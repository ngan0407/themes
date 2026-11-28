"""v3: confirmation layer ("actions over talk").

Per ticker, the official records of the last `radar_days` days are turned into a smart-money score:
  insider_buy   value-weighted (log scale from $100k), x1.5 per extra insider in a cluster
  holder_stake  new 13D 1.0, 13D/A 0.3 (an amendment can be a sale as well as a purchase)
  contract      $-weighted (log scale from $7.5m), small business x1.5
  restatement   -1.0 (red flag)
then scaled by a size factor: SEC's company_tickers.json is ordered by market value, so its rank is a free
size proxy (top 500 x0.4, 500-1500 x0.7, rest x1.0) — small caps weigh most, per the design brief.

Outputs: the radar (tickers ranked, with the theme they belong to if any) and per-theme "smart_money"
(0..1), shown next to crowding but kept out of the main score so talk and action stay separately readable.
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from .config import Settings
from .sources import load_events


@dataclass
class RadarRow:
    ticker: str
    company: str
    score: float
    size_rank: int | None
    kinds: dict[str, int] = field(default_factory=dict)
    lines: list[str] = field(default_factory=list)
    themes: list[str] = field(default_factory=list)
    red_flag: bool = False


def size_ranks(s: Settings) -> dict[str, int]:
    p = s.data_dir / "sources" / "company_tickers.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for k, v in sorted(d.items(), key=lambda kv: int(kv[0])):
        out.setdefault(v["ticker"].upper(), int(k))
    return out


def size_factor(rank: int | None) -> float:
    if rank is None:
        return 0.85  # unknown (OTC, foreign, newly listed): treat as smallish
    return 0.4 if rank < 500 else 0.7 if rank < 1500 else 1.0


def _event_points(e: dict) -> float:
    k = e.get("kind")
    amt = e.get("amount_usd") or 0
    if k == "insider_buy":
        m = re.match(r"(\d+) insiders", e.get("actor") or "")
        n = int(m.group(1)) if m else 1
        return min(1.5, max(0.2, math.log10(max(amt, 1e5) / 1e5) / 2 + 0.2)) * (1.5 ** (n - 1))
    if k == "holder_stake":
        return 0.3 if "amended" in (e.get("text") or "") else 1.0
    if k == "contract":
        base = min(1.2, max(0.2, math.log10(max(amt, 7.5e6) / 7.5e6) / 2 + 0.2))
        return base * (1.5 if "small business" in (e.get("actor") or "") else 1.0)
    if k == "restatement":
        return -1.0
    return 0.0


def build_radar(s: Settings, as_of: date, days: int = 14) -> dict[str, RadarRow]:
    start = (as_of - timedelta(days=days)).isoformat()
    ranks = size_ranks(s)
    rows: dict[str, RadarRow] = {}
    raw = defaultdict(float)
    try:
        uni = json.loads((s.root / "config" / "universe.json").read_text(encoding="utf-8"))
        excl = re.compile(uni.get("radar_exclude_name_regex") or r"$^", re.I)
    except (OSError, ValueError, re.error):
        excl = re.compile(r"$^")
    seen = set()
    events = list(load_events(s).values())
    # OpenInsider's cluster page reports the combined total of all insiders ("3 insiders"); the individual
    # purchases on its other page are parts of that total. Keep the cluster row, drop the parts.
    clusters = {(e.get("ticker"), e.get("day")): e.get("amount_usd") or 0 for e in events
                if e.get("kind") == "insider_buy" and re.match(r"\d+ insiders", e.get("actor") or "")}
    events = [e for e in events if not (e.get("kind") == "insider_buy" and (e.get("ticker"), e.get("day")) in clusters
                                        and not re.match(r"\d+ insiders", e.get("actor") or "")
                                        and (e.get("amount_usd") or 0) <= clusters[(e.get("ticker"), e.get("day"))])]
    for e in sorted(events, key=lambda e: e.get("day", "")):
        tk = (e.get("ticker") or "").upper()
        if not tk or not (start <= e.get("day", "") <= as_of.isoformat()) or e.get("kind") == "policy":
            continue
        if excl.search(e.get("company") or ""):
            continue
        # OpenInsider's pages overlap (cluster page + purchases page list the same trade): one trade counts once
        key = (tk, e["kind"], e.get("day"), round(e.get("amount_usd") or 0, -3)) if e["kind"] == "insider_buy" else e["id"]
        if key in seen:
            continue
        seen.add(key)
        tk = s.ticker_aliases.get(tk, tk)
        r = rows.setdefault(tk, RadarRow(ticker=tk, company=e.get("company") or "", score=0.0, size_rank=ranks.get(tk)))
        r.kinds[e["kind"]] = r.kinds.get(e["kind"], 0) + 1
        r.lines.append(f"{e['day']} {e['kind'].replace('_', ' ')}: {e.get('text', '')[:160]}")
        raw[tk] += _event_points(e)
        r.red_flag = r.red_flag or e["kind"] == "restatement"
    for tk, r in rows.items():
        r.score = round(raw[tk] * size_factor(r.size_rank), 2)
    return rows


def attach(themes, radar: dict[str, RadarRow]) -> None:
    """Per-theme smart-money score from the radar rows of its tickers; rows learn their themes."""
    for t in themes:
        tks = set(t.first_order) | set(t.second_order) | set(t.also_mentioned)
        pos = sum(max(radar[x].score, 0) for x in tks if x in radar)
        neg = sum(min(radar[x].score, 0) for x in tks if x in radar)
        t.scores["smart_money"] = round(max(0.0, 1 - math.exp(-pos / 2)) + max(-0.5, neg / 4), 2)
        hits = [x for x in tks if x in radar]
        if hits:
            parts = []
            for x in sorted(hits):
                kinds = ", ".join(k.replace("_", " ") + " " + str(n) for k, n in radar[x].kinds.items())
                parts.append(f"{x} ({kinds})")
            t.notes["smart_money"] = "records on " + ", ".join(parts)
        for x in hits:
            radar[x].themes.append(t.key)
