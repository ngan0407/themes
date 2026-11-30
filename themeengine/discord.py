"""v1: Discord human channels (read-only).

Reading happens in Chrome (Claude in Chrome, page DOM only: no typing, no clicks in message boxes, no
API token). The reader produces a batch file:

  {"server", "guild", "fetched_at", "reader",
   "channels": {"<channel id>": {"name", "stat": {n, first, last, reachedEnd, reachedStart, reachedStop,
                                                  wrong, stop_at},
                                 "msgs": [{id, author, ts, text, embed, reply, atts, links, bot}]}}}

`import_batch` merges it into data/discord/<guild>/messages.jsonl (one message per line, deduplicated
by id; a later copy replaces an earlier one, e.g. an edit) and updates data/discord/<guild>/state.json:
per channel the newest message id read (the cursor for the next run) and coverage checks.
A channel is gap-free when this batch reached either the channel start or the previous cursor.
Anything else is reported as a gap, and the next read must start from the stored cursor.

`harvest_discord` turns stored messages into Mentions for the theme pipeline.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .config import Settings
from .models import Mention

JOIN_RE = re.compile(r"(just showed up|joined the party|slid into the server|hopped into the server|just landed|is here\.|"
                     r"appeared\.|Say hi!|Glad you're here|Good to see you|Yay you made it|Everyone welcome|"
                     r"We hope you brought pizza|has added .* to the server|Wave to say hi)", re.I)
GIF_RE = re.compile(r"(klipy\.com|tenor\.com|giphy\.com)/", re.I)
CASHTAG_RE = re.compile(r"\$([A-Za-z]{1,5}(?:\.[A-Za-z])?)\b")
UPPER_RE = re.compile(r"(?<![A-Za-z$])([A-Z]{2,5})(?![A-Za-z])")
EDITED_RE = re.compile(r"\s*\(edited\)\s*\n?[A-Z][a-z]+day, [A-Z][a-z]+ \d{1,2}, \d{4} at [\d:]+ [AP]M", re.M)


def _big(a: str) -> int:
    return int(a)


def snowflake_time(i: str) -> datetime:
    return datetime.fromtimestamp(((int(i) >> 22) + 1420070400000) / 1000, timezone.utc)


def _starts_near_creation(cid: str, oldest_ts: str | None, minutes: int = 60) -> bool:
    """A channel's first message within an hour of the channel's creation = the read reached its start
    (some channels, e.g. #general, show no 'Welcome to #' header)."""
    if not oldest_ts:
        return False
    t = datetime.fromisoformat(oldest_ts.replace("Z", "+00:00"))
    return (t - snowflake_time(cid)).total_seconds() <= minutes * 60


def load_cfg(s: Settings) -> dict:
    p = s.root / "config" / "discord.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"servers": {}}


def store_dir(s: Settings, guild: str) -> Path:
    return s.data_dir / "discord" / guild


def _load_state(d: Path) -> dict:
    try:
        return json.loads((d / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"channels": {}, "imports": []}


def _load_msgs(d: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    p = d / "messages.jsonl"
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    m = json.loads(line)
                    out[m["id"]] = m
                except (ValueError, KeyError):
                    continue
    return out


def clean_text(t: str) -> str:
    return EDITED_RE.sub("", t or "").strip()


FEED_SIG_RE = re.compile(r"(Written|Compiled) by Claude|Not financial advice", re.I)


def is_feed(m: dict, sv: dict) -> bool:
    """A bot post in an automated channel (members also chat there; their posts stay people evidence)."""
    if m.get("ch") not in (sv.get("automated_channels") or {}):
        return False
    authors = {a.lower() for a in sv.get("feed_authors", [])}
    return m.get("channel") in set(sv.get("feed_only_channels", [])) or bool(m.get("bot")) or (m.get("author") or "").lower() in authors \
        or bool(FEED_SIG_RE.search((m.get("text") or "") + (m.get("embed") or "")))


def import_batch(s: Settings, batch: dict) -> dict:
    """Merge a reader batch. Returns a report {channel: {new, total, cursor, gap}}."""
    guild = str(batch["guild"])
    d = store_dir(s, guild)
    d.mkdir(parents=True, exist_ok=True)
    state, msgs = _load_state(d), _load_msgs(d)
    report = {}
    for cid, ch in (batch.get("channels") or {}).items():
        st = ch.get("stat") or {}
        if st.get("err"):
            report[ch.get("name", cid)] = {"error": st["err"], "gap": True}
            continue
        prev = state["channels"].get(cid, {})
        cursor = prev.get("last_id")
        new = 0
        ids = []
        for m in ch.get("msgs") or []:
            if not m.get("id") or not m.get("ts"):
                continue
            ids.append(m["id"])
            rec = {"id": m["id"], "ch": cid, "channel": ch.get("name", cid), "author": m.get("author"), "ts": m["ts"],
                   "text": clean_text(m.get("text", "")), "embed": m.get("embed", ""), "reply": m.get("reply", ""),
                   "atts": int(m.get("atts") or 0), "links": m.get("links") or [], "bot": bool(m.get("bot"))}
            if m["id"] not in msgs:
                new += 1
            msgs[m["id"]] = rec
        oldest = min(ids, key=_big) if ids else None
        if not st.get("reachedStart") and oldest and _starts_near_creation(cid, next((m["ts"] for m in ch["msgs"] if m.get("id") == oldest), None)):
            st = dict(st, reachedStart=True, start_rule="first message within 60 min of channel creation")
        newest = max(ids, key=_big) if ids else None
        covered_back = bool(st.get("reachedStart")) or (cursor is not None and oldest is not None and _big(oldest) <= _big(cursor)) \
            or bool(st.get("reachedStop"))
        reached_end = bool(st.get("reachedEnd")) or st.get("n", 0) == 0
        gap = not (covered_back and reached_end)
        if cursor is None and not st.get("reachedStart"):
            gap = True  # first read must reach the channel start
        last = max([x for x in [cursor, newest] if x], key=_big) if (cursor or newest) else None
        state["channels"][cid] = {
            "name": ch.get("name", cid), "last_id": cursor if gap else last,
            "last_ts": max((msgs[i]["ts"] for i in [last] if i in msgs), default=prev.get("last_ts")),
            "complete_from_start": prev.get("complete_from_start", False) or bool(st.get("reachedStart") and not gap),
            "last_read": batch.get("fetched_at"), "open_gap": gap,
        }
        report[ch.get("name", cid)] = {"new": new, "read": len(ids), "cursor": state["channels"][cid]["last_id"], "gap": gap}
    state["imports"].append({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                             "fetched_at": batch.get("fetched_at"), "reader": batch.get("reader"),
                             "sha1": hashlib.sha1(json.dumps(batch, sort_keys=True).encode()).hexdigest()[:12]})
    with (d / "messages.jsonl").open("w", encoding="utf-8") as f:
        for m in sorted(msgs.values(), key=lambda m: _big(m["id"])):
            f.write(json.dumps(m, ensure_ascii=False) + "\n")
    (d / "state.json").write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")
    return report


def cursors(s: Settings, guild: str) -> dict[str, str | None]:
    """channel id -> id to read back to on the next run (None = read to the channel start)."""
    st = _load_state(store_dir(s, guild))
    return {cid: v.get("last_id") for cid, v in st["channels"].items()}


def extract_tickers(text: str, known: set[str], stop: set[str], repeated: set[str] | None = None) -> list[str]:
    """$CASHTAGS always; bare ALL-CAPS words only if a known ticker or seen in >= 2 messages."""
    out = {m.upper() for m in CASHTAG_RE.findall(text)}
    for tok in UPPER_RE.findall(text):
        if tok in stop:
            continue
        if tok in known or (repeated is not None and tok in repeated):
            out.add(tok)
    return sorted(out)


def harvest_discord(s: Settings, known_tickers: set[str], cohorts: dict[str, str]) -> tuple[list[Mention], dict]:
    cfg = load_cfg(s)
    stop = {w.upper() for w in cfg.get("ticker_stopwords", [])}
    known_tickers = set(known_tickers) | {t.upper() for t in cfg.get("extra_known_tickers", [])}
    odds_kw = [w.lower() for w in cfg.get("odds_keywords", [])]
    personal = re.compile(cfg.get("personal_action_regex", r"$^"), re.I)
    from .harvest import classify  # local import to avoid a cycle
    mentions: list[Mention] = []
    stats = Counter()
    for guild, sv in (cfg.get("servers") or {}).items():
        d = store_dir(s, guild)
        msgs = _load_msgs(d)
        if not msgs:
            continue
        owners = {o.lower() for o in sv.get("owners", [])}
        owner_x = sv.get("owner_x_handle") or ""
        drop = set(sv.get("drop_channels", []))
        odds = set(sv.get("odds_channels", []))
        short = sv.get("short", guild[-4:])
        tok_count = Counter(t for m in msgs.values() for t in set(UPPER_RE.findall(m.get("text") or "")))
        repeated = {t for t, n in tok_count.items() if n >= 2 and len(t) >= 2}
        for m in msgs.values():
            stats["messages"] += 1
            text = m.get("text") or ""
            if is_feed(m, sv):  # bot feeds: reported by feeds.py, never counted as people
                stats["feeds (reported separately)"] += 1
                continue
            if m.get("channel") in drop:
                stats["dropped: channel"] += 1
                continue
            if not m.get("author") or JOIN_RE.search(text) and len(text) < 220:
                stats["dropped: system/join"] += 1
                continue
            if m.get("bot") and m["author"].lower() not in owners:
                stats["dropped: bot"] += 1
                continue
            if not text.strip() or (GIF_RE.search(" ".join(m.get("links") or [])) and len(text) < 20):
                stats["dropped: empty/gif"] += 1
                continue
            if m.get("channel") in odds and not any(k in text.lower() for k in odds_kw):
                stats["dropped: sports/odds"] += 1
                continue
            # replies repeat the quoted message in `reply`; only the author's own text is evidence
            is_owner = m["author"].lower() in owners
            handle = owner_x if (is_owner and owner_x) else f"discord:{short}:{m['author']}"
            if is_owner and owner_x:
                cohorts.setdefault(owner_x.lower(), cohorts.get(owner_x.lower(), "INSIDER"))
            else:
                cohorts[handle.lower()] = sv.get("member_cohort", "DISCORD")
            kind = classify(text, "n/a")
            if kind != "action" and personal.search(text):
                kind = "action"
            verified = "n/a" if (is_owner or m.get("links")) else "unverified"
            day = datetime.fromisoformat(m["ts"].replace("Z", "+00:00")).date()
            mentions.append(Mention(
                id="dc" + m["id"], source="discord", day=day, handle=handle, text=text[:1500],
                tickers=extract_tickers(text, known_tickers, stop, repeated), tags=[], kind=kind, verified=verified,
                url=f"https://discord.com/channels/{guild}/{m['ch']}/{m['id']}", report=f"discord:{short}:{m.get('channel')}",
            ))
            stats["kept"] += 1
    return mentions, dict(stats)
