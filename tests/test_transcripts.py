import json
import shutil
from datetime import date

import pytest

from themeengine.config import ROOT, load_settings
from themeengine.models import Harvest, Mention, Theme
from themeengine.transcripts import (build_request, link_deepdives, load_deepdives, management, tag_transcripts,
                                     write_request)


def env(tmp_path, with_transcripts=True):
    root = tmp_path / "themes"
    shutil.copytree(ROOT / "config", root / "config")
    tr = tmp_path / "Transcripts"
    if with_transcripts:
        d = tr / "data" / "transcripts" / "MU"
        d.mkdir(parents=True)
        sig = lambda q, direction, conf="High", tag="supply_demand", themes=("dram",): {  # noqa: E731
            "type": "supply_demand", "tag": tag, "quote": q, "speaker": "CEO", "position": "qa:1", "direction": direction,
            "confidence": conf, "reason": "test", "links": {"x_calls": [], "theses": [], "themes": list(themes)}}
        (d / "2026-11-20_micron-call.json").write_text(json.dumps({
            "ticker": "MU", "company": "Micron", "event_type": "earnings", "date": "2026-11-20", "title": "Q1 call",
            "source_url": "https://example.com/mu", "source_kind": "web_transcript", "speakers": [], "text_path": "",
            "signals": [sig("DRAM sold out through 2027", "confirms"), sig("tight all year", "confirms", "Medium"),
                        sig("pricing may soften", "challenges", "Low"),
                        sig("factors that could cause actual results to differ materially include tariffs", "challenges"),
                        sig("education unit cut cash burn", "challenges", tag="consumer", themes=("consumer",)),
                        {"type": "evasion", "tag": "evasion", "quote": "we don't guide that", "direction": "new"}],
            "metrics_added": [], "metrics_dropped": [], "drift": [], "analyst_topics": {}, "processed_at": "x"}))
        (d / "broken.json").write_text("{not json")
        dd = tr / "reports" / "deepdive"
        dd.mkdir(parents=True)
        (dd / "2026-11-30_memory-supply.json").write_text(json.dumps({
            "theme": "Memory shortage beneficiaries", "thesis": "DRAM shortage lifts memory test and packaging",
            "status": "unconfirmed", "sources": [], "search_terms": ["HBM", "DRAM"], "gaps": [], "kill_criteria": ["prices fall"],
            "companies": [{"ticker": "FORM", "company": "FormFactor", "class": "hidden", "score_reason": "quantified",
                           "quotes": [{"quote": "HBM probe cards sold out", "date": "2026-11-01", "source_kind": "sec_8k", "url": "u"}],
                           "checks": {}},
                          {"ticker": "MU", "company": "Micron", "class": "obvious", "score_reason": "", "quotes": [], "checks": {}}]}))
    return load_settings(root=root, x_root=str(tmp_path / "noX"), transcripts_root=str(tr))


def test_missing_folder_is_skipped(tmp_path):
    s = env(tmp_path, with_transcripts=False)
    h = Harvest([], [], {})
    tag_transcripts(h, s)
    assert h.mentions == [] and "skipped" in h.sources["transcripts"]
    assert load_deepdives(s) == []


def test_signals_are_data_one_per_event_theme_direction(tmp_path):
    s = env(tmp_path)
    h = Harvest([], [], {})
    tag_transcripts(h, s)
    ms = sorted([m for m in h.mentions if m.tags == ["dram"]], key=lambda m: m.direction)
    assert [(m.direction, m.tags, m.kind) for m in ms] == [("challenges", ["dram"], "data"), ("confirms", ["dram"], "data")]
    assert all(m.source == "transcript" and m.handle == "transcript:MU" for m in ms)
    assert "sold out" in ms[1].text  # strongest (High) quote kept for the event
    assert ms[0].verified == "contradicted"  # a management challenge counts against the theme
    assert h.sources["transcript records"] == 1  # broken file skipped
    assert not any("factors" in m.text for m in h.mentions)  # boilerplate dropped
    assert {tuple(m.tags) for m in h.mentions} == {("dram",), ("consumer",)}  # own topic kept, not pulled into dram


def test_transcripts_never_count_as_people(tmp_path):
    from themeengine.score import score_theme
    s = env(tmp_path)
    h = Harvest([], [], {})
    tag_transcripts(h, s)
    people = [Mention(id=f"x{i}", source="x-insight", day=date(2026, 11, 25), handle=f"a{i}", text="dram tight",
                      tickers=["MU"], tags=["dram"]) for i in range(2)]
    t = Theme(key="dram", tags=["dram"], mentions=people + h.mentions, first_order=["MU"])
    score_theme(t, s, date(2026, 11, 30), {}, 10, None)
    assert t.notes["breadth"].startswith("2 independent sources")


def test_management_summary_and_deepdive_link(tmp_path):
    s = env(tmp_path)
    h = Harvest([], [], {})
    tag_transcripts(h, s)
    th = Theme(key="dram", tags=["dram"], mentions=[], first_order=["MU", "SKHY"])
    mg = management([th], h.mentions, s, date(2026, 11, 30))
    assert mg["dram"]["confirms"] == 1 and mg["dram"]["challenges"] == 1 and mg["dram"]["companies"] == ["MU"]
    dds = link_deepdives(load_deepdives(s), [th], s, radar={})
    assert dds[0]["linked_themes"] == ["dram"] and dds[0]["hidden"][0]["ticker"] == "FORM"


def test_deepdive_request_handoff(tmp_path):
    s = env(tmp_path)
    board = {"as_of": "2026-11-30", "radar": [{"ticker": "BORR", "themes": ["dram"], "score": 2.0}],
             "themes": [{"key": "dram", "tags": ["dram", "nand"], "score": 46.5, "status": "steady", "direction": "mixed",
                         "first_order": ["MU", "SNDK"], "second_order": ["LRCX"], "kill_criteria": ["no mention 30d"],
                         "evidence": [{"handle": "jukan05", "text": "DRAM tight"}, {"handle": "records:sec", "text": "x"}]}]}
    req = build_request(board, "nand", title="Memory shortage", terms=["HBM"], keywords={"dram": ["dram", "memory"]})
    assert req["theme_key"] == "dram" and req["slug"] == "memory-shortage"
    assert req["candidates"]["obvious"] == ["MU", "SNDK"] and "BORR" in req["candidates"]["hidden"]
    assert req["search_terms"][:2] == ["HBM", "dram"] and req["cohort_context"] == ["jukan05: DRAM tight"]
    p = write_request(s, req)
    assert p.parent.name == "deepdive" and json.loads(p.read_text())["theme_key"] == "dram"
    with pytest.raises(FileExistsError):
        write_request(s, req)
    with pytest.raises(KeyError):
        build_request(board, "quantum")
