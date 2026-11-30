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
    b.add_argument("--transcripts-root", help="transcript engine folder (default: config inputs.transcripts_root)")
    b.add_argument("--fetch-prices", action="store_true")
    b.add_argument("--no-prices", action="store_true")
    di = sub.add_parser("discord-import")
    di.add_argument("batch", nargs="+", help="reader batch JSON file(s)")
    dc = sub.add_parser("discord-cursors")
    pl = sub.add_parser("pull", help="download free public records (SEC, OpenInsider, war.gov, Federal Register)")
    pl.add_argument("--from-dir", help="read responses saved from the browser instead (folder with manifest.json)")
    pl.add_argument("--list-urls", action="store_true", help="print the URLs a pull needs, then stop")
    pl.add_argument("--today", help="YYYY-MM-DD (default: today)")
    rp = sub.add_parser("report", help="PDF: Claude's analysis (data/analysis/<date>.json) + board -> reports/")
    rp.add_argument("--date", default=date.today().isoformat())
    ie = sub.add_parser("import-contracts", help="war.gov rows read in the browser (data/sources/inbox/*_wargov.json)")
    ie.add_argument("batch")
    dr = sub.add_parser("deepdive-request", help="hand a theme deep dive to the transcript engine")
    dr.add_argument("theme_key", help="theme key on the latest board (e.g. cyber)")
    dr.add_argument("--title", help="theme title for the dossier (default: the theme's label)")
    dr.add_argument("--thesis", default="")
    dr.add_argument("--terms", default="", help="extra search terms, comma-separated")
    dr.add_argument("--slug")
    dr.add_argument("--board", help="board JSON (default: newest data/boards/*.json)")
    dr.add_argument("--transcripts-root")
    dr.add_argument("--force", action="store_true", help="overwrite an existing request of the same slug")
    d = sub.add_parser("doctor")
    d.add_argument("--x-root")
    d.add_argument("--transcripts-root")
    a = ap.parse_args(argv)

    s = load_settings(x_root=getattr(a, "x_root", None), transcripts_root=getattr(a, "transcripts_root", None))
    if a.cmd == "deepdive-request":
        from themeengine.transcripts import build_request, write_request
        bp = Path(a.board) if a.board else max((s.data_dir / "boards").glob("????-??-??.json"))
        tags = json.loads((s.root / "config" / "tags.json").read_text(encoding="utf-8"))
        req = build_request(json.loads(bp.read_text(encoding="utf-8")), a.theme_key, slug=a.slug, title=a.title,
                            thesis=a.thesis, terms=[t.strip() for t in a.terms.split(",") if t.strip()],
                            keywords=s.keywords, labels=tags.get("labels", {}))
        print(write_request(s, req, force=a.force))
        print(f"next: start 'deepdive {req['slug']}' from the transcript desk (http://127.0.0.1:8766)")
        return 0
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
        from pathlib import Path
        from themeengine.sources import pull
        day = date.fromisoformat(a.today) if a.today else None
        if a.list_urls:  # dry run against an empty folder: every fetch fails, the URLs are recorded
            import tempfile
            from themeengine import sources as S
            seen = []
            orig = S.Fetcher.get
            def rec(self, url, sec=False, save=None):  # noqa: E306
                seen.append(url)
                return ""  # empty response: every source carries on, so all URLs get listed
            S.Fetcher.get = rec
            with tempfile.TemporaryDirectory() as td:
                (Path(td) / "manifest.json").write_text("{}")
                pull(s, day, Path(td))
            S.Fetcher.get = orig
            print("\n".join(dict.fromkeys(seen)))
            return 0
        for k, v in pull(s, day, Path(a.from_dir) if a.from_dir else None).items():
            print(f"{k}: {v}")
        return 0
    if a.cmd == "discord-cursors":
        from themeengine.discord import cursors, load_cfg
        print(json.dumps({g: cursors(s, g) for g in load_cfg(s).get("servers", {})}, indent=1))
        return 0
    h = harvest(s)
    if a.cmd == "doctor":
        print(json.dumps({"x_root": str(s.x_root), "transcripts_root": str(s.transcripts_root), "sources": h.sources, "mentions": len(h.mentions),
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
