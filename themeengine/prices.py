"""Daily closes for the crowding and AI-correlation scores. Free sources only, no keys.

Lookup order per symbol:
  1. this engine's cache       data/prices/<SYM>.json
  2. the X system's cache      <x_root>/data/prices/<SYM>.json  (read-only, used as-is)
  3. Yahoo's public chart API  only with fetch=True (run on the laptop; costs nothing)
Missing prices are fine: the scores fall back to non-price proxies and say so.
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=1y&interval=1d"
UA = {"User-Agent": "Mozilla/5.0 (theme-engine price check)"}


def _safe(sym: str) -> str:
    return re.sub(r"[^A-Za-z0-9=.\-]", "_", sym)


def _read(path: Path) -> list[tuple[str, float]] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        out = [(b["day"], float(b["close"])) for b in raw.get("bars", []) if b.get("close") is not None]
        return sorted(out) or None
    except (OSError, ValueError, KeyError, TypeError):
        return None


class Prices:
    def __init__(self, own_dir: Path, x_dir: Path | None = None, fetch: bool = False):
        self.own_dir, self.x_dir, self.fetch = own_dir, x_dir, fetch
        self.source: dict[str, str] = {}
        self._mem: dict[str, list[tuple[str, float]] | None] = {}

    def closes(self, sym: str) -> list[tuple[str, float]] | None:
        sym = sym.upper()
        if sym in self._mem:
            return self._mem[sym]
        out = None
        own = self.own_dir / f"{_safe(sym)}.json"
        fresh_own = own.is_file() and own.stat().st_mtime > time.time() - 20 * 3600
        if fresh_own or (own.is_file() and not self.fetch):
            out, self.source[sym] = _read(own), "own cache"
        if out is None and self.fetch:
            out = self._yahoo(sym)
            if out:
                self.source[sym] = "yahoo"
                self.own_dir.mkdir(parents=True, exist_ok=True)
                own.write_text(json.dumps({"fetched": datetime.now(timezone.utc).isoformat(timespec="minutes"),
                                           "bars": [{"day": d, "close": c} for d, c in out]}), encoding="utf-8")
        if out is None and own.is_file():
            out, self.source[sym] = _read(own), "own cache (stale)"
        if out is None and self.x_dir:
            out = _read(self.x_dir / f"{_safe(sym)}.json")
            if out:
                self.source[sym] = "X cache"
        self._mem[sym] = out
        return out

    def _yahoo(self, sym: str) -> list[tuple[str, float]] | None:
        try:
            req = urllib.request.Request(YAHOO.format(sym=sym), headers=UA)
            with urllib.request.urlopen(req, timeout=15) as r:
                d = json.loads(r.read().decode())
            res = d["chart"]["result"][0]
            ts, cl = res["timestamp"], res["indicators"]["quote"][0]["close"]
            time.sleep(0.3)
            return [(datetime.fromtimestamp(t, timezone.utc).date().isoformat(), float(c))
                    for t, c in zip(ts, cl) if c is not None] or None
        except Exception as exc:  # network, schema, rate limit: degrade quietly
            log.info("yahoo %s failed: %s", sym, exc)
            return None


def _upto(series, as_of: date):
    a = as_of.isoformat()
    return [(d, c) for d, c in series if d <= a]


MIN_SESSIONS = 20


def move_pct(series, as_of: date, days: int) -> float | None:
    s = _upto(series or [], as_of)
    if len(s) < days + 1:
        return None
    return (s[-1][1] / s[-1 - days][1] - 1) * 100


def excess_move(series, bench, as_of: date, days: int) -> tuple[float, int] | None:
    """Move minus benchmark move over the longest common window <= days (>= 20 sessions)."""
    a, b = dict(_upto(series or [], as_of)), dict(_upto(bench or [], as_of))
    common = sorted(set(a) & set(b))
    n = min(days, len(common) - 1)
    if n < MIN_SESSIONS:
        return None
    d0, d1 = common[-1 - n], common[-1]
    return ((a[d1] / a[d0]) - (b[d1] / b[d0])) * 100, n


def corr(a, b, as_of: date, days: int) -> float | None:
    """Pearson correlation of daily returns over the last `days` common sessions."""
    a, b = dict(_upto(a or [], as_of)), dict(_upto(b or [], as_of))
    common = sorted(set(a) & set(b))[-(days + 1):]
    if len(common) < MIN_SESSIONS + 1:
        return None
    ra = [a[common[i]] / a[common[i - 1]] - 1 for i in range(1, len(common))]
    rb = [b[common[i]] / b[common[i - 1]] - 1 for i in range(1, len(common))]
    n = len(ra)
    ma, mb = sum(ra) / n, sum(rb) / n
    va = sum((x - ma) ** 2 for x in ra)
    vb = sum((y - mb) ** 2 for y in rb)
    if va <= 0 or vb <= 0:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(ra, rb)) / math.sqrt(va * vb)
