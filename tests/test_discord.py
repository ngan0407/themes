import json
import shutil

from themeengine.config import ROOT, load_settings
from themeengine.discord import cursors, extract_tickers, import_batch, snowflake_time
from themeengine.harvest import harvest

G = "1575615858011807876"
GEN = "1575615859244802220"      # created 2026-11-26 20:54 UTC
STOCKS = "1575615997451440161"


def batch(msgs_by_ch, stats=None, fetched="2026-11-28T10:00:00Z"):
    ch = {}
    for cid, msgs in msgs_by_ch.items():
        st = {"n": len(msgs), "reachedEnd": True, "reachedStart": True, "wrong": 0}
        st.update((stats or {}).get(cid, {}))
        ch[cid] = {"name": "general" if cid == GEN else "stocks", "stat": st, "msgs": msgs}
    return {"server": "UXS", "guild": G, "fetched_at": fetched, "reader": "test", "channels": ch}


def m(i, author, ts, text="", **kw):
    return dict(id=str(i), author=author, ts=ts, text=text, **kw)


def env(tmp_path):
    root = tmp_path / "themes"
    shutil.copytree(ROOT / "config", root / "config")
    return load_settings(root=root, x_root=str(tmp_path / "noX"))


def test_snowflake():
    assert snowflake_time(GEN).isoformat().startswith("2026-11-26T20:54")


def test_import_cursor_and_gaps(tmp_path):
    s = env(tmp_path)
    b1 = batch({STOCKS: [m(1575667974919036990, "MEDS", "2026-11-27T00:21:59Z", "LFG"),
                         m(1575670047135760425, "widowbest", "2026-11-27T00:30:13Z", "healthcare looks good")]})
    r = import_batch(s, b1)
    assert r["stocks"]["new"] == 2 and not r["stocks"]["gap"]
    assert cursors(s, G)[STOCKS] == "1575670047135760425"
    # second run that did NOT reach back to the cursor: gap, cursor kept
    b2 = batch({STOCKS: [m(1575999999999999999, "x", "2026-11-28T01:00:00Z", "later")]},
               {STOCKS: {"reachedStart": False, "reachedStop": False}})
    r = import_batch(s, b2)
    assert r["stocks"]["gap"] and cursors(s, G)[STOCKS] == "1575670047135760425"
    # third run reads back to the cursor: gap closed, cursor advances; duplicate not double counted
    b3 = batch({STOCKS: [m(1575670047135760425, "widowbest", "2026-11-27T00:30:13Z", "healthcare looks good"),
                         m(1575999999999999999, "x", "2026-11-28T01:00:00Z", "later")]},
               {STOCKS: {"reachedStart": False, "reachedStop": True}})
    r = import_batch(s, b3)
    assert not r["stocks"]["gap"] and r["stocks"]["new"] == 0
    assert cursors(s, G)[STOCKS] == "1575999999999999999"


def test_start_rule_by_creation_time(tmp_path):
    s = env(tmp_path)
    b = batch({GEN: [m(1575620187309215785, None, "2026-11-26T21:12:06Z", "UndefinedMystic has added MonitoRSS to the server.")]},
              {GEN: {"reachedStart": False}})
    r = import_batch(s, b)
    assert not r["general"]["gap"]


def test_tickers():
    known = {"APPN", "BOX", "NVDA"}
    stop = {"AI", "CEO", "LM", "AO"}
    assert extract_tickers("VMAX is pilling me on APPN and BOX -- AI plays", known, stop) == ["APPN", "BOX"]
    assert extract_tickers("$DBGI trading at $.14", known, stop) == ["DBGI"]
    assert extract_tickers("my YTD is like inverse urs LM,AO", known, stop) == []
    assert extract_tickers("Was eying MP and HYMC", known, stop, repeated={"MP"}) == ["MP"]


def test_harvest_rules(tmp_path):
    s = env(tmp_path)
    p = s.root / "config" / "discord.json"
    cfg = json.loads(p.read_text()); cfg["extra_known_tickers"] = ["APPN", "BOX"]; p.write_text(json.dumps(cfg))
    msgs = {STOCKS: [
        m(1575907792445907086, "UndefinedMystic", "2026-11-27T16:14:56Z", "VMAX is pilling me on APPN and BOX -- as new cyber architechture plays"),
        m(1575939858109833239, "thehanibal", "2026-11-27T18:22:21Z", "grabbed a 5% position in NVDA shares here AH"),
        m(1575912712595046472, "Benv", "2026-11-27T16:34:29Z", "rare earth stocks oversold + Management of MP and USAR buying shares at the open market"),
        m(1575913990599741533, "Gokeyforever", "2026-11-27T16:39:34Z", "Was eying MP and HYMC on the rare earth move"),
        m(1575669752330846382, "JAX", "2026-11-27T00:29:03Z", "mcruz121\n hopped into the server.\n — \nWave to say hi!"),
        m(1575749094201360424, "mason", "2026-11-27T05:44:20Z", "", links=["https://klipy.com/gifs/x"]),
    ]}
    import_batch(s, batch(msgs))
    h = harvest(s)
    ds = {x.text[:12]: x for x in h.mentions if x.source == "discord"}
    assert len(ds) == 4                                  # join + gif dropped
    owner = ds["VMAX is pill"]
    assert owner.handle == "pennycheck" and "cyber" in owner.tags and owner.tickers == ["APPN", "BOX"]
    assert ds["grabbed a 5%"].kind == "action" and ds["grabbed a 5%"].verified == "unverified"
    assert "rare-earth" in ds["rare earth s"].tags and ds["rare earth s"].kind == "action"
    # members of one server are one independent source
    assert s.source_id(ds["rare earth s"].handle) == s.source_id(ds["Was eying MP"].handle)
    assert s.source_id(owner.handle) == "pennycheck"


def test_feeds_are_reported_not_scored(tmp_path):
    from datetime import date
    from themeengine.discord import harvest_discord
    from themeengine.feeds import build_feeds
    s = env(tmp_path)
    ib = "1575619470087553204"  # insider-buys, an automated channel in config/discord.json
    b = {"server": "UXS", "guild": G, "fetched_at": "2026-11-30T00:00:00Z", "reader": "test", "channels": {ib: {
        "name": "insider-buys", "stat": {"n": 1, "reachedEnd": True, "reachedStart": True, "wrong": 0},
        "msgs": [m("1575700000000000000", "Claude", "2026-11-29T12:00:00Z", bot=True,
                   embed="Cluster buy: $BORR 2 insiders $81.9m; also $ZZZQ"),
                 m("1575700000000000001", "Back to Scott", "2026-11-29T12:05:00Z", text="I loaded more $ABVX in the 60s")]}}}
    import_batch(s, b)
    ms, stats = harvest_discord(s, set(), {})
    assert [x.text for x in ms] == ["I loaded more $ABVX in the 60s"]  # member chat in a bot channel = people
    assert stats.get("feeds (reported separately)") == 1
    fd = build_feeds(s, date(2026, 11, 30), set(), {"BORR": ["energy"]}, {"drill": {"BORR"}})
    ch = next(c for c in fd["channels"] if c["name"] == "insider-buys")
    assert ch["window"] == 1 and ch["top_tickers"][:2] == ["BORR", "ZZZQ"]
    assert fd["tickers"]["BORR"]["themes"] == ["drill", "energy"] and fd["tickers"]["ZZZQ"]["themes"] == []
