"""v2: direct pulls from the original public sources behind the Discord bots (all free, no keys).

Runs on the laptop: `python run.py pull`. Each fetcher returns normalized events
  {id, source, kind, day, ticker, company, actor, amount_usd, text, url}
kinds: insider_buy | holder_stake | restatement | contract | policy
saved to data/sources/events.jsonl (deduplicated by id; reruns are safe) plus the raw downloads under
data/sources/raw/<source>/<date>.* for auditing. Failures in one source never stop the others.

Parsers are pure functions over the downloaded text so they are tested offline on fixtures.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urlencode

from .config import Settings

UA_BROWSER = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) ThemeEngine/0.2"


def _id(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


def _money(s: str) -> float | None:
    s = (s or "").replace(",", "").replace("$", "").replace("+", "").strip()
    m = re.match(r"^-?\d+(\.\d+)?", s)
    return float(m.group(0)) if m else None


# ---------------------------------------------------------------- HTML table helper

class _Table(HTMLParser):
    """Collects rows of every <table> as lists of cell texts (and the first link per cell)."""

    def __init__(self, cls: str | None = None):
        super().__init__()
        self.cls, self.tables, self._in, self._row, self._cell, self._depth = cls, [], False, None, None, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table" and (self.cls is None or self.cls in (a.get("class") or "").split()):
            self._in, self._depth = True, self._depth + 1
            self.tables.append([])
        elif self._in and tag == "tr":
            self._row = []
        elif self._in and tag in ("td", "th") and self._row is not None:
            self._cell = {"text": "", "href": None}
        elif self._in and tag == "a" and self._cell is not None and not self._cell["href"]:
            self._cell["href"] = a.get("href")

    def handle_endtag(self, tag):
        if tag == "table" and self._in:
            self._in = False
        elif self._in and tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append({"text": " ".join(self._cell["text"].split()), "href": self._cell["href"]})
            self._cell = None
        elif self._in and tag == "tr" and self._row is not None:
            if self._row:
                self.tables[-1].append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell["text"] += data


# ---------------------------------------------------------------- parsers (offline-testable)

def parse_openinsider(page: str, min_value: float = 0) -> list[dict]:
    """OpenInsider screener table (class 'tinytable'): X, Filing Date, Trade Date, Ticker, Company/Insider,
    ..., Trade Type, Price, Qty, Owned, ΔOwn, Value. Header names locate the columns."""
    p = _Table("tinytable")
    p.feed(page)
    out = []
    for t in p.tables:
        if not t:
            continue
        head = [c["text"].replace("\xa0", " ").strip().lower() for c in t[0]]

        def col(*names):
            for n in names:
                for i, h in enumerate(head):
                    if h == n or h.startswith(n):
                        return i
            return None
        ci = {k: col(*v) for k, v in {
            "filed": ("filing date",), "trade": ("trade date",), "ticker": ("ticker",), "company": ("company name",),
            "insider": ("insider name", "industry"), "title": ("title",), "type": ("trade type",), "price": ("price",),
            "qty": ("qty",), "value": ("value",), "ins": ("ins",)}.items()}
        if ci["ticker"] is None or ci["value"] is None:
            continue
        for r in t[1:]:
            g = lambda k: r[ci[k]]["text"] if ci[k] is not None and ci[k] < len(r) else ""
            if g("type") and not g("type").startswith("P"):
                continue
            val = _money(g("value"))
            if val is None or val < min_value:
                continue
            tk = g("ticker").upper()
            filed = g("filed")[:10]
            try:
                day = date.fromisoformat(g("trade")[:10] or filed)
            except ValueError:
                continue
            who = g("insider") if ci["insider"] is not None and head[ci["insider"]].startswith("insider") else ""
            n_ins = g("ins")
            actor = (f"{n_ins} insiders" if n_ins and n_ins.isdigit() and int(n_ins) > 1 else who) or "insider"
            text = (f"{tk} {g('company')}: {actor}{(' (' + g('title') + ')') if g('title') else ''} bought "
                    f"{g('qty')} sh @ {g('price')} = {g('value')} (trade {g('trade')[:10]}, filed {filed}; Form 4 code P)")
            href = r[ci["ticker"]]["href"] or ""
            out.append({"id": _id("oi", tk, g("trade")[:10], actor, g("value")), "source": "openinsider", "kind": "insider_buy",
                        "day": day.isoformat(), "ticker": tk, "company": g("company"), "actor": actor, "amount_usd": val,
                        "text": text, "url": ("http://openinsider.com" + href) if href.startswith("/") else (href or "http://openinsider.com")})
    return out


ATOM_ENTRY = re.compile(r"<entry>(.*?)</entry>", re.S)


def _tag(x: str, t: str) -> str:
    m = re.search(rf"<{t}[^>]*>(.*?)</{t}>", x, re.S)
    return html.unescape(m.group(1).strip()) if m else ""


def parse_sec_current_atom(xml: str, cik_ticker: dict[str, str]) -> list[dict]:
    """EDGAR 'getcurrent' Atom feed for Schedule 13D/13D-A. Titles look like
    'SCHEDULE 13D/A - COMPASS MINERALS INTERNATIONAL INC (0001227654) (Subject)'. Only the Subject entry
    (the company whose shares are held) maps to a ticker; the Filed-by entry names the holder."""
    by_acc: dict[str, dict] = {}
    for e in ATOM_ENTRY.findall(xml):
        title, upd = _tag(e, "title"), _tag(e, "updated")
        m = re.match(r"^(.*?) - (.*) \((\d{10})\) \((Subject|Filed by|Reporting)\)", title)
        link = re.search(r'<link[^>]*href="([^"]+)"', e)
        summ = _tag(e, "summary")
        acc = re.search(r"AccNo:\s*([\d-]+)", re.sub(r"<[^>]+>", " ", html.unescape(summ)))
        if not m:
            continue
        form, name, cik, role = m.groups()
        key = acc.group(1) if acc else (link.group(1) if link else title)
        rec = by_acc.setdefault(key, {"form": form, "subject": None, "filer": None, "day": upd[:10],
                                      "url": link.group(1) if link else ""})
        if role == "Subject":
            rec["subject"] = (name, cik)
        else:
            rec["filer"] = name
    out = []
    for acc, r in by_acc.items():
        if not r["subject"]:
            continue
        name, cik = r["subject"]
        tk = cik_ticker.get(cik.lstrip("0"), "")
        amend = "/A" in r["form"]
        out.append({"id": _id("13d", acc), "source": "sec-edgar", "kind": "holder_stake", "day": r["day"], "ticker": tk,
                    "company": name, "actor": r["filer"] or "", "amount_usd": None,
                    "text": f"{r['form']}: {r['filer'] or 'holder'} {'amended its' if amend else 'filed a new'} 5%+ stake filing on {name}"
                            f"{' (' + tk + ')' if tk else ''}", "url": r["url"]})
    return out


def parse_efts_hits(js: dict, cik_ticker: dict[str, str], kind: str, label: str) -> list[dict]:
    """EDGAR full-text search JSON (efts.sec.gov/LATEST/search-index) -> events."""
    out = []
    for h in (js.get("hits") or {}).get("hits") or []:
        s = h.get("_source") or {}
        ciks = s.get("ciks") or []
        names = s.get("display_names") or []
        cik = (ciks[0] if ciks else "").lstrip("0")
        name = re.sub(r"\s*\(CIK \d+\)\s*", "", names[0]) if names else ""
        tk = cik_ticker.get(cik, "")
        m = re.search(r"\(([A-Z.\-]{1,6})(?:,|\))", names[0]) if names else None
        tk = tk or (m.group(1) if m else "")
        adsh = s.get("adsh") or h.get("_id", "").split(":")[0]
        url = (f"https://www.sec.gov/Archives/edgar/data/{cik}/{adsh.replace('-', '')}/" if cik and adsh else "https://efts.sec.gov")
        out.append({"id": _id("efts", kind, adsh), "source": "sec-edgar", "kind": kind, "day": s.get("file_date", "")[:10],
                    "ticker": tk, "company": re.sub(r"\s*\([A-Z.\-, ]+\)\s*$", "", name), "actor": "",
                    "amount_usd": None, "text": f"{s.get('form', '8-K')} {label}: {name}", "url": url})
    return out


# real formats (war.gov, Nov 2026): "Carahsoft Technology Corp., Reston, Virginia, was awarded a $413,793,192 ...",
# "Rolls-Royce Corp., Indianapolis, Indiana, is awarded an $88,005,612 modification", "Valneva USA Inc.,* Bethesda,
# Maryland, has been awarded a maximum $75,386,573", "Amentum Services Inc., Chantilly, Virginia was awarded a ..."
AWARD_RE = re.compile(
    r"^(?P<co>[A-Z][\w&.,'’ \-]{1,160}?),\*?\s+(?P<loc>[A-Z][\w .'’\-]+,\s+[A-Z][\w .'’\-]+?)[,\s]+"
    r"(?:has been|have been|was|were|is being|are being|is|are)\s+(?:awarded|issued)\s+(?:a|an)?\s*"
    r"(?:[\w]+[- ]){0,6}?\$(?P<amt>[\d,]+(?:\.\d+)?)", re.S)


def parse_war_gov_day(page: str, day: str, url: str, min_usd: float) -> list[dict]:
    """A war.gov 'Contracts for <date>' page: paragraphs 'Company, City, State, was awarded a $X ... contract
    for ...'. Returns one event per award >= min_usd (company names; tickers are mapped later)."""
    text = html.unescape(re.sub(r"<[^>]+>", "\n", page))
    out = []
    for para in [p.strip() for p in re.split(r"\n\s*\n|\n", text) if len(p.strip()) > 60]:
        m = AWARD_RE.search(para)
        if not m:
            continue
        amt = _money(m.group("amt"))
        if amt is None or amt < min_usd:
            continue
        co = re.sub(r"^(?:and\s+)", "", m.group("co").strip()).rstrip(",*")
        small = bool(re.search(re.escape(co) + r",\*", para))
        out.append({"id": _id("war", day, co, amt), "source": "war.gov", "kind": "contract", "day": day, "ticker": "",
                    "company": co, "actor": "Department of War" + (" (small business)" if small else ""), "amount_usd": amt,
                    "text": " ".join(para.split())[:600], "url": url})
    return out


def parse_war_gov_index(page: str) -> list[tuple[str, str]]:
    """Index page -> [(YYYY-MM-DD, url)] for 'Contracts For <Month> <d>, <yyyy>' links."""
    out = []
    for href, label in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>\s*(?:<[^>]+>\s*)*Contracts For ([A-Za-z]+\.? \d{1,2}, \d{4})', page, re.I):
        try:
            d = datetime.strptime(label.replace(".", ""), "%B %d, %Y").date()
        except ValueError:
            try:
                d = datetime.strptime(label.replace(".", ""), "%b %d, %Y").date()
            except ValueError:
                continue
        out.append((d.isoformat(), href if href.startswith("http") else "https://www.war.gov" + href))
    return out


def parse_war_gov_rss(xml: str) -> list[tuple[str, str]]:
    """war.gov contracts RSS: <item><title>Contracts for Nov. 27, 2026</title><link>...</link>."""
    out = []
    for item in re.findall(r"<item>(.*?)</item>", xml or "", re.S):
        t, l = _tag(item, "title"), _tag(item, "link")
        m = re.search(r"Contracts? [Ff]or ([A-Za-z]+\.? \d{1,2}, \d{4})", t)
        if m and l:
            for fmt in ("%B %d, %Y", "%b %d, %Y"):
                try:
                    out.append((datetime.strptime(m.group(1).replace(".", ""), fmt).date().isoformat(), l))
                    break
                except ValueError:
                    continue
    return out


def parse_local_war_gov(s: Settings, since: date, min_usd: float) -> list[dict]:
    """Contract pages saved from the user's own browser: data/sources/raw/wargov/<YYYY-MM-DD>.txt or .html."""
    out = []
    d = s.data_dir / "sources" / "raw" / "wargov"
    for p in (sorted(d.glob("????-??-??.*")) if d.is_dir() else []):
        if p.stem >= since.isoformat() and p.suffix in (".txt", ".html"):
            out += parse_war_gov_day(p.read_text(encoding="utf-8", errors="replace"), p.stem,
                                     "https://www.war.gov/News/Contracts/", min_usd)
    return out


def parse_federal_register(js: dict, terms: list[str]) -> list[dict]:
    out = []
    for d in js.get("results") or []:
        blob = " ".join([d.get("title") or "", d.get("abstract") or ""]).lower()
        if terms and not any(t in blob for t in terms):
            continue
        ags = ", ".join(a.get("name", "") for a in d.get("agencies") or [] if isinstance(a, dict))
        out.append({"id": _id("fr", d.get("document_number")), "source": "federal-register", "kind": "policy",
                    "day": (d.get("publication_date") or "")[:10], "ticker": "", "company": "", "actor": ags,
                    "amount_usd": None,
                    "text": (f"{d.get('type', '')}: {d.get('title', '')}" + (f" — {d['abstract']}" if d.get("abstract") else ""))[:600],
                    "url": d.get("html_url") or ""})
    return out


def name_key(s: str) -> str:
    s = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())
    s = re.sub(r"\b(inc|incorporated|corp|corporation|co|company|llc|lp|ltd|plc|holdings?|group|the|sa|nv|ag)\b", " ", s)
    return " ".join(s.split())


def map_company_tickers(events: list[dict], title_ticker: dict[str, str]) -> None:
    """Fill missing tickers from SEC company_tickers.json: exact normalized name, else the same first two words
    (contractor names are often subsidiaries: 'Astronics Test Systems Inc.' -> 'Astronics Corp')."""
    by2: dict[str, str] = {}
    by1: dict[str, str] = {}   # SEC names that are a single distinctive word (Boeing, Amentum, Astronics)
    for k, v in title_ticker.items():
        w = k.split()
        if len(w) >= 2:
            by2.setdefault(" ".join(w[:2]), v)
        elif w and len(w[0]) >= 5:
            by1.setdefault(w[0], v)
    for e in events:
        if e.get("ticker") or not e.get("company"):
            continue
        w = name_key(e["company"]).split()
        if not w:
            continue
        # the one-word fallback (Boeing, Astronics) is skipped for small-business awards: those firms are
        # rarely the listed company of the same first name (Sabre Systems LLC is not Sabre Corp)
        one = "" if "small business" in (e.get("actor") or "") else by1.get(w[0], "")
        e["ticker"] = (title_ticker.get(" ".join(w)) or by2.get(" ".join(w[:2])) or one)


# ---------------------------------------------------------------- network (laptop only)

class Fetcher:
    def __init__(self, s: Settings, cfg: dict):
        self.s, self.cfg = s, cfg
        email = (cfg.get("sec_contact_email") or "").strip()
        self.sec_ua = f"{cfg.get('sec_contact_name', 'ThemeEngine research')} {email}".strip()
        self.raw = s.data_dir / "sources" / "raw"
        self.log: list[str] = []
        self._last_sec = 0.0
        self.offline: dict[str, str] | None = None
        self.offline_dir: Path | None = None
        self.urls: list[str] = []

    def get(self, url: str, sec: bool = False, save: str | None = None) -> str:
        if self.offline is not None:  # responses saved from the user's browser: {url: file} in manifest.json
            self.urls.append(url)
            if url not in self.offline:
                raise OSError(f"not in the saved responses: {url}")
            body = (self.offline_dir / self.offline[url]).read_text(encoding="utf-8")
            if save:
                p = self.raw / save
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(body, encoding="utf-8")
            return body
        if sec:  # EDGAR fair access: <= 10 requests/second, declared contact
            wait = 0.15 - (time.time() - self._last_sec)
            if wait > 0:
                time.sleep(wait)
            self._last_sec = time.time()
        req = urllib.request.Request(url, headers={"User-Agent": self.sec_ua if sec else UA_BROWSER,
                                                   "Accept-Encoding": "identity"})
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read().decode("utf-8", "replace")
        if save:
            p = self.raw / save
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body, encoding="utf-8")
        return body

    def sec_maps(self) -> tuple[dict[str, str], dict[str, str]]:
        p = self.s.data_dir / "sources" / "company_tickers.json"
        if not p.is_file() or p.stat().st_mtime < time.time() - 7 * 86400:
            body = self.get("https://www.sec.gov/files/company_tickers.json", sec=True)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body, encoding="utf-8")
        d = json.loads(p.read_text(encoding="utf-8"))
        cik_t = {str(v["cik_str"]): v["ticker"] for v in d.values()}
        title_t = {}
        for v in d.values():
            title_t.setdefault(name_key(v["title"]), v["ticker"])
        return cik_t, title_t


def pull(s: Settings, today: date | None = None, from_dir: Path | None = None) -> dict:
    """Download (laptop) or, with from_dir, read responses saved from the user's browser (manifest.json maps each
    URL to a file). Same parsers, same deduplicated store either way."""
    cfg = json.loads((s.root / "config" / "sources.json").read_text(encoding="utf-8"))
    f = Fetcher(s, cfg)
    if from_dir is not None:
        f.offline_dir = Path(from_dir)
        man = f.offline_dir / "manifest.json"
        f.offline = json.loads(man.read_text(encoding="utf-8")) if man.is_file() else {}
    today = today or date.today()
    since = today - timedelta(days=int(cfg.get("days_back", 7)))
    stamp = today.isoformat()
    events: list[dict] = []
    report: dict[str, str] = {}
    # saved browser responses need no contact header (the user's own browser fetched them)
    has_email = "@" in (cfg.get("sec_contact_email") or "") or from_dir is not None
    cik_t, title_t = {}, {}
    if has_email:
        try:
            cik_t, title_t = f.sec_maps()
        except Exception as exc:
            report["sec ticker map"] = f"failed: {exc}"
    else:
        report["sec"] = ("www.sec.gov requires an email in config/sources.json (sec_contact_email); 13D filings and the "
                         "ticker map skipped. The 8-K full-text search still runs.")

    def run(name, fn):
        try:
            ev = fn()
            events.extend(ev)
            report[name] = f"{len(ev)} events"
        except Exception as exc:  # one source failing never stops the rest
            report[name] = f"failed: {exc.__class__.__name__}: {exc}"[:300]

    oi = cfg.get("openinsider", {})
    if oi.get("enabled"):
        run("openinsider", lambda: [e for i, u in enumerate(oi.get("pages", []))
                                    for e in parse_openinsider(f.get(u, save=f"openinsider/{stamp}_{i}.html"), oi.get("min_value_usd", 0))
                                    if e["day"] >= since.isoformat()])
    sd = cfg.get("sec_13d", {})
    if sd.get("enabled") and has_email:
        def _13d():
            ev = []
            for form in sd.get("forms", []):
                q = urlencode({"action": "getcurrent", "type": form, "owner": "include", "count": sd.get("count", 100), "output": "atom"})
                ev += parse_sec_current_atom(f.get("https://www.sec.gov/cgi-bin/browse-edgar?" + q, sec=True,
                                                   save=f"sec13d/{stamp}_{form.replace(' ', '_').replace('/', '-')}.xml"), cik_t)
            return [e for e in ev if e["day"] >= since.isoformat()]
        run("sec 13D", _13d)
    if cfg.get("sec_402", {}).get("enabled"):
        def _402():
            q = urlencode({"q": '"Item 4.02"', "forms": "8-K", "dateRange": "custom", "startdt": since.isoformat(), "enddt": stamp})
            js = json.loads(f.get("https://efts.sec.gov/LATEST/search-index?" + q, sec=True, save=f"sec402/{stamp}.json"))
            return parse_efts_hits(js, cik_t, "restatement", "Item 4.02 non-reliance (restatement)")
        run("sec 8-K 4.02", _402)
    wg = cfg.get("war_gov", {})
    if wg.get("enabled"):
        def _war():
            ev = parse_local_war_gov(s, since, wg.get("min_usd", 7.5e6))  # pages saved from the user's browser
            idx = []
            try:  # public RSS feed (meant for feed readers); the site blocks scripted page downloads
                idx = parse_war_gov_rss(f.get(wg["rss"], save=f"wargov/{stamp}_rss.xml")) if wg.get("rss") else []
            except Exception as exc:
                report["war.gov note"] = (f"RSS unavailable ({exc}); contract pages are read in the user's Chrome during "
                                          "the theme-board run and saved to data/sources/raw/wargov/")
            have = {e["day"] for e in ev}
            for d, u in idx:
                if d >= since.isoformat() and d not in have:
                    try:
                        ev += parse_war_gov_day(f.get(u, save=f"wargov/{d}.html"), d, u, wg.get("min_usd", 7.5e6))
                    except Exception as exc:
                        report["war.gov note"] = (f"contract pages blocked for scripts ({exc}); read them in Chrome during "
                                                  "the theme-board run")
                        break
            map_company_tickers(ev, title_t)
            return ev
        run("war.gov contracts", _war)
    fr = cfg.get("federal_register", {})
    if fr.get("enabled"):
        def _fr():
            params = [("per_page", "100"), ("order", "newest"), ("conditions[publication_date][gte]", since.isoformat())]
            params += [("conditions[agencies][]", a) for a in fr.get("agencies", [])]
            js = json.loads(f.get("https://www.federalregister.gov/api/v1/documents.json?" + urlencode(params),
                                  save=f"fedreg/{stamp}.json"))
            return parse_federal_register(js, [t.lower() for t in fr.get("terms", [])])
        run("federal register", _fr)
    new = store_events(s, events)
    report["stored"] = f"{new} new of {len(events)} pulled"
    return report


# rough SEC-name map for big primes (subsidiary names rarely match SEC titles); extend freely
PRIME_TICKERS = {"rtx": "RTX", "raytheon": "RTX", "pratt whitney": "RTX", "lockheed martin": "LMT", "boeing": "BA",
                 "northrop grumman": "NOC", "general dynamics": "GD", "huntington ingalls": "HII", "l3 technologies": "LHX",
                 "l3harris": "LHX", "bae systems": "BAESY", "kbr": "KBR", "amentum": "AMTM", "parsons": "PSN",
                 "leidos": "LDOS", "saic": "SAIC", "science application": "SAIC", "dell": "DELL", "sikorsky": "LMT",
                 "rolls royce": "RYCEY", "drs": "DRS", "valneva": "VALN", "astronics": "ATRO", "carahsoft": ""}


def import_contract_rows(s: Settings, batch: dict) -> int:
    """Re-importing a batch refreshes ticker matches (same ids are replaced)."""
    """Compact war.gov rows read in the user's browser -> contract events (deduplicated)."""
    ev = []
    for day, co, amt, small, what in batch.get("rows", []):
        k = name_key(co)
        tk = next((v for p, v in PRIME_TICKERS.items() if k.startswith(p)), "")
        ev.append({"id": _id("war", day, co, float(amt)), "source": "war.gov", "kind": "contract", "day": day, "ticker": tk,
                   "company": co, "actor": "Department of War" + (" (small business)" if small else ""),
                   "amount_usd": float(amt), "text": f"{co} awarded ${amt / 1e6:,.1f}m DoW contract" + (f" for {what}" if what else ""),
                   "url": "https://www.war.gov/News/Contracts/"})
    try:  # exact / first-words SEC name match if the ticker map has been downloaded
        p = s.data_dir / "sources" / "company_tickers.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        title_t = {}
        for v in d.values():
            title_t.setdefault(name_key(v["title"]), v["ticker"])
        map_company_tickers(ev, title_t)
    except (OSError, ValueError):
        pass
    return store_events(s, ev)


def store_events(s: Settings, events: list[dict]) -> int:
    p = s.data_dir / "sources" / "events.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    have = load_events(s)
    new = 0
    for e in events:
        if e["id"] not in have:
            new += 1
        have[e["id"]] = e
    with p.open("w", encoding="utf-8") as fh:
        for e in sorted(have.values(), key=lambda e: (e.get("day", ""), e["id"])):
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")
    return new


def load_events(s: Settings) -> dict[str, dict]:
    p = s.data_dir / "sources" / "events.jsonl"
    out = {}
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
                out[e["id"]] = e
            except (ValueError, KeyError):
                continue
    return out
