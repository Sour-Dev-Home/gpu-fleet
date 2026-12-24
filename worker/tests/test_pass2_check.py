"""fleet-pass2 check: each movie cue of the card an export would write is judged against its frames (ADR 0146). The
calls are faked at subprocess.run; every name and text is invented. Scene times are seconds from the scene's start:
eight shots of 4 s, each starting 0.2 s before the round time (shot 3 at 7.8)."""

import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest
from fleet_worker.pass2 import cli, cuecheck, timing
from pass2_fixtures import write
from test_pass2_timing import World, clip, cue, doc  # noqa: F401 (clip is a fixture)

SEEN = [("now", None)]


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Checked(World):
    """A chapter whose scenes have the card an export wrote, and a fake judge."""

    def __init__(self, tmp_path, clip, monkeypatch):  # noqa: F811
        super().__init__(tmp_path, clip, monkeypatch)
        self.judged: dict = {}  # brief -> per call: [(seen, before)], the last for good
        self.calls: list[dict] = []  # per judge call: brief, prompt, names
        self.lost: list = []  # what the dropped-content call answers
        self.dropped: list[dict] = []  # per dropped-content call: its payload
        self.dropped_fails = False

    def scene(self, name, cues, kind="movie", **more):
        path = super().scene(name, cues, kind, **more)
        self.card(name)
        return path

    def card(self, name):
        """As the export writes it: the entries without their shots."""
        pass2 = doc(self.data / name / "pass2.json")
        entries = [{k: v for k, v in e.items() if k != "shots"} for e in pass2["entries"]]
        write(self.data / name / "scene-card.json", {"schema": "scene-card-v2", "scene": name,
                                                      "kind": pass2["kind"], "entries": entries})  # fmt: skip

    def run(self, cmd, *, cwd, input, **kw):
        if "--json-schema" not in cmd:
            return super().run(cmd, cwd=cwd, input=input, **kw)
        self.envs.append(("dropped", kw.get("env")))
        self.dropped.append(json.loads(input.split("\nINPUT:\n", 1)[1]))
        if self.limit_on == "dropped":
            out = {"type": "result", "subtype": "success", "is_error": True, "result": "usage limit reached"}  # fmt: skip
        elif self.dropped_fails:
            raise subprocess.TimeoutExpired("claude", 1)
        else:
            out = {"type": "result", "subtype": "success", "structured_output": {"lost": self.lost}, "usage": {}}  # fmt: skip
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(out), stderr="")

    def _look(self, cwd, prompt):
        names = sorted(p.name for p in Path(cwd).iterdir())
        brief = re.search(r"DESCRIPTION: (.*)", prompt).group(1)
        with self.lock:
            self.calls.append({"brief": brief, "prompt": prompt, "names": names})
            nth = sum(x["brief"] == brief for x in self.calls)
        if brief in self.hang or (brief, nth) in self.hang:
            raise subprocess.TimeoutExpired("claude", 1)
        if self.limit_on in (brief, (brief, nth)):
            return json.dumps({"type": "result", "subtype": "success", "is_error": True,
                               "result": "Claude AI usage limit reached"})  # fmt: skip
        script = self.judged.get(brief, [SEEN])
        things = [{"what": "a hidden lantern", "seen": seen}
                  | ({} if before is None else {"before": before})
                  for seen, before in script[min(nth, len(script)) - 1]]  # fmt: skip
        calls = [{"type": "tool_use", "id": n, "name": "Read", "input": {"file_path": f"/x/{n}"}} for n in names]  # fmt: skip
        results = [{"type": "tool_result", "tool_use_id": n} for n in names]
        return "\n".join(json.dumps(x) for x in [
            {"type": "assistant", "message": {"content": calls}},
            {"type": "user", "message": {"content": results}},
            {"type": "result", "subtype": "success", "result": json.dumps({"things": things}), "usage": {}}])  # fmt: skip

    def check(self, *more):
        return cli.main(["check", "--data", str(self.data), "--chapter", "ch1", "--table", str(self.table), *more])  # fmt: skip

    def accept(self, what):
        return cli.main(["check", "--data", str(self.data), "--accept", what])


@pytest.fixture
def world(tmp_path, clip, monkeypatch):  # noqa: F811
    return Checked(tmp_path, clip, monkeypatch)


def brief(n):
    return f"Cue number {n} shows here."


def result(world, scene="ch1-s001"):
    return doc(world.data / scene / "cue-check.json")


def verdicts(world, scene="ch1-s001"):
    return {r["id"]: r["verdict"] for r in result(world, scene)["cues"]}


# ---- the judge ----
def test_a_cue_whose_things_are_all_on_screen_passes_after_one_call(world):
    world.scene("ch1-s001", [cue(1, 8.5, [2, 3])])
    assert world.check() == 0
    assert verdicts(world) == {"silent:1": "pass"}
    assert len(world.calls) == 1
    names, prompt = world.calls[0]["names"], world.calls[0]["prompt"]
    assert {"now_a.jpg", "now_b.jpg", "now_c.jpg"} <= set(names)
    earlier = [n for n in names if n.startswith("earlier_")]
    assert 0 < len(earlier) <= 17 and len(names) == len(earlier) + 3
    assert brief(1) in prompt and "in much more detail" not in prompt  # the short text only
    assert not {"hand", "sonnet", "producer"} & set(re.findall(r"\w+", prompt.lower()))


def test_at_most_seventeen_earlier_frames(world):
    world.scene("ch1-s001", [cue(1, 30.0, [1, 2, 3, 4, 5, 6, 7, 8])])
    assert world.check() == 0
    assert len(world.calls[0]["names"]) <= 20


def test_the_looks_of_the_people_named_are_sent(world):
    world.scene("ch1-s001", [cue(1, 8.5, [3], brief="Ilse waits with a lamp.")])
    assert world.check() == 0
    prompt = world.calls[0]["prompt"]
    assert "A courier in a red scarf." in prompt and "grey mail" not in prompt


@pytest.mark.parametrize(
    ("answers", "verdict", "calls"),
    [
        ([[("no", None)]], "fail", 2),
        ([[("no", None)], SEEN], "pass", 2),  # the second call must fail it too
        ([[("now", None), ("no", None)], [("partly", False)]], "fail", 2),
        ([[("partly", True)]], "pass", 1),  # an earlier frame showed it
        ([[("partly", False)]], "fail", 2),
        ([[("earlier", None)]], "pass", 1),
    ],
    ids=["no", "second-passes", "one-of-two", "partly-shown", "partly-new", "earlier"],
)
def test_the_verdict(world, answers, verdict, calls):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    world.judged = {brief(1): answers}
    assert world.check() == 0
    assert verdicts(world) == {"silent:1": verdict} and len(world.calls) == calls


def test_a_cue_whose_three_frames_cross_a_cut_fails_with_no_call(world):
    world.scene("ch1-s001", [cue(1, 7.85, [3])])  # 7.75 is still the shot before
    assert world.check() == 0
    assert verdicts(world) == {"silent:1": "fail"} and not world.calls
    assert result(world)["cues"][0]["reason"] == "cut"


def test_an_answer_that_does_not_say_whether_a_partly_shown_thing_came_before_is_refused(world):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    world.judged = {brief(1): [[("partly", None)]]}
    assert world.check() == 1
    assert verdicts(world) == {"silent:1": "unchecked"} and len(world.calls) == 2


def test_a_second_call_that_fails_leaves_the_cue_unchecked(world):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    world.judged, world.hang = {brief(1): [[("no", None)]]}, {(brief(1), 2)}
    assert world.check() == 1
    assert verdicts(world) == {"silent:1": "unchecked"}


# ---- what is checked ----
def test_the_cards_texts_and_times_are_judged_in_a_hand_made_scene_too(world):
    world.scene("ch1-s001", [cue(1, 8.5, [3])], producer="hand")
    card = doc(world.data / "ch1-s001" / "scene-card.json")
    card["entries"][1] |= {"brief": "Edited on the page.", "at": 9.0}
    write(world.data / "ch1-s001" / "scene-card.json", card)
    before = (world.data / "ch1-s001" / "pass2.json").read_bytes()
    assert world.check() == 0
    assert [c["brief"] for c in world.calls] == ["Edited on the page."]
    assert result(world)["cues"][0]["sha256"] == sha(
        '["silent:1", 9.0, "Edited on the page.", [3]]'
    )
    assert (world.data / "ch1-s001" / "pass2.json").read_bytes() == before


def test_the_result_holds_hashes_of_the_cues_and_footage_and_no_text(world):
    world.scene("ch1-s001", [cue(1, 8.5, [3]), cue(2, 16.5, [5])])
    world.judged = {brief(1): [[("no", None)]]}
    assert world.check() == 0
    got = result(world)
    one = sha(f'["silent:1", 8.5, "{brief(1)}", [3]]')  # the cue's own shots too
    two = sha(f'["silent:2", 16.5, "{brief(2)}", [5]]')
    assert [r["sha256"] for r in got["cues"]] == [one, two]
    assert got["cues_sha256"] == sha(json.dumps([one, two]))
    assert got["footage_sha256"] == cuecheck.footage_hash(world.data / "ch1-s001", 100.0)
    for text in ("shows here", "lantern", "courier"):
        assert text not in json.dumps(got)


def test_the_footage_hash_covers_the_scene_start_and_every_piece(tmp_path):
    (tmp_path / "manifest.tsv").write_text(
        "shot\tpiece\tstart\tlength\tfile\tsha256\n002\t1\t104.000\t4.000\tshots/2.mp4\tbb\n"
        "001\t1\t100.000\t4.000\tshots/1.mp4\taa\n", encoding="utf-8")  # fmt: skip
    said = '["100.000", [[1, 1, "100.000", "4.000", "aa"], [2, 1, "104.000", "4.000", "bb"]]]'
    assert cuecheck.footage_hash(tmp_path, 100.0) == sha(said)


def test_an_in_engine_scene_and_a_scene_with_no_card_are_not_checked(world, capsys):
    world.scene("ch1-s001", [cue(1, 8.5, [3])], kind="evt")
    world.scene("ch1-s002", [cue(2, 8.5, [3])])
    (world.data / "ch1-s002" / "scene-card.json").unlink()
    assert world.check() == 0 and not world.calls
    assert "ch1-s002 check: skipped, no scene card" in capsys.readouterr().out
    assert world.check("--scene", "ch1-s002") == 1
    assert world.check("--scene", "ch1-s009") == 1


def test_scene_picks_one_scene(world):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    world.scene("ch1-s002", [cue(2, 8.5, [3])])
    assert world.check("--scene", "ch1-s002") == 0
    assert [c["brief"] for c in world.calls] == [brief(2)]


def test_a_missing_clip_fails_its_scene_only(world):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    world.scene("ch1-s002", [cue(2, 8.5, [3])])
    (world.data / "ch1-s001" / "shots" / "3.mp4").unlink()
    assert world.check() == 1
    assert verdicts(world, "ch1-s002") == {"silent:2": "pass"}


# ---- the calls ----
def test_kept_answers_are_used_until_the_prompt_changes(world, monkeypatch):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    world.judged = {brief(1): [[("no", None)]]}
    assert world.check() == 0 and world.check() == 0
    assert len(world.calls) == 2 and verdicts(world) == {"silent:1": "fail"}
    real = cuecheck.load_prompt
    monkeypatch.setattr(cuecheck, "load_prompt", lambda v: real(v) + "One more rule.\n")
    assert world.check() == 0
    assert len(world.calls) == 4


def test_the_usage_limit_stops_with_exit_3_and_a_rerun_asks_only_what_is_left(world):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    world.scene("ch1-s002", [cue(2, 8.5, [3])])
    world.judged, world.limit_on = {brief(2): [[("no", None)]]}, (brief(2), 2)
    assert world.check() == 3
    assert verdicts(world) == {"silent:1": "pass"}
    assert not (world.data / "ch1-s002" / "cue-check.json").exists()
    world.limit_on = None
    assert world.check() == 0
    assert [c["brief"] for c in world.calls] == [brief(1), brief(2), brief(2), brief(2)]
    assert verdicts(world, "ch1-s002") == {"silent:2": "fail"}


def test_at_most_three_judge_calls_at_once(world):
    world.scene("ch1-s001", [cue(n, 4.0 * n + 0.5, [n + 1]) for n in range(1, 7)])
    world.delay = 0.05
    assert world.check() == 0
    assert 1 < world.peak <= 3


def test_no_call_carries_the_api_key(world, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "planted-key")
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    exported(world, "ch1-s001", [("silent:1", "An old lamp stands there.")])
    assert world.check() == 0
    assert {k for k, _ in world.envs} == {"look", "dropped"}
    for _, env in world.envs:
        assert env is not None and "ANTHROPIC_API_KEY" not in env


def test_only_ids_counts_and_verdicts_reach_the_console(world, capsys):
    world.scene("ch1-s001", [cue(1, 8.5, [3]), cue(2, 16.5, [5])])
    exported(world, "ch1-s001", [("silent:1", "An old lamp stands there.")])
    world.judged = {brief(2): [[("no", None)]]}
    world.lost = [{"old_id": "silent:1", "what": "the old lamp", "long_only": False, "important": True}]  # fmt: skip
    assert world.check() == 0
    out = "".join(capsys.readouterr())
    assert "ch1-s001 silent:2 fail" in out and "pass=1 fail=1" in out
    for text in ("lantern", "lamp", "shows here", "courier"):
        assert text not in out


# ---- a stop inside a spoken line ----
@pytest.mark.parametrize(
    ("at", "importance", "told"),
    [
        (9.0, "essential", True),
        (9.0, "detail", False),  # it does not stop the movie
        (8.0, "essential", False),  # as the line starts
        (10.0, "essential", False),  # as it ends
        (12.5, "essential", False),
    ],
)
def test_an_essential_cue_inside_a_line_is_told_and_never_held(world, capsys, at, importance, told):
    world.line = (8.0, 10.0)
    world.scene("ch1-s001", [cue(1, at, [3], importance=importance)])
    assert world.check() == 0
    assert verdicts(world) == {"silent:1": "pass"}
    said = (
        "ch1-s001 silent:1 warning: stops the movie inside a spoken line" in capsys.readouterr().out
    )
    assert said == told


def test_only_the_scenes_own_lines_count(world, capsys):
    world.line = (109.0, 111.0)  # the first scene's line lies in the second scene's time
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    world.scene("ch1-s002", [cue(1, 10.0, [3], importance="essential")])
    assert world.check() == 0
    assert "warning" not in capsys.readouterr().out


def test_a_cue_at_a_line_edge_that_is_not_a_whole_millisecond_is_outside_it():
    cues = [cue(1, 8.0, [3], importance="essential"), cue(2, 10.0, [3], importance="essential")]
    assert cuecheck.inside_a_line(cues, [(7.9996, 10.0004)]) == []


def test_the_warning_is_given_when_the_usage_limit_stops_the_scene(world, capsys):
    world.line, world.limit_on = (8.0, 10.0), brief(1)
    world.scene("ch1-s001", [cue(1, 9.0, [3], importance="essential")])
    assert world.check() == 3
    assert "ch1-s001 silent:1 warning" in capsys.readouterr().out


# ---- the maintainer's word ----
def test_a_failed_cue_can_be_accepted_and_the_acceptance_outlasts_a_rerun(world):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    world.judged = {brief(1): [[("no", None)]]}
    assert world.check() == 0
    assert world.accept("ch1-s001:silent:1") == 0
    one = sha(f'["silent:1", 8.5, "{brief(1)}", [3]]')
    assert result(world)["accepted"] == [one] and verdicts(world) == {"silent:1": "fail"}
    assert world.check() == 0
    assert result(world)["accepted"] == [one]


def other_footage(world, how):
    """The scene cut again, or its start moved, after the cue was checked."""
    if how == "piece":
        path = world.data / "ch1-s001" / "manifest.tsv"
        path.write_text(path.read_text("utf-8").replace(f"{3:064x}", "f" * 64), "utf-8")
    else:
        path = world.data / "ch1" / "borders.confirmed.json"
        got = doc(path)
        got["scenes"][0]["start"] += 0.01
        write(path, got)


@pytest.mark.parametrize("how", ["piece", "start"])
def test_an_acceptance_does_not_outlast_the_footage_it_was_given_on(world, how):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    world.judged = {brief(1): [[("no", None)]]}
    assert world.check() == 0 and world.accept("ch1-s001:silent:1") == 0
    other_footage(world, how)
    assert world.check() == 0
    assert result(world)["accepted"] == [] and verdicts(world) == {"silent:1": "fail"}


@pytest.mark.parametrize("how", ["piece", "start"])
def test_a_cue_cannot_be_accepted_once_the_footage_changed(world, how, capsys):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    world.judged = {brief(1): [[("no", None)]]}
    assert world.check() == 0
    other_footage(world, how)
    assert world.accept("ch1-s001:silent:1") == 1
    assert result(world)["accepted"] == []
    assert "footage" in capsys.readouterr().out


@pytest.mark.parametrize("why", ["passed", "changed", "unknown", "unchecked"])
def test_only_a_failed_cue_as_it_was_checked_can_be_accepted(world, why):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    if why != "unchecked":
        world.judged = {} if why == "passed" else {brief(1): [[("no", None)]]}
        assert world.check() == 0
    if why == "changed":
        card = doc(world.data / "ch1-s001" / "scene-card.json")
        card["entries"][1]["at"] = 8.6
        write(world.data / "ch1-s001" / "scene-card.json", card)
    assert world.accept("ch1-s001:silent:9" if why == "unknown" else "ch1-s001:silent:1") == 1
    path = world.data / "ch1-s001" / "cue-check.json"
    assert not path.exists() or not doc(path)["accepted"]


@pytest.mark.parametrize(
    "kept",
    [
        [],
        5,
        ["now"],
        [["a hidden lantern", "bogus", None]],
        [["a hidden lantern", ["now"], None]],
        [["a hidden lantern", "partly", "yes"]],
        [[5, "now", None]],
        [["\ud800", "now", None]],
    ],
    ids=["empty", "number", "not-rows", "seen", "seen-list", "before", "what", "half-a-character"],
)
def test_a_damaged_kept_answer_is_asked_again_and_never_a_pass(world, kept):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    world.judged = {brief(1): [[("no", None)]]}
    assert world.check() == 0
    path = world.data / "ch1-s001" / "cue-check-answers.json"
    write(path, {"looks": dict.fromkeys(doc(path)["looks"], kept)})
    assert world.check() == 0
    assert len(world.calls) == 4 and verdicts(world) == {"silent:1": "fail"}


def test_a_file_of_kept_answers_nested_too_deep_counts_as_none(world):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    (world.data / "ch1-s001" / "cue-check-answers.json").write_text("[" * 200_000, encoding="utf-8")
    assert world.check() == 0
    assert verdicts(world) == {"silent:1": "pass"}


DAMAGED = [
    {"cues": 5},
    {"cues": [5]},
    {"cues": [{}]},
    {"cues": [{"id": "silent:1"}]},
    {"cues": [{"id": "silent:1", "verdict": "fail", "sha256": ["x"]}]},
    {"accepted": 5},
    {"accepted": None},
    {"accepted": [["x"]]},
    {"accepted": ["\ud800"]},
]


@pytest.mark.parametrize("damage", DAMAGED, ids=json.dumps)
def test_a_damaged_result_accepts_nothing_and_is_made_again(world, damage):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    world.judged = {brief(1): [[("no", None)]]}
    assert world.check() == 0
    path = world.data / "ch1-s001" / "cue-check.json"
    good = doc(path)
    write(path, good | damage)
    assert world.accept("ch1-s001:silent:1") == 1
    assert world.check() == 0
    assert doc(path) == good


def test_check_needs_a_chapter_and_a_table(world, capsys):
    assert cli.main(["check", "--data", str(world.data)]) == 2
    assert "--chapter" in capsys.readouterr().err


# ---- what a new wording dropped ----
def exported(world, scene, cues):
    """The texts of the last exported card, as the export keeps them."""
    write(world.data / scene / "cue-exported.json", {"cues": [
        {"id": i, "at": 8.5, "brief": b, "full": b} for i, b in cues]})  # fmt: skip


def test_a_changed_card_gets_one_call_for_what_it_dropped(world, capsys):
    world.scene("ch1-s001", [cue(1, 8.5, [3]), cue(2, 16.5, [5])])
    exported(world, "ch1-s001", [("silent:1", "An old lamp stands there."), ("silent:2", brief(2))])
    world.lost = [{"old_id": "silent:1", "what": "the old lamp", "long_only": False, "important": True}]  # fmt: skip
    assert world.check() == 0
    (payload,) = world.dropped
    assert [x["short"] for x in payload["old"]] == ["An old lamp stands there.", brief(2)]
    assert [x["short"] for x in payload["new"]] == [brief(1), brief(2)]
    got = doc(world.data / "ch1-s001" / "cue-dropped.json")
    assert got["things"] == world.lost
    out = capsys.readouterr().out
    assert "ch1-s001 dropped: 1 (1 important) silent:1" in out
    assert verdicts(world) == {"silent:1": "pass", "silent:2": "pass"}  # it never blocks
    assert world.check() == 0
    assert len(world.dropped) == 1


@pytest.mark.parametrize(
    "text",
    [
        '{"cues": [{"id": "silent:1", "at": 8.5}]}',
        '{"cues": [{"id": ["x"], "at": 8.5, "brief": "An old lamp."}]}',
        '{"cues": [{"id": "silent:1", "at": 8.5, "brief": ["An old lamp."]}]}',
        '{"cues": [{"id": "silent:1", "at": 8.5, "brief": "\\ud800"}]}',
        '{"cues": [{"id": "silent:1", "at": 8.5, "brief": "An old lamp.", "full": "\\ud800"}]}',
        "[" * 200_000,
    ],
    ids=[
        "no-text",
        "id-not-text",
        "brief-not-text",
        "half-a-character",
        "in-the-long-text",
        "nested-too-deep",
    ],
)
def test_a_damaged_file_of_old_texts_does_not_stop_the_check(world, text):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    (world.data / "ch1-s001" / "cue-exported.json").write_text(text, encoding="utf-8")
    assert world.check() == 0
    assert verdicts(world) == {"silent:1": "pass"} and not world.dropped


@pytest.mark.parametrize("things", [{}, {"things": [{"old_id": ["x"]}]}], ids=["none", "id-not-text"])  # fmt: skip
def test_a_damaged_kept_comparison_is_made_again(world, things):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    exported(world, "ch1-s001", [("silent:1", "An old lamp stands there.")])
    assert world.check() == 0
    path = world.data / "ch1-s001" / "cue-dropped.json"
    write(path, {"key": doc(path)["key"]} | things)
    assert world.check() == 0
    assert len(world.dropped) == 2 and "dropped" not in result(world)


@pytest.mark.parametrize("before", [None, "same"])
def test_a_card_with_no_earlier_export_or_the_same_texts_gets_no_dropped_call(world, before):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    if before:
        exported(world, "ch1-s001", [("silent:1", brief(1))])
    assert world.check() == 0 and not world.dropped


def test_a_dropped_content_call_that_fails_never_blocks(world, capsys):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    exported(world, "ch1-s001", [("silent:1", "An old lamp stands there.")])
    world.dropped_fails = True
    assert world.check() == 0
    assert verdicts(world) == {"silent:1": "pass"}
    assert "ch1-s001 dropped: not checked" in capsys.readouterr().out


def test_the_usage_limit_on_the_dropped_call_exits_3(world):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    exported(world, "ch1-s001", [("silent:1", "An old lamp stands there.")])
    world.limit_on = "dropped"
    assert world.check() == 3


@pytest.mark.parametrize("fault", ["failed", "limit"])
def test_a_comparison_that_was_not_made_is_recorded_and_made_later_without_judging_again(
    world, fault
):
    world.scene("ch1-s001", [cue(1, 8.5, [3])])
    exported(world, "ch1-s001", [("silent:1", "An old lamp stands there.")])
    world.dropped_fails, world.limit_on = fault == "failed", "dropped" if fault == "limit" else None
    assert world.check() == (3 if fault == "limit" else 0)
    assert result(world)["dropped"] == "pending" and verdicts(world) == {"silent:1": "pass"}
    world.dropped_fails, world.limit_on = False, None
    assert world.check() == 0
    assert "dropped" not in result(world)
    assert len(world.dropped) == 2 and len(world.calls) == 1


def test_a_card_whose_movie_cues_were_all_removed_is_compared_too(world):
    world.scene("ch1-s001", [])
    exported(world, "ch1-s001", [("silent:1", "An old lamp stands there.")])
    assert world.check() == 0
    (payload,) = world.dropped
    assert payload["new"] == [] and not world.calls
    assert result(world)["cues"] == [] and "dropped" not in result(world)


# ---- the frames judged ----
def judged_frames(world, at, shots, starts):
    world.starts = starts
    world.scene("ch1-s001", [cue(1, at, shots)])
    pieces = timing.pieces_of(world.data, "ch1-s001", 100.0)
    made = cuecheck._cue(cue(1, at, shots), shots, pieces, "")
    return [(p.shot, t) for name, t, p in made.frames if name.startswith("earlier_")]


def test_each_of_the_cues_own_shots_gives_an_earlier_frame_and_no_other_shot_does(world):
    starts = [0.0, 3.8, 3.95, 9.0, 14.0, 20.0, 24.0, 28.0]  # shot 2 lasts 0.15 s
    got = judged_frames(world, 15.0, [1, 2, 3, 5], starts)  # shot 4 is between, not the cue's
    assert {shot for shot, _ in got} == {1, 2, 3, 5}
    assert len(got) <= 17 and [t for _, t in got] == sorted(t for _, t in got)
    assert len(got) >= 14 and all(t < 14.75 for _, t in got)


def test_a_cue_at_under_a_tenth_of_a_second_crosses_the_scenes_start(world):
    world.scene("ch1-s001", [cue(1, 0.05, [1])])
    assert world.check() == 0
    assert verdicts(world) == {"silent:1": "fail"} and not world.calls
    assert result(world)["cues"][0]["reason"] == "cut"
