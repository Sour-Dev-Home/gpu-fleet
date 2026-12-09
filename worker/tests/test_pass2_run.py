import dataclasses
import json
import os

import pytest
from fleet_worker.pass2 import bundle, config, run
from pass2_fixtures import make_chapter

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


def test_one_repair_with_paths_and_codes_then_success(inp, tmp_path):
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
    assert notes[1] == (
        "your previous output was invalid: $.entries[0].brief name: orientation brief names Ilse, who the game has "
        "not shown yet"
    )


def test_a_cap_repair_tells_the_model_the_length_and_the_cap(inp, tmp_path):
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
    full_cap = CFG["orientation_full_cap"]
    assert (
        f"$.entries[0].full cap: orientation full is 500 characters; the cap is {full_cap}"
        in notes[1]
    )
    cap = CFG["orientation_brief_cap"]
    assert (
        f"$.entries[0].brief cap: orientation brief is 400 characters; the cap is {cap}" in notes[1]
    )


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

    assert run.PROMPT == "pass2-v4"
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
    assert doc["prompt_version"] == "pass2-v4" and doc["key"] == bundle.cache_key(
        inp, "d" * 64, "pass2-v4"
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
