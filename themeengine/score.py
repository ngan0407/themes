"""Stages 3, 4, 6: evidence ledger, scoring and kill criteria.

Every component is 0..1. Positive components are weighted (config weights, sum 1) into a base;
crowding and AI/semis correlation then scale it down:
    score = 100 * base * (1 - p_crowd * crowding) * (1 - p_ai * ai_correlation)

breadth          independent sources in the score window (Aion squad etc. count once), with a
                 bonus for spanning several cohorts (TA, PM, quant, insider ...)
conviction       directional calls on first-order names (structural 1.0, tactical 0.5) plus linked
                 active theses by confidence (High 1, Medium 0.6, Low 0.3)
acceleration     last 7 days of mentions vs the weekly rate of the 21 days before
expert           share of time-weighted evidence from expert cohorts (PM / insider / fundamental /
                 specialist / flow)
research_action  share of evidence that is a data point (verified or with numbers) or an action
                 (buying, filing, contract, vote ...); contradicted findings count against
crowding         price: first-order median move over ~3 months vs SPY (+60% -> 1.0); plus talk
                 saturation (share of the whole cohort already on it)
ai_correlation   price: median 60-day return correlation of first-order names to SMH;
                 fallback without prices: share of first-order names in the AI/semis basket
"""

from __future__ import annotations

import math
import statistics
from collections import Counter
from datetime import date, timedelta

from .config import Settings
from .models import NOT_PEOPLE, Mention, Theme
from .prices import Prices, corr, excess_move

CONF = {"High": 1.0, "Medium": 0.6, "Low": 0.3}


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def _decay(m: Mention, as_of: date, half: float) -> float:
    return 0.5 ** (max((as_of - m.day).days, 0) / half)


def volume(mentions: list[Mention], s: Settings, as_of: date) -> tuple[int, int]:
    """Theme-tagged findings in the recent and prior windows, for share-of-voice acceleration
    (report length varies a lot, so raw counts would mostly measure report size)."""
    w = s.windows
    r0 = as_of - timedelta(days=w["recent_days"])
    p0 = r0 - timedelta(days=w["prior_days"])
    tagged = [m for m in mentions if m.source not in ("x-call", "transcript") and any(t not in s.context_tags for t in m.tags)]
    return (sum(1 for m in tagged if r0 < m.day <= as_of), sum(1 for m in tagged if p0 < m.day <= r0))


def score_theme(t: Theme, s: Settings, as_of: date, cohorts: dict[str, str], cohort_size: int,
                prices: Prices | None, vol: tuple[int, int] | None = None) -> Theme:
    w = s.windows
    win_start = as_of - timedelta(days=w["score_days"])
    ms = [m for m in t.mentions if m.day >= win_start]
    cs = [c for c in t.calls if c.day >= win_start]
    half = w["decay_half_life_days"]
    sc: dict[str, float] = {}
    notes: dict[str, str] = {}

    # breadth (independent sources)
    people = [m for m in ms + cs if m.handle and m.source not in NOT_PEOPLE]
    records = [m for m in ms if m.source == "records"]
    srcs = {s.source_id(m.handle) for m in people}
    groups = {cohorts.get(m.handle.lower(), "?") for m in people}
    groups.discard("?")
    sc["breadth"] = _clamp((1 - math.exp(-len(srcs) / 3)) * (0.7 + 0.3 * min(len(groups), 3) / 3))
    notes["breadth"] = f"{len(srcs)} independent sources, {len(groups)} cohorts"

    # conviction
    longs = sum((1.0 if c.horizon == "structural" else 0.5) for c in cs if c.direction == "long")
    shorts = sum((1.0 if c.horizon == "structural" else 0.5) for c in cs if c.direction == "short")
    active = [x for x in t.theses if x.status == "active"]
    th_pts = sum(CONF.get(x.confidence, 0.3) for x in active)
    sc["conviction"] = _clamp(1 - math.exp(-(longs + shorts + th_pts) / 3))
    notes["conviction"] = f"{len(cs)} calls ({longs:g} long / {shorts:g} short pts), {len(active)} active theses"
    if longs + shorts == 0:
        t.direction = "talk only"
    elif longs >= 2 * shorts:
        t.direction = "bullish"
    elif shorts >= 2 * longs:
        t.direction = "bearish"
    else:
        t.direction = "mixed"

    # acceleration
    talk = [m for m in t.mentions if m.source != "transcript"]  # quarterly events are not chatter
    recent = [m for m in talk if m.day > as_of - timedelta(days=w["recent_days"])]
    prior = [m for m in talk
             if as_of - timedelta(days=w["recent_days"] + w["prior_days"]) < m.day <= as_of - timedelta(days=w["recent_days"])]
    prior_rate = len(prior) / (w["prior_days"] / w["recent_days"])
    if vol:
        rs, ps = (len(recent) + 0.5) / (vol[0] + 1), (len(prior) + 0.5) / (vol[1] + 1)
        ratio = rs / ps
        notes["acceleration"] = (f"{len(recent)} mentions last {w['recent_days']}d ({rs:.0%} of findings) vs "
                                 f"{len(prior)} in prior {w['prior_days']}d ({ps:.0%})")
    else:
        ratio = (len(recent) + 1) / (prior_rate + 1)
        notes["acceleration"] = f"{len(recent)} mentions last {w['recent_days']}d vs {prior_rate:.1f}/wk before"
    sc["acceleration"] = _clamp((ratio - 0.5) / 2.5)

    # evidence mix (time-weighted)
    wts = [(m, _decay(m, as_of, half)) for m in ms]
    tot = sum(x for _, x in wts) or 1.0
    expert = sum(x for m, x in wts if cohorts.get(m.handle.lower(), "") in s.expert_cohorts)
    sc["expert"] = _clamp(expert / tot)
    good = sum(x for m, x in wts if m.kind in ("data", "action") and m.verified != "contradicted")
    bad = sum(x for m, x in wts if m.verified == "contradicted")
    sc["research_action"] = _clamp((good - bad) / tot)
    kinds = Counter(m.kind for m in ms)
    notes["evidence"] = ", ".join(f"{k} {kinds[k]}" for k in ("data", "action", "opinion") if kinds[k])
    if bad:
        notes["evidence"] += f", {sum(1 for m in ms if m.verified == 'contradicted')} contradicted"

    # crowding
    talk_sat = len(srcs) / max(cohort_size, 1)
    moves, corrs = [], []
    if prices and t.first_order:
        bench = prices.closes(s.prices.get("benchmark", "SPY"))
        ai = prices.closes(s.prices.get("ai_basket_etf", "SMH"))
        spans = []
        for tk in t.first_order:
            ser = prices.closes(s.price_symbols.get(tk, tk))
            if not ser:
                continue
            ex = excess_move(ser, bench, as_of, s.prices.get("move_days", 63)) if bench else None
            if ex is not None:
                moves.append(ex[0])
                spans.append(ex[1])
            if ai:
                c = corr(ser, ai, as_of, s.prices.get("corr_days", 60))
                if c is not None:
                    corrs.append(c)
    if moves:
        px_crowd = _clamp(statistics.median(moves) / 60)
        sc["crowding"] = _clamp(max(px_crowd, talk_sat - 0.2))
        notes["crowding"] = (f"first-order median {statistics.median(moves):+.0f}% vs SPY over ~{int(statistics.median(spans))} sessions "
                             f"({len(moves)}/{len(t.first_order)} names priced); {len(srcs)}/{cohort_size} of cohort on it")
    else:
        sc["crowding"] = _clamp(talk_sat - 0.2) if talk_sat > 0.2 else 0.0
        notes["crowding"] = f"no prices: talk only, {len(srcs)}/{cohort_size} of cohort on it"
        t.flags.append("crowding unpriced")

    # AI / semis correlation
    if corrs:
        sc["ai_correlation"] = _clamp(statistics.median(corrs))
        notes["ai_correlation"] = f"median daily-return corr to SMH {statistics.median(corrs):.2f} ({len(corrs)}/{len(t.first_order)} names, up to 60 sessions)"
    elif t.first_order:
        share = sum(1 for x in t.first_order if x in s.ai_basket) / len(t.first_order)
        sc["ai_correlation"] = share
        notes["ai_correlation"] = f"no prices: {share:.0%} of first-order names in AI/semis basket"
        t.flags.append("correlation by basket")
    else:
        sc["ai_correlation"] = 0.5
        notes["ai_correlation"] = "no tickers mapped: unknown (0.5)"

    base = sum(s.weights[k] * sc[k] for k in s.weights)
    mult = (1 - s.penalties["crowding"] * sc["crowding"]) * (1 - s.penalties["ai_correlation"] * sc["ai_correlation"])
    if not t.first_order:  # a narrative with no names to trade yet
        mult *= 1 - s.penalties.get("untickered", 0.4)
        t.flags.append("no tickers yet")
    t.scores, t.notes = sc, notes
    t.score = round(100 * base * mult, 1)

    if sc["ai_correlation"] < 0.4 and sc["crowding"] < 0.4 and t.first_order:
        t.flags.append("off-basket" if corrs else "off-basket (unpriced)")
    if records:
        rk = Counter(m.direction for m in records)
        notes["records"] = "official records: " + ", ".join(f"{k.replace('_', ' ')} {n}" for k, n in rk.most_common())
        if any(k in rk for k in ("insider_buy", "holder_stake", "contract")):
            t.flags.append("records confirm")
        if "restatement" in rk:
            t.flags.append("red flag filing")
    early = [m for m in ms if m.early]
    if early:
        t.flags.append("under-the-radar")
        notes["early"] = f"{len(early)} under-the-radar items (not yet in mainstream coverage when logged)"
    if len(srcs) == 1:
        t.flags.append("single source")
    if not any(m.verified in ("verified", "partly") for m in ms) and not any(m.kind == "action" for m in ms):
        t.flags.append("unverified")
    kill(t, s, as_of, ms)
    return t


def kill(t: Theme, s: Settings, as_of: date, window_mentions: list[Mention]) -> None:
    """Kill criteria: what would end the theme, and which have already fired."""
    dead_days = s.windows["dead_after_days"]
    crit = [f"No new independent mention for {dead_days} days"]
    for x in t.theses:
        if x.invalidation:
            crit.append(f"Thesis {x.id}: {x.invalidation}")
    stops = [f"{c.tickers[0]} {c.direction} stop {c.stop:g} (@{c.handle})" for c in t.calls
             if c.stop is not None and c.status == "open"][:4]
    if stops:
        crit.append("Calls stopped: " + "; ".join(stops))
    crit.append("Crowding above 0.8 while acceleration fades (priced in)")
    t.kill_criteria = crit

    fired = []
    last = max((m.day for m in t.mentions), default=None)
    if last is None or (as_of - last).days > dead_days:
        fired.append(f"no mention since {last}")
    if t.theses and all(x.status == "broken" for x in t.theses):
        # a broken thesis can be a bearish call that failed; only kill when the talk has also gone quiet
        if last is None or (as_of - last).days > 14:
            fired.append("all linked theses broken and no mention for 14 days")
        else:
            t.flags.append("linked thesis broken")
    resolved = [c for c in t.calls if c.status in ("stopped", "target_hit", "closed_by_author")]
    if len(resolved) >= 2 and sum(c.status == "stopped" for c in resolved) / len(resolved) > 0.5:
        fired.append("most resolved calls were stopped out")
    if t.scores.get("crowding", 0) > 0.8 and t.scores.get("acceleration", 1) < 0.2:
        fired.append("crowded and fading")
    t.killed_by = fired
