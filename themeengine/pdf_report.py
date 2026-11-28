"""Theme report PDF: Claude's analysis (data/analysis/<date>.json) + the board data (data/boards/<date>.json).

Saved to reports/<date>_theme_report.pdf (git-ignored, private: contains subscriber/member content).
Works without an analysis file too (data-only report), so a run never fails on the PDF step.
Needs reportlab (pip install reportlab); everything else in the engine stays stdlib-only.
"""

from __future__ import annotations

import json
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

INK = colors.HexColor("#111111")
NAVY = colors.HexColor("#1757ac")
GREEN = colors.HexColor("#0a7d1f")
RED = colors.HexColor("#c0292a")
AMBER = colors.HexColor("#a65f00")
LINE = colors.HexColor("#d9d9d9")
HEAD = colors.HexColor("#eef3fa")
STATUS_COLOR = {"new": NAVY, "strengthening": GREEN, "steady": INK, "weakening": AMBER, "dead": RED}


def _styles():
    ss = getSampleStyleSheet()
    base = ParagraphStyle("b", parent=ss["Normal"], fontName="Helvetica", fontSize=9, leading=12, textColor=INK)
    return {
        "title": ParagraphStyle("t", parent=base, fontName="Helvetica-Bold", fontSize=18, leading=22, spaceAfter=4),
        "sub": ParagraphStyle("s", parent=base, fontSize=9, textColor=INK),
        "h1": ParagraphStyle("h1", parent=base, fontName="Helvetica-Bold", fontSize=13, leading=16, spaceBefore=10,
                             spaceAfter=5, textColor=NAVY),
        "h2": ParagraphStyle("h2", parent=base, fontName="Helvetica-Bold", fontSize=11, leading=14, spaceBefore=8,
                             spaceAfter=3),
        "body": base,
        "bullet": ParagraphStyle("bl", parent=base, leftIndent=10, bulletIndent=0, spaceAfter=2),
        "cell": ParagraphStyle("c", parent=base, fontSize=7.6, leading=9.4, alignment=TA_LEFT),
        "cellb": ParagraphStyle("cb", parent=base, fontName="Helvetica-Bold", fontSize=7.6, leading=9.4),
        "small": ParagraphStyle("sm", parent=base, fontSize=7.4, leading=9.2),
    }


def _e(x) -> str:
    return escape(str(x if x is not None else ""))


def _num(v: float | None, fmt: str = "{:+.1f}", good_up: bool = True) -> str:
    if v is None:
        return "new"
    col = GREEN if (v > 0) == good_up and v != 0 else RED if v != 0 else INK
    return f'<font color="{col.hexval()}"><b>{fmt.format(v)}</b></font>'


def _score_color(v: float, invert: bool = False) -> str:
    if v == 0 and not invert:
        return "–"
    hi, lo = (RED, GREEN) if invert else (GREEN, RED)
    col = hi if v >= 0.6 else lo if v < 0.3 else AMBER
    return f'<font color="{col.hexval()}"><b>{v:.2f}</b></font>'


def _table(rows, widths, header=True, zebra=True):
    t = Table(rows, colWidths=widths, repeatRows=1 if header else 0)
    st = [("GRID", (0, 0), (-1, -1), 0.3, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
          ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
          ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]
    if header:
        st.append(("BACKGROUND", (0, 0), (-1, 0), HEAD))
    if zebra:
        for i in range(2, len(rows), 2):
            st.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#fafafa")))
    t.setStyle(TableStyle(st))
    return t


def build_pdf(board: dict, analysis: dict | None, out: Path) -> Path:
    S = _styles()
    a = analysis or {}
    th = {t["key"]: t for t in board.get("themes", [])}
    story = []
    P = lambda txt, st="body": Paragraph(txt, S[st])  # noqa: E731

    # ---- header
    story.append(P(f"Theme Engine Report · {_e(board.get('as_of'))}", "title"))
    meta = board.get("meta", {})
    story.append(P(f"{len(th)} themes · compared to {_e(board.get('compared_to'))} · independent cohort "
                   f"{_e(meta.get('cohort_size'))} · <b>Private: contains subscriber and member content.</b>", "sub"))
    if a.get("author"):
        story.append(P(f"Analysis: {_e(a['author'])}", "small"))
    story.append(Spacer(1, 6))
    if a.get("headline"):
        story.append(P(f'<font color="{NAVY.hexval()}"><b>{_e(a["headline"])}</b></font>'))

    # ---- 1 executive summary
    if a.get("executive_summary"):
        story.append(P("1 · Executive summary", "h1"))
        for x in a["executive_summary"]:
            story.append(Paragraph(_e(x), S["bullet"], bulletText="•"))

    # ---- 2 regime
    if a.get("regime"):
        story.append(P("2 · Big picture", "h1"))
        for x in a["regime"]:
            story.append(P(_e(x)))
            story.append(Spacer(1, 3))

    # ---- 3 board table
    story.append(P("3 · Theme board", "h1"))
    story.append(P("Score = attention and evidence quality (breadth, conviction, acceleration, expert backing, data/action), "
                   "marked down for crowding and AI/semis correlation. Smart money = official records on the theme's tickers "
                   "(kept out of the score). Crowding and AI corr: higher is worse.", "small"))
    rows = [[P(h, "cellb") for h in ("Status", "Theme", "Score", "Chg", "Smart $", "Crowd", "AI corr", "Direction",
                                     "First-order tickers", "Verdict (Claude)")]]
    for t in board.get("themes", []):
        stc = STATUS_COLOR.get(t["status"], INK)
        prev = t.get("prev_score")
        verdict = (a.get("themes", {}).get(t["key"], {}) or {}).get("verdict", "")
        rows.append([
            P(f'<font color="{stc.hexval()}"><b>{_e(t["status"])}</b></font>', "cell"),
            P(f"<b>{_e(t['key'])}</b>" + (f"<br/>+ {_e(', '.join(t['tags'][1:]))}" if len(t["tags"]) > 1 else ""), "cell"),
            P(f"<b>{t['score']:.1f}</b>", "cell"),
            P(_num(None if prev is None else t["score"] - prev), "cell"),
            P(_score_color(max(t["scores"].get("smart_money", 0), 0)), "cell"),
            P(_score_color(t["scores"].get("crowding", 0), invert=True), "cell"),
            P(_score_color(t["scores"].get("ai_correlation", 0), invert=True) if t["first_order"] else "–", "cell"),
            P(_e(t["direction"]), "cell"),
            P(_e(", ".join(t["first_order"]) or "–"), "cell"),
            P(f'<font color="{NAVY.hexval()}">{_e(verdict)}</font>', "cell"),
        ])
    story.append(_table(rows, [18*mm, 23*mm, 11*mm, 10*mm, 12*mm, 12*mm, 12*mm, 15*mm, 29*mm, 38*mm]))

    # ---- 4 deep dives
    story.append(PageBreak())
    story.append(P("4 · Theme deep dives", "h1"))
    order = [t["key"] for t in board.get("themes", []) if t["key"] in a.get("themes", {})] or \
        [t["key"] for t in board.get("themes", [])[:8]]
    for key in order:
        t, an = th[key], a.get("themes", {}).get(key, {})
        block = [P(f"{_e(key)} · score {t['score']:.1f} · {_e(t['status'])} · {_e(t['direction'])}"
                   + (f' · <font color="{NAVY.hexval()}">{_e(an.get("verdict", ""))}</font>' if an.get("verdict") else ""), "h2")]
        if an.get("view"):
            block.append(P(_e(an["view"])))
        kv = []
        for lab, k in (("Bull case", "bull"), ("Bear case", "bear"), ("Watch", "watch")):
            if an.get(k):
                col = GREEN if k == "bull" else RED if k == "bear" else NAVY
                kv.append([P(f'<font color="{col.hexval()}"><b>{lab}</b></font>', "cell"), P(_e(an[k]), "cell")])
        sc = t["scores"]
        kv.append([P("<b>Scores</b>", "cell"), P(
            f"breadth {sc.get('breadth', 0):.2f} · conviction {sc.get('conviction', 0):.2f} · acceleration "
            f"{sc.get('acceleration', 0):.2f} · expert {sc.get('expert', 0):.2f} · data/action {sc.get('research_action', 0):.2f} · "
            f"crowding {sc.get('crowding', 0):.2f} · AI corr {sc.get('ai_correlation', 0):.2f} · smart money {sc.get('smart_money', 0):.2f}", "cell")])
        for lab, k in (("Breadth", "breadth"), ("Conviction", "conviction"), ("Crowding", "crowding"),
                       ("AI correlation", "ai_correlation"), ("Records", "smart_money")):
            if t["notes"].get(k):
                kv.append([P(f"<b>{lab}</b>", "cell"), P(_e(t["notes"][k]), "cell")])
        if t.get("theses"):
            kv.append([P("<b>Theses</b>", "cell"), P(_e("; ".join(f"{x['id']} ({x['status']}, {x['confidence']})"
                                                                 for x in t["theses"])), "cell")])
        if t.get("calls"):
            kv.append([P("<b>Calls</b>", "cell"), P(_e("; ".join(
                f"@{c['handle']} {c['direction']} {c['ticker']} ({c['horizon']}, {c['day']})" for c in t["calls"][-6:])), "cell")])
        kv.append([P(f'<font color="{RED.hexval()}"><b>Invalidation</b></font>', "cell"),
                   P(_e(" | ".join(t.get("kill_criteria", []))), "cell")])
        ev = "<br/>".join(f"{_e(e['day'])} <b>{_e(e['handle'].split(':')[-1] or '?')}</b> [{_e(e['kind'])}] {_e(e['text'][:220])}"
                          for e in t.get("evidence", [])[:5])
        kv.append([P("<b>Key evidence</b>", "cell"), P(ev, "cell")])
        block.append(_table(kv, [26*mm, 154*mm], header=False, zebra=False))
        block.append(Spacer(1, 6))
        story.append(KeepTogether(block[:3]))
        story.extend(block[3:])

    # ---- 5 radar
    radar = board.get("radar", [])
    pos = [r for r in radar if r["score"] > 0 and (r.get("size_rank") is None or r["size_rank"] >= 500)][:20]
    flags = [r for r in radar if r.get("red_flag")]
    if pos or flags:
        story.append(PageBreak())
        story.append(P("5 · Smart-money radar (official records, last 14 days)", "h1"))
        story.append(P("Insider open-market buys (Form 4 code P), 13D stakes and DoW contract wins, weighted to small caps by SEC "
                       "size rank; the 500 largest companies are left off this list but count toward theme scores. Funds, trusts "
                       "and blank-check companies excluded.", "small"))
        notes = a.get("radar_notes", {})
        rows = [[P(h, "cellb") for h in ("Ticker", "Score", "Size rank", "Records", "In theme", "Claude's note / latest record")]]
        for r in pos:
            note = notes.get(r["ticker"]) or (r["lines"][-1] if r["lines"] else "")
            rows.append([P(f"<b>{_e(r['ticker'])}</b><br/>{_e(r['company'][:34])}", "cell"),
                         P(_score_color(min(r["score"] / 3, 1)).replace(f"{min(r['score'] / 3, 1):.2f}", f"{r['score']:.2f}"), "cell"),
                         P(_e(r.get("size_rank") if r.get("size_rank") is not None else "–"), "cell"),
                         P(_e(", ".join(f"{k.replace('_', ' ')} {n}" for k, n in r["kinds"].items())), "cell"),
                         P(_e(", ".join(r["themes"]) or "–"), "cell"),
                         P(_e(note), "cell")])
        story.append(_table(rows, [30*mm, 12*mm, 14*mm, 24*mm, 18*mm, 82*mm]))
        if flags:
            story.append(Spacer(1, 4))
            story.append(P(f'<font color="{RED.hexval()}"><b>Red flags (Item 4.02 restatements):</b></font> '
                           + _e(", ".join(f"{r['ticker']} ({r['company'][:28]})" for r in flags))))

    # ---- 6 divergences, 7 watchlist, 8 caveats
    for num, title, key in (("6", "Divergences and outliers", "divergences"), ("7", "Watchlist and catalysts", "watchlist"),
                            ("8", "Data caveats and method", "caveats")):
        if a.get(key):
            story.append(P(f"{num} · {title}", "h1"))
            for x in a[key]:
                story.append(Paragraph(_e(x), S["bullet"], bulletText="•"))
    ctx = ", ".join(f"{t} ({n})" for t, n in meta.get("context_tags", []))
    if ctx:
        story.append(Spacer(1, 4))
        story.append(P(f"Market-context tags set aside (not themes): {_e(ctx)}", "small"))

    def _page(c, d):
        c.saveState()
        c.setFont("Helvetica", 7)
        c.setFillColor(INK)
        c.drawString(15*mm, 8*mm, f"Theme Engine · {board.get('as_of')} · private")
        c.drawRightString(A4[0] - 15*mm, 8*mm, f"page {d.page}")
        c.restoreState()

    out.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=15*mm, rightMargin=15*mm, topMargin=14*mm, bottomMargin=14*mm,
                            title=f"Theme Engine Report {board.get('as_of')}", author="Theme Engine")
    doc.build(story, onFirstPage=_page, onLaterPages=_page)
    return out


def build_for_date(root: Path, day: str) -> Path:
    board = json.loads((root / "data" / "boards" / f"{day}.json").read_text(encoding="utf-8"))
    ap = root / "data" / "analysis" / f"{day}.json"
    analysis = json.loads(ap.read_text(encoding="utf-8")) if ap.is_file() else None
    return build_pdf(board, analysis, root / "reports" / f"{day}_theme_report.pdf")
