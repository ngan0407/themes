"""Theme engine command line.

  python run.py board                      build today's board from the X reports (read-only)
  python run.py board --as-of 2026-11-20   board as it looked on a past date
  python run.py board --fetch-prices       also download free Yahoo daily closes (no key, no credits)
  python run.py board --x-root D:\\other\\X  read the X system from another folder
  python run.py doctor                     show what inputs are visible
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from themeengine.board import build_board, save
from themeengine.config import load_settings
from themeengine.harvest import harvest
from themeengine.prices import Prices
from themeengine.render import to_html, to_markdown


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="run.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("board")
    b.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    b.add_argument("--x-root")
    b.add_argument("--fetch-prices", action="store_true")
    b.add_argument("--no-prices", action="store_true")
    di = sub.add_parser("discord-import")
    di.add_argument("batch", nargs="+", help="reader batch JSON file(s)")
    dc = sub.add_parser("discord-cursors")
    sub.add_parser("pull", help="download free public records (SEC, OpenInsider, war.gov, Federal Register)")
    rp = sub.add_parser("report", help="PDF: Claude's analysis (data/analysis/<date>.json) + board -> reports/")
    rp.add_argument("--date", default=date.today().isoformat())
    ie = sub.add_parser("import-contracts", help="war.gov rows read in the browser (data/sources/inbox/*_wargov.json)")
    ie.add_argument("batch")
    d = sub.add_parser("doctor")
    d.add_argument("--x-root")
    a = ap.parse_args(argv)

    s = load_settings(x_root=getattr(a, "x_root", None))
    if a.cmd == "discord-import":
        from themeengine.discord import import_batch
        for f in a.batch:
            rep = import_batch(s, json.loads(Path(f).read_text(encoding="utf-8")))
            gaps = [k for k, v in rep.items() if v.get("gap")]
            print(f"{f}: " + ", ".join(f"{k} +{v.get('new', 0)}" for k, v in rep.items() if v.get("read")))
            print("GAPS (re-read from cursor): " + ", ".join(gaps) if gaps else "no gaps")
        return 0
    if a.cmd == "report":
        from themeengine.pdf_report import build_for_date
        print(build_for_date(s.root, a.date))
        return 0
    if a.cmd == "import-contracts":
        from themeengine.sources import import_contract_rows
        print(f"{import_contract_rows(s, json.loads(Path(a.batch).read_text(encoding='utf-8')))} new contract events")
        return 0
    if a.cmd == "pull":
        from themeengine.sources import pull
        for k, v in pull(s).items():
            print(f"{k}: {v}")
        return 0
    if a.cmd == "discord-cursors":
        from themeengine.discord import cursors, load_cfg
        print(json.dumps({g: cursors(s, g) for g in load_cfg(s).get("servers", {})}, indent=1))
        return 0
    h = harvest(s)
    if a.cmd == "doctor":
        print(json.dumps({"x_root": str(s.x_root), "sources": h.sources, "mentions": len(h.mentions),
                          "theses": len(h.theses), "cohort_handles": len(h.cohorts),
                          "warnings": h.warnings[:20]}, indent=1))
        return 0
    prices = None
    if not a.no_prices:
        x_px = s.x_root / "data" / "prices" if s.x_root else None
        prices = Prices(s.data_dir / "prices", x_px if x_px and x_px.is_dir() else None, fetch=a.fetch_prices)
    board = build_board(h, s, a.as_of, prices)
    paths = save(board, s, to_html(board), to_markdown(board))
    print(f"{len(board.themes)} themes from {len(h.mentions)} mentions; compared to {board.compared_to}")
    for t in board.themes[:15]:
        print(f"  {board.status[t.key]:<13} {t.key:<22} {t.score:5.1f}  {', '.join(t.first_order[:5])}")
    if h.warnings:
        print(f"{len(h.warnings)} input warnings (run.py doctor to list)")
    for k, p in paths.items():
        print(f"{k}: {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
