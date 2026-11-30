"""Automated Discord channels (bots and pennycheck's own AI agent) as a separate feed layer.

Bot posts are read in full like the human channels, but they are reports of public sources, not people:
they never count toward breadth and never enter the theme score. The board shows them in their own
section: what each feed posted in the window, which tickers they named, and where those tickers meet a
current theme (confirmation) or no theme at all (off-radar candidates).
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from .config import Settings
from .discord import UPPER_RE, _load_msgs, is_feed, load_cfg, store_dir

NOISE_RE = re.compile(r"^(Image|GIF|Video)$|^\d+$", re.M)
# bots name companies in fixed formats: $TICK, "TICK (Company)" / "TICK (NASDAQ)", movers "TICK +10.8%",
# and SEC RSS cards "SCHEDULE 13D/A - Company (CIK) (Subject)"
CASH_RE = re.compile(r"\$([A-Z]{1,5})\b")
PAREN_RE = re.compile(r"(?<![A-Za-z$])([A-Z]{2,5}) \((?:NASDAQ|NYSE|AMEX|OTC|SIX|KOSDAQ|TSE|[A-Z][a-z])")
MOVER_RE = re.compile(r"(?<![A-Za-z$])([A-Z]{2,5}) [+\-\u2212]\d{1,3}(?:\.\d+)?%")
SEC_SUBJECT_RE = re.compile(r"SCHEDULE 13D(?:/A)? - (.+?) \((\d{10})\) \(Subject\)")


def cik_tickers(s: Settings) -> dict[int, str]:
    import json
    try:
        d = json.loads((s.data_dir / "sources" / "company_tickers.json").read_text(encoding="utf-8"))
        return {int(v["cik_str"]): v["ticker"] for v in d.values()}
    except (OSError, ValueError, KeyError):
        return {}


def feed_tickers(text: str, known: set[str], stop: set[str], ciks: dict[int, str]) -> list[str]:
    out = set(CASH_RE.findall(text)) | set(PAREN_RE.findall(text)) | set(MOVER_RE.findall(text))
    out |= {ciks[int(c)] for _, c in SEC_SUBJECT_RE.findall(text) if int(c) in ciks}
    # bare words only when already known to the engine (X tickers, AI basket), never jargon
    out |= {t for t in UPPER_RE.findall(text) if t in known and len(t) >= 3}
    return sorted(t for t in out if t not in stop)


def feed_text(m: dict) -> str:
    """A bot post's content: its text plus its embed card (RSS and filing bots post embeds only)."""
    parts = [m.get("text") or "", m.get("embed") or ""]
    t = "\n".join(p for p in parts if p.strip())
    return NOISE_RE.sub("", t).strip()


def build_feeds(s: Settings, as_of: date, known_tickers: set[str], ticker_themes: dict[str, list[str]],
                theme_tickers: dict[str, set[str]], days: int = 7) -> dict:
    cfg = load_cfg(s)
    stop = {w.upper() for w in cfg.get("ticker_stopwords", []) + cfg.get("feed_ticker_stopwords", [])}
    ciks = cik_tickers(s)
    known = {t.upper() for t in known_tickers} | {t.upper() for t in cfg.get("extra_known_tickers", [])}
    start = as_of - timedelta(days=days)
    out = {"days": days, "channels": [], "items": [], "tickers": {}, "theme_hits": {}}
    tk_hits: dict[str, dict] = defaultdict(lambda: {"n": 0, "channels": set(), "themes": set()})
    theme_hits: Counter = Counter()
    for guild, sv in (cfg.get("servers") or {}).items():
        auto = sv.get("automated_channels") or {}
        if not auto:
            continue
        skip = set(sv.get("feed_skip_channels", []))
        msgs = [m for m in _load_msgs(store_dir(s, guild)).values() if is_feed(m, sv)]
        per_ch: dict[str, list[dict]] = defaultdict(list)
        for m in msgs:
            per_ch[m["ch"]].append(m)
        for cid, info in auto.items():
            ms = sorted(per_ch.get(cid, []), key=lambda m: m["ts"])
            name = info["name"]
            win = [m for m in ms if _day(m["ts"]) and start < _day(m["ts"]) <= as_of]
            ctk: Counter = Counter()
            for m in win:
                if name in skip:
                    continue
                text = feed_text(m)
                if not text:
                    continue
                tks = [x for x in feed_tickers(text, known, stop, ciks) if x not in s.index_like]
                tks = sorted({s.ticker_aliases.get(x, x) for x in tks})
                per_tk = {x: set(ticker_themes.get(x, [])) | {k for k, v in theme_tickers.items() if x in v} for x in tks}
                themes = sorted(set().union(*per_tk.values())) if per_tk else []
                ctk.update(tks)
                for x in tks:
                    h = tk_hits[x]
                    h["n"] += 1
                    h["channels"].add(name)
                    h["themes"].update(per_tk[x])
                theme_hits.update(themes)
                out["items"].append({"channel": name, "category": info.get("category", ""), "ts": m["ts"],
                                     "author": m.get("author"), "text": text[:2500], "tickers": tks, "themes": themes,
                                     "links": m.get("links") or [], "atts": m.get("atts", 0),
                                     "url": f"https://discord.com/channels/{guild}/{cid}/{m['id']}"})
            out["channels"].append({"name": name, "category": info.get("category", ""), "what": info.get("what", ""),
                                    "total": len(ms), "window": len(win), "skipped": name in skip,
                                    "last_ts": ms[-1]["ts"] if ms else None,
                                    "top_tickers": [x for x, _ in ctk.most_common(8)]})
    out["items"].sort(key=lambda i: i["ts"], reverse=True)
    out["tickers"] = {x: {"n": h["n"], "channels": sorted(h["channels"]), "themes": sorted(h["themes"])}
                      for x, h in sorted(tk_hits.items(), key=lambda kv: -kv[1]["n"])}
    out["theme_hits"] = dict(theme_hits)
    return out


def _day(ts: str) -> date | None:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).date()
    except (ValueError, AttributeError):
        return None
