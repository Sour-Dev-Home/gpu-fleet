import dataclasses

import pytest
from fleet_worker.pass2 import bundle, config, window
from pass2_fixtures import make_chapter

CFG = config.defaults()


@pytest.fixture
def inp(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    return bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)
    # evt scene: orientation [1], box:demo_002:3 [2], silent:1 [3], silent:2 [4], silent:3 [5], choice:demo_002:5 []


def base(inp):
    """The estimate of a window with no shots and no entries: the floor every budget must clear."""
    return bundle.estimate(config.WINDOW_PROMPT, {**inp.bundle, "shots": [], "entries": []})[1]


def test_a_budget_that_fits_everything_makes_one_window(inp):
    ws = window.plan(inp, CFG, budget=10**6)
    assert len(ws) == 1 and [e["id"] for e in ws[0].entries] == [e["id"] for e in inp.skeleton]


def test_cuts_fall_between_entries_and_every_shot_is_in_exactly_one_window(inp):
    ws = window.plan(inp, CFG, budget=base(inp) + 150)  # about one entry with its shot per window
    assert len(ws) > 1
    ids = [e["id"] for w in ws for e in w.entries]
    assert ids == [e["id"] for e in inp.skeleton]  # every entry once, in order
    shots = [
        s for w in ws if w.first_shot is not None for s in range(w.first_shot, w.last_shot + 1)
    ]
    assert shots == [s["shot"] for s in inp.bundle["shots"]]


def test_the_start_entries_are_in_window_1(inp):
    ws = window.plan(inp, CFG, budget=base(inp) + 150)
    assert ws[0].entries[0]["type"] == "orientation"
    assert all(e["type"] not in window.START_TYPES for w in ws[1:] for e in w.entries)


def test_an_entry_without_shots_stays_in_seq_order(inp):
    ws = window.plan(inp, CFG, budget=base(inp) + 150)
    last = ws[-1]
    assert last.entries[-1]["id"] == "choice:demo_002:5"


def test_recap_is_not_in_any_window(inp):
    recap = {
        **inp.skeleton[-1],
        "id": "recap",
        "type": "recap",
        "shots": [],
        "seq": len(inp.skeleton) + 1,
    }
    with_recap = dataclasses.replace(inp, skeleton=inp.skeleton + [recap])
    ws = window.plan(with_recap, CFG, budget=10**6)
    assert all(e["type"] != "recap" for w in ws for e in w.entries)


def test_an_entry_too_big_for_the_largest_context_skips_the_scene_naming_it(inp, monkeypatch):
    monkeypatch.setattr(
        config, "MAX_NUM_CTX", base(inp) + config.OPTIONS[config.WINDOW_PROMPT]["num_predict"] + 10
    )
    got = window.plan(inp, CFG, budget=base(inp) + 5)
    assert isinstance(got, bundle.Skip) and "orientation" in got.reason


def test_window_bundles_carry_only_their_shots_and_entries_and_the_earlier_entries(inp):
    ws = window.plan(inp, CFG, budget=base(inp) + 150)
    w2 = ws[1]
    earlier = [{"id": "orientation", "brief": "b", "full": "f"}]
    b = window.bundle_for(inp, w2, earlier)
    assert [s["shot"] for s in b["shots"]] == list(range(w2.first_shot, w2.last_shot + 1))
    assert [e["id"] for e in b["entries"]] == [e["id"] for e in w2.entries]
    assert b["earlier_entries"] == earlier and b["dialogue"] == inp.bundle["dialogue"]
    assert "earlier_entries" not in window.bundle_for(inp, ws[0], [])


def test_the_recap_bundle_has_no_shots_and_every_written_entry(inp):
    written = [{"id": e["id"], "brief": "b", "full": "f", "type": e["type"]} for e in inp.skeleton]
    b = window.recap_bundle(inp, written)
    assert b["shots"] == [] and [e["id"] for e in b["earlier_entries"]] == [
        e["id"] for e in inp.skeleton
    ]
    assert set(b["earlier_entries"][0]) == {"id", "brief", "full"}
