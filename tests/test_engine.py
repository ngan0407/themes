import json
import shutil
from datetime import date, timedelta
from pathlib import Path

import pytest

from themeengine.board import build_board, save
from themeengine.config import ROOT, load_settings
from themeengine.harvest import classify, harvest
from themeengine.prices import Prices, corr, move_pct
from themeengine.render import to_html, to_markdown

AS_OF = date(2026, 11, 28)


def d(n):
    return (AS_OF - timedelta(days=n)).isoformat()


def write(p: Path, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj), encoding="utf-8")


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "themes"
    shutil.copytree(ROOT / "config", root / "config")
    x = tmp_path / "X"
    write(x / "config" / "handles.json", {"analysts": [
        {"handle": "ShanghaoJin", "cohort": "PM"}, {"handle": "labubu_trader", "cohort": "TA"},
        {"handle": "pennycheck", "cohort": "INSIDER"}, {"handle": "DeepInference", "cohort": "QUANT"},
        {"handle": "TradableAstro", "cohort": "QUANT"}, {"handle": "acemoney21", "cohort": "TA"}]
        + [{"handle": f"other{i}", "cohort": "TA"} for i in range(14)]})
    ins = [
        # nuclear: broad, accelerating, data/actions
        {"day": d(1), "claim": "pennycheck: utility signed 1.2 GW nuclear PPA with OKLO, filed with FERC", "tickers": ["OKLO"], "themes": ["nuclear", "power"], "source_handle": "pennycheck", "verified": "verified"},
        {"day": d(2), "claim": "Jin: SMR order book up 40% q/q per channel checks", "tickers": ["OKLO", "SMR"], "themes": ["smr"], "source_handle": "ShanghaoJin", "verified": "partly"},
        {"day": d(3), "claim": "labubu likes the nuclear basket breakout", "tickers": ["SMR", "OKLO"], "themes": ["nuclear"], "source_handle": "labubu_trader"},
        {"day": d(4), "claim": "acemoney21: uranium enrichment names next, CCJ setup for nuclear fuel", "tickers": ["CCJ", "SMR"], "themes": ["nuclear"], "source_handle": "acemoney21"},
        {"day": d(20), "claim": "Jin: DOE loan for nuclear reactor restart is coming", "tickers": ["OKLO"], "themes": ["nuclear"], "source_handle": "ShanghaoJin"},
        # optical: AI basket, single-ish source group (Aion counts once)
        {"day": d(2), "claim": "DeepInference model flags COHR upside on optical transceiver demand", "tickers": ["COHR", "LITE"], "themes": ["optical", "cpo"], "source_handle": "DeepInference"},
        {"day": d(3), "claim": "TradableAstro: optical names LITE and COHR into earnings", "tickers": ["LITE", "COHR"], "themes": ["optical"], "source_handle": "TradableAstro"},
        {"day": d(5), "claim": "Aion: cpo attach rates rising for optical", "tickers": ["COHR"], "themes": ["cpo", "optical"], "source_handle": "DeepInference", "verified": "contradicted"},
        # stale theme: only old mentions -> dead
        {"day": d(45), "claim": "labubu: quantum names squeeze", "tickers": ["IONQ"], "themes": ["quantum"], "source_handle": "labubu_trader"},
        {"day": d(44), "claim": "acemoney21: IONQ quantum breakout", "tickers": ["IONQ"], "themes": ["quantum"], "source_handle": "acemoney21"},
        # context tag only
        {"day": d(1), "claim": "VIX term structure inverted per labubu", "tickers": ["VIX"], "themes": ["vix", "positioning"], "source_handle": "labubu_trader"},
        # broken entry
        {"claim": "no day here"},
    ]
    write(x / "reports" / "2026-11-27_US.insights.json", {"report": "2026-11-27_US", "insights": ins})
    write(x / "reports" / "2026-11-27_US.calls.json", {"report": "2026-11-27_US", "calls": [
        {"handle": "labubu_trader", "ticker": "OKLO", "direction": "long", "horizon": "structural", "made_at": d(3) + "T14:00:00Z", "stop": 60, "source_post_id": "1"},
        {"handle": "acemoney21", "ticker": "SMR", "direction": "long", "horizon": "tactical", "made_at": d(4) + "T14:00:00Z"},
        {"handle": "DeepInference", "ticker": "COHR", "direction": "short", "horizon": "tactical", "made_at": d(2) + "T14:00:00Z"},
        {"handle": "x", "ticker": "", "direction": "long", "made_at": d(1)},
    ]})
    write(x / "reports" / "theses.json", {"updated": d(1), "theses": [
        {"id": "nuclear-buildout", "title": "Nuclear power buildout for AI load", "status": "active", "confidence": "High",
         "opened": d(30), "updated": d(1), "invalidation": "PPA pricing below $80/MWh"},
        {"id": "quantum-hype", "title": "Quantum squeeze", "status": "broken", "confidence": "Low", "opened": d(50), "updated": d(30)},
    ]})
    return load_settings(root=root, x_root=str(x)), x


def test_harvest_reads_and_skips_bad(env):
    s, _ = env
    h = harvest(s)
    assert h.sources["x-insights files"] == 1
    assert len([m for m in h.mentions if m.source == "x-insight"]) == 11
    assert len([m for m in h.mentions if m.source == "x-call"]) == 3
    assert len(h.theses) == 2
    assert any("missing day" in w for w in h.warnings) and any("incomplete call" in w for w in h.warnings)
    # alias smr -> nuclear
    assert all("smr" not in m.tags for m in h.mentions)


def test_missing_x_is_empty_not_error(tmp_path):
    root = tmp_path / "themes"
    shutil.copytree(ROOT / "config", root / "config")
    s = load_settings(root=root, x_root=str(tmp_path / "nope"))
    h = harvest(s)
    assert h.mentions == [] and h.warnings
    b = build_board(h, s, AS_OF, None)
    assert b.themes == []
    assert "<html" in to_html(b)


def test_short_keywords_whole_word(env):
    from themeengine.harvest import _kw_hit
    s, _ = env
    assert not _kw_hit("satellite", "Does anyone have the Leopold letter?", s)
    assert _kw_hit("satellite", "LEO constellation demand", s)
    assert _kw_hit("cpo", "optical transceivers", s)


def test_classify():
    assert classify("Director bought 169,910 sh (Form 4)", "n/a") == "action"
    assert classify("Revenue up 40% q/q", "n/a") == "data"
    assert classify("I like this name", "n/a") == "opinion"
    assert classify("I like this name", "verified") == "data"


def test_board_scoring_and_status(env):
    s, _ = env
    b = build_board(harvest(s), s, AS_OF, None)
    keys = [t.key for t in b.themes]
    assert "nuclear" in keys and "optical" in keys
    assert "vix" not in keys and "positioning" not in keys
    nuc = next(t for t in b.themes if t.key == "nuclear")
    opt = next(t for t in b.themes if t.key == "optical")
    assert "power" not in nuc.tags  # single mention: below min_mentions, not a candidate
    assert "cpo" in opt.tags
    assert nuc.first_order[:2] == ["OKLO", "SMR"] or set(nuc.first_order[:2]) == {"OKLO", "SMR"}
    assert nuc.direction == "bullish" and opt.direction == "bearish"
    assert nuc.score > opt.score            # broad, verified, off-basket beats single-group AI name
    assert opt.scores["ai_correlation"] == 1.0 and "correlation by basket" in opt.flags
    assert nuc.scores["ai_correlation"] == 0.0 and "off-basket (unpriced)" in nuc.flags
    assert "1 independent sources" in opt.notes["breadth"]  # Aion squad counts once
    assert any(x.id == "nuclear-buildout" for x in nuc.theses)
    assert any("PPA pricing" in k for k in nuc.kill_criteria)
    assert any("OKLO long stop 60" in k for k in nuc.kill_criteria)
    assert b.status["nuclear"] in ("new", "strengthening")
    q = [t for t in b.themes if t.key == "quantum"]
    assert any("no mention since" in k for k in q[0].killed_by)
    assert q and b.status["quantum"] == "dead" and b.themes[-1].key == "quantum"
    assert b.compared_to.startswith("recomputed")


def test_saved_board_is_next_comparison(env):
    s, _ = env
    h = harvest(s)
    b1 = build_board(h, s, AS_OF - timedelta(days=1), None)
    save(b1, s, to_html(b1), to_markdown(b1))
    b2 = build_board(h, s, AS_OF, None)
    assert b2.compared_to == f"saved board {AS_OF - timedelta(days=1)}"
    md = to_markdown(b2)
    assert "# Theme board 2026-11-28" in md and "nuclear" in md


def _series(start, n, step):
    out, p = [], 100.0
    for i in range(n):
        p *= 1 + step(i)
        out.append(((date(2026, 6, 1) + timedelta(days=i)).isoformat(), p))
    return out


def test_price_math_and_cache(tmp_path, env):
    a = _series(0, 120, lambda i: 0.01 if i % 2 else -0.008)
    b = _series(0, 120, lambda i: 0.012 if i % 2 else -0.009)
    c = _series(0, 120, lambda i: -0.01 if i % 2 else 0.009)
    asof = date(2026, 9, 28)
    assert corr(a, b, asof, 60) > 0.9 and corr(a, c, asof, 60) < -0.9
    assert move_pct(a, asof, 10) is not None
    xdir = tmp_path / "xpx"
    write(xdir / "SMH.json", {"bars": [{"day": d_, "close": p} for d_, p in a]})
    pr = Prices(tmp_path / "own", xdir, fetch=False)
    assert pr.closes("SMH") and pr.source["SMH"] == "X cache"
    assert pr.closes("NOPE") is None


def test_prices_drive_penalties(env, tmp_path):
    s, x = env
    px = x / "data" / "prices"
    up = _series(0, 200, lambda i: 0.012 if i % 2 else -0.002)      # strong uptrend (~+50% in 3m)
    flat = _series(0, 200, lambda i: 0.002 if i % 2 else -0.002)
    smh = _series(0, 200, lambda i: 0.01 if i % 3 else -0.012)
    def shift(series):
        last = date.fromisoformat(series[-1][0])
        off = (AS_OF - last).days
        return [((date.fromisoformat(d_) + timedelta(days=off)).isoformat(), p) for d_, p in series]
    for sym, ser in {"SPY": flat, "SMH": smh, "OKLO": up, "SMR": up, "CCJ": flat, "COHR": smh, "LITE": smh}.items():
        write(px / f"{sym}.json", {"bars": [{"day": d_, "close": p} for d_, p in shift(ser)]})
    b = build_board(harvest(s), s, AS_OF, Prices(s.data_dir / "prices", px))
    nuc = next(t for t in b.themes if t.key == "nuclear")
    opt = next(t for t in b.themes if t.key == "optical")
    assert "crowding unpriced" not in nuc.flags and "vs SPY" in nuc.notes["crowding"]
    assert nuc.scores["crowding"] > 0.3
    assert opt.scores["ai_correlation"] > 0.9 and "corr to SMH" in opt.notes["ai_correlation"]
    assert "off-basket" not in opt.flags


def test_tag_validation_drops_unsupported(env):
    s, x = env
    p = x / "reports" / "2026-11-26_US.insights.json"
    write(p, {"report": "2026-11-26_US", "insights": [
        {"day": d(2), "claim": "NYMO reading -50 vs target -40 per Chartradamus", "tickers": [], "themes": ["consumer"], "source_handle": "Chartradamus"},
        {"day": d(2), "claim": "OKLO added to by labubu on the pullback", "tickers": ["OKLO"], "themes": ["nuclear"], "source_handle": "labubu_trader"},
        {"day": d(2), "claim": "Row X · Stance: Long · Who: labubu", "tickers": ["OKLO"], "themes": ["nuclear", "ticker-matrix"], "source_handle": "labubu_trader"},
        {"day": d(2), "claim": "Under the radar: small fab wins nuclear valve contract", "tickers": ["OKLO"], "themes": ["nuclear", "under-the-radar-(web-check"], "source_handle": "zephyr"},
    ]})
    h = harvest(s)
    ms = {m.text[:10]: m for m in h.mentions if m.report == "2026-11-26_US"}
    assert ms["NYMO readi"].tags == []                 # no 'consumer' word: dropped
    assert ms["OKLO added"].tags == ["nuclear"]        # no keyword, but OKLO is a nuclear anchor
    assert "Row X · St" not in ms                      # matrix row skipped
    assert ms["Under the "].early and ms["Under the "].tags == ["nuclear"]
