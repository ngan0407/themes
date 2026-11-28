"""Stage 1: harvest mentions from other systems' outputs (read-only).

v0 source: the X consensus system's reports folder
  reports/*.insights.json   findings  {day, claim, tickers, themes, source_handle, source_url, verified, theses, calls}
  reports/*.calls.json      calls     {handle, ticker, direction, horizon, made_at, stop, status, quote, notes, ...}
  reports/theses.json       theses    {id, title, status, confidence, supporters, opposers, invalidation, history}
  config/handles.json       cohort labels (optional)

Files are only opened for reading. Bad entries are skipped with a warning; a missing folder gives
an empty harvest, never an error.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path

from .config import Settings
from .models import Harvest, Mention, ThesisRec

ACTION_RE = re.compile(
    r"\b(bought|buys|buying|purchas\w*|sold|sells|selling|form ?4|13d|13g|filed|filing|files|awarded|award|"
    r"contract|voted|votes|permit\w*|tariff\w*|export control\w*|ban(ned|s)?|signed|acquir\w*|stake|"
    r"buyback|repurchas\w*|insider buy\w*|purchase orders?|backlog)\b",
    re.I,
)
NUMBER_RE = re.compile(r"(\d[\d,.]*\s?(%|bn|b\b|m\b|mn|k\b|x\b|gw|mw|bps)|\$\s?\d)", re.I)


def _day(v) -> date | None:
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if not v:
        return None
    s = str(v).strip()
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(s[:10])
        except ValueError:
            return None


def norm_tag(tag: str, s: Settings) -> str:
    t = re.sub(r"\s+", "-", str(tag).strip().lower().lstrip("#"))
    return s.aliases.get(t, t)


def norm_ticker(t: str) -> str:
    return str(t).strip().lstrip("$").upper()


def classify(text: str, verified: str) -> str:
    """opinion / data / action, from the claim text and its verification state."""
    if ACTION_RE.search(text):
        return "action"
    if verified in ("verified", "partly") or NUMBER_RE.search(text):
        return "data"
    return "opinion"


def _mid(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def _load_json(path: Path, warnings: list[str]):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        warnings.append(f"{path.name}: unreadable ({exc.__class__.__name__}: {exc})"[:300])
        return None


def load_cohorts(x_root: Path) -> dict[str, str]:
    p = x_root / "config" / "handles.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    out = {}
    for a in d.get("analysts", []):
        if a.get("handle"):
            out[a["handle"].lower()] = str(a.get("cohort", "")).upper()
    return out


def harvest_x(s: Settings) -> Harvest:
    h = Harvest(mentions=[], theses=[], cohorts={}, warnings=[], sources={})
    if not s.x_root:
        h.warnings.append("X system path not set; harvest is empty")
        return h
    rep = s.x_root / "reports"
    if not rep.is_dir():
        h.warnings.append(f"X reports folder not found: {rep}")
        return h
    h.cohorts = load_cohorts(s.x_root)
    seen: set[str] = set()

    # insights
    files = sorted(rep.glob("*.insights.json"))
    h.sources["x-insights files"] = len(files)
    for f in files:
        d = _load_json(f, h.warnings)
        if not isinstance(d, dict):
            continue
        report = str(d.get("report") or f.name.replace(".insights.json", ""))
        for i, it in enumerate(d.get("insights") or []):
            if not isinstance(it, dict):
                continue
            day, claim = _day(it.get("day")), str(it.get("claim") or "").strip()
            if not day or len(claim) < 8:
                h.warnings.append(f"{f.name} #{i}: missing day or claim, skipped")
                continue
            mid = _mid("ins", day, claim)
            if mid in seen:
                continue
            seen.add(mid)
            verified = str(it.get("verified") or "n/a")
            h.mentions.append(Mention(
                id=mid, source="x-insight", day=day, handle=str(it.get("source_handle") or "").lstrip("@"),
                text=claim,
                tickers=sorted({norm_ticker(t) for t in it.get("tickers") or [] if str(t).strip()}),
                tags=sorted({norm_tag(t, s) for t in it.get("themes") or [] if str(t).strip()}),
                kind=classify(claim, verified), verified=verified, url=str(it.get("source_url") or ""),
                report=report, theses=[str(x) for x in it.get("theses") or []],
            ))

    # calls (same call can be re-emitted in later files with new evidence: keep the latest copy)
    files = sorted(rep.glob("*.calls.json"))
    h.sources["x-calls files"] = len(files)
    calls: dict[str, Mention] = {}
    for f in files:
        d = _load_json(f, h.warnings)
        if not isinstance(d, dict):
            continue
        report = str(d.get("report") or f.name.replace(".calls.json", ""))
        for i, c in enumerate(d.get("calls") or []):
            if not isinstance(c, dict):
                continue
            day, tk = _day(c.get("made_at")), norm_ticker(c.get("ticker") or "")
            direction = str(c.get("direction") or "").lower()
            if not day or not tk or direction not in ("long", "short") or not c.get("handle"):
                h.warnings.append(f"{f.name} #{i}: incomplete call, skipped")
                continue
            handle = str(c["handle"]).lstrip("@")
            key = _mid("call", handle.lower(), tk, direction, c.get("made_at"), c.get("source_post_id") or "")
            text = " ".join(x for x in [str(c.get("quote") or ""), str(c.get("notes") or ""),
                                         str(c.get("thesis_check") or "")] if x).strip()
            try:
                stop = float(c["stop"]) if c.get("stop") is not None else None
            except (TypeError, ValueError):
                stop = None
            calls[key] = Mention(
                id=key, source="x-call", day=day, handle=handle, text=text or f"{direction} {tk}",
                tickers=[tk], kind="call", report=report, direction=direction,
                horizon=str(c.get("horizon") or "tactical"), status=str(c.get("status") or "open"), stop=stop,
                url=(f"https://x.com/{handle}/status/{c['source_post_id']}" if c.get("source_post_id") else ""),
            )
    h.mentions.extend(calls.values())

    # theses
    tp = rep / "theses.json"
    if tp.is_file():
        d = _load_json(tp, h.warnings)
        for t in (d or {}).get("theses") or []:
            if not isinstance(t, dict) or not t.get("id"):
                continue
            h.theses.append(ThesisRec(
                id=str(t["id"]), title=str(t.get("title") or t["id"]), status=str(t.get("status") or "active"),
                confidence=str(t.get("confidence") or "Low"), opened=_day(t.get("opened")),
                updated=_day(t.get("updated")),
                supporters=[str(x).lstrip("@") for x in t.get("supporters") or []],
                opposers=[str(x).lstrip("@") for x in t.get("opposers") or []],
                invalidation=str(t.get("invalidation") or ""),
                history=[e for e in t.get("history") or [] if isinstance(e, dict)],
            ))
        h.sources["x-theses"] = len(h.theses)
    return h


def harvest(s: Settings) -> Harvest:
    """All sources. v0: X system only; later versions append Discord, transcripts, news."""
    return harvest_x(s)
