"""Stage 7: the theme board. new / strengthening / weakening / dead, with evidence.

Comparison base: the newest saved board older than as_of (data/boards/<date>.json); if none exists
(first run), the engine recomputes the board as it would have looked `compare_days` earlier from
the same history, so the very first board already shows movement.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from .cluster import build_themes
from .config import Settings
from .models import Harvest, Theme
from .prices import Prices
from .score import score_theme, volume

STATUS_ORDER = ["new", "strengthening", "steady", "weakening", "dead"]


@dataclass
class Board:
    as_of: date
    themes: list[Theme]
    status: dict[str, str]
    prev_score: dict[str, float | None]
    compared_to: str
    meta: dict = field(default_factory=dict)
    radar: dict = field(default_factory=dict)
    feeds: dict = field(default_factory=dict)
    management: dict = field(default_factory=dict)   # theme -> on-record management summary (transcript engine)
    deepdives: list = field(default_factory=list)    # transcript-engine dossiers linked to themes


def compute(h: Harvest, s: Settings, as_of: date, prices: Prices | None) -> tuple[list[Theme], dict]:
    themes, meta = build_themes(h, s, as_of)
    size = len(h.cohorts) or len({m.handle.lower() for m in h.mentions if m.handle}) or 1
    # independent cohort size: grouped handles count once
    if h.cohorts:
        size = len({s.source_id(x) for x in h.cohorts})
    meta["cohort_size"] = size
    vol = volume(h.mentions, s, as_of)
    meta["volume_recent_prior"] = vol
    for t in themes:
        score_theme(t, s, as_of, h.cohorts, size, prices, vol)
    themes.sort(key=lambda t: -t.score)
    return themes, meta


def _load_prev(s: Settings, as_of: date) -> tuple[dict[str, float], str] | None:
    d = s.data_dir / "boards"
    if not d.is_dir():
        return None
    best = None
    for p in d.glob("????-??-??.json"):
        try:
            day = date.fromisoformat(p.stem)
        except ValueError:
            continue
        if day < as_of and (best is None or day > best[0]):
            best = (day, p)
    if not best:
        return None
    try:
        raw = json.loads(best[1].read_text(encoding="utf-8"))
        return {t["key"]: float(t["score"]) for t in raw.get("themes", []) if t.get("status") != "dead"}, f"saved board {best[0]}"
    except (OSError, ValueError, KeyError):
        return None


def build_board(h: Harvest, s: Settings, as_of: date, prices: Prices | None = None) -> Board:
    themes, meta = compute(h, s, as_of, prices)
    prev = _load_prev(s, as_of)
    if prev is None:
        back = as_of - timedelta(days=s.windows["compare_days"])
        old, _ = compute(h, s, back, prices)
        prev = ({t.key: t.score for t in old if not t.killed_by}, f"recomputed as of {back}")
    prev_scores, compared_to = prev
    mv = s.thresholds["move_points"]
    status, prev_score = {}, {}
    for t in themes:
        p = prev_scores.get(t.key)
        if p is None:  # a merged sub-tag may have been the key before
            p = next((prev_scores[x] for x in t.tags if x in prev_scores), None)
        prev_score[t.key] = p
        if t.killed_by:
            status[t.key] = "dead"
        elif p is None:
            status[t.key] = "new"
        elif t.score - p >= mv:
            status[t.key] = "strengthening"
        elif p - t.score >= mv:
            status[t.key] = "weakening"
        else:
            status[t.key] = "steady"
    themes.sort(key=lambda t: (STATUS_ORDER.index(status[t.key]) == 4, -t.score))
    from .radar import attach, build_radar
    radar = build_radar(s, as_of)
    attach(themes, radar)
    from .transcripts import link_deepdives, load_deepdives, management
    mgmt = management(themes, h.mentions, s, as_of)
    dds = link_deepdives(load_deepdives(s), themes, s, radar)
    from .feeds import build_feeds
    from .harvest import ticker_theme_map
    known = {x for m in h.mentions for x in m.tickers} | s.ai_basket | set(s.ticker_aliases.values())
    feeds = build_feeds(s, as_of, known, ticker_theme_map(h, s),
                        {t.key: set(t.first_order) for t in themes if not t.killed_by})
    meta["dropped_since_compare"] = sorted(k for k in prev_scores if k not in {t.key for t in themes}
                                           and not any(k in t.tags for t in themes))
    return Board(as_of=as_of, themes=themes, status=status, prev_score=prev_score, compared_to=compared_to, meta=meta,
                 radar=radar, feeds=feeds, management=mgmt, deepdives=dds)


def board_json(b: Board) -> dict:
    def ev(m):
        return {"day": m.day.isoformat(), "handle": m.handle, "kind": m.kind, "verified": m.verified,
                "text": m.text, "tickers": m.tickers, "url": m.url, "report": m.report}

    return {
        "as_of": b.as_of.isoformat(), "compared_to": b.compared_to, "meta": b.meta,
        "themes": [{
            "key": t.key, "tags": t.tags, "status": b.status[t.key], "score": t.score,
            "prev_score": b.prev_score[t.key], "direction": t.direction, "scores": t.scores, "notes": t.notes,
            "flags": t.flags, "first_order": t.first_order, "second_order": t.second_order,
            "also_mentioned": t.also_mentioned, "kill_criteria": t.kill_criteria, "killed_by": t.killed_by,
            "theses": [{"id": x.id, "title": x.title, "status": x.status, "confidence": x.confidence} for x in t.theses],
            "calls": [{"day": c.day.isoformat(), "handle": c.handle, "ticker": c.tickers[0], "direction": c.direction,
                       "horizon": c.horizon, "status": c.status, "stop": c.stop, "url": c.url} for c in t.calls],
            "evidence": [ev(m) for m in sorted(t.mentions, key=lambda m: m.day, reverse=True)],
            "management": b.management.get(t.key),
        } for t in b.themes],
        "radar": [{"ticker": r.ticker, "company": r.company, "score": r.score, "size_rank": r.size_rank, "kinds": r.kinds,
                   "themes": r.themes, "red_flag": r.red_flag, "lines": r.lines}
                  for r in sorted(b.radar.values(), key=lambda r: -abs(r.score))],
        "feeds": b.feeds,
        "deepdives": b.deepdives,
    }


def save(b: Board, s: Settings, html: str, md: str) -> dict[str, Path]:
    d = s.data_dir / "boards"
    d.mkdir(parents=True, exist_ok=True)
    stem = b.as_of.isoformat()
    paths = {"json": d / f"{stem}.json", "html": d / f"{stem}.html", "md": d / f"{stem}.md"}
    paths["json"].write_text(json.dumps(board_json(b), indent=1, ensure_ascii=False), encoding="utf-8")
    paths["html"].write_text(html, encoding="utf-8")
    paths["md"].write_text(md, encoding="utf-8")
    return paths
