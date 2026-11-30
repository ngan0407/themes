"""Transcript engine as a read-only source (on-record management evidence).

Reads the transcript engine's drop-in files (E:\\Claude_Projects\\Transcripts by default, config inputs.transcripts_root):
  data/transcripts/<TICKER>/<date>_<slug>.json   per-event records with signals (quote, direction, confidence, links)
  reports/deepdive/<date>_<slug>.json            theme dossiers (obvious / hidden / at-risk companies with quotes)
  config/deepdive/<slug>.json                     deep-dive requests (only read here, for an explicit theme_key)

Management statements are data, not people: they never count toward breadth, never create a theme and never
feed acceleration. One event confirming (or challenging) a theme counts as one data point in the evidence mix,
however many sentences say it. Missing folder or bad files: the engine carries on without them.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

from .config import Settings
from .models import Harvest, Mention

CONF_RANK = {"High": 0, "Medium": 1, "Low": 2}
# signal types that say something about the business (evasions and reported changes are shown, never scored)
SCORED_TYPES = {"guidance", "supply_demand", "theme", "metric_change", "drift"}
# safe-harbour and risk-factor boilerplate is not a management view on anything
BOILERPLATE_RE = re.compile(r"forward[- ]looking|could cause actual results|factors that could|risks and uncertainties|"
                            r"differ materially|risk factors|^[▪•]?\s*(?:our|the) (?:ability|complex)|we undertake no obligation",
                            re.I)
DD_NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(.+)\.json$")


def _day(x: str) -> date | None:
    try:
        return date.fromisoformat((x or "")[:10])
    except ValueError:
        return None


def load_records(s: Settings) -> list[dict]:
    root = s.transcripts_root
    if not root or not (root / "data" / "transcripts").is_dir():
        return []
    out = []
    for p in sorted((root / "data" / "transcripts").glob("*/*.json")):
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(r, dict) and r.get("ticker") and _day(r.get("date", "")):
            r["_file"] = p.name
            out.append(r)
    return out


def load_deepdives(s: Settings) -> list[dict]:
    root = s.transcripts_root
    if not root or not (root / "reports" / "deepdive").is_dir():
        return []
    out = []
    for p in sorted((root / "reports" / "deepdive").glob("*.json")):
        m = DD_NAME_RE.match(p.name)
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or not m:
            continue
        d["_date"], d["_slug"] = m[1], m[2]
        req = root / "config" / "deepdive" / f"{m[2]}.json"
        try:  # the request may carry the theme key it was raised for (requests written by this engine do)
            d.setdefault("theme_key", json.loads(req.read_text(encoding="utf-8")).get("theme_key"))
        except (OSError, ValueError):
            pass
        out.append(d)
    return out


def signal_themes(sig: dict, ticker: str, vocab: set[str], tmap: dict[str, list[str]], s: Settings) -> set[str]:
    """A signal joins a theme by tag (its own theme tag or the transcript engine's links). Only a signal with no theme
    of its own (plain guidance, supply/demand) joins by ticker, through the ticker's usual theme: a statement already
    about another topic (a consumer unit, say) must not be pulled into the company's theme."""
    tag = s.aliases.get((sig.get("tag") or "").lower(), (sig.get("tag") or "").lower())
    if tag in vocab and tag not in s.context_tags:
        return {tag}  # the statement's own topic wins over company-level links
    tags = {s.aliases.get(t, t) for t in (sig.get("links") or {}).get("themes", []) or []}
    tags = {t for t in tags if t and t not in s.context_tags}
    if not tags and sig.get("type") in ("guidance", "supply_demand"):
        tags = {t for t in tmap.get(ticker, []) if t not in s.context_tags}
    return tags


def tag_transcripts(h: Harvest, s: Settings) -> None:
    from .harvest import ticker_theme_map
    recs = load_records(s)
    if not recs:
        if s.transcripts_root:
            h.sources["transcripts"] = f"not found at {s.transcripts_root} (skipped)"
        return
    vocab = set(s.keywords) | {t for t, n in Counter(t for m in h.mentions for t in m.tags).items()
                               if n >= 2 and t not in s.context_tags}
    tmap = ticker_theme_map(h, s)
    n_sig = 0
    for r in recs:
        tk = s.ticker_aliases.get(r["ticker"].upper(), r["ticker"].upper())
        best: dict[tuple[str, str], dict] = {}
        for sig in r.get("signals") or []:
            q = sig.get("quote") or ""
            # risk-factor lists come as bullets or semicolon-separated phrases
            if sig.get("type") not in SCORED_TYPES or not q or BOILERPLATE_RE.search(q) or q.lstrip().startswith("▪") \
                    or q.count(";") >= 2:
                continue
            n_sig += 1
            d = sig.get("direction") or "new"
            for th in signal_themes(sig, tk, vocab, tmap, s):
                k = (th, d)
                if k not in best or CONF_RANK.get(sig.get("confidence"), 3) < CONF_RANK.get(best[k].get("confidence"), 3):
                    best[k] = sig
        day = _day(r["date"])
        for (th, d), sig in best.items():
            h.mentions.append(Mention(
                id=f"tr:{r['_file']}:{th}:{d}", source="transcript", day=day, handle=f"transcript:{tk}",
                text=f"{sig.get('speaker') or r.get('company')}: {sig['quote']}", tickers=[tk], tags=[th], kind="data",
                # on record either way; a challenge counts against the theme in the evidence mix
                verified="contradicted" if d == "challenges" else "verified", url=r.get("source_url", ""),
                report=f"transcript:{r.get('source_kind', '')}:{r.get('event_type', '')}", direction=d))
    h.sources["transcript records"] = len(recs)
    h.sources["transcript signals"] = n_sig


def management(themes, mentions, s: Settings, as_of: date, days: int = 120) -> dict[str, dict]:
    """Per theme: what management said on the record in the last `days` days (one item per event, theme and direction).
    Looks further back than the scoring window: companies report quarterly."""
    out: dict[str, dict] = {}
    start = as_of - timedelta(days=days)
    tr = [m for m in mentions if m.source == "transcript" and start <= m.day <= as_of]
    for t in themes:
        tagset = set(t.tags)
        ms = [m for m in tr if tagset & set(m.tags)]
        if not ms:
            continue
        by = defaultdict(list)
        for m in ms:
            by[m.direction].append(m)
        pick = lambda xs: [{"ticker": m.tickers[0], "day": m.day.isoformat(), "quote": m.text, "url": m.url,  # noqa: E731
                            "source": m.report.split(":")[1] if ":" in m.report else ""}
                           for m in sorted(xs, key=lambda m: m.day, reverse=True)[:3]]
        out[t.key] = {"confirms": len(by["confirms"]), "challenges": len(by["challenges"]), "new": len(by["new"]),
                      "companies": sorted({m.tickers[0] for m in ms}), "events": len({m.id.split(":")[1] for m in ms}),
                      "top_confirms": pick(by["confirms"]), "top_challenges": pick(by["challenges"]),
                      "top_new": pick(by["new"])}
        c, ch = len(by["confirms"]), len(by["challenges"])
        t.notes["management"] = f"on record ({days}d): {c} confirm, {ch} challenge, {len(by['new'])} new, " \
                                f"from {', '.join(out[t.key]['companies'][:6])}"
        if c and c > ch:
            t.flags.append("management confirms")
        if ch and ch >= c:
            t.flags.append("management challenges")
    return out


def link_deepdives(dds: list[dict], themes, s: Settings, radar: dict) -> list[dict]:
    """Dossier -> themes (explicit theme_key, else theme keywords in its title/thesis/terms, else shared tickers);
    hidden beneficiaries cross-checked against the smart-money radar."""
    from .harvest import _kw_hit
    out = []
    for d in dds:
        text = " ".join([d.get("theme", ""), d.get("thesis", ""), " ".join(d.get("search_terms", []))])
        comp = d.get("companies") or []
        tks = {c.get("ticker") for c in comp if c.get("class") in ("obvious", "hidden")}
        linked = []
        for t in themes:
            if t.killed_by:
                continue
            if d.get("theme_key") and d["theme_key"] in t.tags:
                linked.append(t.key)
            elif not d.get("theme_key") and (any(_kw_hit(tag, text, s) for tag in t.tags)
                                             or len(tks & set(t.first_order)) >= 2):
                linked.append(t.key)

        def row(c):
            q = (c.get("quotes") or [{}])[0]
            r = radar.get(c.get("ticker"))
            return {"ticker": c.get("ticker"), "company": c.get("company", ""), "reason": c.get("score_reason", ""),
                    "quote": (q.get("quote") or "")[:300], "date": q.get("date", ""), "source": q.get("source_kind", ""),
                    "url": q.get("url", ""),
                    "radar": (", ".join(f"{k.replace('_', ' ')} x{n}" for k, n in r.kinds.items()) if r else ""),
                    "red_flag": bool(r and r.red_flag)}
        by = defaultdict(list)
        for c in comp:
            by[c.get("class", "")].append(c)
        out.append({"slug": d["_slug"], "date": d["_date"], "theme": d.get("theme", ""), "thesis": d.get("thesis", ""),
                    "status": d.get("status", ""), "linked_themes": linked,
                    "counts": {k: len(v) for k, v in by.items()},
                    "hidden": [row(c) for c in by["hidden"][:12]], "obvious": [row(c) for c in by["obvious"][:8]],
                    "at_risk": [row(c) for c in by["at_risk"][:8]],
                    "kill_criteria": d.get("kill_criteria", []), "gaps": d.get("gaps", [])})
        for t in themes:
            if t.key in linked:
                t.notes["deepdive"] = f"deep dive {d['_date']} ({d.get('status', '')}): {len(by['hidden'])} hidden, " \
                                      f"{len(by['obvious'])} obvious, {len(by['at_risk'])} at risk"
    return out


# ---------------------------------------------------------------- deep-dive hand-off (theme chat -> transcripts)

def slugify(x: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", x.lower()).strip("-")[:60]


def build_request(board: dict, theme_key: str, *, slug: str | None = None, title: str | None = None,
                  thesis: str = "", terms: list[str] | None = None, source: dict | None = None,
                  keywords: dict[str, list[str]] | None = None, labels: dict[str, str] | None = None) -> dict:
    """A request in the transcript engine's config/deepdive/<slug>.json format, pre-filled from the theme board:
    candidates (theme tickers, radar names in the theme), cohort context (strongest people evidence), kill criteria."""
    th = next((t for t in board.get("themes", []) if t["key"] == theme_key or theme_key in t.get("tags", [])), None)
    if th is None:
        raise KeyError(f"theme '{theme_key}' is not on the board of {board.get('as_of')}")
    label = (labels or {}).get(th["key"], th["key"])
    kw = [w for tag in th.get("tags", []) for w in (keywords or {}).get(tag, [])]
    people = [e for e in th.get("evidence", []) if not e["handle"].startswith(("records:", "transcript:"))]
    radar_in = [r["ticker"] for r in board.get("radar", []) if th["key"] in r.get("themes", []) and r["score"] > 0]
    return {
        "slug": slug or slugify(title or label),
        "theme": title or label,
        "thesis": thesis or f"{label}: who benefits on the record, beyond the names the cohort already trades.",
        "status": "unconfirmed",
        "theme_key": th["key"],
        "requested_by": "theme-engine",
        "requested_on": board.get("as_of"),
        "source": source or {"who": "theme engine board", "date": board.get("as_of"),
                             "summary": f"{label}: score {th['score']:.1f}, {th['status']}, {th['direction']}"},
        "confirmed": [],
        "interpretation": [],
        "cohort_context": [f"{e['handle'].split(':')[-1]}: {e['text'][:200]}" for e in people[:6]],
        "search_terms": list(dict.fromkeys((terms or []) + kw)),
        "risk_terms": [],
        "candidates": {"obvious": th.get("first_order", [])[:8],
                       "hidden": list(dict.fromkeys(th.get("second_order", [])[:8] + radar_in))[:10],
                       "at_risk": []},
        "kill_criteria": th.get("kill_criteria", [])[:3],
        "quarters": 8, "max_hits_per_term": 300, "docs_per_company": 2, "max_docs": 250,
        "candidate_query_terms": list(dict.fromkeys((terms or []) + kw))[:8],
    }


def write_request(s: Settings, req: dict, force: bool = False) -> Path:
    """Drop the request into the transcript engine's request folder (the agreed drop-in point) and keep a copy here.
    Never overwrites an existing request unless forced."""
    if not s.transcripts_root or not s.transcripts_root.is_dir():
        raise FileNotFoundError(f"transcript engine folder not found: {s.transcripts_root}")
    dst = s.transcripts_root / "config" / "deepdive" / f"{req['slug']}.json"
    if dst.exists() and not force:
        raise FileExistsError(f"{dst} exists; pick another slug or pass --force")
    body = json.dumps(req, indent=1, ensure_ascii=False)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(body, encoding="utf-8")
    mine = s.data_dir / "deepdive_requests" / f"{req['slug']}.json"
    mine.parent.mkdir(parents=True, exist_ok=True)
    mine.write_text(body, encoding="utf-8")
    return dst
