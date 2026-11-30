"""Stage 2 + 5: cluster mentions into candidate themes and map them to tickers.

Themes start from the lower-case theme tags the X reports attach to each finding. Market-context
tags (macro, positioning, vix, ...) are set aside: they describe the tape, not an investable theme.
A small tag whose mentions mostly also carry a bigger tag is folded into it (e.g. "cpo" mentions
that nearly always say "optical" become part of the optical theme).

Tickers: first-order = names the theme talks about repeatedly and that mostly appear in this theme;
second-order = config/universe.json second_order (your supplier / picks-and-shovels map);
also-mentioned = everything else co-mentioned, shown but not scored.
Calls attach to every theme where their ticker is first-order. Theses attach through the findings
that cite them, or when a theme tag appears in the thesis id/title.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, timedelta

from .config import Settings
from .models import NOT_PEOPLE, Harvest, Mention, Theme


def _in_window(m: Mention, start: date, end: date) -> bool:
    return start <= m.day <= end


def build_themes(h: Harvest, s: Settings, as_of: date) -> tuple[list[Theme], dict]:
    w, th = s.windows, s.thresholds
    start = as_of - timedelta(days=max(w["score_days"], w["dead_after_days"]) + w["prior_days"])
    pool = [m for m in h.mentions if _in_window(m, start, as_of)]
    # management statements (transcripts) join themes after they are formed: they never shape a theme's tags,
    # merges or main tickers
    mgmt = [m for m in pool if m.source == "transcript"]
    talk = [m for m in pool if m.source not in ("x-call", "transcript")]
    calls = [m for m in pool if m.source == "x-call"]

    context = Counter()
    tag_ms: dict[str, list[Mention]] = defaultdict(list)
    for m in talk:
        for t in m.tags:
            if t in s.context_tags:
                context[t] += 1
            else:
                tag_ms[t].append(m)

    # a theme needs people talking about it; official records confirm themes but never create them
    cands = {t: ms for t, ms in tag_ms.items()
             if sum(1 for m in ms if m.source not in NOT_PEOPLE) >= th["min_mentions"]}
    # fold small tags into bigger ones they mostly co-occur with
    parent = {t: t for t in cands}
    ids = {t: {m.id for m in ms} for t, ms in cands.items()}
    for t in sorted(cands, key=lambda x: (len(ids[x]), x)):
        best, best_ov = None, 0.0
        for u in cands:
            if u == t or len(ids[u]) <= len(ids[t]) or parent[u] != u:
                continue
            ov = len(ids[t] & ids[u]) / len(ids[t])
            if ov >= th["merge_overlap"] and ov > best_ov:
                best, best_ov = u, ov
        if best:
            parent[t] = best

    def root(t: str) -> str:
        while parent[t] != t:
            t = parent[t]
        return t

    groups: dict[str, list[str]] = defaultdict(list)
    for t in cands:
        groups[root(t)].append(t)

    # ticker -> mention counts per theme, for first-order share
    themes: list[Theme] = []
    for key, tags in groups.items():
        seen, ms = set(), []
        for t in sorted(tags, key=lambda x: (x != key, x)):
            for m in cands[t]:
                if m.id not in seen:
                    seen.add(m.id)
                    ms.append(m)
        themes.append(Theme(key=key, tags=sorted(tags, key=lambda x: (x != key, x)), mentions=sorted(ms, key=lambda m: m.day)))

    total_by_ticker = Counter(t for m in talk for t in m.tickers)
    for th_ in themes:
        cnt = Counter(t for m in th_.mentions for t in m.tickers if t not in s.index_like)
        first = [t for t, n in cnt.most_common()
                 if n >= th["first_order_min_mentions"] and n / max(total_by_ticker[t], 1) >= th["first_order_share"]]
        th_.first_order = first[:12]
        so = []
        for tag in th_.tags:
            so += [t for t in s.second_order.get(tag, []) if t not in th_.first_order and t not in so]
        th_.second_order = so
        th_.also_mentioned = [t for t, _ in cnt.most_common() if t not in th_.first_order and t not in so][:10]
        fo = set(th_.first_order)
        th_.calls = sorted([c for c in calls if c.tickers and c.tickers[0] in fo], key=lambda c: c.day)
        tagset = set(th_.tags)
        th_.mentions = sorted(th_.mentions + [m for m in mgmt if tagset & set(m.tags)], key=lambda m: m.day)

    # theses
    by_id = {t.id: t for t in h.theses}
    cites = Counter(x for m in talk for x in m.theses)
    for th_ in themes:
        # linked = cited by >= 2 of the theme's findings and >= 25% of all that thesis's citations
        cnt = Counter(x for m in th_.mentions for x in m.theses if x in by_id)
        linked = {x for x, n in cnt.items() if n >= 2 and n >= 0.25 * cites[x]}
        words = [re.escape(t) for t in th_.tags if len(t) >= 3]
        rx = re.compile(r"(?<![a-z])(" + "|".join(words) + r")(?![a-z])", re.I) if words else None
        for t in h.theses:
            if t.id in linked or (rx and (rx.search(t.id) or rx.search(t.title))):
                th_.theses.append(t)

    meta = {"context_tags": context.most_common(15), "candidate_tags": len(cands), "themes": len(themes)}
    return themes, meta
