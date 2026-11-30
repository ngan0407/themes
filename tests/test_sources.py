import json
import shutil

from themeengine.config import ROOT, load_settings
from themeengine.harvest import harvest
from themeengine.sources import (map_company_tickers, name_key, parse_efts_hits, parse_federal_register,
                                 parse_openinsider, parse_sec_current_atom, parse_war_gov_day, parse_war_gov_index,
                                 store_events)

OI = """<html><body><table class="tinytable"><thead><tr>
<th>X</th><th>Filing&nbsp;Date</th><th>Trade&nbsp;Date</th><th>Ticker</th><th>Company Name</th><th>Insider Name</th>
<th>Title</th><th>Trade&nbsp;Type</th><th>Price</th><th>Qty</th><th>Owned</th><th>&Delta;Own</th><th>Value</th></tr></thead>
<tbody>
<tr><td></td><td>2026-11-25 16:05:11</td><td>2026-11-23</td><td><a href="/COHR">COHR</a></td><td>Coherent Corp.</td>
<td>Pagliuca Stephen</td><td>Dir</td><td>P - Purchase</td><td>$203.95</td><td>+169,910</td><td>251,910</td><td>+207%</td><td>+$34,653,145</td></tr>
<tr><td></td><td>2026-11-25 16:10:00</td><td>2026-11-24</td><td><a href="/XYZ">XYZ</a></td><td>Tiny Co</td>
<td>Doe Jane</td><td>CEO</td><td>P - Purchase</td><td>$2.00</td><td>+1,000</td><td>5,000</td><td>+25%</td><td>+$2,000</td></tr>
<tr><td></td><td>2026-11-25 16:12:00</td><td>2026-11-24</td><td><a href="/ABC">ABC</a></td><td>Abc Inc</td>
<td>Roe Rich</td><td>CFO</td><td>S - Sale</td><td>$50.00</td><td>-10,000</td><td>0</td><td>-100%</td><td>-$500,000</td></tr>
</tbody></table></body></html>"""

ATOM = """<?xml version="1.0"?><feed>
<entry><title>SCHEDULE 13D/A - COMPASS MINERALS INTERNATIONAL INC (0001227654) (Subject)</title>
<link rel="alternate" href="https://www.sec.gov/Archives/edgar/data/1227654/000119312526480531/x-index.htm"/>
<summary type="html">&lt;b&gt;Filed:&lt;/b&gt; 2026-11-27 &lt;b&gt;AccNo:&lt;/b&gt; 0001193125-26-480531 &lt;b&gt;Size:&lt;/b&gt; 184 KB</summary>
<updated>2026-11-27T16:30:00-05:00</updated></entry>
<entry><title>SCHEDULE 13D/A - KM&amp;T Investment Holdings, LLC (0001947799) (Filed by)</title>
<link rel="alternate" href="https://www.sec.gov/Archives/edgar/data/1947799/000119312526480531/x-index.htm"/>
<summary type="html">&lt;b&gt;Filed:&lt;/b&gt; 2026-11-27 &lt;b&gt;AccNo:&lt;/b&gt; 0001193125-26-480531</summary>
<updated>2026-11-27T16:30:00-05:00</updated></entry>
<entry><title>SCHEDULE 13D - STARTEEPO SICAV a.s. (0002134293) (Filed by)</title>
<summary type="html">AccNo: 0001493152-26-054525</summary><updated>2026-11-27T10:00:00-05:00</updated></entry>
</feed>"""

WAR_INDEX = """<div><a href="/News/Contracts/Contract/Article/4300001/">Contracts For Nov. 27, 2026</a>
<a href="https://www.war.gov/News/Contracts/Contract/Article/4299990/">Contracts For November 26, 2026</a></div>"""

WAR_DAY = """<div class="body"><p>ARMY</p>
<p>Kratos Unmanned Aerial Systems Inc., Sacramento, California, was awarded a $48,200,000 firm-fixed-price contract for
target drones. Work will be performed in Sacramento, California, with an estimated completion date of Nov. 30, 2029.</p>
<p>Small Shop LLC, Dayton, Ohio, was awarded a $1,200,000 modification for spare parts (W58RGZ-26-C-0001).</p>
<p>NAVY</p><p>General Dynamics Electric Boat, Groton, Connecticut, is being awarded a $1,050,000,000 cost-plus-incentive-fee
modification to previously awarded contract N00024-24-C-2110 for submarine long-lead material.</p></div>"""

EFTS = {"hits": {"hits": [{"_id": "0001493152-26-054000:x.htm", "_source": {
    "ciks": ["0001084752"], "display_names": ["American Resources Corp  (AREC)  (CIK 0001084752)"],
    "file_date": "2026-11-24", "form": "8-K", "adsh": "0001493152-26-054000"}}]}}

FR = {"results": [
    {"document_number": "2026-24001", "type": "Proposed Rule", "title": "Section 301 Overcapacity: Proposed Action and Request for Comments",
     "abstract": "Proposed tariffs of up to 20 percent ...", "publication_date": "2026-11-25",
     "html_url": "https://www.federalregister.gov/d/2026-24001", "agencies": [{"name": "Trade Representative, Office of United States"}]},
    {"document_number": "2026-24002", "type": "Notice", "title": "Sunshine Act Meetings", "abstract": "",
     "publication_date": "2026-11-25", "html_url": "x", "agencies": []}]}


def test_openinsider():
    ev = parse_openinsider(OI, min_value=100000)
    assert len(ev) == 1
    e = ev[0]
    assert e["ticker"] == "COHR" and e["amount_usd"] == 34653145 and e["day"] == "2026-11-23"
    assert "Pagliuca" in e["actor"] and e["url"] == "http://openinsider.com/COHR" and e["kind"] == "insider_buy"


def test_sec_13d_atom():
    ev = parse_sec_current_atom(ATOM, {"1227654": "CMP"})
    assert len(ev) == 1                                      # only accessions with a Subject entry
    e = ev[0]
    assert e["ticker"] == "CMP" and e["actor"].startswith("KM&T") and e["day"] == "2026-11-27"
    assert "amended" in e["text"]


def test_efts_402():
    ev = parse_efts_hits(EFTS, {}, "restatement", "Item 4.02 non-reliance (restatement)")
    assert ev[0]["ticker"] == "AREC" and ev[0]["kind"] == "restatement" and ev[0]["day"] == "2026-11-24"
    assert ev[0]["url"].startswith("https://www.sec.gov/Archives/edgar/data/1084752/000149315226054000")


REAL_WAR = """NAVY
Rolls-Royce Corp., Indianapolis, Indiana, is awarded an $88,005,612 modification (P00007) to a previously awarded contract.
Defense Logistics Agency
Valneva USA Inc.,* Bethesda, Maryland, has been awarded a maximum $75,386,573 firm-fixed-price contract for the Japanese Encephalitis Virus Vaccine.
Amentum Services Inc., Chantilly, Virginia was awarded a $34,407,938 modification (P00120) to contract W58RGZ-25-C-0003.
Boeing Defense, Space & Security, a division of The Boeing Co., Seattle, Washington, has been awarded a $2,819,046,560 modification.
Amentum Technology Inc., Tullahoma, Tennessee, has been awarded a cost-plus-fixed-fee $68,276,868 task order for the 21st Communication Squadron.
Greenfield International Corp.,* Woodbridge, Virginia (W912QR-27-D-A002); Crico Enterprise LLC,* Louisville, Kentucky (W912QR-27-D-A001), will compete for each order of the $20,000,000 firm-fixed-price contract.
CORRECTION: The $16,100,000,000 contract announced on Nov. 20, 2026, to fifty-eight awardees was erroneously published.
Astronics Test Systems Inc., Irvine, California, has been awarded a $10,659,652 firm-fixed-price, requirements contract.
"""


def test_war_gov_real_formats():
    ev = parse_war_gov_day(REAL_WAR, "2026-11-27", "u", 7_500_000)
    cos = [e["company"] for e in ev]
    assert cos == ["Rolls-Royce Corp.", "Valneva USA Inc.", "Amentum Services Inc.",
                   "Boeing Defense, Space & Security, a division of The Boeing Co.", "Amentum Technology Inc.",
                   "Astronics Test Systems Inc."]
    assert ev[1]["amount_usd"] == 75_386_573 and "small business" in ev[1]["actor"]
    titles = {name_key("Astronics Corp"): "ATRO", name_key("Rolls Royce Holdings plc"): "RYCEY"}
    map_company_tickers(ev, titles)
    assert ev[5]["ticker"] == "ATRO"


def test_radar_dedup_exclude_and_size(tmp_path):
    from datetime import date
    from themeengine.radar import build_radar
    root = tmp_path / "themes"
    shutil.copytree(ROOT / "config", root / "config")
    s = load_settings(root=root, x_root=str(tmp_path / "noX"))
    (s.data_dir / "sources").mkdir(parents=True)
    (s.data_dir / "sources" / "company_tickers.json").write_text(json.dumps(
        {"0": {"cik_str": 1, "ticker": "BIG", "title": "Big Co"}, "2000": {"cik_str": 2, "ticker": "SMOL", "title": "Smol Inc"}}))
    ev = [
        {"id": "a", "source": "openinsider", "kind": "insider_buy", "day": "2026-11-23", "ticker": "SMOL", "company": "Smol Inc",
         "actor": "Doe Jane", "amount_usd": 1_000_000, "text": "x", "url": ""},
        {"id": "b", "source": "openinsider", "kind": "insider_buy", "day": "2026-11-23", "ticker": "SMOL", "company": "Smol Inc",
         "actor": "2 insiders", "amount_usd": 1_000_000, "text": "same trade, cluster page", "url": ""},
        {"id": "c", "source": "openinsider", "kind": "insider_buy", "day": "2026-11-23", "ticker": "BIG", "company": "Big Co",
         "actor": "Roe", "amount_usd": 1_000_000, "text": "x", "url": ""},
        {"id": "d", "source": "openinsider", "kind": "insider_buy", "day": "2026-11-23", "ticker": "FNDX", "company": "Mexico Fund Inc",
         "actor": "Roe", "amount_usd": 1_000_000, "text": "x", "url": ""},
    ]
    store_events(s, ev)
    r = build_radar(s, date(2026, 11, 28))
    assert r["SMOL"].kinds["insider_buy"] == 1             # cluster total kept, its individual part dropped
    assert "same trade, cluster page" in r["SMOL"].lines[0]
    assert "FNDX" not in r                                   # funds excluded
    assert r["SMOL"].score > r["BIG"].score                  # small caps weigh more
    ev2 = [{"id": "w", "source": "war.gov", "kind": "contract", "day": "2026-11-23", "ticker": "", "company": "Sabre Systems LLC",
            "actor": "Department of War (small business)", "amount_usd": 9e7, "text": "", "url": ""}]
    map_company_tickers(ev2, {name_key("Sabre Corp"): "SABR"})
    assert ev2[0]["ticker"] == ""


def test_war_gov():
    idx = parse_war_gov_index(WAR_INDEX)
    assert idx == [("2026-11-27", "https://www.war.gov/News/Contracts/Contract/Article/4300001/"),
                   ("2026-11-26", "https://www.war.gov/News/Contracts/Contract/Article/4299990/")]
    ev = parse_war_gov_day(WAR_DAY, "2026-11-27", "u", 7_500_000)
    assert [e["company"] for e in ev] == ["Kratos Unmanned Aerial Systems Inc.", "General Dynamics Electric Boat"]
    assert ev[0]["amount_usd"] == 48_200_000 and ev[1]["amount_usd"] == 1_050_000_000
    map_company_tickers(ev, {name_key("Kratos Unmanned Aerial Systems Inc."): "KTOS"})
    assert ev[0]["ticker"] == "KTOS"


def test_war_gov_rss_and_local(tmp_path):
    from themeengine.sources import parse_local_war_gov, parse_war_gov_rss
    rss = "<rss><channel><item><title>Contracts for Nov. 27, 2026</title><link>https://www.war.gov/x/4300001/</link></item></channel></rss>"
    assert parse_war_gov_rss(rss) == [("2026-11-27", "https://www.war.gov/x/4300001/")]
    root = tmp_path / "themes"
    shutil.copytree(ROOT / "config", root / "config")
    s = load_settings(root=root, x_root=str(tmp_path / "noX"))
    d = s.data_dir / "sources" / "raw" / "wargov"
    d.mkdir(parents=True)
    (d / "2026-11-27.txt").write_text(WAR_DAY.replace("<p>", "\n").replace("</p>", "\n"), encoding="utf-8")
    from datetime import date
    ev = parse_local_war_gov(s, date(2026, 11, 20), 7_500_000)
    assert len(ev) == 2 and ev[0]["day"] == "2026-11-27"


def test_federal_register():
    ev = parse_federal_register(FR, ["tariff", "section 301"])
    assert len(ev) == 1 and ev[0]["kind"] == "policy" and "Section 301" in ev[0]["text"]


def test_records_become_evidence(tmp_path):
    root = tmp_path / "themes"
    shutil.copytree(ROOT / "config", root / "config")
    s = load_settings(root=root, x_root=str(tmp_path / "noX"))
    evs = parse_openinsider(OI, 100000) + parse_federal_register(FR, ["tariff"])
    assert store_events(s, evs) == 2 and store_events(s, evs) == 0      # rerun is deduplicated
    h = harvest(s)
    rec = [m for m in h.mentions if m.source == "records"]
    assert len(rec) == 2 and all(m.kind == "action" and m.verified == "verified" for m in rec)
    pol = next(m for m in rec if m.direction == "policy")
    assert "tariffs" in pol.tags
    ins = next(m for m in rec if m.direction == "insider_buy")
    assert ins.tags == []          # no X data: COHR has no usual theme yet, and "Dir"/"CEO" text never tags
    from datetime import date
    from themeengine.cluster import build_themes
    themes, _ = build_themes(h, s, date(2026, 11, 28))
    assert themes == []            # records alone never create a theme
    assert s.source_id(rec[0].handle).startswith("records:")


def test_pull_from_saved_browser_responses(tmp_path):
    """Laptop shell unavailable: responses saved from the browser go through the same parsers and store."""
    import json
    import shutil
    from datetime import date
    from themeengine.config import ROOT, load_settings
    from themeengine.sources import load_events, pull
    root = tmp_path / "themes"
    shutil.copytree(ROOT / "config", root / "config")
    s = load_settings(root=root, x_root=str(tmp_path / "noX"))
    d = tmp_path / "saved"
    d.mkdir()
    fr = {"count": 1, "results": [{"title": "Notice of Action: Section 301 tariff on imports", "type": "Notice",
                                   "abstract": "USTR proposes a section 301 tariff.", "document_number": "2026-1",
                                   "html_url": "https://www.federalregister.gov/d/2026-1", "publication_date": "2026-11-30",
                                   "agencies": [{"name": "Trade Representative, Office of United States"}]}]}
    (d / "fr.json").write_text(json.dumps(fr))
    url = ("https://www.federalregister.gov/api/v1/documents.json?per_page=100&order=newest&conditions%5Bpublication_date"
           "%5D%5Bgte%5D=2026-11-23&conditions%5Bagencies%5D%5B%5D=trade-representative-office-of-united-states"
           "&conditions%5Bagencies%5D%5B%5D=industry-and-security-bureau&conditions%5Bagencies%5D%5B%5D=international-"
           "trade-administration")
    (d / "manifest.json").write_text(json.dumps({url: "fr.json"}))
    rep = pull(s, date(2026, 11, 30), d)
    assert rep["federal register"] == "1 events" and rep["openinsider"].startswith("failed")
    assert any(e["kind"] == "policy" for e in load_events(s).values())
