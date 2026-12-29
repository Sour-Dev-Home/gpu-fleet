import dataclasses
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fleet_worker.pass2 import bundle, config, run
from pass2_fixtures import make_chapter


@pytest.fixture(autouse=True)
def _gate_passes(
    monkeypatch,
):  # these tests run whole chapters; the guard has its own tests (ADR 0134)
    monkeypatch.setattr(
        "fleet_worker.pass2.refscore.gate", lambda data, chapter, **_: (True, "passed")
    )


CFG = config.defaults()


@pytest.fixture
def inp(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    return bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)


def good_answer(inp):
    out = []
    for e in inp.skeleton:
        a = {
            "id": e["id"],
            "brief": "A courier waits.",
            "full": "A courier in a red scarf waits by the tower.",
        }
        if e["type"] in ("box", "silent"):
            a["importance"] = "detail"
        out.append(a)
    return {"entries": out}


def test_a_valid_answer_is_merged_into_the_skeleton_and_written(inp, tmp_path):
    out = tmp_path / "pass2.json"
    got = run.run_scene(inp, lambda b, n: good_answer(inp), "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "written" and got.first_codes == []
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["schema"] == "pass2-v2" and doc["key"] == bundle.cache_key(inp, "d" * 64, run.PROMPT)
    assert doc["prompt_version"] == run.PROMPT
    assert [e["id"] for e in doc["entries"]] == [e["id"] for e in inp.skeleton]
    box = next(e for e in doc["entries"] if e["type"] == "box")
    assert box["importance"] == "detail" and box["event"] == "demo_002" and box["shots"] == [2]
    assert doc["entries"][0]["importance"] == "essential"  # fixed by type, never the model's
    assert doc["checks"]["marks"] == ["???"]


def test_a_rerun_with_the_same_key_is_cached_and_asks_nothing(inp, tmp_path):
    out = tmp_path / "pass2.json"
    run.run_scene(inp, lambda b, n: good_answer(inp), "m:1", "d" * 64, CFG, 15.0, out)
    got = run.run_scene(
        inp, lambda b, n: pytest.fail("asked the model"), "m:1", "d" * 64, CFG, 15.0, out
    )
    assert got.status == "cached"


def test_one_repair_with_ids_and_codes_then_success(inp, tmp_path):
    notes = []
    bad = good_answer(inp)
    bad["entries"][0]["brief"] = "Ilse waits."  # a name before its reveal (rule 7)

    def ask(b, note):
        notes.append(note)
        return bad if len(notes) == 1 else good_answer(inp)

    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert got.status == "written" and got.first_codes == ["name"]
    # The note carries each problem's message (ids, lengths, caps and character names, never dialogue): with the
    # code alone the model could not tell how much to cut (ch1, 2026-12-08) or which name to drop (2026-12-09).
    # Keyed by entry id (ADR 0096 amendment): a $.entries[i] path points into an answer the model never sees.
    assert notes[1] == (
        "your previous output was invalid: orientation name: orientation brief names Ilse, who the game has "
        "not shown yet"
    )


def test_a_repair_note_holds_only_hard_problems_not_caps(inp, tmp_path):
    # ADR 0096 amendment: soft cap lines crowded the hard ones out of the 8-line note (ch1, 2026-12-09)
    notes = []
    bad = good_answer(inp)
    bad["entries"][0]["brief"] = "x" * 400
    bad["entries"][0]["full"] = "y" * 500
    bad["entries"][1]["brief"] = "Ilse waits."  # a hard problem, so there is a repair at all

    def ask(b, note):
        notes.append(note)
        return bad if len(notes) == 1 else good_answer(inp)

    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert got.status == "written" and got.first_codes == ["cap", "name"]
    assert " cap:" not in notes[1] and "box:demo_002:3 name:" in notes[1]


def _asker(first, second):
    """ask_fn returning `first`, then `second`; records each (bundle, note)."""
    calls = []

    def ask(b, note):
        calls.append((b, note))
        return first if len(calls) == 1 else second

    return ask, calls


def test_the_repair_keeps_clean_entries_and_re_asks_only_the_failed_one(inp, tmp_path):
    first = good_answer(inp)
    first["entries"][0]["brief"] = "Ilse waits."  # orientation: a name before its reveal
    first["entries"][2]["full"] = "A bell rings over the empty market at dawn."  # kept as written
    fixed = {"entries": [dict(good_answer(inp)["entries"][0], brief="Someone waits.")]}
    ask, calls = _asker(first, fixed)
    out = tmp_path / "pass2.json"
    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "written" and got.first_codes == ["name"]
    assert len(calls) == 2
    assert [e["id"] for e in calls[1][0]["entries"]] == ["orientation"]
    assert {k: v for k, v in calls[1][0].items() if k != "entries"} == {
        k: v for k, v in inp.bundle.items() if k != "entries"
    }
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert [e["id"] for e in doc["entries"]] == [e["id"] for e in inp.skeleton]
    assert doc["entries"][0]["brief"] == "Someone waits."
    assert doc["entries"][2]["full"] == "A bell rings over the empty market at dawn."
    assert got.entries_asked == 1 and got.entries_returned == 1


def test_an_entry_with_only_a_cap_problem_is_kept_not_re_asked(inp, tmp_path):
    first = good_answer(inp)
    first["entries"][0]["brief"] = "x" * (CFG["orientation_brief_cap"] + 5)  # soft: kept as written
    first["entries"][0]["full"] = "y" * CFG["orientation_full_cap"]
    first["entries"][1]["brief"] = "Ilse waits."  # box: hard
    fixed = {"entries": [good_answer(inp)["entries"][1]]}
    ask, calls = _asker(first, fixed)
    out = tmp_path / "pass2.json"
    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "written"
    assert [e["id"] for e in calls[1][0]["entries"]] == ["box:demo_002:3"]
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["entries"][0]["brief"] == first["entries"][0]["brief"]
    assert any(f["flag"] == "over-cap" for f in doc["flags"])


def test_an_entry_the_first_answer_left_out_is_re_asked(inp, tmp_path):
    first = good_answer(inp)
    left_out = first["entries"].pop(3)
    ask, calls = _asker(first, {"entries": [left_out]})
    out = tmp_path / "pass2.json"
    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "written" and got.first_codes == ["missing"]
    assert [e["id"] for e in calls[1][0]["entries"]] == [left_out["id"]]
    assert (
        calls[1][1]
        == f"your previous output was invalid: {left_out['id']} missing: {left_out['id']} has no text"
    )
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert [e["id"] for e in doc["entries"]] == [e["id"] for e in inp.skeleton]


def test_a_json_failure_re_asks_the_whole_scene(inp, tmp_path):
    ask, calls = _asker(None, good_answer(inp))
    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert got.status == "written" and got.first_codes == ["json"]
    assert calls[1][0] == inp.bundle
    assert got.entries_asked == len(inp.skeleton) == got.entries_returned


def test_a_note_names_an_unknown_id_and_never_an_index_into_an_answer_the_model_cannot_see(
    inp, tmp_path
):
    first = good_answer(inp)
    first["entries"].append({**first["entries"][0], "id": "zzz"})
    ask, calls = _asker(first, good_answer(inp))
    run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert "$.entries[" not in calls[1][1] and '"zzz" extra' in calls[1][1]


def test_a_re_asked_entry_with_a_hard_problem_still_fails_the_scene(inp, tmp_path):
    first = good_answer(inp)
    first["entries"][0]["brief"] = "Ilse waits."
    ask, calls = _asker(first, {"entries": [first["entries"][0]]})
    out = tmp_path / "pass2.json"
    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "failed" and "name" in got.detail and not out.exists()
    assert len(calls) == 2  # still exactly one repair


def test_a_partial_repair_that_is_not_json_fails_the_scene_as_json(inp, tmp_path):
    first = good_answer(inp)
    first["entries"][0]["brief"] = "Ilse waits."
    ask, _ = _asker(first, None)
    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert got.status == "failed" and got.detail == "invalid after repair: ['json']"
    assert got.entries_asked == 1 and got.entries_returned == 0


def _mixed(entry):
    """The model's mix-up: the long text in brief, the short one in full."""
    return dict(entry, brief=entry["full"], full=entry["brief"])


def test_a_brief_longer_than_its_full_is_swapped_and_counted(inp, tmp_path):
    ans = good_answer(inp)
    ans["entries"][1] = _mixed(ans["entries"][1])
    out = tmp_path / "pass2.json"
    got = run.run_scene(inp, lambda b, n: ans, "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "written" and got.swapped == 1 and got.first_codes == []
    box = json.loads(out.read_text(encoding="utf-8"))["entries"][1]
    assert box["brief"] == "A courier waits." and box["full"].startswith("A courier in a red")


def test_the_swap_measures_lengths_as_the_rule_does_without_padding(inp, tmp_path):
    # ch1-s003: a full padded with whitespace is longer raw but shorter to the brief-longer rule, which strips
    ans = good_answer(inp)
    mixed = _mixed(ans["entries"][1])
    ans["entries"][1] = dict(mixed, full=mixed["full"] + " " * 80)
    got = run.run_scene(inp, lambda b, n: ans, "m:1", "d" * 64, CFG, 15.0, tmp_path / "p.json")
    assert got.status == "written" and got.swapped == 1


def test_a_run_without_a_swap_counts_zero_and_equal_lengths_are_untouched(inp, tmp_path):
    ans = good_answer(inp)
    ans["entries"][1]["brief"] = ans["entries"][1]["full"] = "Same length text."
    got = run.run_scene(inp, lambda b, n: ans, "m:1", "d" * 64, CFG, 15.0, tmp_path / "p.json")
    assert got.status == "written" and got.swapped == 0


def test_a_re_asked_entry_is_swapped_too(inp, tmp_path):
    first = good_answer(inp)
    first["entries"][0]["brief"] = "Ilse waits."
    fixed = {"entries": [_mixed(good_answer(inp)["entries"][0])]}
    ask, _ = _asker(first, fixed)
    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert got.status == "written" and got.swapped == 1


def test_a_window_answer_with_brief_longer_than_full_is_swapped_and_passes(inp, tmp_path):
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    sub = dataclasses.replace(inp, skeleton=part)
    ids = {e["id"] for e in part}
    ans = {"entries": [_mixed(a) for a in good_answer(inp)["entries"] if a["id"] in ids]}
    out = tmp_path / "w.json"
    got = run.run_scene(sub, lambda b, n: ans, "m:1", "d" * 64, CFG, 15.0, out, partial=True)
    assert got.status == "written" and got.swapped == len(part) and got.first_codes == []


def _missing_case(inp):
    first = good_answer(inp)
    first["entries"][0]["brief"] = "Ilse waits."  # hard
    first["entries"][1]["brief"] = "Ilse waits."  # hard
    good = good_answer(inp)["entries"]
    return first, good


def test_a_re_ask_that_returns_one_of_two_gets_one_targeted_third_ask(inp, tmp_path):
    first, good = _missing_case(inp)
    calls = []
    replies = [first, {"entries": [good[0]]}, {"entries": [good[1]]}]

    def ask(b, note):
        calls.append((b, note))
        return replies[len(calls) - 1]

    out = tmp_path / "pass2.json"
    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "written" and len(calls) == 3
    assert [e["id"] for e in calls[2][0]["entries"]] == [good[1]["id"]]
    assert calls[2][1] == f"answer these ids: {good[1]['id']}"
    assert got.entries_asked == 2 and got.entries_returned == 1 and got.entries_missing_reasked == 1
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert [e["id"] for e in doc["entries"]] == [e["id"] for e in inp.skeleton]


def test_no_third_ask_when_the_re_ask_returned_every_asked_id_even_if_one_is_broken(inp, tmp_path):
    first, good = _missing_case(inp)
    ask, calls = _asker(first, {"entries": [good[0], first["entries"][1]]})
    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert got.status == "failed" and "name" in got.detail and len(calls) == 2
    assert got.entries_missing_reasked is None


def test_a_third_ask_that_omits_the_id_again_fails_as_missing_after_three_calls(inp, tmp_path):
    first, good = _missing_case(inp)
    calls = []
    replies = [first, {"entries": [good[0]]}, {"entries": []}]

    def ask(b, note):
        calls.append(note)
        return replies[len(calls) - 1]

    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert got.status == "failed" and "missing" in got.detail and len(calls) == 3
    assert got.entries_missing_reasked == 1


def test_a_whole_re_ask_that_leaves_an_id_out_also_gets_one_targeted_ask(inp, tmp_path):
    # Seen on ch1-s003 (2026-12-11): the first answer ran past its length and was not JSON, the whole re-ask came
    # back as JSON without one entry, and the scene failed as missing without the targeted ask the owner path gets.
    good = good_answer(inp)["entries"]
    calls = []
    replies = [None, {"entries": good[:-1]}, {"entries": [good[-1]]}]

    def ask(b, note):
        calls.append((b, note))
        return replies[len(calls) - 1]

    out = tmp_path / "pass2.json"
    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "written" and len(calls) == 3
    assert [e["id"] for e in calls[2][0]["entries"]] == [good[-1]["id"]]
    assert calls[2][1] == f"answer these ids: {good[-1]['id']}"
    assert got.entries_missing_reasked == 1
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert [e["id"] for e in doc["entries"]] == [e["id"] for e in inp.skeleton]


def test_a_window_whose_repair_leaves_an_id_out_gets_one_targeted_ask(inp, tmp_path):
    # ch1-s003 window 2 (2026-12-11): not JSON, then a repair without one entry. A window now asks once for the
    # ids still missing, as a single-call scene does, instead of failing the whole scene.
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    assert len(part) >= 2
    sub = dataclasses.replace(inp, skeleton=part)
    ids = [e["id"] for e in part]
    good = [a for a in good_answer(inp)["entries"] if a["id"] in set(ids)]
    calls = []
    replies = [None, {"entries": good[:-1]}, {"entries": [good[-1]]}]

    def ask(b, note):
        calls.append((b, note))
        return replies[len(calls) - 1]

    out = tmp_path / "w.json"
    got = run.run_scene(sub, ask, "m:1", "d" * 64, CFG, 15.0, out, partial=True)
    assert got.status == "written" and len(calls) == 3
    assert [e["id"] for e in calls[2][0]["entries"]] == [good[-1]["id"]]
    assert calls[2][1] == f"answer these ids: {good[-1]['id']}"
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert [e["id"] for e in doc["entries"]] == ids


def test_a_window_entry_still_wrong_after_the_repair_is_re_asked_alone(inp, tmp_path):
    # one entry kept a hard problem (a name not shown yet) through both whole-window tries
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    sub = dataclasses.replace(inp, skeleton=part)
    good = [a for a in good_answer(inp)["entries"] if a["id"] in {e["id"] for e in part}]
    bad = [dict(good[0]), *good[1:]]
    bad[0]["brief"] = "Ilse waits."
    calls = []
    replies = [{"entries": bad}, {"entries": bad}, {"entries": [good[0]]}]

    def ask(b, note):
        calls.append((b, note))
        return replies[len(calls) - 1]

    got = run.run_scene(sub, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "w.json", partial=True)
    assert got.status == "written" and len(calls) == 3
    assert [e["id"] for e in calls[2][0]["entries"]] == [good[0]["id"]]
    assert good[0]["id"] in calls[2][1] and not calls[2][1].startswith("answer these ids")


def _window_two_wrong(inp):
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    assert len(part) >= 2
    sub = dataclasses.replace(inp, skeleton=part)
    good = [a for a in good_answer(inp)["entries"] if a["id"] in {e["id"] for e in part}]
    bad = [dict(good[0]), dict(good[1]), *good[2:]]
    bad[0]["brief"] = bad[1]["brief"] = "Ilse waits."  # a name not shown yet: hard
    return sub, good, bad


def test_a_window_third_answer_that_drops_an_owner_keeps_its_earlier_text(inp, tmp_path):
    sub, good, bad = _window_two_wrong(inp)
    replies = [{"entries": bad}, {"entries": bad}, {"entries": [good[0]]}]
    calls = []

    def ask(b, note):
        calls.append(note)
        return replies[len(calls) - 1]

    got = run.run_scene(sub, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "w.json", partial=True)
    assert got.status == "failed" and len(calls) == 3
    held = {e["id"]: e for e in got.answer["entries"]}
    assert held[good[1]["id"]]["brief"] == "Ilse waits."  # the model's text, not dropped


def test_a_window_third_answer_extra_entry_is_not_counted_as_swapped(inp, tmp_path):
    sub, good, bad = _window_two_wrong(inp)
    stray = _mixed(good[-1]) if len(good) > 2 else _mixed(good[0])
    stray = dict(stray, id="zzz")
    replies = [{"entries": bad}, {"entries": bad}, {"entries": [good[0], good[1], stray]}]
    calls = []

    def ask(b, note):
        calls.append(note)
        return replies[len(calls) - 1]

    got = run.run_scene(sub, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "w.json", partial=True)
    assert got.status == "written" and got.swapped == 0


def test_a_single_call_re_ask_extra_entry_is_not_counted_as_swapped(inp, tmp_path):
    first = good_answer(inp)
    first["entries"][0]["brief"] = "Ilse waits."
    stray = dict(_mixed(good_answer(inp)["entries"][1]), id="zzz")
    fixed = {"entries": [good_answer(inp)["entries"][0], stray]}
    ask, _ = _asker(first, fixed)
    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert got.status == "written" and got.swapped == 0


def test_an_importance_still_absent_after_the_repair_is_flagged_not_failed(inp, tmp_path):
    # ADR 0105: importance is the model's proposal and the export needs the reviewer to confirm every one
    # (ADR 0093), so an entry the model never gave one is written and flagged for the reviewer, not a failed scene
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    sub = dataclasses.replace(inp, skeleton=part)
    good = [a for a in good_answer(inp)["entries"] if a["id"] in {e["id"] for e in part}]
    bad = [dict(good[0]), *good[1:]]
    del bad[0]["importance"]
    out = tmp_path / "w.json"
    got = run.run_scene(
        sub, lambda b, n: {"entries": bad}, "m:1", "d" * 64, CFG, 15.0, out, partial=True
    )
    assert got.status == "written"
    doc = json.loads(out.read_text(encoding="utf-8"))
    first = next(e for e in doc["entries"] if e["id"] == good[0]["id"])
    assert "importance" not in first
    assert {"flag": "no-importance", "reasons": [good[0]["id"]]} in doc["flags"]


def test_an_entry_given_twice_keeps_its_first_copy_instead_of_failing(inp, tmp_path):
    # ch1-s003 window 7 (2026-12-11): the model wrote one id twice and the window failed as duplicate after repair
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    sub = dataclasses.replace(inp, skeleton=part)
    good = [a for a in good_answer(inp)["entries"] if a["id"] in {e["id"] for e in part}]
    twice = [
        *good,
        {**good[0], "brief": "A second copy.", "full": "A second copy of the same entry."},
    ]
    out = tmp_path / "w.json"
    got = run.run_scene(
        sub, lambda b, n: {"entries": twice}, "m:1", "d" * 64, CFG, 15.0, out, partial=True
    )
    assert got.status == "written"
    doc = json.loads(out.read_text(encoding="utf-8"))
    firsts = [e for e in doc["entries"] if e["id"] == good[0]["id"]]
    assert len(firsts) == 1 and firsts[0]["brief"] == good[0]["brief"]


def test_an_invalid_importance_is_dropped_not_merged(inp, tmp_path):
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    sub = dataclasses.replace(inp, skeleton=part)
    good = [a for a in good_answer(inp)["entries"] if a["id"] in {e["id"] for e in part}]
    bad = [{**good[0], "importance": "high"}, *good[1:]]
    out = tmp_path / "w.json"
    got = run.run_scene(
        sub, lambda b, n: {"entries": bad}, "m:1", "d" * 64, CFG, 15.0, out, partial=True
    )
    assert got.status == "written"
    first = next(
        e
        for e in json.loads(out.read_text(encoding="utf-8"))["entries"]
        if e["id"] == good[0]["id"]
    )
    assert "importance" not in first


COPIED = (
    "morning came late to the square"  # 6 words of the fixture's script (script_run_words is 6)
)


def test_the_note_names_the_copied_words_and_the_detail_does_not(inp, tmp_path):
    first = good_answer(inp)
    first["entries"][2]["full"] = "She thinks Morning came late to the square, and waits."
    ask, calls = _asker(first, {"entries": [first["entries"][2]]})  # the repair copies again
    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert got.status == "failed" and got.first_codes == ["script-run"]
    assert (
        f"silent:1 script-run: silent:1 full repeats 6 or more script words in a row; say it in your own "
        f'words, not "{COPIED}"' in calls[1][1]
    )
    assert "morning" not in got.detail.lower() and "square" not in got.detail.lower()


def test_run_in_returns_the_first_run_the_text_holds():
    from fleet_worker.pass2.rules import run_in, script_runs

    runs = script_runs(
        ["Morning came late to the square.", "Someone left the clock tower open."], 3
    )
    assert run_in("the clock tower opens; morning came late", runs, 3) == ("the", "clock", "tower")
    assert run_in("nothing here", runs, 3) is None


def test_a_text_over_its_cap_is_written_and_flagged_not_refused(inp, tmp_path):
    # ADR 0096: over-length is soft. The scene is written with an over-cap flag naming the entry (ids and numbers,
    # never text), so the reviewer shortens it on the pass 2 page; the export still refuses an over-cap text.
    calls = []
    over = good_answer(inp)
    over["entries"][0]["brief"] = "x" * (CFG["orientation_brief_cap"] + 5)
    over["entries"][0]["full"] = (
        "y" * CFG["orientation_full_cap"]
    )  # within its cap, and not shorter than brief

    def ask(b, note):
        calls.append(note)
        return over

    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert got.status == "written" and got.first_codes == ["cap"]
    assert len(calls) == 1  # a length alone is not worth a repair that may break a hard rule
    doc = json.loads((tmp_path / "pass2.json").read_text(encoding="utf-8"))
    flag = next(f for f in doc["flags"] if f["flag"] == "over-cap")
    cap = CFG["orientation_brief_cap"]
    assert flag["reasons"] == [f"orientation brief is {cap + 5} characters; the cap is {cap}"]
    assert doc["entries"][0]["brief"] == over["entries"][0]["brief"]


def test_a_hard_problem_after_the_repair_still_fails_the_scene(inp, tmp_path):
    bad = good_answer(inp)
    bad["entries"][0]["brief"] = "Ilse waits."
    got = run.run_scene(inp, lambda b, n: bad, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert got.status == "failed" and not (tmp_path / "pass2.json").exists()


def test_importance_on_a_type_that_does_not_propose_it_is_dropped_not_refused(inp, tmp_path):
    # The answer schema allows importance on every entry, so the model kept adding it to the orientation and the
    # whole scene failed (ch1, 2026-12-08). Code drops it there; box and silent keep theirs.
    answer = good_answer(inp)
    skeleton = {e["id"]: e for e in inp.skeleton}
    for e in answer["entries"]:
        if skeleton[e["id"]]["type"] not in ("box", "silent"):
            e["importance"] = (
                "unasked"  # not even a valid value: it must never reach the checks or the file
            )

    got = run.run_scene(
        inp, lambda b, n: answer, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json"
    )
    assert got.status == "written" and got.first_codes == []
    entries = json.loads((tmp_path / "pass2.json").read_text(encoding="utf-8"))["entries"]
    for e in entries:
        if skeleton[e["id"]]["type"] not in (
            "box",
            "silent",
        ):  # code's importance (or none), never the model's
            assert e.get("importance") == skeleton[e["id"]].get("importance"), e["id"]


def test_pass2_asks_with_the_prompt_that_names_the_caps():
    from fleet_worker.packaged import load_prompt, load_schema

    prompt = load_prompt(run.PROMPT)
    assert '"brief_max"' in prompt and '"full_max"' in prompt
    assert load_schema(run.PROMPT) == load_schema("pass2-v2")  # the answer's shape did not change


def test_pass2_v4_tells_the_model_a_seen_character_is_present_and_silent():
    # ADR 0097: the bundle marks each cast member's via; the prompt says what "seen" means
    from fleet_worker.packaged import load_prompt
    from fleet_worker.pass2.config import OPTIONS

    assert run.PROMPT == "pass2-v8"
    prompt = load_prompt(run.PROMPT)
    assert '"via"' in prompt and '"seen"' in prompt and "does not speak" in prompt
    assert OPTIONS["pass2-v4"] == OPTIONS["pass2-v3"]  # only the prompt and the bundle changed
    # v3's text stays as it was: a prompt version is never edited in place
    assert '"via"' not in load_prompt("pass2-v3")


def test_a_failure_mid_chapter_keeps_finished_scenes_and_the_old_file(inp, tmp_path, monkeypatch):
    out = tmp_path / "pass2.json"
    out.write_text('{"schema": "pass2-v2", "key": "old"}', encoding="utf-8")
    got = run.run_scene(inp, lambda b, n: {"entries": []}, "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "failed" and "missing" in got.detail
    assert json.loads(out.read_text(encoding="utf-8"))["key"] == "old"

    def boom(src, dst):
        raise OSError("disk gone")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        run.run_scene(inp, lambda b, n: good_answer(inp), "m:1", "d" * 64, CFG, 15.0, out)
    assert json.loads(out.read_text(encoding="utf-8"))["key"] == "old"
    assert not list(tmp_path.glob("*.tmp"))


def test_answer_flags_split_essential_and_detail_overflow():
    entries = [
        {
            "id": "silent:1",
            "type": "silent",
            "room": 2.0,
            "importance": "essential",
            "brief": "x" * 40,
        },
        {
            "id": "silent:2",
            "type": "silent",
            "room": 2.0,
            "importance": "detail",
            "brief": "x" * 40,
        },
        {
            "id": "silent:3",
            "type": "silent",
            "room": 9.0,
            "importance": "detail",
            "brief": "x" * 40,
        },
    ]
    flags = {f["flag"]: f["reasons"] for f in run.answer_flags(entries, 15.0, 0.5)}
    assert [r.split(":")[0] for r in flags["pause-needed"]] == ["silent"]
    assert len(flags["pause-needed"]) == 1 and len(flags["gap-overflow"]) == 1


def test_an_oversized_bundle_is_skipped_not_sent(inp, tmp_path, monkeypatch):
    monkeypatch.setitem(config.OPTIONS, run.PROMPT, {**config.OPTIONS[run.PROMPT], "num_ctx": 4200})
    monkeypatch.setattr(
        bundle, "MAX_NUM_CTX", 4200
    )  # too big for the larger tier as well (ADR 0098)
    got = run.run_scene(
        inp, lambda b, n: pytest.fail("sent"), "m:1", "d" * 64, CFG, 15.0, tmp_path / "p.json"
    )
    assert got.status == "skipped" and "too large" in got.detail


def test_a_bundle_over_the_pinned_size_but_within_the_larger_tier_is_sent(
    inp, tmp_path, monkeypatch
):
    monkeypatch.setitem(config.OPTIONS, run.PROMPT, {**config.OPTIONS[run.PROMPT], "num_ctx": 4200})
    sent = []
    run.run_scene(inp, lambda b, n: sent.append(1), "m:1", "d" * 64, CFG, 15.0, tmp_path / "p.json")
    assert sent  # ADR 0098: asked at MAX_NUM_CTX instead of skipped


def test_run_scene_with_another_version_keys_and_records_that_version(inp, tmp_path):
    out = (
        tmp_path / "p.json"
    )  # pass2-v3 is a real older version with its own prompt file and OPTIONS
    got = run.run_scene(
        inp, lambda b, n: good_answer(inp), "m:1", "d" * 64, CFG, 15.0, out, version="pass2-v3"
    )
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert got.status == "written"
    assert doc["prompt_version"] == "pass2-v3"
    assert (
        doc["key"]
        == bundle.cache_key(inp, "d" * 64, "pass2-v3")
        != bundle.cache_key(inp, "d" * 64, run.PROMPT)
    )


def test_the_budget_follows_the_version_asked_for(inp, tmp_path, monkeypatch):
    monkeypatch.setitem(config.OPTIONS, "pass2-v3", {**config.OPTIONS["pass2-v3"], "num_ctx": 4200})
    monkeypatch.setattr(bundle, "MAX_NUM_CTX", 4200)
    got = run.run_scene(
        inp,
        lambda b, n: pytest.fail("sent"),
        "m:1",
        "d" * 64,
        CFG,
        15.0,
        tmp_path / "a.json",
        version="pass2-v3",
    )
    assert got.status == "skipped" and "too large" in got.detail
    sent = []
    run.run_scene(inp, lambda b, n: sent.append(1), "m:1", "d" * 64, CFG, 15.0, tmp_path / "b.json")
    assert sent  # the default version's budget is untouched


def test_the_default_version_is_unchanged(inp, tmp_path):
    out = tmp_path / "p.json"
    run.run_scene(inp, lambda b, n: good_answer(inp), "m:1", "d" * 64, CFG, 15.0, out)
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["prompt_version"] == "pass2-v8" and doc["key"] == bundle.cache_key(
        inp, "d" * 64, "pass2-v8"
    )
    assert "windows" not in doc


def test_run_scene_partial_accepts_a_window_skeleton(inp, tmp_path):
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    sub = dataclasses.replace(inp, skeleton=part)
    ans = {
        "entries": [a for a in good_answer(inp)["entries"] if a["id"] in {e["id"] for e in part}]
    }
    got = run.run_scene(
        sub, lambda b, n: ans, "m:1", "d" * 64, CFG, 15.0, tmp_path / "w.json", partial=True
    )
    assert got.status == "written"


def _cli_run(tmp_path, monkeypatch, answers):
    """fleet-pass2 run on the fixture chapter, the model answering `answers` in turn: (log rows, notes sent)."""
    import httpx
    from fleet_worker.packaged import load_model_lock
    from fleet_worker.pass2 import cli

    ((name, digest),) = load_model_lock("pass2/models.lock").items()
    make_chapter(tmp_path / "data", tmp_path / "table")
    sent = []

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": name, "digest": "sha256:" + digest}]}
            )
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion", "vision"]})
        sent.append(json.loads(request.content)["messages"][0]["content"])
        answer = answers[min(len(sent), len(answers)) - 1]
        done = {"message": {"content": json.dumps(answer)}, "done": True, "done_reason": "stop"}
        return httpx.Response(200, text=json.dumps(done))

    monkeypatch.setattr(
        cli,
        "_client",
        lambda url, limit=900.0: httpx.Client(base_url=url, transport=httpx.MockTransport(handler)),
    )
    data = tmp_path / "data"
    argv = [
        "run",
        "--writer",
        "local",
        "--data",
        str(data),
        "--chapter",
        "ch1",
        "--table",
        str(tmp_path / "table"),
    ]
    cli.main(argv)
    log = (data / "review" / "pass2-runs.jsonl").read_text(encoding="utf-8")
    return log, sent


def test_the_run_log_counts_a_repair_and_never_holds_the_copied_words(
    inp, tmp_path, monkeypatch, capsys
):
    first = good_answer(inp)
    first["entries"][2]["full"] = "She thinks morning came late to the square, and waits."
    fixed = {"entries": [good_answer(inp)["entries"][2]]}
    log, sent = _cli_run(tmp_path / "c", monkeypatch, [first, fixed])
    row = json.loads(log)
    assert row["status"] == "written" and row["first_codes"] == ["script-run"]
    assert row["entries_asked"] == 1 and row["entries_returned"] == 1
    assert len(sent) == 2 and f'not "{COPIED}"' in sent[1]  # the note reaches the model
    assert "square" not in log and "square" not in capsys.readouterr().out
    doc = (tmp_path / "c" / "data" / "ch1-s002" / "pass2.json").read_text(encoding="utf-8")
    # pass2.json holds the script in its checks (as before); the note's quote and wording never reach it
    assert f'"{COPIED}"' not in doc and "your own words" not in doc


def test_the_run_log_counts_are_null_for_a_first_try_pass(inp, tmp_path, monkeypatch):
    log, sent = _cli_run(tmp_path / "c", monkeypatch, [good_answer(inp)])
    row = json.loads(log)
    assert row["status"] == "written" and len(sent) == 1
    assert row["entries_asked"] is None and row["entries_returned"] is None
    assert row["swapped"] == 0 and row["entries_missing_reasked"] is None


def test_the_run_log_counts_a_swap_and_no_text(inp, tmp_path, monkeypatch):
    ans = good_answer(inp)
    ans["entries"][1] = _mixed(ans["entries"][1])
    log, _ = _cli_run(tmp_path / "c", monkeypatch, [ans])
    row = json.loads(log)
    assert row["status"] == "written" and row["swapped"] == 1 and "courier" not in log


def test_a_failed_scene_keeps_its_last_answer_beside_the_scene(inp, tmp_path):
    # ADR 0100: the scene editor starts from the answer pass 2 could not write
    first = good_answer(inp)
    first["entries"][0]["brief"] = "Ilse waits."
    ask, _ = _asker(first, {"entries": [first["entries"][0]]})
    out = tmp_path / "pass2.json"
    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "failed" and not out.exists()
    doc = json.loads((tmp_path / run.FAILED).read_text(encoding="utf-8"))
    assert (doc["schema"], doc["scene"], doc["kind"], doc["model"], doc["prompt_version"]) == (
        "pass2-failed-v1", inp.scene, inp.kind, "m:1", run.PROMPT,
    )  # fmt: skip
    assert doc["key"] == bundle.cache_key(inp, "d" * 64, run.PROMPT)
    assert [e["id"] for e in doc["entries"]] == [e["id"] for e in inp.skeleton]
    assert doc["entries"][0]["brief"] == "Ilse waits."
    assert all({"type", "seq", "shots", "brief", "full"} <= set(e) for e in doc["entries"])
    assert {"id": inp.skeleton[0]["id"], "code": "name"} in doc["problems"]
    assert all(set(p) == {"id", "code"} for p in doc["problems"])
    assert "Ilse" not in json.dumps(doc["problems"]) and "Ilse" not in repr(got)


def test_a_not_json_failure_keeps_empty_entries(inp, tmp_path):
    out = tmp_path / "pass2.json"
    got = run.run_scene(inp, lambda b, n: None, "m:1", "d" * 64, CFG, 15.0, out)
    doc = json.loads((tmp_path / run.FAILED).read_text(encoding="utf-8"))
    assert got.status == "failed"
    assert all(e["brief"] == "" and e["full"] == "" for e in doc["entries"])
    assert all(e["importance"] is None for e in doc["entries"] if e["type"] in ("box", "silent"))
    assert doc["problems"] == [{"id": None, "code": "json"}]


def test_the_next_failure_replaces_the_failed_file(inp, tmp_path):
    out = tmp_path / "pass2.json"
    run.run_scene(inp, lambda b, n: None, "m:1", "d" * 64, CFG, 15.0, out)
    first = good_answer(inp)
    first["entries"][0]["brief"] = "Ilse waits."
    ask, _ = _asker(first, {"entries": [first["entries"][0]]})
    run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, out)
    doc = json.loads((tmp_path / run.FAILED).read_text(encoding="utf-8"))
    assert doc["entries"][0]["brief"] == "Ilse waits."


def test_a_written_scene_deletes_an_old_failed_file(inp, tmp_path):
    out = tmp_path / "pass2.json"
    (tmp_path / run.FAILED).write_text("{}", encoding="utf-8")
    got = run.run_scene(inp, lambda b, n: good_answer(inp), "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "written" and not (tmp_path / run.FAILED).exists()


def test_lenient_entries_never_raises_on_a_bad_answer(inp):
    for bad in (None, [], {"entries": "x"}, {"entries": [1, {"id": 3}, {"id": "nope"}]}):
        got = run.lenient_entries(inp.skeleton, bad)
        assert [e["id"] for e in got] == [e["id"] for e in inp.skeleton]
        assert all(e["brief"] == "" and e["full"] == "" for e in got)


HAND_DOC = {
    "schema": "pass2-v2",
    "scene": "ch1-s002",
    "kind": "evt",
    "producer": "hand",
    "entries": [],
}


def test_a_hand_made_scene_is_not_asked_and_not_written(inp, tmp_path):
    # ADR 0100: the scene editor's pass2.json is the scene's until the maintainer stops using it
    out = tmp_path / "pass2.json"
    raw = json.dumps(HAND_DOC).encode()
    out.write_bytes(raw)
    calls = []
    got = run.run_scene(
        inp, lambda b, n: calls.append(1) or good_answer(inp), "m:1", "d" * 64, CFG, 15.0, out
    )
    assert (
        (got.status, got.detail) == ("hand", run.HAND) and calls == [] and out.read_bytes() == raw
    )


def test_an_unreadable_pass2_is_not_hand_made(tmp_path):
    p = tmp_path / "pass2.json"
    assert run.hand_made(p) is False
    p.write_text("{not json", encoding="utf-8")
    assert run.hand_made(p) is False
    p.write_text(json.dumps({**HAND_DOC, "producer": "fleet-pass2"}), encoding="utf-8")
    assert run.hand_made(p) is False


def _old_failed(path, key):
    path.write_text(json.dumps({"schema": run.FAILED_SCHEMA, "key": key}), encoding="utf-8")


def _too_big(monkeypatch):
    monkeypatch.setattr(run, "budget", lambda inp, version: (False, 99999))


def test_a_cached_scene_drops_a_failed_file_of_another_key(inp, tmp_path):
    # ADR 0100: the scene is written and current, so an older failure must not stay beside it
    out = tmp_path / "pass2.json"
    assert (
        run.run_scene(inp, lambda b, n: good_answer(inp), "m:1", "d" * 64, CFG, 15.0, out).status
        == "written"
    )
    _old_failed(tmp_path / run.FAILED, "old")
    got = run.run_scene(inp, lambda b, n: pytest.fail("asked"), "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "cached" and not (tmp_path / run.FAILED).exists()


def test_a_skipped_scene_drops_a_failed_file_of_another_key(inp, tmp_path, monkeypatch):
    _too_big(monkeypatch)
    _old_failed(tmp_path / run.FAILED, "old")
    got = run.run_scene(inp, lambda b, n: None, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert got.status == "skipped" and not (tmp_path / run.FAILED).exists()


def test_a_skipped_scene_drops_an_unreadable_failed_file(inp, tmp_path, monkeypatch):
    _too_big(monkeypatch)
    (tmp_path / run.FAILED).write_text("{not json", encoding="utf-8")
    run.run_scene(inp, lambda b, n: None, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert not (tmp_path / run.FAILED).exists()


def test_a_skipped_scene_keeps_a_failed_file_with_the_current_key(inp, tmp_path, monkeypatch):
    _too_big(monkeypatch)
    _old_failed(tmp_path / run.FAILED, bundle.cache_key(inp, "d" * 64, run.PROMPT))
    got = run.run_scene(inp, lambda b, n: None, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert got.status == "skipped" and (tmp_path / run.FAILED).exists()


def test_a_scene_made_by_hand_during_the_call_is_not_overwritten(inp, tmp_path):
    # ADR 0100: Use in the editor while the runner works on the scene
    out = tmp_path / "pass2.json"
    raw = json.dumps(HAND_DOC).encode()

    def ask(b, note):
        out.write_bytes(raw)
        return good_answer(inp)

    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, out)
    assert (got.status, got.detail) == ("hand", run.HAND) and out.read_bytes() == raw


def test_a_hand_made_scene_drops_a_stale_failed_file(inp, tmp_path):
    # ADR 0100: the editor's Use can land while the worker is mid-run; no failed file stays beside a hand-made scene
    out = tmp_path / "pass2.json"
    out.write_text(json.dumps(HAND_DOC), encoding="utf-8")
    _old_failed(tmp_path / run.FAILED, "old")
    got = run.run_scene(inp, lambda b, n: pytest.fail("asked"), "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "hand" and not (tmp_path / run.FAILED).exists()


def test_a_scene_made_by_hand_during_a_failing_run_keeps_no_failed_file(inp, tmp_path):
    out = tmp_path / "pass2.json"

    def ask(b, n):
        out.write_text(json.dumps(HAND_DOC), encoding="utf-8")  # Use lands while the model answers

    got = run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "failed" and not (tmp_path / run.FAILED).exists()


GOLDEN_FAILED = (
    Path(__file__).parents[2] / "review" / "tests" / "golden" / "pass2v2" / "failed-v1.json"
)


def test_the_failed_file_matches_the_shared_golden_file(tmp_path):
    # the review app's reader is pinned to the same file (review/tests/test_editor.py)
    g = json.loads(GOLDEN_FAILED.read_text(encoding="utf-8"))
    i, want = g["input"], g["file"]
    scene = SimpleNamespace(scene=i["scene"], kind=i["kind"])
    entries = run.lenient_entries(i["skeleton"], i["answer"])
    doc = run.failed_doc(scene, i["key"], i["model"], i["prompt_version"], entries, i["problems"])
    assert doc == want
    run.keep_failed(tmp_path / "pass2.json", doc)
    assert json.loads((tmp_path / run.FAILED).read_text(encoding="utf-8")) == want


# ADR 0105 amendment: each text is trimmed to whole sentences within its cap
def test_trimmed_leaves_a_text_under_its_cap_alone():
    ans = {"entries": [{"id": "a", "brief": "One. Two.", "full": "One two three."}]}
    assert run._trimmed(ans, {"a": (50, 50)}) == ans


def test_trimmed_keeps_the_whole_leading_sentences_that_fit_the_cap():
    ans = {"entries": [{"id": "a", "brief": "Aaaa. Bbbb. Cccc.", "full": "Aaaa. Bbbb. Cccc."}]}
    got = run._trimmed(ans, {"a": (11, 100)})
    assert got["entries"][0]["brief"] == "Aaaa. Bbbb."
    assert got["entries"][0]["full"] == "Aaaa. Bbbb. Cccc."


def test_trimmed_keeps_a_first_sentence_alone_that_is_over_the_cap():
    # the full is longer than the brief, so this tests the cap rule alone, not the brief-longer repair
    ans = {"entries": [{"id": "a", "brief": "Aaaaaaaaaa. Bb.", "full": "Ffffffffffffffffffff."}]}
    assert run._trimmed(ans, {"a": (5, 99)})["entries"][0]["brief"] == "Aaaaaaaaaa."


def test_trimmed_drops_an_unfinished_last_sentence_even_under_the_cap_and_with_no_cap():
    ans = {"entries": [{"id": "a", "brief": "Done. Cut of", "full": "Done. Cut of"}]}
    assert run._trimmed(ans, {"a": (99, 99)})["entries"][0]["brief"] == "Done."
    assert run._trimmed(ans, {"a": (None, None)})["entries"][0]["full"] == "Done."
    assert (
        run._trimmed(ans, {})["entries"][0]["brief"] == "Done. Cut of"
    )  # an unknown id is left alone


def test_trimmed_keeps_a_single_unfinished_sentence_never_empty():
    ans = {"entries": [{"id": "a", "brief": " no stop ", "full": "x" * 30}]}
    got = run._trimmed(ans, {"a": (5, 5)})["entries"][0]
    assert got["brief"] == " no stop " and got["full"] == "x" * 30


def test_trimmed_passes_malformed_input_through():
    for bad in (None, {"entries": "x"}, {"nope": 1}):
        assert run._trimmed(bad, {}) == bad
    ans = {
        "entries": [
            "s",
            {"id": 3, "brief": "A. b"},
            {"id": "z", "brief": "A. b"},
            {"id": "a", "brief": 5},
        ]
    }
    assert run._trimmed(ans, {"a": (1, 1)}) == ans


def test_a_single_call_answer_over_its_cap_is_written_trimmed(inp, tmp_path):
    over = good_answer(inp)
    cap = CFG["orientation_brief_cap"]
    sentence = "A courier waits by the tower."
    text = " ".join([sentence] * (cap // len(sentence) + 3))
    over["entries"][0]["brief"] = text
    over["entries"][0]["full"] = text + " " + text
    got = run.run_scene(inp, lambda b, n: over, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert got.status == "written"
    doc = json.loads((tmp_path / "pass2.json").read_text(encoding="utf-8"))
    brief = doc["entries"][0]["brief"]
    assert len(brief) <= cap and brief.endswith(".") and text.startswith(brief)


def test_a_window_answer_cut_mid_sentence_is_written_to_its_last_whole_sentence(inp, tmp_path):
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    sub = dataclasses.replace(inp, skeleton=part)
    ids = {e["id"] for e in part}
    ans = good_answer(inp)
    ans["entries"] = [a for a in ans["entries"] if a["id"] in ids]
    cut = ("A courier waits by the tower. " * 40)[:800]  # the schema's maxLength cuts mid-sentence
    ans["entries"][0]["full"] = cut
    out = tmp_path / "w.json"
    got = run.run_scene(sub, lambda b, n: ans, "m:1", "d" * 64, CFG, 15.0, out, partial=True)
    assert got.status == "written"
    full = json.loads(out.read_text(encoding="utf-8"))["entries"][0]["full"]
    assert full.endswith(".") and len(full) < 800


# fix round 1 (ADR 0105)
def _long(cap):
    s = "A courier waits by the tower."
    return " ".join([s] * (cap // len(s) + 3))


def test_a_single_call_re_ask_answer_is_trimmed_too(inp, tmp_path):
    first = good_answer(inp)
    first["entries"][0]["brief"] = "Ilse waits."  # hard: a name before its reveal
    cap = CFG["orientation_brief_cap"]
    again = {
        "entries": [dict(good_answer(inp)["entries"][0], brief=_long(cap), full=_long(cap) * 2)]
    }
    ask, _ = _asker(first, again)
    out = tmp_path / "pass2.json"
    assert run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, out).status == "written"
    brief = json.loads(out.read_text(encoding="utf-8"))["entries"][0]["brief"]
    assert len(brief) <= cap and brief.endswith(".")


def test_a_single_call_targeted_ask_answer_is_trimmed_too(inp, tmp_path):
    first = good_answer(inp)
    first["entries"][0]["brief"] = "Ilse waits."
    first["entries"] = first["entries"][:-1]  # and the last id is left out
    last = good_answer(inp)["entries"][-1]
    cap = CFG[f"{inp.skeleton[-1]['type']}_full_cap"]
    third_entry = dict(last, full=_long(cap) + " Cut of")
    replies = [first, {"entries": [good_answer(inp)["entries"][0]]}, {"entries": [third_entry]}]
    calls = []

    def ask(b, note):
        calls.append(note)
        return replies[len(calls) - 1]

    out = tmp_path / "pass2.json"
    assert run.run_scene(inp, ask, "m:1", "d" * 64, CFG, 15.0, out).status == "written"
    full = json.loads(out.read_text(encoding="utf-8"))["entries"][-1]["full"]
    assert len(full) <= cap and full.endswith(".")


def test_a_window_third_answer_is_trimmed_too(inp, tmp_path):
    sub, good, bad = _window_two_wrong(inp)
    cap = CFG[f"{sub.skeleton[0]['type']}_full_cap"]
    fixed = dict(good[0], full=_long(cap) + " Cut of")
    replies = [{"entries": bad}, {"entries": bad}, {"entries": [fixed, good[1]]}]
    calls = []

    def ask(b, note):
        calls.append(note)
        return replies[len(calls) - 1]

    out = tmp_path / "w.json"
    got = run.run_scene(sub, ask, "m:1", "d" * 64, CFG, 15.0, out, partial=True)
    assert got.status == "written" and len(calls) == 3
    full = json.loads(out.read_text(encoding="utf-8"))["entries"][0]["full"]
    assert len(full) <= cap and full.endswith(".")


def _t(text, cap=None):
    return run._trim_text(text, cap)


def test_an_abbreviation_or_an_initial_does_not_end_a_sentence():
    assert (
        _t("Mr. Okabe walks to the long hall at night.", 20)
        == "Mr. Okabe walks to the long hall at night."
    )
    assert _t("Dr. Ilse waits. She goes.", 20) == "Dr. Ilse waits."
    assert _t("J. Okabe walks.", 5) == "J. Okabe walks."
    assert _t("He sells fish, etc. She buys. Then leaves.", 30) == "He sells fish, etc. She buys."
    assert _t("One. Two. Three.", 9) == "One. Two."


def test_a_last_sentence_ending_in_a_quote_bracket_or_ellipsis_is_finished():
    for done in (
        'Go. She whispers, "Run."',
        "Go. (He waits.)",
        "Go. He waits…",
        "Go. She says \u201cRun.\u201d",
    ):
        assert _t(done) == done


def test_a_text_that_needs_no_trimming_comes_back_exactly():
    text = "A door opens.\n\nShe runs."
    assert _t(text, 999) == text
    assert _t(text) == text


def test_a_brief_left_longer_than_its_trimmed_full_is_trimmed_to_the_full():
    # ch1 (2026-12-11): trimming the full to one short sentence left the brief longer, a hard brief-longer failure
    ans = {
        "entries": [
            {
                "id": "x",
                "brief": "He waits. He looks up.",
                "full": "A man waits now. Then a far longer sentence that runs past the cap.",
            }
        ]
    }
    got = run._trimmed(ans, {"x": (40, 20)})["entries"][0]
    assert got["full"] == "A man waits now."
    assert got["brief"] == "He waits." and len(got["brief"]) <= len(got["full"])


def test_a_brief_whose_first_sentence_outruns_the_trimmed_full_is_swapped_with_it():
    ans = {
        "entries": [
            {
                "id": "x",
                "brief": "He stands still beside the door.",
                "full": "A man waits. Then a far longer sentence that runs past the cap.",
            }
        ]
    }
    got = run._trimmed(ans, {"x": (40, 20)})["entries"][0]
    assert got["brief"] == "A man waits." and got["full"] == "He stands still beside the door."


def test_a_window_that_answers_not_json_twice_gets_one_more_try(inp, tmp_path):
    # ch1-s001 window 5 (2026-12-11): two answers that were not JSON failed the scene with no retry for that case
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    sub = dataclasses.replace(inp, skeleton=part)
    good = [a for a in good_answer(inp)["entries"] if a["id"] in {e["id"] for e in part}]
    calls = []
    replies = [None, None, {"entries": good}]

    def ask(b, note):
        calls.append(note)
        return replies[len(calls) - 1]

    got = run.run_scene(sub, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "w.json", partial=True)
    assert got.status == "written" and len(calls) == 3
    assert "JSON" in calls[2]


def test_a_window_still_not_json_after_the_extra_try_fails_after_three_calls(inp, tmp_path):
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    sub = dataclasses.replace(inp, skeleton=part)
    calls = []

    def ask(b, note):
        calls.append(note)

    got = run.run_scene(sub, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "w.json", partial=True)
    assert got.status == "failed" and "json" in got.detail and len(calls) == 3


def test_a_swap_after_trimming_fits_each_text_to_the_field_it_moves_into():
    # the new full is rebuilt from the model's whole brief, not from the copy already cut at the brief's cap
    ans = {
        "entries": [
            {
                "id": "x",
                "brief": "He waits by the old door. He looks up. He sighs at length.",
                "full": "Night. " + "A" * 80 + ".",
            }
        ]
    }
    got = run._trimmed(ans, {"x": (40, 60)})["entries"][0]
    assert got["brief"] == "Night."
    assert got["full"] == "He waits by the old door. He looks up. He sighs at length."


def test_a_swap_after_trimming_keeps_the_new_brief_within_its_cap():
    full = " ".join(c * 59 + "." for c in "BCD") + " " + "E" * 99 + "."
    ans = {"entries": [{"id": "x", "brief": "F" * 189 + ".", "full": full}]}
    got = run._trimmed(ans, {"x": (120, 200)})["entries"][0]
    assert got["brief"] == "B" * 59 + "." and got["full"] == "F" * 189 + "."


def test_a_window_whose_second_try_is_not_json_gets_one_more_try_even_if_the_first_parsed(
    inp, tmp_path
):
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    sub = dataclasses.replace(inp, skeleton=part)
    good = [a for a in good_answer(inp)["entries"] if a["id"] in {e["id"] for e in part}]
    bad = [{**good[0], "full": ""}, *good[1:]]
    replies = [{"entries": bad}, None, {"entries": good}]
    calls = []

    def ask(b, note):
        calls.append(note)
        return replies[len(calls) - 1]

    got = run.run_scene(sub, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "w.json", partial=True)
    assert got.status == "written" and len(calls) == 3


def test_the_extra_try_after_not_json_is_still_refused_for_a_script_run(inp, tmp_path):
    part = [e for e in inp.skeleton if e["type"] == "silent"]
    sub = dataclasses.replace(inp, skeleton=part)
    good = [a for a in good_answer(inp)["entries"] if a["id"] in {e["id"] for e in part}]
    copied = {"entries": [{**good[0], "full": "Then morning came late to the square."}, *good[1:]]}
    replies = [None, None, copied, copied]
    calls = []

    def ask(b, note):
        calls.append(note)
        return replies[len(calls) - 1]

    got = run.run_scene(sub, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "w.json", partial=True)
    assert got.status == "failed" and "script-run" in got.detail


def test_a_fragment_gets_one_repair_then_becomes_a_flag_not_a_failure(inp, tmp_path):
    # ADR 0114 (amended): a movie cue that is still a fragment after its one repair is flagged like a cap; the export
    # refuses it until the reviewer fixes it, and the scene's good entries are kept
    from test_pass2_window import movie_of

    movie = movie_of(inp)
    stuck = good_answer(movie)
    silent = [e["id"] for e in movie.skeleton if e["type"] == "silent"]
    assert silent, "the fixture scene needs a cue"
    for e in stuck["entries"]:
        if e["id"] in silent:
            e["brief"] = "Gulls wheel overhead"
    calls = []

    def ask(b, note):
        calls.append(note)
        return stuck

    got = run.run_scene(movie, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert len(calls) == 2 and "fragment" in calls[1]  # asked once, repaired once, no second repair
    assert got.status == "written" and got.first_codes == ["fragment"]
    doc = json.loads((tmp_path / "pass2.json").read_text(encoding="utf-8"))
    flag = next(f for f in doc["flags"] if f["flag"] == "fragment")
    assert [r.split()[0] for r in flag["reasons"]] == silent


def _sentences(answer):
    """good_answer's cues are fragments in a movie: make each one a full sentence."""
    for e in answer["entries"]:
        if e["id"].startswith("silent"):
            e["brief"] = e["full"] = "A courier waits by the tower."
    return answer


def _long_card(answer, text="A courier waits by the tower. A boat arrives. They leave together."):
    for e in answer["entries"]:
        if e["id"] in ("card", "orientation"):
            e["full"] = text
    return answer


def test_a_movie_cue_over_the_old_gap_is_not_repaired_or_flagged(inp, tmp_path):
    # ADR 0115: the pause makes the gap no limit; a stale fits_chars on a cue changes nothing
    from test_pass2_window import movie_of

    movie = movie_of(inp)
    sk = [{**e, "fits_chars": 1} if e["type"] == "silent" else e for e in movie.skeleton]
    movie = dataclasses.replace(movie, skeleton=sk)
    calls = []

    def ask(b, note):
        calls.append(note)
        return _sentences(good_answer(movie))

    got = run.run_scene(movie, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert len(calls) == 1 and got.status == "written" and got.first_codes == []


def test_a_card_of_three_sentences_gets_one_repair_then_becomes_a_flag_not_a_failure(inp, tmp_path):
    from test_pass2_window import movie_of

    movie = movie_of(inp)
    stuck = _long_card(_sentences(good_answer(movie)))
    calls = []

    def ask(b, note):
        calls.append(note)
        return stuck

    got = run.run_scene(movie, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert len(calls) == 2 and "card setup: card full is 3 sentences; at most 2" in calls[1]
    assert "courier" not in calls[1]  # ids and numbers, never the text
    assert got.status == "written" and got.first_codes == ["setup"]
    doc = json.loads((tmp_path / "pass2.json").read_text(encoding="utf-8"))
    flag = next(f for f in doc["flags"] if f["flag"] == "setup")
    assert flag["reasons"] == ["card full is 3 sentences; at most 2"]


def test_a_card_that_is_fixed_by_the_repair_leaves_no_flag(inp, tmp_path):
    from test_pass2_window import movie_of

    movie = movie_of(inp)
    replies = [_long_card(_sentences(good_answer(movie))), _sentences(good_answer(movie))]
    got = run.run_scene(
        movie, lambda b, n: replies.pop(0), "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json"
    )
    assert got.status == "written" and not replies
    doc = json.loads((tmp_path / "pass2.json").read_text(encoding="utf-8"))
    assert not any(f["flag"] == "setup" for f in doc["flags"])


def test_a_split_scene_card_that_survives_the_repair_is_flagged_not_failed(inp, tmp_path):
    from fleet_worker.pass2 import window
    from test_pass2_window import answer_for, movie_of, small

    movie = movie_of(inp)

    def ask(b, note):
        return _long_card(answer_for(b))

    out = tmp_path / "ch1-s002" / "pass2.json"
    got = window.run_split(movie, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    assert got.status == "written", got.detail
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert any(f["flag"] == "setup" for f in doc["flags"])


def test_answer_flags_skip_a_movie_cue_that_has_no_room():
    cue = {
        "id": "silent:1",
        "type": "silent",
        "brief": "x" * 90,
        "importance": "essential",
        "silence_after": 2.0,
    }
    assert run.answer_flags([cue], 15.0, 0.5) == []


def test_a_split_scene_fragment_that_survives_the_repair_is_flagged_not_failed(inp, tmp_path):
    from fleet_worker.pass2 import window
    from test_pass2_window import answer_for, movie_of, small

    movie = movie_of(inp)
    cues = [e["id"] for e in movie.skeleton if e["type"] == "silent"]

    def ask(b, note):
        a = answer_for(b)
        for e in a["entries"]:
            if e["id"] in cues:
                e["brief"] = "Gulls wheel overhead"  # no full stop: a fragment, every time
        return a

    out = tmp_path / "ch1-s002" / "pass2.json"
    got = window.run_split(movie, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    assert got.status == "written", got.detail
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert any(f["flag"] == "fragment" for f in doc["flags"])


def _long_cue(
    answer, text="A courier waits by the tower. A boat arrives at dusk. Then they leave together."
):
    for e in answer["entries"]:
        if e["id"].startswith("silent"):
            e["brief"] = e["full"] = text
    return answer


def test_a_cue_of_three_sentences_gets_one_repair_then_becomes_a_flag_not_a_failure(inp, tmp_path):
    from test_pass2_window import movie_of

    movie = movie_of(inp)
    silent = [e["id"] for e in movie.skeleton if e["type"] == "silent"]
    calls = []

    def ask(b, note):
        calls.append(note)
        return _long_cue(_sentences(good_answer(movie)))

    got = run.run_scene(movie, ask, "m:1", "d" * 64, CFG, 15.0, tmp_path / "pass2.json")
    assert len(calls) == 2 and "cue-sentences" in calls[1] and "courier" not in calls[1]
    assert got.status == "written" and got.first_codes == ["cue-sentences"]
    doc = json.loads((tmp_path / "pass2.json").read_text(encoding="utf-8"))
    flag = next(f for f in doc["flags"] if f["flag"] == "cue-sentences")
    assert [r.split()[0] for r in flag["reasons"]] == silent


def test_a_split_scene_cue_of_three_sentences_that_survives_the_repair_is_flagged_not_failed(
    inp, tmp_path
):
    from fleet_worker.pass2 import window
    from test_pass2_window import answer_for, movie_of, small

    movie = movie_of(inp)

    def ask(b, note):
        return _long_cue(answer_for(b))

    out = tmp_path / "ch1-s002" / "pass2.json"
    got = window.run_split(movie, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    assert got.status == "written", got.detail
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert any(f["flag"] == "cue-sentences" and f["reasons"] for f in doc["flags"])
