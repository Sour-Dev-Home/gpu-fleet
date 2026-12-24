"""fleet-pass2 timing: a movie cue sits where what its brief names is on screen (ADR 0145). Both calls are faked at
subprocess.run; every name, look and text is invented. Scene times are seconds from the scene's start: eight shots of
4 s, one spoken line at 5.0 to 7.0."""

import itertools
import json
import random
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fleet_worker.pass2 import cli, timing
from pass2_fixtures import write
from videos import make_mp4

SCENE_START, SHOT = 100.0, 4.0
LINE = "Morning came late to the old square today."
NAME_LINE = (5.0, 7.0)


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    return make_mp4(tmp_path_factory.mktemp("clips") / "shot.mp4", seconds=SHOT)


def cue(n, at, shots, **more):
    return {"id": f"silent:{n}", "type": "silent", "shots": shots, "after": None, "shot_at": at, "at": at,
            "silence_after": 5.0, "brief": f"Cue number {n} shows here.",
            "full": f"Cue number {n} shows here in much more detail.", "importance": "detail", **more}  # fmt: skip


def pass2_doc(scene, cues, **more):
    fixed = {"brief": "A quiet square at dawn.", "full": "A quiet square at dawn."}
    entries = [{"id": "card", "type": "card", "shots": [], **fixed, "importance": "essential"}, *cues,
               {"id": "recap", "type": "recap", "shots": [], **fixed, "importance": "detail"}]  # fmt: skip
    for seq, e in enumerate(entries, 1):
        e["seq"] = seq
    checks = {"guarded": ["Bram"], "shown": {}, "script": [LINE], "literals": [], "marks": []}
    return {"schema": "pass2-v2", "scene": scene, "kind": "movie", "key": "k" * 64, "model": "sonnet",
            "model_digest": "claude-code/sonnet", "prompt_version": "pass2-v8", "checks": checks, "flags": [],
            "entries": entries, **more}  # fmt: skip


class World:
    """A chapter folder and a fake `claude`."""

    def __init__(self, tmp_path, clip, monkeypatch):
        self.data, self.table, self.clip = tmp_path / "data", tmp_path / "table", clip
        self.scenes: list[dict] = []
        self.seen: dict[
            str, list
        ] = {}  # brief -> per look: [(form, scene time | None)], the last for good
        self.rewords: list = []  # what each reword call answers, the last for good
        self.looks: list[dict] = []  # per frame look: brief, prompt, names
        self.asked: list[dict] = []  # per reword call: its payload and note
        self.read_all, self.bad_frame, self.limit_on = True, None, None
        self.active, self.peak, self.delay = 0, 0, 0.0
        self.hang: set = set()  # briefs, or (brief, look number), whose look times out
        self.envs: list = []  # (kind of call, the environment it got)
        self.lock = threading.Lock()
        monkeypatch.setattr(shutil, "which", lambda name: name)
        monkeypatch.setattr(subprocess, "run", self.run)
        self.line = NAME_LINE  # the one spoken line of each scene
        # where each shot starts: 0.2 s before the round times, so that a cue on one already has its margin
        self.starts = [max(0.0, SHOT * n - 0.2) for n in range(8)]

    # ---- the folder ----
    def scene(self, name, cues, kind="movie", **more):
        start = SCENE_START + 100 * len(self.scenes)
        self.scenes.append({"scene": name, "event": f"demo_{name[-1]}", "kind": kind, "start": start, "end": start + 32.0})  # fmt: skip
        folder = self.data / name
        (folder / "shots").mkdir(parents=True, exist_ok=True)
        rows = ["shot\tpiece\tstart\tlength\tfile\tsha256"]
        ends = [*self.starts[1:], 32.0]
        for n, (a, z) in enumerate(zip(self.starts, ends, strict=True), 1):
            shutil.copy(self.clip, folder / "shots" / f"{n}.mp4")
            rows.append(f"{n:03d}\t1\t{start + a:.3f}\t{z - a:.3f}\tshots/{n}.mp4\t{n:064x}")
            write(folder / "describe" / f"{n:03d}-1.json", {"version": "describe-v1", "input_sha256": f"{n:064x}",
                                                             "text": f"Shot {n} holds a lamp."})  # fmt: skip
        (folder / "manifest.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        write(folder / "pass2.json", pass2_doc(name, cues, **more))
        self._chapter()
        return folder / "pass2.json"

    def _chapter(self):
        ch = self.data / "ch1"
        write(ch / "borders.confirmed.json", {"chapter": "ch1", "scenes": self.scenes})
        write(ch / "lines.json", {"lines": [
            {"scene": s["scene"], "event": s["event"], "order": 1, "t": s["start"] + self.line[0],
             "end": s["start"] + self.line[1], "score": 0.9} for s in self.scenes]})  # fmt: skip
        write(ch / "names.json", {"chapter": "ch1", "speakers": []})
        write(ch / "bible.json", {"schema": "bible-v1", "chapter": "ch1", "entities": [
            {"id": f"char-0{i}", "kind": "character", "label": label, "full": full, "speaker": who,
             "first": None, "appearances": []}
            for i, (who, label, full) in enumerate(
                [("Ilse", "the courier with a red scarf", "A courier in a red scarf."),
                 ("Dorn", "the guard with grey mail", "A guard in grey mail.")], 1)]})  # fmt: skip
        self.table.mkdir(exist_ok=True)
        (self.table / "script-table.jsonl").write_text("".join(json.dumps(
            {"scene": s["event"], "source": "evt", "order": 1, "text": LINE, "speakerName": "Ilse"}) + "\n"
            for s in self.scenes), encoding="utf-8")  # fmt: skip

    # ---- the fake ----
    def run(self, cmd, *, cwd, input, **kw):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            time.sleep(self.delay)
            self.envs.append(("reword" if "--json-schema" in cmd else "look", kw.get("env")))
            out = self._reword(input) if "--json-schema" in cmd else self._look(cwd, input)
        finally:
            with self.lock:
                self.active -= 1
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    def _reword(self, prompt):
        payload, _, note = prompt.split("\nINPUT:\n", 1)[1].partition("\n\n")
        with self.lock:
            self.asked.append({"payload": json.loads(payload), "note": note})
            got = self.rewords[min(len(self.asked), len(self.rewords)) - 1]
        return json.dumps(
            {"type": "result", "subtype": "success", "structured_output": got, "usage": {}}
        )

    def _look(self, cwd, prompt):
        names = sorted(p.name for p in Path(cwd).iterdir())
        brief = re.search(r"SHORT form: (.*)", prompt).group(1)
        with self.lock:
            self.looks.append({"brief": brief, "prompt": prompt, "names": names})
            nth = sum(x["brief"] == brief for x in self.looks)
        if brief in self.hang or (brief, nth) in self.hang:
            raise subprocess.TimeoutExpired("claude", 1)
        if self.limit_on in (brief, (brief, nth)):
            return json.dumps({"type": "result", "subtype": "success", "is_error": True,
                               "result": "Claude AI usage limit reached"})  # fmt: skip
        script = self.seen.get(brief, [[("short", 0.0)]])
        things = []
        for form, at in script[min(nth, len(script)) - 1]:
            frame = None
            if at is not None:
                frame = next(
                    int(n[1:3]) for n in names if float(n.split("_t")[1][:-4]) >= at - 1e-9
                )
            things.append(
                {"form": form, "what": "a hidden lantern", "frame": self.bad_frame or frame}
            )
        reads = names if self.read_all else names[:-1]
        calls = [
            {"type": "tool_use", "id": n, "name": "Read", "input": {"file_path": f"/x/{n}"}}
            for n in reads
        ]
        results = [{"type": "tool_result", "tool_use_id": n} for n in reads]
        return "\n".join(json.dumps(x) for x in [
            {"type": "assistant", "message": {"content": calls}},
            {"type": "user", "message": {"content": results}},
            {"type": "result", "subtype": "success", "result": json.dumps({"things": things}), "usage": {}}])  # fmt: skip

    def timing(self, *more):
        return cli.main(
            [
                "timing",
                "--data",
                str(self.data),
                "--chapter",
                "ch1",
                "--table",
                str(self.table),
                *more,
            ]
        )


@pytest.fixture
def world(tmp_path, clip, monkeypatch):
    return World(tmp_path, clip, monkeypatch)


def said(n, *times, form="short"):
    """One look per time for cue n."""
    return {f"Cue number {n} shows here.": [[(form, t)] for t in times]}


def doc(path):
    return json.loads(path.read_text(encoding="utf-8"))


def entry(path, n):
    return next(e for e in doc(path)["entries"] if e["id"] == f"silent:{n}")


def outcomes(path):
    return {c["id"]: c["outcome"] for c in doc(path)["timing"]["cues"]}


def early(path):
    return [r for f in doc(path)["flags"] if f["flag"] == "cue-early" for r in f["reasons"]]


def reword(at, brief="A lamp stands by the door.", full="A lamp stands by the door, unlit."):
    return {"at": at, "brief": brief, "full": full}


# ---- keep and move ----
def test_a_cue_whose_things_show_within_a_third_of_a_second_is_kept_after_one_look(world):
    path = world.scene("ch1-s001", [cue(1, 8.2, [3])])
    world.seen = said(1, 8.4)
    assert world.timing() == 0
    assert entry(path, 1)["at"] == 8.2 and entry(path, 1)["silence_after"] == 5.0
    assert outcomes(path) == {"silent:1": "keep"}
    assert len(world.looks) == 1


def test_only_what_the_brief_names_sets_the_time(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = {"Cue number 1 shows here.": [[("short", 8.0), ("long", 11.0)]]}
    assert world.timing() == 0
    assert outcomes(path) == {"silent:1": "keep"}


def test_an_early_cue_moves_after_two_looks_and_its_after_and_silence_follow(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = said(1, 10.0)
    assert world.timing() == 0
    e = entry(path, 1)
    assert 10.0 <= e["at"] <= 10.6 and len(world.looks) == 2
    assert e["after"] == "demo_1:1" and e["silence_after"] == round(32.0 - e["at"], 2)
    assert e["shot_at"] == 8.0 and e["brief"] == "Cue number 1 shows here."
    assert outcomes(path) == {"silent:1": "moved"}
    assert doc(path)["timing"]["cues"][0] == {
        "id": "silent:1",
        "outcome": "moved",
        "from": 8.0,
        "to": e["at"],
    }
    assert doc(path)["key"] == "k" * 64  # run's cache still holds (ADR 0145)


def test_a_moved_cue_never_lands_inside_a_line(world):
    path = world.scene("ch1-s001", [cue(1, 4.0, [2])])
    world.seen = said(1, 5.5)
    assert world.timing() == 0
    assert entry(path, 1)["at"] == 7.0


def test_two_looks_that_differ_by_more_than_six_tenths_leave_the_cue_and_flag_it(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = said(1, 9.0, 11.0)
    assert world.timing() == 0
    assert entry(path, 1)["at"] == 8.0
    assert outcomes(path) == {"silent:1": "unresolved"}
    assert [r.split()[0] for r in early(path)] == ["silent:1"]
    assert "lantern" not in json.dumps(doc(path)["flags"])


def test_two_looks_that_agree_take_the_later_time(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = said(1, 10.0, 10.5)
    assert world.timing() == 0
    assert entry(path, 1)["at"] >= 10.5 and outcomes(path) == {"silent:1": "moved"}


def test_a_thing_one_look_finds_and_the_other_does_not_leaves_the_cue(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = said(1, None, 9.0)
    assert world.timing() == 0
    assert entry(path, 1)["at"] == 8.0 and outcomes(path) == {"silent:1": "unresolved"}
    assert not world.asked


def test_a_scene_saved_by_someone_else_during_the_calls_is_not_overwritten(world, monkeypatch):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = said(1, 10.0)
    saved = json.dumps({**doc(path), "producer": "hand"})

    def look_and_save(cmd, **kw):
        path.write_text(saved, encoding="utf-8")
        return world.run(cmd, **kw)

    monkeypatch.setattr(subprocess, "run", look_and_save)
    assert world.timing() == 1
    assert path.read_text(encoding="utf-8") == saved


def test_a_field_the_entry_did_not_have_is_never_added(world):
    bare = cue(1, 8.0, [3])
    for k in ("shot_at", "silence_after", "after"):
        del bare[k]
    path = world.scene("ch1-s001", [bare])
    world.seen = said(1, 10.0)
    before = set(entry(path, 1))
    assert world.timing() == 0
    assert entry(path, 1)["at"] >= 10.0 and set(entry(path, 1)) == before


# ---- reword ----
@pytest.mark.parametrize(
    ("cues", "seen"),
    [
        ([cue(1, 8.0, [3])], 12.3),  # past the start of the shot after its last one
        ([cue(1, 8.0, [3, 4, 5])], 14.0),  # more than 5 s later
        ([cue(1, 8.0, [3]), cue(2, 10.5, [3])], 10.0),  # less than 1 s before the next cue
        ([cue(1, 8.0, [3])], None),  # never found
    ],
    ids=["past-shots", "long-wait", "next-cue", "never-found"],
)
def test_a_cue_that_cannot_just_move_is_reworded(world, cues, seen):
    path = world.scene("ch1-s001", cues)
    world.seen = said(1, seen)
    world.rewords = [reword(8.0)]
    assert world.timing() == 0
    e = entry(path, 1)
    assert (e["brief"], e["full"], e["at"]) == (
        "A lamp stands by the door.",
        "A lamp stands by the door, unlit.",
        8.0,
    )
    assert e["importance"] == "detail" and len(doc(path)["entries"]) == len(cues) + 2
    assert outcomes(path)["silent:1"] == "reworded" and not early(path)
    assert (
        world.looks[-1]["brief"] == "A lamp stands by the door."
    )  # the new text was looked at too
    payload = world.asked[0]["payload"]
    assert payload["current"]["brief"] == "Cue number 1 shows here."
    assert (
        payload["slots"][0]["at"] == 8.0
        and payload["shots"][0]["description"] == "Shot 3 holds a lamp."
    )


def test_the_next_cue_rule_uses_the_next_cues_new_time(world):
    # cue 2 sits at 10.5 and moves to 11.9: cue 1 may then move to 10.2, which its old time would have refused
    path = world.scene("ch1-s001", [cue(1, 8.0, [3]), cue(2, 10.5, [3, 4])])
    world.seen = said(1, 10.0) | said(2, 11.8)
    assert world.timing() == 0
    assert outcomes(path) == {"silent:1": "moved", "silent:2": "moved"}
    ats = [entry(path, n)["at"] for n in (1, 2)]
    assert ats[1] - ats[0] >= 1 and not world.asked


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        (reword(9.3), "slot"),
        (reword(8.0, brief="A lamp."), "fragment"),
        (reword(8.0, brief="Bram lifts the old lamp."), "name"),
        (reword(8.0, full="A lamp stands by the door, unlit, " + "very " * 80 + "still."), "cap"),
    ],
    ids=["slot", "sentence", "name", "cap"],
)
def test_a_rewording_that_breaks_a_rule_three_times_keeps_the_old_text_and_flags(
    world, answer, why
):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = said(1, None)
    world.rewords = [answer]
    assert world.timing() == 0
    assert entry(path, 1) == {**cue(1, 8.0, [3]), "seq": 2}
    assert outcomes(path) == {"silent:1": "unresolved"} and early(path)
    assert len(world.asked) == 3 and why in world.asked[1]["note"]


def test_a_rewording_that_names_what_is_not_on_screen_yet_is_asked_again(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = said(1, None) | {"A cart rolls into view.": [[("short", 11.0)]]}
    world.rewords = [
        reword(8.0, "A cart rolls into view.", "A cart rolls into view slowly."),
        reword(8.0),
    ]
    assert world.timing() == 0
    assert entry(path, 1)["brief"] == "A lamp stands by the door."
    assert len(world.asked) == 2 and re.search(
        r"on screen only from 11\.\d", world.asked[1]["note"]
    )


# ---- what is not touched ----
def test_a_hand_made_scene_is_left_byte_for_byte_with_no_call(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])], producer="hand")
    before = path.read_bytes()
    world.seen = said(1, 10.0)
    assert world.timing() == 0
    assert path.read_bytes() == before and not world.looks


def test_report_prints_numbers_for_every_scene_and_writes_nothing(world, capsys):
    paths = [
        world.scene("ch1-s001", [cue(1, 8.0, [3])], producer="hand"),
        world.scene("ch1-s002", [cue(2, 8.0, [3])]),
    ]
    before = [p.read_bytes() for p in paths]
    files = sorted(world.data.rglob("*"))
    world.seen = said(1, 10.0) | said(2, None)
    assert world.timing("--report") == 0
    assert [p.read_bytes() for p in paths] == before and sorted(world.data.rglob("*")) == files
    out = capsys.readouterr().out
    assert re.search(r"ch1-s001 silent:1 moved 8\.00 -> 10\.\d\d", out)
    assert "ch1-s002 silent:2 reword" in out and not world.asked


def test_an_in_engine_scene_is_not_timed(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])], kind="evt")
    before = path.read_bytes()
    assert world.timing() == 0
    assert path.read_bytes() == before and not world.looks


def test_scene_picks_one_scene(world):
    world.scene("ch1-s001", [cue(1, 8.0, [3])])
    other = world.scene("ch1-s002", [cue(2, 8.0, [3])])
    before = other.read_bytes()
    assert world.timing("--scene", "ch1-s001") == 0
    assert other.read_bytes() == before and len(world.looks) == 1


# ---- the calls ----
@pytest.mark.parametrize("fault", ["unread", "bad-frame", "nothing-named"])
def test_a_look_with_an_unread_frame_or_a_frame_that_does_not_exist_is_refused(world, fault):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    before = path.read_bytes()
    world.seen = said(1, 10.0, form="long" if fault == "nothing-named" else "short")
    if fault == "unread":
        world.read_all = False
    elif fault == "bad-frame":
        world.bad_frame = 99
    assert world.timing() == 1
    assert path.read_bytes() == before and not list(path.parent.glob("*.tmp"))


def test_the_frames_cover_the_cues_shots_and_the_next_three_and_are_at_most_36(world):
    world.scene("ch1-s001", [cue(1, 4.0, [2, 3])])
    assert world.timing() == 0
    names = world.looks[0]["names"]
    assert len(names) <= 36
    assert {int(n.split("_shot")[1].split("_")[0]) for n in names} == {2, 3, 4, 5, 6}
    assert re.fullmatch(r"f01_shot2_t4\.\d\d\.jpg", names[0])


def test_the_looks_sent_are_only_the_named_peoples_with_their_names(world):
    path = world.scene(
        "ch1-s001",
        [cue(1, 8.0, [3], brief="Ilse waits with a lamp.", full="Ilse waits with a lamp there.")],
    )
    assert world.timing() == 0
    prompt = world.looks[0]["prompt"]
    assert "Ilse" in prompt and "A courier in a red scarf." in prompt
    assert "Dorn" not in prompt and "grey mail" not in prompt
    assert outcomes(path) == {"silent:1": "keep"}


def test_a_matching_record_makes_no_call_until_a_text_changes(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = said(1, 10.0)
    assert world.timing() == 0
    calls, written = len(world.looks), path.read_bytes()
    assert world.timing() == 0
    assert len(world.looks) == calls and path.read_bytes() == written
    changed = doc(path)
    changed["entries"][1]["brief"] = "Another thing shows here."
    write(path, changed)
    assert world.timing() == 0
    assert len(world.looks) > calls


def test_the_usage_limit_stops_with_exit_3_and_keeps_finished_scenes(world):
    first = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    second = world.scene("ch1-s002", [cue(2, 8.0, [3])])
    third = world.scene("ch1-s003", [cue(3, 8.0, [3])])
    before = [second.read_bytes(), third.read_bytes()]
    world.limit_on = "Cue number 2 shows here."
    assert world.timing() == 3
    assert "timing" in doc(first) and [second.read_bytes(), third.read_bytes()] == before
    assert [x["brief"][11] for x in world.looks] == ["1", "2"]


def test_at_most_three_calls_at_once(world):
    world.scene("ch1-s001", [cue(n, 4.0 * n, [n + 1]) for n in range(1, 7)])
    world.delay = 0.05
    assert world.timing() == 0
    assert 1 < world.peak <= 3


def test_no_derived_text_reaches_the_console(world, capsys):
    world.scene("ch1-s001", [cue(1, 8.0, [3]), cue(2, 16.0, [5])])
    world.seen = said(1, None) | said(2, 18.0)
    world.rewords = [reword(8.0)]
    assert world.timing() == 0
    out = "".join(capsys.readouterr())
    assert "silent:1" in out
    for text in ("lantern", "lamp", "shows here", "courier", "Ilse", "square"):
        assert text not in out


def test_a_moved_cue_drops_the_over_speech_note_about_its_old_time(world):
    flags = [
        {
            "flag": "cue-over-speech",
            "reasons": ["silent:1 sits at the end of a line", "silent:9 too"],
        }
    ]
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])], flags=flags)
    world.seen = said(1, 10.0)
    assert world.timing() == 0
    assert doc(path)["flags"] == [{"flag": "cue-over-speech", "reasons": ["silent:9 too"]}]


# ---- flags: only what the change overtook ----
def _old_flags():
    names = ("over-cap", "fragment", "cue-sentences", "cue-over-speech")
    return [{"flag": f, "reasons": [f"silent:1 {f}"]} for f in names]


def test_a_moved_cue_keeps_the_notes_about_its_text(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])], flags=_old_flags())
    world.seen = said(1, 10.0)
    assert world.timing() == 0
    assert [f["flag"] for f in doc(path)["flags"]] == ["over-cap", "fragment", "cue-sentences"]


def test_a_cue_reworded_at_the_same_time_keeps_the_note_about_its_time(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])], flags=_old_flags())
    world.seen = said(1, None)
    world.rewords = [reword(8.0)]
    assert world.timing() == 0
    assert [f["flag"] for f in doc(path)["flags"]] == ["cue-over-speech"]


# ---- agreement ----
@pytest.mark.parametrize(
    "seen", [(4.6, 5.1), (5.1, 6.5)], ids=["raw-times-agree", "resulting-times-agree"]
)
def test_two_looks_agree_on_either_the_seen_or_the_resulting_times(world, seen):
    path = world.scene("ch1-s001", [cue(1, 4.0, [2])])  # a line is spoken from 5.0 to 7.0
    world.seen = said(1, *seen)
    assert world.timing() == 0
    assert outcomes(path) == {"silent:1": "moved"} and entry(path, 1)["at"] == 7.0


def test_where_frames_are_further_apart_than_the_limit_one_step_still_agrees(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3, 4, 5, 6, 7, 8])])  # 24 s: a frame each 0.8 s
    world.seen = said(1, 9.5, 10.3)
    assert world.timing() == 0
    assert outcomes(path) == {"silent:1": "moved"} and 10.2 <= entry(path, 1)["at"] <= 10.4


def _agreement(own, later, seen):
    """The limit for a cue in a first shot of `own` seconds, with three shots of `later` seconds after it."""
    starts = [0.0, own, own + later, own + 2 * later]
    pieces = [
        timing.Piece(n, starts[n - 1], own if n == 1 else later, Path("x.mp4"), "s", 1)
        for n in range(1, 5)
    ]
    sc = timing.Scene.__new__(timing.Scene)
    sc.pieces = pieces
    return sc.agreement([1], seen)


def test_the_coarse_frames_of_the_next_shots_never_widen_the_limit():
    # the next shots get a frame each 9 s: looks at 1.1 s and 9.2 s must not count as the same moment
    assert _agreement(4.0, 15.0, [1.1, 9.2]) == pytest.approx(timing.AGREE, abs=1e-5)
    assert _agreement(4.0, 15.0, [9.2, 18.2]) == pytest.approx(timing.AGREE, abs=1e-5)


def test_neighbouring_frames_just_under_the_limit_apart_agree():
    # 16 s of the cue's own shots is a step of 0.593 s; a frame's own length can push neighbours past 0.6 s
    assert _agreement(16.0, 4.0, [1.0, 1.6]) >= 0.592 + timing.FRAME


# ---- frame spacing ----
def _planned(length):
    """Four shots of this length, the cue in the first: shot -> the times taken in it."""
    pieces = [timing.Piece(n, length * (n - 1), length, Path("x.mp4"), "s", 1) for n in range(1, 5)]
    return {p.shot: times for p, times, *_ in timing.plan([1], pieces)}


@pytest.mark.parametrize(("length", "step"), [(8.0, 0.5), (14.0, 0.53), (30.0, 1.12)])
def test_most_frames_go_to_the_cues_own_shots(length, step):
    got = _planned(length)
    own = got.pop(1)
    later = sum(map(len, got.values()))
    assert max(b - a for a, b in itertools.pairwise(own)) <= step + 1e-6
    assert later <= 8 and len(own) + later <= 36
    assert [t[0] for t in got.values()] == [0.12, 0.12, 0.12]


# ---- a look that fails ----
def test_a_look_that_times_out_leaves_that_cue_and_is_asked_again_next_run(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3]), cue(2, 16.0, [5])])
    world.seen = said(1, 10.0) | said(2, 18.0)
    world.hang = {"Cue number 2 shows here."}
    assert world.timing() == 0
    assert outcomes(path) == {"silent:1": "moved", "silent:2": "unresolved"}
    assert [r.split()[0] for r in early(path)] == ["silent:2"]
    assert doc(path)["timing"]["complete"] is False
    world.hang, asked = set(), len(world.looks)
    assert world.timing() == 0
    assert {x["brief"] for x in world.looks[asked:]} == {"Cue number 2 shows here."}
    assert outcomes(path)["silent:2"] == "moved" and not early(path)
    assert doc(path)["timing"]["complete"] is True


def test_a_look_refused_twice_fails_only_its_own_cue(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3]), cue(2, 16.0, [5])])
    world.seen = said(2, 18.0, form="long")
    assert world.timing() == 0
    assert outcomes(path) == {"silent:1": "keep", "silent:2": "unresolved"}
    assert sum(x["brief"] == "Cue number 2 shows here." for x in world.looks) == 2


def test_a_scene_whose_every_look_failed_is_left_unchanged(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3]), cue(2, 16.0, [5])])
    before = path.read_bytes()
    world.hang = {"Cue number 1 shows here.", "Cue number 2 shows here."}
    assert world.timing() == 1
    assert path.read_bytes() == before


def test_a_rewording_that_times_out_leaves_that_cue(world, monkeypatch):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = said(1, None)

    def run(cmd, **kw):
        if "--json-schema" in cmd:
            raise subprocess.TimeoutExpired("claude", 1)
        return world.run(cmd, **kw)

    monkeypatch.setattr(subprocess, "run", run)
    assert world.timing() == 0
    assert outcomes(path) == {"silent:1": "unresolved"}
    assert doc(path)["timing"]["complete"] is False


def test_finished_looks_are_reused_after_the_usage_limit(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = said(1, 10.0)
    world.limit_on = ("Cue number 1 shows here.", 2)
    assert world.timing() == 3
    side = path.parent / "timing-looks.json"
    assert len(json.loads(side.read_text(encoding="utf-8"))["looks"]) == 1
    assert not list(path.parent.glob("*.tmp"))
    world.limit_on = None
    assert world.timing() == 0
    assert len(world.looks) == 3 and outcomes(path) == {"silent:1": "moved"}


def test_a_side_file_that_cannot_be_written_does_not_fail_the_scene(world, monkeypatch):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = said(1, 10.0)
    real = timing._write_atomic

    def write_atomic(p, d):
        if p.name == timing.LOOKS_FILE:
            raise PermissionError("held by another process")
        real(p, d)

    monkeypatch.setattr(timing, "_write_atomic", write_atomic)
    assert world.timing() == 0
    assert outcomes(path) == {"silent:1": "moved"}


# ---- what is sent ----
def test_no_call_carries_the_api_key_or_the_admin_token(world, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "planted-key")
    monkeypatch.setenv("FLEET_ADMIN_TOKEN", "planted-token")
    world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = said(1, None)
    world.rewords = [reword(8.0)]
    assert world.timing() == 0
    assert {k for k, _ in world.envs} == {"look", "reword"}
    for _, env in world.envs:
        assert env is not None and not {"ANTHROPIC_API_KEY", "FLEET_ADMIN_TOKEN"} & set(env)


def test_a_rewording_that_holds_a_run_of_script_words_is_refused(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = said(1, None)
    world.rewords = [reword(8.0, full=f"A lamp stands there. {LINE}")]
    assert world.timing() == 0
    assert entry(path, 1)["brief"] == "Cue number 1 shows here." and len(world.asked) == 3
    assert "script" in world.asked[1]["note"]


def test_script_sentences_are_dropped_from_the_looks_and_descriptions_sent(world):
    world.scene("ch1-s001", [cue(1, 8.0, [3], brief="Ilse waits with a lamp.")])
    bible = doc(world.data / "ch1" / "bible.json")
    bible["entities"][0]["full"] = f"A courier in a red scarf. {LINE}"
    write(world.data / "ch1" / "bible.json", bible)
    described = world.data / "ch1-s001" / "describe" / "003-1.json"
    write(described, {**doc(described), "text": f"Shot 3 holds a lamp. {LINE}"})
    world.seen = {"Ilse waits with a lamp.": [[("short", None)]]}
    world.rewords = [reword(8.0)]
    assert world.timing() == 0
    prompt = world.looks[0]["prompt"]
    assert "red scarf" in prompt and LINE not in prompt
    assert world.asked[0]["payload"]["shots"][0]["description"] == "Shot 3 holds a lamp."


def test_a_persons_look_is_sent_for_a_listed_form_of_their_name(world):
    world.scene("ch1-s001", [cue(1, 8.0, [3], brief="Quickfoot waits with a lamp."),
                             cue(2, 16.0, [5], brief="A quickfooted shape passes by.")])  # fmt: skip
    write(world.data / "ch1" / "names.json", {"chapter": "ch1", "speakers": [
        {"speaker": "Ilse", "box": "Ilse", "forms": ["Quickfoot"], "shown_from": None}]})  # fmt: skip
    assert world.timing() == 0
    prompts = {x["brief"]: x["prompt"] for x in world.looks}
    assert "Quickfoot, the courier with a red scarf" in prompts["Quickfoot waits with a lamp."]
    assert "red scarf" not in prompts["A quickfooted shape passes by."]


def test_a_rewording_whose_long_form_names_what_is_not_on_screen_yet_is_asked_again(world):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    cart = "A cart rolls into view."
    world.seen = said(1, None) | {cart: [[("short", 8.0), ("long", 11.0)]]}
    world.rewords = [reword(8.0, cart, "A cart rolls into view slowly."), reword(8.0)]
    assert world.timing() == 0
    assert entry(path, 1)["brief"] == "A lamp stands by the door." and len(world.asked) == 2


# ---- --scene ----
def test_an_unknown_scene_is_named_and_exits_1(world, capsys):
    world.scene("ch1-s001", [cue(1, 8.0, [3])])
    assert world.timing("--scene", "ch1-s001", "--scene", "ch1-s009") == 1
    assert "ch1-s009 timing: skipped, not in the chapter" in capsys.readouterr().out
    assert world.looks


def test_an_in_engine_scene_asked_for_is_a_printed_skip(world, capsys):
    world.scene("ch1-s001", [cue(1, 8.0, [3])], kind="evt")
    assert world.timing("--scene", "ch1-s001") == 0
    assert "ch1-s001 timing: skipped, not a movie" in capsys.readouterr().out


# ---- the margin after a cut ----
# The game cuts a little after our cut times, so a cue on a cut would freeze the movie on the shot before.
ON_CUTS = [SHOT * n for n in range(8)]


@pytest.fixture
def cuts(world):
    world.starts = ON_CUTS
    return world


@pytest.mark.parametrize(("at", "new"), [(8.0, 8.2), (8.05, 8.2), (8.25, 8.25)])
def test_a_cue_sits_at_least_a_fifth_of_a_second_after_its_shots_cut(world, at, new):
    world.starts = ON_CUTS
    path = world.scene("ch1-s001", [cue(1, at, [3])])
    assert world.timing() == 0
    e = entry(path, 1)
    assert e["at"] == pytest.approx(new) and not early(path)
    if new != at:  # silence_after and after follow, as for any move
        assert e["silence_after"] == pytest.approx(32.0 - new) and e["after"] == "demo_1:1"
        assert outcomes(path) == {"silent:1": "margin"}
    else:
        assert e["silence_after"] == 5.0 and outcomes(path) == {"silent:1": "keep"}
    assert len(world.looks) == 1  # arithmetic only: no call for the margin


@pytest.mark.parametrize(
    ("line", "new"),
    [
        ((8.22, 9.0), 8.17),  # a line starts within 0.05 s of 8.2: just before it
        ((8.17, 9.0), 8.12),  # the new time would be in the line
        ((8.12, 9.0), 9.0),  # no room before the line: the silence after it
    ],
    ids=["near-line", "in-line", "after-line"],
)
def test_a_line_right_after_the_cut_bounds_the_margin(world, line, new):
    world.line, world.starts = line, ON_CUTS
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    assert world.timing() == 0
    assert entry(path, 1)["at"] == pytest.approx(new) and not early(path)


@pytest.mark.parametrize(
    ("line", "cues"),
    [
        ((8.12, 12.5), [cue(1, 8.0, [3])]),  # the line ends past the cue's shots
        ((8.12, 14.0), [cue(1, 8.0, [3, 4])]),  # more than 5 s later
        ((8.12, 9.0), [cue(1, 8.0, [3]), cue(2, 9.5, [3])]),  # less than 1 s before the next cue
    ],
    ids=["past-shots", "long-wait", "next-cue"],
)
def test_a_cue_with_no_room_after_its_cut_stays_and_is_flagged(world, line, cues):
    world.line, world.starts = line, ON_CUTS
    path = world.scene("ch1-s001", cues)
    assert world.timing() == 0
    assert entry(path, 1)["at"] == 8.0 and outcomes(path)["silent:1"] == "unresolved"
    assert [r.split()[0] for r in early(path)] == ["silent:1"]


def test_the_margin_never_takes_a_cue_up_to_the_next_one(world):
    world.starts = ON_CUTS
    path = world.scene("ch1-s001", [cue(1, 8.0, [3]), cue(2, 8.15, [3])])
    assert world.timing() == 0
    assert [entry(path, n)["at"] for n in (1, 2)] == [8.0, 8.2]
    assert [r.split()[0] for r in early(path)] == ["silent:1"]


@pytest.mark.parametrize(
    ("shots", "new"),
    [([3, 4], 8.45), ([3], 8.125)],
    ids=["next-own-shot", "middle"],
)
def test_a_shot_too_short_for_the_margin(world, shots, new):
    world.starts = [0.0, 4.0, 8.0, 8.25, 16.0, 20.0, 24.0, 28.0]  # shot 3 lasts 0.25 s
    path = world.scene("ch1-s001", [cue(1, 8.0, shots)])
    assert world.timing() == 0
    assert entry(path, 1)["at"] == pytest.approx(new) and not early(path)


def test_a_cue_moved_to_just_after_a_cut_gets_the_margin_too(world):
    world.starts = ON_CUTS
    path = world.scene("ch1-s001", [cue(1, 9.0, [3, 4])])
    world.seen = said(1, 12.0)  # the first frame of shot 4 is 0.12 s after its cut
    assert world.timing() == 0
    assert entry(path, 1)["at"] == pytest.approx(12.2) and outcomes(path) == {"silent:1": "moved"}


@pytest.mark.parametrize("line", [(5.0, 7.0), (8.22, 9.0), (8.12, 9.0)])
def test_a_second_run_does_not_move_a_cue_again(world, line):
    world.line, world.starts = line, ON_CUTS
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    assert world.timing() == 0
    first = entry(path, 1)
    assert first["at"] != 8.0
    bare = doc(path)
    del bare["timing"]  # decided again from the file as it now is
    write(path, bare)
    assert world.timing() == 0
    assert entry(path, 1) == first and outcomes(path) == {"silent:1": "keep"}


def test_the_margin_checks_again_the_cut_it_was_pushed_over(world):
    # after the line at 9.0 the margin of the flash shot's cut lands just past the next cut
    world.line, world.starts = (8.12, 9.0), [0.0, 4.0, 8.0, 8.95, 9.1, 20.0, 24.0, 28.0]
    path = world.scene("ch1-s001", [cue(1, 8.0, [3, 4, 5])])
    assert world.timing() == 0
    assert entry(path, 1)["at"] == pytest.approx(9.3) and not early(path)


@pytest.mark.parametrize(
    ("cut", "line", "least"),
    [(8.0004, (5.0, 7.0), 8.2004), (8.0, (8.12, 9.0004), 9.0004)],
    ids=["after-a-cut", "after-a-line"],
)
def test_the_new_time_is_never_rounded_back_over_a_cuts_margin_or_into_a_line(cut, line, least):
    pieces = [
        timing.Piece(1, 0.0, cut, Path(), "x", 1),
        timing.Piece(2, cut, 6.0, Path(), "x", 1),
    ]
    sc = timing.Scene(None, None, "s", {}, None, cut + 6.0, [line], [], pieces, set(), 0, None)
    new = timing.margin(sc, {"id": "silent:1", "at": cut, "shots": [2]}, None)
    assert least <= new < least + 0.0011


@pytest.mark.parametrize(
    ("cut", "lines", "least"),
    [
        (8.0, [(7.5, 8.1504), (8.2004, 9.0)], 8.1504),
        (8.0004, [(8.1505, 9.0)], 8.0004 + timing.LEAST),
    ],
    ids=["into-the-line-before", "under-the-least-after-the-cut"],
)
def test_rounding_away_from_a_line_ahead_keeps_clear_of_what_is_behind(cut, lines, least):
    pieces = [
        timing.Piece(1, 0.0, cut, Path(), "x", 1),
        timing.Piece(2, cut, 6.0, Path(), "x", 1),
    ]
    sc = timing.Scene(None, None, "s", {}, None, cut + 6.0, lines, [], pieces, set(), 0, None)
    new = timing.margin(sc, {"id": "silent:1", "at": cut, "shots": [2]}, None)
    assert least - 1e-6 <= new < least + 0.0011
    assert timing.margin(sc, {"id": "silent:1", "at": new, "shots": [2]}, None) == new


def test_a_time_that_lands_just_before_a_cut_is_not_moved_again():
    # 0.7 + 0.2 is a hair under 0.9, which is as close to the cut at 0.92 as counts for the shot after it
    starts = [0.0, 0.3, 0.4, 0.7, 0.92]
    pieces = [timing.Piece(n, a, z - a, Path(), "x", 1)
              for n, (a, z) in enumerate(zip(starts, [*starts[1:], 1.99], strict=True), 1)]  # fmt: skip
    sc = timing.Scene(None, None, "s", {}, None, 1.99, [(0.3, 0.801)], [], pieces, set(), 0, None)
    own = [2, 3, 4, 5]
    new = timing.margin(sc, {"id": "silent:1", "at": 0.3, "shots": own}, None)
    assert new is not None
    assert timing.margin(sc, {"id": "silent:1", "at": new, "shots": own}, None) == new


def scene_of(starts, end, lines):
    pieces = [timing.Piece(n, a, z - a, Path(), "x", 1)
              for n, (a, z) in enumerate(zip(starts, [*starts[1:], end], strict=True), 1)]  # fmt: skip
    return timing.Scene(None, None, "s", {}, None, end, lines, [], pieces, set(), 0, None)


def test_a_time_rounded_up_into_the_next_shot_gets_that_shots_margin():
    # the line ends at 8.9796; 8.98 is as close to the cut at 9.0 as counts for the shot after it
    sc = scene_of([0.0, 8.0, 9.0], 20.0, [(8.12, 8.9796)])
    new = timing.margin(sc, {"id": "silent:1", "at": 8.0, "shots": [2, 3]}, None)
    assert new == pytest.approx(9.2)
    assert timing.margin(sc, {"id": "silent:1", "at": new, "shots": [2, 3]}, None) == new


@pytest.mark.parametrize(
    ("cut", "lines", "shots", "next_at"),
    [
        (12.9, [(8.12, 12.8796), (13.0, 17.5)], [2, 3], None),  # 9.5 s later
        (9.0, [(8.12, 8.9796)], [2], None),  # past its own shots
        (9.0, [(8.12, 8.9796)], [2, 3], 9.985),  # under 1 s before the next cue
    ],
    ids=["wait", "own-shots", "gap"],
)
def test_the_next_shots_margin_obeys_the_wait_the_shots_and_the_gap(cut, lines, shots, next_at):
    sc = scene_of([0.0, 8.0, cut], 20.0, lines)
    assert timing.margin(sc, {"id": "silent:1", "at": 8.0, "shots": shots}, next_at) is None


def test_a_reworded_cue_is_never_put_back_into_the_line_before_its_slot(world):
    world.line = (8.5, 10.0004)
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = {"Cue number 1 shows here.": [[("short", 9.0), ("short", None)]]}
    world.rewords = [reword(10.001)]
    assert world.timing() == 0
    assert entry(path, 1)["at"] == 10.001
    assert 10.001 in [s["at"] for s in world.asked[0]["payload"]["slots"]]


@pytest.mark.parametrize(("end", "at"), [(10.0004, 10.001), (10.0006, 10.001), (10.0, 10.0)])
def test_a_new_time_is_never_rounded_back_into_the_line_it_was_moved_past(end, at):
    e = {"id": "silent:1", "at": 8.2, "shots": [2]}
    timing._retime(scene_of([0.0, 8.0], 20.0, [(8.5, end)]), e, end)
    assert e["at"] == at


def test_rounding_ahead_of_a_line_keeps_the_room_before_it():
    sc = scene_of([0.0, 8.0], 20.0, [(8.2004, 9.0)])
    new = timing.margin(sc, {"id": "silent:1", "at": 8.0, "shots": [2]}, None)
    assert new == pytest.approx(8.15)  # 8.1504 rounded up would leave under ROOM


@pytest.mark.parametrize(
    "damage",
    [
        [],
        [[True, "x", "soon"]],
        [["yes", "x", 10.0]],
        [[True, "x", -5.0]],
        [[True, "x", float("nan")]],
        [[True, "x", 10**400]],
        [[True, "\ud800", 10.0]],
        5,
    ],
    ids=[
        "empty",
        "time-text",
        "short-text",
        "negative",
        "nan",
        "huge",
        "half-a-character",
        "number",
    ],
)
def test_a_damaged_kept_look_is_asked_again(world, damage):
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = said(1, 10.0)
    before = path.read_bytes()
    assert world.timing() == 0
    done, asked = doc(path), len(world.looks)
    side = path.parent / "timing-looks.json"
    write(side, {"looks": dict.fromkeys(doc(side)["looks"], damage)})
    path.write_bytes(before)
    assert world.timing() == 0
    assert len(world.looks) == 2 * asked and doc(path) == done


@pytest.mark.parametrize(
    ("cut", "cues"),
    [
        (16.0, [cue(1, 8.0, [3, 4])]),  # more than 5 s later
        (12.0, [cue(1, 8.0, [3, 4]), cue(2, 12.21, [4])]),  # less than 1 s before the next cue
    ],
    ids=["long-wait", "next-cue"],
)
def test_a_jump_from_a_short_shot_obeys_the_wait_and_the_gap(world, cut, cues):
    world.starts = [0.0, 4.0, 8.0, 8.25, cut, 20.0, 24.0, 28.0]
    for c in cues:
        c["shots"] = [3, 5] if c["id"] == "silent:1" else [5]
    path = world.scene("ch1-s001", cues)
    assert world.timing() == 0
    assert entry(path, 1)["at"] == pytest.approx(8.125)


@pytest.mark.parametrize(
    ("starts", "line", "at"),
    [
        ([0.0, 4.0, 8.0, 8.15, 16.0, 20.0, 24.0, 28.0], (5.0, 7.0), 8.0),  # the middle of 0.15 s
        ([0.0, 4.0, 8.0, 9.05, 16.0, 20.0, 24.0, 28.0], (8.12, 9.0), 8.0),  # a line ends on a cut
    ],
    ids=["short-shot", "line-end-on-a-cut"],
)
def test_a_time_whose_frames_cross_a_cut_is_flagged(world, starts, line, at):
    world.starts, world.line = starts, line
    path = world.scene("ch1-s001", [cue(1, at, [3, 4] if line[0] > 8 else [3])])
    assert world.timing() == 0
    assert [r.split()[0] for r in early(path)] == ["silent:1"]
    assert outcomes(path) == {"silent:1": "unresolved"} or entry(path, 1)["at"] != at


def layout(rng):
    """Cuts (flash shots too), lines near them and cues, on whole hundredths of a second."""
    starts = [0]
    for _ in range(rng.randint(3, 9)):
        starts.append(starts[-1] + rng.choice([3, 10, 15, 22, 30, 95, 200, 400, 700]))
    end = starts.pop()
    lines, t = [], 0
    while t < end:
        t += rng.choice([1, 4, 30, 150, 400])
        if rng.random() < 0.6:
            t = min((c for c in starts if c >= t), default=t) + rng.choice([-5, 0, 3, 12, 17, 22])
        length = rng.choice([8, 88, 200, 600])
        if t >= 0 and (not lines or t >= lines[-1][1]):
            lines.append((t, t + length))
            t += length
    cues, last = [], -100
    for c in sorted(rng.sample(range(len(starts)), rng.randint(1, len(starts)))):
        at = starts[c] + rng.choice([0, 2, 5, 12, 18, 20, 60])
        if at < end and at - last >= 20 and not any(a <= at < b for a, b in lines):
            own = [c + 1 + k for k in range(rng.randint(1, 4)) if c + 1 + k <= len(starts)]
            cues.append({"id": f"silent:{len(cues)}", "at": at / 100, "shots": own})
            last = at
    pieces = [timing.Piece(n, a / 100, (z - a) / 100, Path(), "x", 1)
              for n, (a, z) in enumerate(zip(starts, [*starts[1:], end], strict=True), 1)]  # fmt: skip
    return pieces, [(a / 100, b / 100) for a, b in lines], end / 100, cues


def rules_hold(sc, at):
    starts = sorted(timing.shot_starts(sc.pieces).values())
    cut = max(c for c in starts if c <= at + timing.SAME)
    end = min((c for c in starts if c > cut), default=sc.end)
    if at - cut >= timing.AFTER - 1e-6:
        return True
    if at - cut >= timing.LEAST - 1e-6 and any(
        a - timing.ROOM - 0.001 <= at < a and a - cut < timing.AFTER + timing.ROOM
        for a, _ in sc.spans
    ):
        return True
    return end - cut < timing.AFTER + timing.BEFORE_END and at >= (cut + end) / 2 - timing.SAME


def finer(rng, pieces, spans):
    """As the segmenter writes them: cuts on whole milliseconds, line times on none. The order stays."""
    starts = [0.0] + [round(p.start + rng.randint(0, 9) / 1000, 3) for p in pieces[1:]]
    end = pieces[-1].start + pieces[-1].length
    pieces = [timing.Piece(n, a, z - a, Path(), "x", 1)
              for n, (a, z) in enumerate(zip(starts, [*starts[1:], end], strict=True), 1)]  # fmt: skip
    edges = [t + rng.uniform(0, 0.0045) + 0.005 * (k % 2 == 0) for s in spans for k, t in enumerate(s)]  # fmt: skip
    lines = []
    for a, b in zip(edges[::2], edges[1::2], strict=True):
        if lines and a - lines[-1][1] < 0.1:  # a gap with just the room for one time
            a = lines[-1][1] + timing.ROOM + rng.uniform(0, 0.0009)
        lines.append((a, b))
    return pieces, lines


@pytest.mark.parametrize("fine", [False, True], ids=["hundredths", "finer"])
def test_the_margin_gives_the_same_answer_twice_over_many_layouts(fine):
    rng = random.Random(145)
    for number in range(4000):
        pieces, spans, end, cues = layout(rng)
        if fine:
            pieces, spans = finer(rng, pieces, spans)
            cues = [
                e for e in cues if not any(a <= e["at"] < b for a, b in spans)
            ]  # as layout does
        sc = timing.Scene(None, None, "s", {}, None, end, spans, [], pieces, set(), 0, None)

        def pass_over(entries, sc=sc):
            next_at, early = None, {}
            for e in reversed(entries):
                row = {"id": e["id"], "outcome": "keep", "from": e["at"], "to": e["at"]}
                timing._after_cut(sc, e, row, next_at)
                early[e["id"]], next_at = bool(row.get("early")), e["at"]
            return [e["at"] for e in entries], early

        entries = [dict(e) for e in cues]
        times, early = pass_over(entries)
        again, still = pass_over(entries)
        assert again == times and still == early, number
        assert all(a < b for a, b in itertools.pairwise(times)), number
        for e in entries:
            assert not any(a + 1e-6 < e["at"] < b - 1e-6 for a, b in spans), (number, e["id"])
            assert early[e["id"]] or rules_hold(sc, e["at"]), (number, e["id"])


def test_the_review_app_knows_this_records_version():
    state = Path(__file__).parents[2] / "review" / "src" / "fleet_review" / "pipeline_state.py"
    if not state.is_file():
        pytest.skip("the review package is not beside the worker")
    found = re.search(r'^TIMING_VERSION = "([^"]+)"', state.read_text("utf-8"), re.MULTILINE)
    assert found is not None and found.group(1) == timing.VERSION


def test_a_record_from_before_the_margin_is_redone(world, capsys):
    path = world.scene("ch1-s001", [cue(1, 8.3, [3])])
    assert world.timing() == 0
    old = doc(path)
    assert old["timing"]["version"] == "timing-v2"
    old["timing"]["version"] = "timing-v1"
    write(path, old)
    capsys.readouterr()
    assert world.timing() == 0
    assert "cached" not in capsys.readouterr().out
    assert doc(path)["timing"]["version"] == "timing-v2"
