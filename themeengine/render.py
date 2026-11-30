"""Theme board output: Markdown (for chats) and a self-contained HTML page (private file)."""

from __future__ import annotations

import html as _h

from .board import Board

ICON = {"new": "✦", "strengthening": "▲", "steady": "●", "weakening": "▼", "dead": "✕"}
COMPONENTS = [("breadth", "Breadth"), ("conviction", "Conviction"), ("acceleration", "Acceleration"),
              ("expert", "Expert backing"), ("research_action", "Data / action")]
PENALTIES = [("crowding", "Crowding"), ("ai_correlation", "AI/semis corr.")]


def _e(x) -> str:
    return _h.escape(str(x))


def who(m) -> str:
    """Display name: Discord members as 'name (UXS)', the owner as '@pennycheck (Discord)'."""
    if m.source == "records":
        return {"openinsider": "OpenInsider (Form 4)", "sec-edgar": "SEC EDGAR", "war.gov": "war.gov",
                "federal-register": "Federal Register"}.get(m.handle.split(":", 1)[-1], m.handle)
    if m.source == "transcript":
        return f"{m.tickers[0] if m.tickers else '?'} management (on record)"
    if m.source == "discord":
        parts = m.handle.split(":")
        return f"{parts[-1]} ({parts[1].upper()} Discord)" if m.handle.startswith("discord:") else f"@{m.handle} (Discord)"
    return f"@{m.handle}" if m.handle else "@?"


def _delta(b: Board, key: str, score: float) -> str:
    p = b.prev_score.get(key)
    return "new" if p is None else f"{score - p:+.1f}"


def to_markdown(b: Board, max_evidence: int = 6) -> str:
    out = [f"# Theme board {b.as_of}", "",
           f"Compared to: {b.compared_to}. Themes: {len(b.themes)}. Independent cohort size: {b.meta.get('cohort_size')}.", ""]
    out += ["| Status | Theme | Score | Δ | Smart money | Crowding | Direction | First-order | Flags |",
            "|---|---|---|---|---|---|---|---|---|"]
    for t in sorted(b.themes, key=lambda t: not t.first_order):
        st = b.status[t.key]
        out.append(f"| {ICON[st]} {st} | **{t.key}**{(' (+' + ', '.join(t.tags[1:]) + ')') if len(t.tags) > 1 else ''} "
                   f"| {t.score:.1f} | {_delta(b, t.key, t.score)} | {t.scores.get('smart_money', 0):.2f} "
                   f"| {t.scores.get('crowding', 0):.2f} | {t.direction} | {', '.join(t.first_order) or '-'} "
                   f"| {', '.join(t.flags) or '-'} |")
    for t in b.themes:
        st = b.status[t.key]
        out += ["", f"## {ICON[st]} {t.key}: {t.score:.1f} ({st})", ""]
        out.append("Scores: " + ", ".join(f"{lab} {t.scores[k]:.2f}" for k, lab in COMPONENTS + PENALTIES))
        out += [f"- {k}: {v}" for k, v in t.notes.items()]
        if t.first_order or t.second_order or t.also_mentioned:
            out.append(f"- Tickers: first-order {', '.join(t.first_order) or '-'}; second-order {', '.join(t.second_order) or '-'}; "
                       f"also mentioned {', '.join(t.also_mentioned) or '-'}")
        if t.theses:
            out.append("- Theses: " + "; ".join(f"{x.id} ({x.status}, {x.confidence})" for x in t.theses))
        if t.calls:
            out.append("- Calls: " + "; ".join(f"@{c.handle} {c.direction} {c.tickers[0]} {c.horizon} {c.day} [{c.status}]"
                                              for c in t.calls[-8:]))
        mg = b.management.get(t.key)
        if mg:
            out.append(f"- Management on record: {mg['confirms']} confirm / {mg['challenges']} challenge / {mg['new']} new "
                       f"({', '.join(mg['companies'][:6])})")
            for q in (mg["top_confirms"][:1] + mg["top_challenges"][:1]):
                out.append(f"  - {q['day']} {q['ticker']}: {q['quote'][:220]}")
        out.append("- Kill criteria: " + " | ".join(t.kill_criteria))
        if t.killed_by:
            out.append("- **Fired:** " + "; ".join(t.killed_by))
        out.append("- Evidence (newest first):")
        for m in sorted(t.mentions, key=lambda m: m.day, reverse=True)[:max_evidence]:
            out.append(f"  - {m.day} {who(m)} [{m.kind}, {m.verified}] {m.text}")
    pos = [r for r in sorted(b.radar.values(), key=lambda r: -r.score)
           if r.score > 0 and (r.size_rank is None or r.size_rank >= 500)][:20]
    neg = [r for r in b.radar.values() if r.red_flag]
    if pos or neg:
        out += ["", "## Smart-money radar (official records, last 14 days)", "",
                "| Ticker | Company | Score | Size rank | Records | In theme |", "|---|---|---|---|---|---|"]
        for r in pos:
            out.append(f"| {r.ticker} | {r.company[:40]} | {r.score:.2f} | {r.size_rank if r.size_rank is not None else '-'} "
                       f"| {', '.join(k.replace('_', ' ') + ' ' + str(n) for k, n in r.kinds.items())} | {', '.join(r.themes) or '—'} |")
        if neg:
            out += ["", "Red flags (restatement filings): " + ", ".join(f"{r.ticker} ({r.company[:30]})" for r in neg)]
    for d in b.deepdives:
        out += ["", f"## Deep dive: {d['theme']} ({d['date']}, {d['status']}; themes: {', '.join(d['linked_themes']) or 'none'})",
                "", "Hidden beneficiaries: " + "; ".join(f"{r['ticker']} ({r['company'][:30]})" + (f" [radar: {r['radar']}]" if r['radar'] else "")
                                                         for r in d["hidden"][:10])]
    fd = b.feeds or {}
    live = [c for c in fd.get("channels", []) if c["window"] and not c["skipped"]]
    if live:
        out += ["", f"## Automated feeds (Discord bots, last {fd.get('days', 7)} days; not scored)", "",
                "| Channel | What it is | Posts | Top tickers |", "|---|---|---|---|"]
        for c in sorted(live, key=lambda c: -c["window"]):
            out.append(f"| {c['name']} | {c['what']} | {c['window']} | {', '.join(c['top_tickers'][:6]) or '—'} |")
        hit = [(x, v) for x, v in fd.get("tickers", {}).items() if len(v["channels"]) >= 2][:15]
        if hit:
            out += ["", "Tickers named by 2+ feeds: " + "; ".join(
                f"{x} ({v['n']} posts, {', '.join(v['themes']) or 'no theme'})" for x, v in hit)]
    if b.meta.get("context_tags"):
        out += ["", "Market-context tags set aside: " + ", ".join(f"{t} ({n})" for t, n in b.meta["context_tags"])]
    if b.meta.get("dropped_since_compare"):
        out += ["", "Dropped off since comparison: " + ", ".join(b.meta["dropped_since_compare"])]
    return "\n".join(out) + "\n"


CSS = """
:root{--bg:#fff;--ink:#0b0b0b;--ink2:#2b2b2b;--line:#e4e4e4;--track:#efefef;--bar:#2370cd;--pen:#dc3c3d;
--good:#0aac23;--warn:#fbb315;--serious:#f18a59;--crit:#dc3c3d;--chip:#f3f6fb;--acc:#1757ac}
@media (prefers-color-scheme:dark){:root{--bg:#191919;--ink:#f2f2f2;--ink2:#dcdcdc;--line:#333;--track:#383838;
--bar:#519ced;--pen:#f07070;--chip:#232a35;--acc:#84b9f3}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:1180px;margin:0 auto;padding:24px 20px 60px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:0}
.sub{color:var(--ink2);margin:0 0 18px}
table{width:100%;border-collapse:collapse;margin:8px 0 24px}th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--ink2)}
td.num{font-variant-numeric:tabular-nums;font-weight:600}
.st{white-space:nowrap;font-weight:600}.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:6px}
.new .dot{background:var(--acc)}.strengthening .dot{background:var(--good)}.steady .dot{background:var(--ink2)}
.weakening .dot{background:var(--serious)}.dead .dot{background:var(--crit)}
.up{color:var(--good)}.down{color:var(--crit)}
.chip{display:inline-block;background:var(--chip);border-radius:4px;padding:1px 6px;margin:1px 2px 1px 0;font-size:12px;font-weight:600}
.flag{display:inline-block;border:1px solid var(--line);border-radius:4px;padding:0 5px;margin:1px 2px;font-size:11px}
.flag.alpha{border-color:var(--good);color:var(--good);font-weight:700}
.card{border:1px solid var(--line);border-radius:8px;padding:14px 16px;margin:14px 0}
.head{display:flex;gap:12px;align-items:baseline;flex-wrap:wrap}
.big{font-size:22px;font-weight:700;font-variant-numeric:tabular-nums}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:4px 22px;margin:10px 0}
.m{display:grid;grid-template-columns:110px 1fr 38px;gap:8px;align-items:center;font-size:12px}
.track{height:8px;background:var(--track);border-radius:4px;position:relative;cursor:help}
.fill{position:absolute;left:0;top:0;bottom:0;border-radius:4px;background:var(--bar)}.fill.pen{background:var(--pen)}
.m .v{text-align:right;font-variant-numeric:tabular-nums;font-weight:600}
details{margin-top:8px}summary{cursor:pointer;font-weight:600}
ul{margin:6px 0;padding-left:18px}li{margin:3px 0}
.k{font-size:11px;font-weight:700;text-transform:uppercase;border-radius:3px;padding:0 4px;margin-right:4px;background:var(--chip)}
.k.action{color:var(--good)}.k.data{color:var(--acc)}.k.call{color:var(--serious)}
.fired{color:var(--crit);font-weight:700}
a{color:var(--acc)}
.foot{margin-top:28px;font-size:12px;color:var(--ink2)}
"""


def _meter(label: str, v: float, note: str, pen: bool = False) -> str:
    return (f'<div class="m"><span>{_e(label)}{" (−)" if pen else ""}</span>'
            f'<div class="track" title="{_e(label)}: {v:.2f} — {_e(note)}"><div class="fill{" pen" if pen else ""}" '
            f'style="width:{max(v, 0.02) * 100:.0f}%"></div></div><span class="v">{v:.2f}</span></div>')


def to_html(b: Board, max_evidence: int = 25) -> str:
    rows, nrows, cards = [], [], []
    for t in b.themes:
        st = b.status[t.key]
        d = _delta(b, t.key, t.score)
        dcls = "" if d == "new" else ("up" if d.startswith("+") and d != "+0.0" else "down" if d.startswith("-") else "")
        flags = "".join(f'<span class="flag{" alpha" if f == "off-basket" else ""}">{_e(f)}</span>' for f in t.flags)
        tick = "".join(f'<span class="chip">{_e(x)}</span>' for x in t.first_order) or "–"
        (rows if t.first_order else nrows).append(f'<tr><td class="st {st}"><span class="dot"></span>{ICON[st]} {st}</td>'
                    f'<td><a href="#t-{_e(t.key)}"><b>{_e(t.key)}</b></a>'
                    f'{("<br><small>+ " + _e(", ".join(t.tags[1:])) + "</small>") if len(t.tags) > 1 else ""}</td>'
                    f'<td class="num">{t.score:.1f}</td><td class="num {dcls}">{d}</td>'
                    f'<td class="num">{t.scores.get("smart_money", 0):.2f}</td><td class="num">{t.scores.get("crowding", 0):.2f}</td>'
                    f'<td>{_e(t.direction)}</td>'
                    f'<td>{tick}</td><td>{flags}</td></tr>')
        note_for = {"breadth": t.notes.get("breadth", ""), "conviction": t.notes.get("conviction", ""),
                    "acceleration": t.notes.get("acceleration", ""), "expert": "share of evidence from expert cohorts",
                    "research_action": t.notes.get("evidence", ""), "crowding": t.notes.get("crowding", ""),
                    "ai_correlation": t.notes.get("ai_correlation", "")}
        meters = "".join(_meter(lab, t.scores[k], note_for[k]) for k, lab in COMPONENTS)
        meters += "".join(_meter(lab, t.scores[k], note_for[k], pen=True) for k, lab in PENALTIES)
        meters += _meter("Smart money", max(t.scores.get("smart_money", 0), 0), t.notes.get("smart_money", "no records on these tickers"))
        notes = "".join(f"<li><b>{_e(k)}:</b> {_e(v)}</li>" for k, v in t.notes.items())
        tk = (f"<li><b>First-order:</b> {', '.join(map(_e, t.first_order)) or '–'} · <b>Second-order:</b> "
              f"{', '.join(map(_e, t.second_order)) or '– (add in config/universe.json)'} · <b>Also mentioned:</b> "
              f"{', '.join(map(_e, t.also_mentioned)) or '–'}</li>")
        th = "".join(f"<li>{_e(x.id)}: {_e(x.title)} <b>({_e(x.status)}, {_e(x.confidence)})</b></li>" for x in t.theses)
        calls = "".join(
            f'<li>{c.day} <b>@{_e(c.handle)}</b> {_e(c.direction)} <b>{_e(c.tickers[0])}</b> {_e(c.horizon)} [{_e(c.status)}]'
            f'{f" stop {c.stop:g}" if c.stop is not None else ""}{f" <a href={chr(34)}{_e(c.url)}{chr(34)}>post</a>" if c.url else ""}</li>'
            for c in reversed(t.calls))
        kills = "".join(f"<li>{_e(k)}</li>" for k in t.kill_criteria)
        fired = (f'<p class="fired">Kill criteria fired: {_e("; ".join(t.killed_by))}</p>' if t.killed_by else "")
        ev = "".join(
            f'<li>{m.day} <b>{_e(who(m))}</b> <span class="k {m.kind}">{m.kind}</span>'
            f'{_e(m.text)} <small>[{_e(m.verified)}]</small>{f" <a href={chr(34)}{_e(m.url)}{chr(34)}>src</a>" if m.url else ""}</li>'
            for m in sorted(t.mentions, key=lambda m: m.day, reverse=True)[:max_evidence])
        cards.append(
            f'<section class="card" id="t-{_e(t.key)}"><div class="head"><h2>{_e(t.key)}</h2>'
            f'<span class="big">{t.score:.1f}</span><span class="st {st}"><span class="dot"></span>{ICON[st]} {st} ({d})</span>'
            f'<span>{_e(t.direction)}</span>{flags}</div>{fired}<div class="grid">{meters}</div>'
            f'<ul>{tk}{notes}</ul>'
            f'{f"<details open><summary>Theses ({len(t.theses)})</summary><ul>{th}</ul></details>" if th else ""}'
            f'{f"<details><summary>Calls ({len(t.calls)})</summary><ul>{calls}</ul></details>" if calls else ""}'
            f'<details><summary>Kill criteria</summary><ul>{kills}</ul></details>'
            f'<details><summary>Evidence ledger ({len(t.mentions)})</summary><ul>{ev}</ul></details></section>')
    rad = sorted([r for r in b.radar.values() if r.score > 0 and (r.size_rank is None or r.size_rank >= 500)],
                 key=lambda r: -r.score)[:20]
    flags = [r for r in b.radar.values() if r.red_flag]
    radar_html = ""
    if rad or flags:
        rr = "".join(
            f'<tr><td><b>{_e(r.ticker)}</b><br><small>{_e(r.company[:40])}</small></td><td class="num">{r.score:.2f}</td>'
            f'<td class="num">{r.size_rank if r.size_rank is not None else "–"}</td>'
            f'<td>{_e(", ".join(k.replace("_", " ") + " " + str(n) for k, n in r.kinds.items()))}</td>'
            f'<td>{_e(", ".join(r.themes)) or "–"}</td><td><small>{"<br>".join(_e(x) for x in r.lines[-3:])}</small></td></tr>'
            for r in rad)
        fl = ", ".join(f"<b>{_e(r.ticker)}</b> {_e(r.company[:30])}" for r in flags)
        radar_html = (f"<h2>Smart-money radar · official records, last 14 days</h2><p class=sub>Insider open-market buys, "
                      f"13D stakes and contract wins, weighted to small caps (SEC size rank; the 500 largest companies are left off this "
                      f"list but still count toward theme scores). Names outside every theme are "
                      f"candidates nobody in the cohort is discussing yet.</p><table><thead><tr><th>Ticker</th><th>Score</th>"
                      f"<th>Size rank</th><th>Records</th><th>In theme</th><th>Latest</th></tr></thead><tbody>{rr}</tbody></table>"
                      + (f"<p><b>Red flags</b> (restatement filings): {fl}</p>" if fl else ""))
    ctx = ", ".join(f"{_e(t)} ({n})" for t, n in b.meta.get("context_tags", []))
    dropped = ", ".join(map(_e, b.meta.get("dropped_since_compare", [])))
    return (f"<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>Theme board {b.as_of}</title><style>{CSS}</style></head><body><main>"
            f"<h1>Theme board · {b.as_of}</h1><p class=sub>Compared to {_e(b.compared_to)} · {len(b.themes)} themes · "
            f"independent cohort {b.meta.get('cohort_size')} · <b>Private: contains subscriber content.</b></p>"
            f"<table><thead><tr><th>Status</th><th>Theme</th><th>Score</th><th>Δ</th><th>Smart $</th><th>Crowd</th><th>Direction</th><th>First-order</th>"
            f"<th>Flags</th></tr></thead><tbody>{''.join(rows)}</tbody></table>"
            + (f"<h2>Narratives without tickers yet</h2><table><thead><tr><th>Status</th><th>Theme</th><th>Score</th><th>Δ</th>"
               f"<th>Direction</th><th>First-order</th><th>Flags</th></tr></thead><tbody>{''.join(nrows)}</tbody></table>" if nrows else "")
            + radar_html + f"{''.join(cards)}"
            f"<p class=foot>Score = 100 × weighted(breadth, conviction, acceleration, expert, data/action) × (1 − 0.35·crowding) × "
            f"(1 − 0.40·AI/semis correlation). <b>off-basket</b> = low AI/semis correlation and low crowding. "
            f"Market-context tags set aside: {ctx or '–'}.{(' Dropped off since comparison: ' + dropped + '.') if dropped else ''}</p>"
            f"</main></body></html>")
