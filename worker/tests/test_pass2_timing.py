"""fleet-pass2 timing: a movie cue sits where what its brief names is on screen (ADR 0145). Both calls are faked at
subprocess.run; every name, look and text is invented. Scene times are seconds from the scene's start: eight shots of
4 s, one spoken line at 5.0 to 7.0."""

import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fleet_worker.pass2 import cli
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
        self.lock = threading.Lock()
        monkeypatch.setattr(shutil, "which", lambda name: name)
        monkeypatch.setattr(subprocess, "run", self.run)

    # ---- the folder ----
    def scene(self, name, cues, kind="movie", **more):
        start = SCENE_START + 100 * len(self.scenes)
        self.scenes.append({"scene": name, "event": f"demo_{name[-1]}", "kind": kind, "start": start, "end": start + 32.0})  # fmt: skip
        folder = self.data / name
        (folder / "shots").mkdir(parents=True, exist_ok=True)
        rows = ["shot\tpiece\tstart\tlength\tfile\tsha256"]
        for n in range(1, 9):
            shutil.copy(self.clip, folder / "shots" / f"{n}.mp4")
            rows.append(
                f"{n:03d}\t1\t{start + SHOT * (n - 1):.3f}\t{SHOT:.3f}\tshots/{n}.mp4\t{n:064x}"
            )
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
            {"scene": s["scene"], "event": s["event"], "order": 1, "t": s["start"] + NAME_LINE[0],
             "end": s["start"] + NAME_LINE[1], "score": 0.9} for s in self.scenes]})  # fmt: skip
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
        if self.limit_on == brief:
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
    path = world.scene("ch1-s001", [cue(1, 8.0, [3])])
    world.seen = said(1, 8.2)
    assert world.timing() == 0
    assert entry(path, 1)["at"] == 8.0 and entry(path, 1)["silence_after"] == 5.0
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
