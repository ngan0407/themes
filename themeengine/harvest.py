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

# actions = someone did something with money, a filing, a vote, a contract or a rule (design brief)
ACTION_RE = re.compile(
    r"\b(bought|buys|buying|purchas\w*|sold(?! out)|sells|selling (?:shares|stock|stake)|form ?4|13d|13g|"
    r"filed|filing|awarded|wins? (?:a |the )?\$?[\w.]* ?contract|contract (?:win|award)\w*|"
    r"voted|votes|permit(?:s|ted)?|tariffs? (?:imposed|announced|raised|on)|export controls? (?:on|tighten\w*|imposed)|"
    r"entity list|ban(?:ned|s)? |signed|acquir\w*|stake|buyback|repurchas\w*|insider buy\w*|purchase orders?)\b",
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


TAG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,23}$")
MATRIX_ROW_RE = re.compile(r"·\s*Stance:", re.I)


def norm_tag(tag: str, s: Settings) -> str:
    t = re.sub(r"\s+", "-", str(tag).strip().lower().lstrip("#"))
    return s.aliases.get(t, t)


def split_tags(raw: list, s: Settings) -> tuple[list[str], list[str]]:
    """(theme tags, section headings). A heading is a configured section prefix or anything that
    is not a short lower-case-with-dashes tag (the reports sometimes tag a finding with its section)."""
    tags, secs = set(), set()
    for x in raw or []:
        if not str(x).strip():
            continue
        t = norm_tag(x, s)
        if not TAG_RE.match(t) or any(t.startswith(p) for p in s.sections):
            secs.add(t)
        else:
            tags.add(t)
    return sorted(tags), sorted(secs)


def norm_ticker(t: str, s: Settings | None = None) -> str:
    x = str(t).strip().lstrip("$").upper()
    return s.ticker_aliases.get(x, x) if s else x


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
            tags, secs = split_tags(it.get("themes"), s)
            if MATRIX_ROW_RE.search(claim) or any(any(x.startswith(p) for p in s.matrix_sections) for x in secs):
                continue  # ticker-matrix table row: duplicates the calls file
            mid = _mid("ins", day, claim)
            if mid in seen:
                continue
            seen.add(mid)
            verified = str(it.get("verified") or "n/a")
            handle = str(it.get("source_handle") or "").strip().lstrip("@")
            if handle.lower() in ("n/a", "na", "none", "-", "?"):
                handle = ""
            h.mentions.append(Mention(
                id=mid, source="x-insight", day=day, handle=handle,
                text=claim,
                tickers=sorted({norm_ticker(t, s) for t in it.get("tickers") or [] if str(t).strip()}),
                tags=tags, early=any(any(x.startswith(p) for p in s.early_sections) for x in secs),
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
            day, tk = _day(c.get("made_at")), norm_ticker(c.get("ticker") or "", s)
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
    h.sources["x-insights kept"] = sum(1 for m in h.mentions if m.source == "x-insight")
    return h


def harvest(s: Settings) -> Harvest:
    """All sources. v0: X system only; later versions append Discord, transcripts, news."""
    h = harvest_x(s)
    validate_tags(h, s)
    tag_discord(h, s)
    tag_records(h, s)
    from .transcripts import tag_transcripts
    tag_transcripts(h, s)
    return h


POLICY_TAGS = ("tariffs", "export-controls", "china")


def tag_records(h: Harvest, s: Settings) -> None:
    """v2: official records pulled by `run.py pull` (data/sources/events.jsonl) -> verified action evidence."""
    from collections import Counter
    from .sources import load_events
    evs = load_events(s)
    if not evs:
        return
    vocab = set(s.keywords) | {t for t, n in Counter(t for m in h.mentions for t in m.tags).items()
                               if n >= 2 and t not in s.context_tags}
    tmap = ticker_theme_map(h, s)
    kinds = Counter()
    for e in evs.values():
        try:
            day = date.fromisoformat(e.get("day", "")[:10])
        except ValueError:
            continue
        tk = s.ticker_aliases.get((e.get("ticker") or "").upper(), (e.get("ticker") or "").upper())
        tickers = [tk] if tk else []
        # formal filing language matches keywords loosely ("CEO", "Bureau of Industry and Security", "original
        # equipment manufacturer"), so records join themes through their ticker's usual theme; only trade-policy
        # notices are keyword-tagged, and only into the policy themes
        tags = ({t for t in POLICY_TAGS if t in vocab and _kw_hit(t, e.get("text", ""), s)}
                if e.get("kind") == "policy" else set())
        for x in tickers:
            tags.update(tmap.get(x, []))
        h.mentions.append(Mention(
            id="ev" + e["id"], source="records", day=day, handle=f"records:{e.get('source', 'record')}", text=e.get("text", ""),
            tickers=tickers, tags=sorted(tags), kind="action", verified="verified", url=e.get("url", ""),
            report=f"{e.get('source')}:{e.get('kind')}", direction=e.get("kind", "")))
        kinds[e.get("kind", "?")] += 1
    for k, v in kinds.items():
        h.sources[f"records {k}"] = v


def ticker_theme_map(h: Harvest, s: Settings) -> dict[str, list[str]]:
    """ticker -> tags it mostly appears under in text-checked X findings (>= 2 findings, >= 40%)."""
    from collections import Counter, defaultdict
    per: dict[str, Counter] = defaultdict(Counter)
    tot: Counter = Counter()
    for m in h.mentions:
        if m.source != "x-insight":
            continue
        for x in m.tickers:
            if x in s.index_like:
                continue
            tot[x] += 1
            for t in m.tags:
                if t not in s.context_tags:
                    per[x][t] += 1
    return {x: [t for t, n in c.items() if n >= 2 and n >= 0.4 * tot[x]] for x, c in per.items()}


def tag_discord(h: Harvest, s: Settings) -> None:
    """Add Discord mentions, tagged by keyword (config keywords + X tag vocabulary) and by the
    tickers' usual X themes."""
    from collections import Counter
    from .discord import harvest_discord
    known = {x for m in h.mentions for x in m.tickers} | s.ai_basket | set(s.ticker_aliases.values())
    ms, stats = harvest_discord(s, known, h.cohorts)
    if not ms and not stats:
        return
    vocab = set(s.keywords) | {t for t, n in Counter(t for m in h.mentions for t in m.tags).items()
                               if n >= 2 and t not in s.context_tags}
    tmap = ticker_theme_map(h, s)
    for m in ms:
        m.tickers = sorted({s.ticker_aliases.get(x, x) for x in m.tickers})
        tags = {t for t in vocab if _kw_hit(t, m.text, s)}
        for x in m.tickers:
            tags.update(tmap.get(x, []))
        m.tags = sorted(tags)
    h.mentions.extend(ms)
    for k, v in stats.items():
        h.sources[f"discord {k}"] = v


def _kw_hit(tag: str, text: str, s: Settings) -> bool:
    words = s.keywords.get(tag) or [w for w in re.split(r"[-\s]+", tag) if len(w) >= 3] or [tag]
    low = text.lower()
    # short keywords (leo, btc, sic, hbm...) must be whole words (plural ok); longer ones match as prefixes
    return any(re.search(r"(?<![a-z])" + re.escape(w.strip()) + (r"(?:s|es)?(?![a-z])" if len(w.strip()) <= 4 else ""), low)
               for w in words)


def validate_tags(h: Harvest, s: Settings) -> None:
    """Drop theme tags the finding's own text doesn't support (the X reports' early tags are noisy).
    Pass 1: tags whose keywords appear in the text are kept; their tickers become anchors (a ticker
    seen in >= 2 text-checked findings of that tag). Pass 2: an unsupported tag survives only if the
    finding names an anchor ticker for it."""
    from collections import Counter, defaultdict
    anchors: dict[str, Counter] = defaultdict(Counter)
    tick_total: Counter = Counter()
    ok: dict[str, set[str]] = {}
    for m in h.mentions:
        if m.source != "x-insight":
            continue
        ok[m.id] = {t for t in m.tags if t in s.context_tags or _kw_hit(t, m.text, s)}
        tick_total.update(set(m.tickers))
        for t in ok[m.id]:
            if t not in s.context_tags:
                anchors[t].update(set(m.tickers))
    dropped = 0
    for m in h.mentions:
        if m.id not in ok:
            continue
        keep = []
        for t in m.tags:
            # anchor = ticker seen in >= 2 text-checked findings of this tag that make up >= 25% of
            # all its findings (so NVDA, mentioned everywhere, can't vouch for every tag)
            if t in ok[m.id] or any(anchors[t][x] >= 2 and anchors[t][x] >= 0.25 * tick_total[x]
                                    for x in m.tickers if x not in s.index_like):
                keep.append(t)
            else:
                dropped += 1
        m.tags = keep
    h.sources["x-tags dropped (unsupported by text)"] = dropped
