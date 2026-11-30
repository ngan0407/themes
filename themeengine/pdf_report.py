"""Theme report PDF: Claude's analysis (data/analysis/<date>.json) + the board (data/boards/<date>.json).

Builds a report in the X consensus system's JSON shape and renders it with the same house style
(themeengine/pdf_style.py), so both systems' reports read alike. Output: reports/<date>_theme_report.pdf
(git-ignored, private: contains subscriber/member content). Without an analysis file it still renders the
board data (data-only report). Needs reportlab; the chart needs matplotlib (skipped if missing).
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from .pdf_style import render

TONE_HEX = {"good": "#2F855A", "bad": "#C53030", "warn": "#B7791F", "info": "#2F6FB3"}
STATUS_HEX = {"new": "#2F6FB3", "strengthening": "#2F855A", "steady": "#5B6470", "weakening": "#B7791F", "dead": "#C53030"}
DIR_HEX = {"bullish": "#2F855A", "bearish": "#C53030", "mixed": "#B7791F"}
# chart categories (palette validated with the dataviz checker: CVD-safe; labels and the table carry identity too)
CAT = [("Off-basket (SMH corr < 0.5)", "#2F855A"), ("Partly linked (0.5-0.7)", "#D69E2E"),
       ("AI/semis basket (corr 0.7+)", "#3B6FC9"), ("No tickers yet (talk only)", "#A0A7B0")]


def _esc(x) -> str:
    """Data text -> safe inline markup. Analysis text may carry its own <b>/<font> markup; board data may not."""
    return str(x if x is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _col(text: str, hexcol: str, bold: bool = True) -> str:
    t = f"<b>{text}</b>" if bold else text
    return f'<font color="{hexcol}">{t}</font>'


def _fmt_day(d: str) -> str:
    try:
        return date.fromisoformat(d).strftime("%d %b %Y").lstrip("0")
    except ValueError:
        return d


def _cat(t: dict) -> int:
    if not t["first_order"]:
        return 3
    c = t["scores"].get("ai_correlation", 0)
    return 0 if c < 0.5 else 1 if c < 0.7 else 2


def _chart(board: dict, labels: dict, out: Path) -> Path | None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import Patch
    except ImportError:
        return None
    themes = board.get("themes", [])[:12][::-1]
    if not themes:
        return None
    fig, ax = plt.subplots(figsize=(7.2, 0.27 * len(themes) + 0.9), dpi=200)
    ys = list(range(len(themes)))
    ax.barh(ys, [t["score"] for t in themes], height=0.62, color=[CAT[_cat(t)][1] for t in themes],
            edgecolor="white", linewidth=1)
    for y, t in zip(ys, themes):
        ax.text(t["score"] + 0.6, y, f"{t['score']:.1f}", va="center", fontsize=7, color="#1F2328")
    ax.set_yticks(ys, [labels.get(t["key"], t["key"]) for t in themes], fontsize=7.5, color="#1F2328")
    ax.set_xlabel("Theme score (attention x evidence, marked down for crowding and AI correlation)", fontsize=7,
                  color="#5B6470")
    ax.tick_params(axis="x", labelsize=7, colors="#5B6470")
    ax.tick_params(axis="y", length=0)
    ax.grid(axis="x", color="#E5E8EB", linewidth=0.6)
    ax.set_axisbelow(True)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color("#D0D7DE")
    ax.set_xlim(0, max(t["score"] for t in themes) * 1.12)
    used = sorted({_cat(t) for t in themes})
    ax.legend(handles=[Patch(color=CAT[i][1], label=CAT[i][0]) for i in used], fontsize=6.8, frameon=False,
              loc="lower right")
    ax.set_title(f"Theme scores, {_fmt_day(board.get('as_of', ''))}: colour = link to the AI/semis basket",
                 fontsize=8.5, loc="left", color="#14213D", fontweight="bold")
    fig.tight_layout()
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out)
    plt.close(fig)
    return out


def _short(text: str, n: int = 190) -> str:
    t = re.sub(r"\s+", " ", str(text)).strip()
    return t if len(t) <= n else t[: n - 1].rsplit(" ", 1)[0] + "…"


def _record_line(line: str) -> str:
    """'2026-11-25 holder stake: SCHEDULE 13D: Fund filed a new 5%+ stake filing on Co (TKR)' -> readable short form."""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2}) [a-z ]+: (.*)", line)
    if not m:
        return _short(line, 150)
    d, rest = date(int(m[1]), int(m[2]), int(m[3])).strftime("%d %b").lstrip("0"), m[4]
    h = re.match(r"SCHEDULE (13D(?:/A)?): (.+?) (filed a new|amended its) 5%\+ stake filing on .*", rest)
    if h:
        return f"{h[1]} ({d}): {h[2]} {'took a new 5%+ stake' if h[3] == 'filed a new' else 'amended its 5%+ stake'}."
    return f"{d}: {_short(rest, 140)}"


def build_report(board: dict, analysis: dict | None, labels: dict, chart: Path | None) -> dict:
    a = analysis or {}
    themes = board.get("themes", [])
    th = {t["key"]: t for t in themes}
    an = a.get("themes", {})
    L = lambda k: labels.get(k, k)  # noqa: E731
    meta = board.get("meta", {})
    day = board.get("as_of", "")

    rep: dict = {
        "title": f"Theme Engine · {_fmt_day(day)}",
        "subtitle": "Durable themes found early, biased to high reward/risk names that do not move with the AI/semis basket",
        "meta": [
            ["Inputs", "X consensus reports and theses (read-only); pennycheck's subscriber Discord (private); transcript "
                       "engine (management statements, deep dives); official records: OpenInsider Form 4 buys, SEC 13D/13D-A and 8-K Item 4.02, war.gov contracts, Federal Register."],
            ["Compared to", f"Board of {_esc(board.get('compared_to', ''))}. Independent sources this run: "
                            f"{_esc(meta.get('cohort_size', '–'))}."],
            ["How to read", "The score ranks attention and evidence quality, then marks down themes whose names already "
                            "moved (crowding) or move with SMH (AI correlation). Official records are scored separately "
                            "as smart money."],
            ["Analysis", "Claude, from the board data; numbers checked against the board and the records file."],
        ],
        "footer": f"Theme Engine · {_fmt_day(day)} · private (subscriber and member content)",
        "sections": [],
    }

    # ---- summary
    blocks: list = []
    if a.get("summary_title") or a.get("headline"):
        blocks.append({"type": "callout", "tone": "info", "title": a.get("summary_title") or a.get("headline"),
                       "text": a.get("summary_text", "")})
    pts = a.get("summary_points") or a.get("executive_summary") or []
    if pts:
        blocks.append({"type": "bullets", "items": pts})
    if chart:
        blocks.append({"type": "image", "path": str(chart), "width": 1.0, "max_height_mm": 95,
                       "caption": "Generated from the board. Grey bars have no main tickers yet, so they carry a 0.6 score "
                                  "multiplier and no price-based scores."})
    if blocks:
        rep["sections"].append({"heading": "Summary", "blocks": blocks})

    # ---- 1 board at a glance
    rows = []
    for i, t in enumerate(themes, 1):
        prev = t.get("prev_score")
        chg = "new" if prev is None else f"{t['score'] - prev:+.1f}"
        aic = f"{t['scores'].get('ai_correlation', 0):.2f}" if t["first_order"] else "–"
        v = an.get(t["key"], {})
        verdict = _col(_esc(v["verdict"]), TONE_HEX.get(v.get("tone", "info"), "#2F6FB3")) if v.get("verdict") else "–"
        rows.append([str(i), f"<b>{_esc(L(t['key']))}</b>",
                     _col(_esc(t["status"]), STATUS_HEX.get(t["status"], "#1F2328")),
                     f"<b>{t['score']:.1f}</b>", chg,
                     _col(_esc(t["direction"]), DIR_HEX.get(t["direction"], "#5B6470"), bold=t["direction"] in DIR_HEX),
                     aic, _esc(", ".join(t["first_order"][:4]) or "–"), verdict])
    rep["sections"].append({"heading": "1. Theme board at a glance", "blocks": [
        {"type": "para", "text": "Key: <b>status</b> compares with last week's board; <b>chg</b> is the score change; "
                                 "<b>AI corr</b> is the median 60-day correlation of the theme's main tickers to SMH (lower "
                                 "is better here); <b>verdict</b> is Claude's read."},
        {"type": "table", "columns": ["#", "Theme", "Status", "Score", "Chg", "Direction", "AI corr", "Main tickers",
                                      "Verdict"],
         "widths": [0.045, 0.19, 0.115, 0.065, 0.06, 0.10, 0.07, 0.15, 0.205], "rows": rows,
         "note": "Full sub-scores for every theme are in the appendix."},
    ]})

    # ---- 2 big picture
    if a.get("regime"):
        rep["sections"].append({"heading": "2. Big picture",
                                "blocks": [{"type": "para", "text": x} for x in a["regime"]]})

    # ---- 3 debates
    deb = a.get("debates") or a.get("divergences")
    if deb:
        rep["sections"].append({"heading": "3. Consensus, divergences and outliers",
                                "blocks": [{"type": "bullets", "items": deb}]})

    # ---- 4 theme by theme
    order = [t["key"] for t in themes if t["key"] in an] or [t["key"] for t in themes[:6]]
    blocks = [{"type": "para", "text": "One block per theme Claude assessed, in board order: the view, the two cases, "
                                       "what would prove it wrong, and the strongest evidence behind it."}]
    for key in order:
        t, v = th[key], an.get(key, {})
        tone = TONE_HEX.get(v.get("tone", "info"), "#2F6FB3")
        head = f"{_esc(L(key))} · score {t['score']:.1f}"
        if v.get("verdict"):
            head += f" · {_col(_esc(v['verdict']), tone)}"
        blocks.append({"type": "subheading", "text": head})
        if v.get("view"):
            blocks.append({"type": "para", "text": v["view"]})
        kv = []
        for lab, k, col in (("Bull case", "bull", "#2F855A"), ("Bear case", "bear", "#C53030"),
                            ("Watch", "watch", "#2F6FB3")):
            if v.get(k) and v[k] != "n/a":
                kv.append([_col(lab, col), v[k]])
        inval = v.get("invalidation") or "; ".join(t.get("kill_criteria", [])[:3])
        if inval:
            kv.append([_col("Invalidation", "#B7791F"), _esc(inval)])
        mg = t.get("management")
        if mg:
            line = (f"<b>{mg['confirms']}</b> confirm, <b>{mg['challenges']}</b> challenge, {mg['new']} new "
                    f"({_esc(', '.join(mg['companies'][:6]))}, last 120 days).")
            for lab, key in (("confirms", "top_confirms"), ("challenges", "top_challenges")):
                if mg[key]:
                    q = mg[key][0]
                    line += f"<br/>{lab.capitalize()[:-1] if lab.endswith('s') else lab}: <b>{_esc(q['ticker'])}</b> " \
                            f"({_esc(q['day'])}) '{_esc(_short(q['quote'].split(': ', 1)[-1], 200))}'"
            kv.append([_col("Management", "#6B46C1"), line])
        sc = t["scores"]
        kv.append(["<b>Data</b>", f"Main tickers: {_esc(', '.join(t['first_order']) or 'none yet')}. Breadth "
                                  f"{sc.get('breadth', 0):.2f}, conviction {sc.get('conviction', 0):.2f}, acceleration "
                                  f"{sc.get('acceleration', 0):.2f}, data/action {sc.get('research_action', 0):.2f}, "
                                  f"crowding {sc.get('crowding', 0):.2f}, smart money {max(sc.get('smart_money', 0), 0):.2f}."])
        blocks.append({"type": "table", "columns": ["", ""], "widths": [0.15, 0.85], "rows": kv, "header": False})
        ev = [f"<b>{_esc(e['handle'].split(':')[-1] or '?')}</b> ({_esc(e['day'][5:])}, {_esc(e['kind'])}): "
              f"{_esc(_short(e['text']))}" for e in t.get("evidence", [])[:3]]
        if ev:
            blocks.append({"type": "bullets", "items": ev})
    rep["sections"].append({"heading": "4. Theme by theme", "blocks": blocks})

    # ---- management on record (transcript engine)
    mrows = []
    for t in themes:
        mg = t.get("management")
        if not mg:
            continue
        q = (mg["top_confirms"] or mg["top_challenges"] or mg["top_new"] or [{}])[0]
        mrows.append([f"<b>{_esc(L(t['key']))}</b>", _col(str(mg["confirms"]), "#2F855A"),
                      _col(str(mg["challenges"]), "#C53030") if mg["challenges"] else "0", str(mg["new"]),
                      _esc(", ".join(mg["companies"][:5])),
                      (f"<b>{_esc(q.get('ticker', ''))}</b> ({_esc(q.get('day', ''))}): '{_esc(_short(q.get('quote', '').split(': ', 1)[-1], 170))}'"
                       if q else "")])
    if mrows:
        mblocks = [{"type": "para", "text": "What company executives said on the record (earnings calls, results releases, "
                                            "shareholder letters), from the transcript engine. One count per event, theme and "
                                            "direction. It feeds the data/action score as evidence, never the people counts; a "
                                            "challenge counts against the theme."}]
        if a.get("management_summary"):
            mblocks.append({"type": "bullets", "items": a["management_summary"]})
        mblocks.append({"type": "table", "columns": ["Theme", "Conf.", "Chall.", "New", "Companies", "Strongest statement"],
                        "widths": [0.15, 0.08, 0.09, 0.06, 0.16, 0.46], "rows": mrows,
                        "note": "Coverage is limited to the names the transcript engine has processed so far."})
        rep["sections"].append({"heading": "5. Management on record", "blocks": mblocks})
    for d in board.get("deepdives") or []:
        hid = [[f"<b>{_esc(r['ticker'])}</b>", _esc(r["company"][:28]), _esc(_short(r["reason"], 110)),
                f"'{_esc(_short(r['quote'], 170))}'" if r["quote"] else "",
                (_col(_esc(r["radar"]), "#2F855A") if r["radar"] else "–") + (" " + _col("red flag", "#C53030") if r["red_flag"] else "")]
               for r in d["hidden"]]
        dblocks = [{"type": "callout", "tone": "warn" if d["status"] != "confirmed" else "good",
                    "title": f"{_esc(d['theme'])} · status: {_esc(d['status'])}", "text": _esc(d["thesis"])},
                   {"type": "para", "text": f"Linked themes: <b>{_esc(', '.join(L(x) for x in d['linked_themes']) or 'none')}</b>. "
                                            f"Dossier {_esc(d['date'])}: {d['counts'].get('hidden', 0)} hidden, "
                                            f"{d['counts'].get('obvious', 0)} obvious, {d['counts'].get('at_risk', 0)} at-risk names."}]
        notes = (a.get("deepdive_notes") or {}).get(d["slug"])
        if notes:
            dblocks.append({"type": "bullets", "items": notes})
        if hid:
            dblocks.append({"type": "table", "columns": ["Ticker", "Company", "Why it ranks", "On-record quote", "Smart money"],
                            "widths": [0.08, 0.17, 0.25, 0.38, 0.12], "rows": hid,
                            "note": "Hidden = smaller or under-covered companies with specific, recent mentions that are not on "
                                    "the cohort or Discord radar. Smart money: official records on the name (theme engine radar)."})
        if d["obvious"]:
            dblocks.append({"type": "para", "text": "<b>Obvious (often priced in):</b> " + _esc(", ".join(r["ticker"] for r in d["obvious"]))})
        if d["at_risk"]:
            dblocks.append({"type": "para", "text": "<b>At risk (sample):</b> " + _esc(", ".join(r["ticker"] for r in d["at_risk"]))})
        if d["kill_criteria"]:
            dblocks.append({"type": "para", "text": "<b>Kill criteria:</b> " + _esc(" | ".join(d["kill_criteria"]))})
        rep["sections"].append({"heading": f"5b. Deep dive: {_esc(_short(d['theme'], 70))}", "blocks": dblocks})

    # ---- 5 radar
    radar = board.get("radar", [])
    pos = [r for r in radar if r["score"] > 0 and (r.get("size_rank") is None or r["size_rank"] >= 500)][:16]
    flags = [r for r in radar if r.get("red_flag")]
    if pos or flags:
        notes = a.get("radar_notes", {})
        rows = []
        for r in pos:
            sig = ", ".join(f"{k.replace('_', ' ')} x{n}" for k, n in r["kinds"].items())
            note = notes.get(r["ticker"]) or _esc(_record_line(r["lines"][-1]) if r["lines"] else "")
            rows.append([f"<b>{_esc(r['ticker'])}</b>", _esc(r["company"][:30]), f"<b>{r['score']:.2f}</b>", _esc(sig),
                         _esc(r.get("size_rank") if r.get("size_rank") is not None else "–"), note])
        blocks = [{"type": "para", "text": "What experienced players are doing, from official records of the last 14 days: "
                                           "insider open-market buys (Form 4 code P), new 13D stakes and contract wins. "
                                           "Smaller companies weigh more (size rank = position in SEC's list by market "
                                           "value); the 500 largest, funds and blank-check companies are left off."},
                  {"type": "table", "columns": ["Ticker", "Company", "Score", "Records", "Size rank", "Claude's read"],
                   "widths": [0.08, 0.19, 0.07, 0.15, 0.08, 0.43], "rows": rows}]
        if flags:
            blocks.append({"type": "callout", "tone": "bad", "title": "Red flags: restatement filings (8-K Item 4.02)",
                           "text": _esc(", ".join(f"{r['ticker']} ({r['company'][:28]})" for r in flags))
                           + ". Treat as names to avoid on the long side."})
        rep["sections"].append({"heading": "5. Smart-money radar", "blocks": blocks})

    # ---- 6 automated feeds
    fd = board.get("feeds") or {}
    live = sorted([c for c in fd.get("channels", []) if c["window"] and not c["skipped"]], key=lambda c: -c["window"])
    if live:
        fnotes = a.get("feed_notes", {})
        blocks = [{"type": "para", "text": f"pennycheck's automated channels (RSS bots and his own AI agent) over the last "
                                           f"{fd.get('days', 7)} days. They report public sources, so they are shown here but "
                                           "never counted as people or put into a theme's score."}]
        if a.get("feed_summary"):
            blocks.append({"type": "bullets", "items": a["feed_summary"]})
        rows = [[f"<b>{_esc(c['name'])}</b>", _esc(c["what"]), str(c["window"]),
                 _esc(", ".join(c["top_tickers"][:5]) or "–"), fnotes.get(c["name"], "")] for c in live]
        blocks.append({"type": "table", "columns": ["Channel", "What it is", "Posts", "Top tickers", "Claude's read"],
                       "widths": [0.15, 0.21, 0.075, 0.165, 0.40], "rows": rows})
        tk = fd.get("tickers", {})
        in_theme = [(x, v) for x, v in tk.items() if v["themes"] and len(v["channels"]) >= 1][:12]
        off = [(x, v) for x, v in tk.items() if not v["themes"] and len(v["channels"]) >= 2][:12]
        if in_theme:
            blocks.append({"type": "para", "text": "<b>Feed names inside current themes:</b> " + _esc("; ".join(
                f"{x} ({', '.join(L(t) for t in v['themes'][:2])}; {v['n']} posts)" for x, v in in_theme))})
        if off:
            blocks.append({"type": "para", "text": "<b>Named by two or more feeds, in no theme yet:</b> " + _esc("; ".join(
                f"{x} ({v['n']} posts: {', '.join(v['channels'][:3])})" for x, v in off))})
        rep["sections"].append({"heading": "6. Automated feeds (Discord bots)", "blocks": blocks})

    # ---- 7 coming up
    if a.get("coming_up"):
        rep["sections"].append({"heading": "7. Coming up", "blocks": [
            {"type": "table", "columns": ["When", "Event", "Theme / why it matters"], "widths": [0.18, 0.44, 0.38],
             "rows": a["coming_up"]}]})
    elif a.get("watchlist"):
        rep["sections"].append({"heading": "7. Coming up", "blocks": [{"type": "bullets", "items": a["watchlist"]}]})

    # ---- 7 caveats
    if a.get("caveats"):
        rep["sections"].append({"heading": "8. Data caveats", "blocks": [{"type": "bullets", "items": a["caveats"]}]})

    # ---- appendix
    rows = []
    for t in themes:
        sc = t["scores"]
        rows.append([f"<b>{_esc(L(t['key']))}</b>", f"<b>{t['score']:.1f}</b>"]
                    + [f"{sc.get(k, 0):.2f}" for k in ("breadth", "conviction", "acceleration", "expert",
                                                       "research_action", "crowding")]
                    + [f"{sc.get('ai_correlation', 0):.2f}" if t["first_order"] else "–",
                       f"{max(sc.get('smart_money', 0), 0):.2f}"])
    ctx = ", ".join(f"{_esc(x)} ({n})" for x, n in meta.get("context_tags", []))
    blocks = [{"type": "para", "text": "Every sub-score on a 0-1 scale. Crowding and AI correlation are penalties (higher "
                                       "is worse); smart money comes from official records and is shown, not scored."},
              {"type": "table", "columns": ["Theme", "Score", "Breadth", "Conv.", "Accel.", "Expert", "Data/act.",
                                            "Crowd", "AI corr", "Smart $"],
               "widths": [0.19, 0.08, 0.09, 0.08, 0.08, 0.08, 0.10, 0.08, 0.10, 0.12], "rows": rows,
               "note": "Score = 100 x (0.25 breadth + 0.20 conviction + 0.15 acceleration + 0.15 expert + 0.25 "
                       "data/action) x (1 - 0.35 crowding) x (1 - 0.40 AI corr) x 0.6 if no main tickers. Smart money "
                       "is not in the score."}]
    if ctx:
        blocks.append({"type": "para", "text": f'<font color="#5B6470">Market-context tags set aside (not themes): {ctx}</font>'})
    rep["sections"].append({"heading": "Appendix: full scores", "blocks": blocks})
    n = 0
    for sec in rep["sections"]:  # sections appear only when they have content: number them in order
        m = re.match(r"^\d+[a-z]?\. (.*)$", sec["heading"])
        if m:
            n += 1
            sec["heading"] = f"{n}. {m[1]}"
    return rep


def build_for_date(root: Path, day: str) -> Path:
    board = json.loads((root / "data" / "boards" / f"{day}.json").read_text(encoding="utf-8"))
    ap = root / "data" / "analysis" / f"{day}.json"
    analysis = json.loads(ap.read_text(encoding="utf-8")) if ap.is_file() else None
    tags = json.loads((root / "config" / "tags.json").read_text(encoding="utf-8"))
    labels = dict(tags.get("labels", {}), **((analysis or {}).get("labels", {})))
    chart = _chart(board, labels, root / "data" / "analysis" / f"{day}_scores.png")
    return render(build_report(board, analysis, labels, chart), root / "reports" / f"{day}_theme_report.pdf",
                  base_dir=root)
