"""fleet-pass2 bible --seen --movies: who is on screen in a movie scene, matched from the shot descriptions by Claude
(ADR 0112). The call is faked; every name, look and description is invented."""

import hashlib
import json
import shutil

import pytest
from fleet_worker.loop import JobFailed
from fleet_worker.pass2 import claude_writer, cli, movie_seen
from pass2_fixtures import make_chapter, write

RED = "A courier in a red scarf."
TEXTS = {
    1: "A courier in a red scarf runs.",
    2: "An empty square.",
    3: "The courier stops by a guard.",
}


def _draft(*entities):
    return {"schema": "bible-v1", "chapter": "ch1", "entities": list(entities)}


def _entity(id_="char-01", full=RED, speaker="Ilse", kind="character", **more):
    return {"id": id_, "kind": kind, "label": f"label {id_}", "full": full, "speaker": speaker,
            "appearances": [], "first": None, **more}  # fmt: skip


@pytest.fixture
def chapter(tmp_path):
    """The fixture chapter with a movie scene of three described shots before its in-engine one, and a draft."""
    data, table = tmp_path / "data", tmp_path / "table"
    make_chapter(data, table, bible=False)
    ch = data / "ch1"
    borders = json.loads((ch / "borders.confirmed.json").read_text(encoding="utf-8"))
    borders["scenes"].insert(0, {"scene": "ch1-s001", "event": "demo_001", "kind": "movie", "start": 80.0, "end": 90.0})  # fmt: skip
    write(ch / "borders.confirmed.json", borders)
    obs = json.loads((data / "ch1-s002" / "pass1" / "001-1.json").read_text(encoding="utf-8"))
    sd = data / "ch1-s001"
    sd.mkdir(parents=True)
    (sd / "manifest.tsv").write_text("shot\tpiece\tstart\tlength\tfile\tsha256\n" + "".join(
        f"{n:03d}\t1\t{77 + 3 * n:.3f}\t3.000\tshots/{n:064x}.mp4\t{n:064x}\n" for n in TEXTS), encoding="utf-8")  # fmt: skip
    for n, text in TEXTS.items():
        write(sd / "pass1" / f"{n:03d}-1.json", obs)
        write(sd / "describe" / f"{n:03d}-1.json", {"version": "describe-v1", "input_sha256": f"{n:064x}", "text": text})  # fmt: skip
    write(
        ch / "bible.draft.json",
        _draft(_entity(), _entity("char-02", "A guard in grey mail.", "Bram")),
    )
    return tmp_path


@pytest.fixture
def claude(monkeypatch):
    """The payloads sent; `.answers` holds what each call gives back, the last one for good."""

    class Fake(list):
        def __call__(self, version, payload, note="", timeout=0):
            self.append((version, payload))
            got = self.answers[min(len(self), len(self.answers)) - 1]
            if isinstance(got, Exception):
                raise got
            return claude_writer.Reply(got, 1.0, 100, "claude-sonnet")

    fake = Fake()
    fake.answers = [{"people": [{"id": "char-01", "shots": [1, 3], "sure": True}]}]
    monkeypatch.setattr(claude_writer, "ask", fake)
    return fake


def _run(tmp_path, *more):
    return cli.main(["bible", "--data", str(tmp_path / "data"), "--chapter", "ch1", "--table",
                     str(tmp_path / "table"), "--seen", "--movies", *more])  # fmt: skip


def _seen(tmp_path):
    return json.loads((tmp_path / "data" / "ch1" / "bible.seen.json").read_text(encoding="utf-8"))


def test_a_movie_scene_gets_suggestions_beside_the_untouched_draft(chapter, claude):
    path = chapter / "data" / "ch1" / "bible.draft.json"
    before = path.read_bytes()
    assert _run(chapter) == 0
    doc = _seen(chapter)
    assert doc["schema"] == "bible-seen-v1"
    assert doc["draft_sha256"] == hashlib.sha256(before).hexdigest()
    assert doc["suggestions"] == {
        "char-01": [{"scene": "ch1-s001", "shots": [1, 3], "level": "likely"}]
    }
    assert path.read_bytes() == before


def test_one_call_per_movie_with_the_looks_and_descriptions_and_no_names(chapter, claude):
    _run(chapter)
    ((version, payload),) = claude  # the in-engine scene is never asked about
    assert version == "seen-v1"
    assert payload == {
        "people": [{"id": "char-01", "label": "label char-01", "looks": RED},
                   {"id": "char-02", "label": "label char-02", "looks": "A guard in grey mail."}],
        "shots": [{"shot": n, "description": t} for n, t in TEXTS.items()],
    }  # fmt: skip
    assert "Ilse" not in json.dumps(payload)


def test_an_unsure_match_is_only_possible(chapter, claude):
    claude.answers = [{"people": [{"id": "char-02", "shots": [3], "sure": False}]}]
    _run(chapter)
    assert _seen(chapter)["suggestions"]["char-02"][0]["level"] == "possible"


def test_what_the_model_made_up_is_left_out(chapter, claude):
    claude.answers = [{"people": [
        {"id": "char-99", "shots": [1], "sure": True}, {"id": "char-02", "shots": [9], "sure": True},
        {"id": "char-01", "shots": [3, 1, 3, 44, True], "sure": True}, "x", {"id": "char-02"}]}]  # fmt: skip
    _run(chapter)
    assert _seen(chapter)["suggestions"] == {"char-01": [{"scene": "ch1-s001", "shots": [1, 3], "level": "likely"}]}  # fmt: skip


def test_the_same_person_twice_is_one_suggestion(chapter, claude):
    claude.answers = [{"people": [{"id": "char-01", "shots": [1], "sure": False},
                                  {"id": "char-01", "shots": [3], "sure": True}]}]  # fmt: skip
    _run(chapter)
    assert _seen(chapter)["suggestions"]["char-01"] == [{"scene": "ch1-s001", "shots": [1, 3], "level": "likely"}]  # fmt: skip


def test_a_rerun_asks_nothing_until_a_look_or_a_description_changes(chapter, claude):
    _run(chapter)
    _run(chapter)
    assert len(claude) == 1 and _seen(chapter)["suggestions"]
    write(chapter / "data" / "ch1-s001" / "describe" / "002-1.json",
          {"version": "describe-v1", "input_sha256": f"{2:064x}", "text": "A full square."})  # fmt: skip
    _run(chapter)
    assert len(claude) == 2


def test_the_confirmed_cast_s_looks_are_used_when_made_from_this_draft(chapter, claude):
    folder = chapter / "data" / "ch1"
    sha = hashlib.sha256((folder / "bible.draft.json").read_bytes()).hexdigest()
    reviewed = _entity(full="A courier in a blue scarf.")
    write(folder / "bible.json", {**_draft(reviewed), "draft_sha256": sha})
    _run(chapter)
    assert [p["looks"] for p in claude[0][1]["people"]] == ["A courier in a blue scarf."]
    write(folder / "bible.json", {**_draft(reviewed), "draft_sha256": "0" * 64})
    _run(chapter)
    assert [p["looks"] for p in claude[1][1]["people"]] == [RED, "A guard in grey mail."]


def test_places_and_cards_without_a_look_are_not_asked_about(chapter, claude):
    write(chapter / "data" / "ch1" / "bible.draft.json",
          _draft(_entity(), _entity("place-01", "A square.", None, "place"), _entity("char-03", "")))  # fmt: skip
    _run(chapter)
    assert [p["id"] for p in claude[0][1]["people"]] == ["char-01"]


def test_no_game_line_leaves_in_a_description(chapter, claude):
    quoted = 'A courier waits. A subtitle reads "Morning came late to the square." They nod.'
    write(chapter / "data" / "ch1-s001" / "describe" / "001-1.json",
          {"version": "describe-v1", "input_sha256": f"{1:064x}", "text": quoted})  # fmt: skip
    _run(chapter)
    assert "Morning came" not in json.dumps(claude[0][1])
    assert claude[0][1]["shots"][0]["description"].startswith("A courier waits.")


def test_a_failed_call_is_tried_twice_then_named_and_the_rest_is_kept(chapter, claude, capsys):
    claude.answers = [JobFailed("model_error", "claude exit 1", True)]
    assert _run(chapter) == 3
    assert len(claude) == 2
    assert "ch1-s001: failed: model_error" in capsys.readouterr().out.splitlines()
    assert _seen(chapter)["suggestions"] == {}


def test_a_failed_rerun_keeps_what_the_scene_had(chapter, claude):
    _run(chapter)
    write(chapter / "data" / "ch1-s001" / "describe" / "002-1.json",
          {"version": "describe-v1", "input_sha256": f"{2:064x}", "text": "A full square."})  # fmt: skip
    claude.answers = [JobFailed("timeout", "x", True)]
    assert _run(chapter) == 3
    assert "char-01" in _seen(chapter)["suggestions"]
    claude.answers = [{"people": []}]  # and it is asked again next time
    assert _run(chapter) == 0
    assert _seen(chapter)["suggestions"] == {}


def test_the_usage_limit_stops_without_a_second_try(chapter, claude, capsys):
    claude.answers = [claude_writer.Limit("usage limit")]
    assert _run(chapter) == 3
    assert len(claude) == 1
    assert "ch1-s001: failed: Claude's usage limit" in capsys.readouterr().out


def _second_movie(chapter):
    data = chapter / "data"
    shutil.copytree(data / "ch1-s001", data / "ch1-s003")
    path = data / "ch1" / "borders.confirmed.json"
    borders = json.loads(path.read_text(encoding="utf-8"))
    borders["scenes"].append({"scene": "ch1-s003", "event": "demo_003", "kind": "movie", "start": 120.0, "end": 130.0})  # fmt: skip
    write(path, borders)


@pytest.mark.parametrize(
    ("error", "why"),
    [(claude_writer.Limit("usage limit"), "Claude's usage limit"),
     (JobFailed("timeout", "claude call timed out", True), "Claude did not answer in time")],
)  # fmt: skip
def test_a_limit_or_a_timeout_names_the_movies_behind_it_without_asking(chapter, claude, capsys, error, why):  # fmt: skip
    _second_movie(chapter)
    claude.answers = [error]
    assert _run(chapter) == 3
    assert len(claude) == 1
    out = capsys.readouterr().out
    assert f"ch1-s001: failed: {why}" in out and f"ch1-s003: failed: {why}" in out


@pytest.mark.parametrize("error", [PermissionError("no"), KeyboardInterrupt()])
def test_an_answer_is_kept_whatever_stops_the_next_movie(chapter, claude, error):
    _second_movie(chapter)
    first = claude.answers[0]

    def ask(version, payload, note="", timeout=0):
        claude.append((version, payload))
        if len(claude) > 1:
            raise error
        return claude_writer.Reply(first, 1.0, 100, "claude-sonnet")

    with pytest.MonkeyPatch.context() as m:
        m.setattr(claude_writer, "ask", ask)
        if isinstance(error, OSError):
            assert _run(chapter) == 3
        else:
            with pytest.raises(KeyboardInterrupt):
                _run(chapter)
    assert [r["scene"] for r in _seen(chapter)["suggestions"]["char-01"]] == ["ch1-s001"]


def test_losing_the_descriptions_keeps_what_the_scene_had(chapter, claude):
    _run(chapter)
    shutil.rmtree(chapter / "data" / "ch1-s001" / "describe")
    assert _run(chapter) == 3
    assert "char-01" in _seen(chapter)["suggestions"]


def test_a_changed_look_asks_about_that_person_only(chapter, claude):
    _run(chapter)
    write(chapter / "data" / "ch1" / "bible.json", {
        **_draft(_entity(label="renamed"), _entity("char-02", "A guard in black mail.", "Bram")),
        "draft_sha256": _seen(chapter)["draft_sha256"]})  # fmt: skip
    claude.answers = [{"people": [{"id": "char-02", "shots": [3], "sure": True}]}]
    _run(chapter)
    assert [p["id"] for p in claude[1][1]["people"]] == [
        "char-02"
    ]  # a new label alone asks nothing
    got = _seen(chapter)["suggestions"]
    assert got["char-01"][0]["shots"] == [1, 3] and got["char-02"][0]["shots"] == [3]


def test_a_game_line_split_by_a_line_break_does_not_leave(chapter, claude):
    write(chapter / "data" / "ch1-s001" / "describe" / "001-1.json",
          {"version": "describe-v1", "input_sha256": f"{1:064x}",
           "text": "A courier waits. Text reads Morning came late\nto the square."})  # fmt: skip
    _run(chapter)
    assert claude[0][1]["shots"][0]["description"] == "A courier waits."


def test_a_partly_described_movie_is_asked_about_and_named(chapter, claude, capsys):
    (chapter / "data" / "ch1-s001" / "describe" / "002-1.json").unlink()
    assert _run(chapter) == 3
    assert len(claude) == 1 and "char-01" in _seen(chapter)["suggestions"]
    assert "ch1-s001: skipped: 1 of its shots, which have no description" in capsys.readouterr().out


EVENT = {"scene": "ch1-s002", "shots": [4], "level": "likely"}


def test_without_event_files_the_in_engine_suggestions_stay(chapter, claude):
    _run(chapter)
    path = chapter / "data" / "ch1" / "bible.seen.json"
    doc = _seen(chapter)
    doc["suggestions"]["char-02"] = [EVENT]
    write(path, doc)
    assert _run(chapter) == 0
    assert _seen(chapter)["suggestions"] == {
        "char-01": [{"scene": "ch1-s001", "shots": [1, 3], "level": "likely"}], "char-02": [EVENT]}  # fmt: skip


SOUND = {"shots": "h", "looks": {}, "people": {}}


@pytest.mark.parametrize("bad", [
    None, "x", {}, {"shots": "h"}, {**SOUND, "people": []}, {**SOUND, "people": {"char-01": None}},
    {**SOUND, "people": {"char-01": {"shots": ["a"], "level": "likely", "scene": "ch1-s002"}}},
])  # fmt: skip
@pytest.mark.parametrize("movies", [True, False])
def test_a_damaged_file_never_crashes(chapter, claude, bad, movies):
    _run(chapter)
    if bad and "looks" in bad:  # only the people are damaged: still asked again
        bad = {**_seen(chapter)["movies"]["ch1-s001"], "people": bad["people"]}
    path = chapter / "data" / "ch1" / "bible.seen.json"
    write(path, {**_seen(chapter), "suggestions": {"char-01": [None, {"scene": 3}]}, "movies": {"ch1-s001": bad}})  # fmt: skip
    (chapter / "evt").mkdir()
    more = ["--movies"] if movies else []
    args = ["bible", "--data", str(chapter / "data"), "--chapter", "ch1", "--table", str(chapter / "table"),
            "--seen", "--evt-dir", str(chapter / "evt"), *more]  # fmt: skip
    assert cli.main(args) == 0
    assert bool(_seen(chapter)["suggestions"]) is movies


def test_a_movie_with_no_descriptions_is_named_and_not_sent(chapter, claude, capsys):
    for n in TEXTS:
        (chapter / "data" / "ch1-s001" / "describe" / f"{n:03d}-1.json").unlink()
    assert _run(chapter) == 3
    assert not claude
    assert "ch1-s001: skipped: no shot descriptions" in capsys.readouterr().out


def test_plain_seen_keeps_the_movie_suggestions_of_this_draft_and_asks_nothing(chapter, claude):
    _run(chapter)
    (chapter / "evt").mkdir()
    args = ["bible", "--data", str(chapter / "data"), "--chapter", "ch1", "--table", str(chapter / "table"),
            "--seen", "--evt-dir", str(chapter / "evt")]  # fmt: skip
    assert cli.main(args) == 0
    assert len(claude) == 1 and "char-01" in _seen(chapter)["suggestions"]
    write(chapter / "data" / "ch1" / "bible.draft.json", _draft(_entity(full="Another look.")))
    assert cli.main(args) == 0  # another draft: its ids may be other people
    assert _seen(chapter)["suggestions"] == {}


def test_movies_goes_only_with_seen(tmp_path, capsys):
    with pytest.raises(SystemExit):
        cli.main(["bible", "--data", str(tmp_path), "--chapter", "ch1", "--table", str(tmp_path), "--movies"])  # fmt: skip
    assert "--movies goes with --seen" in capsys.readouterr().err


def test_event_and_movie_suggestions_join_in_chapter_order():
    evt = {"char-01": [{"scene": "ch1-s002", "shots": [4], "level": "likely"}]}
    movies = {"ch1-s001": {"key": "k", "people": {"char-01": {"shots": [1], "level": "possible"}}}}
    got = movie_seen.joined(evt, movies, ["ch1-s001", "ch1-s002"])
    assert [s["scene"] for s in got["char-01"]] == ["ch1-s001", "ch1-s002"]


def _edit(chapter, change):
    doc = _seen(chapter)
    change(doc)
    write(chapter / "data" / "ch1" / "bible.seen.json", doc)


@pytest.mark.parametrize("movies", [True, False])
def test_a_missing_event_file_keeps_the_scene_s_suggestions(chapter, claude, movies):
    _run(chapter)
    _edit(chapter, lambda d: d["suggestions"].update({"char-02": [EVENT]}))
    (chapter / "evt").mkdir()
    args = ["bible", "--data", str(chapter / "data"), "--chapter", "ch1", "--table", str(chapter / "table"),
            "--seen", "--evt-dir", str(chapter / "evt")]  # fmt: skip
    for _ in range(2):  # and never twice
        assert cli.main(args + ["--movies"] * movies) == 0
        assert _seen(chapter)["suggestions"]["char-02"] == [EVENT]
        assert len(_seen(chapter)["suggestions"]["char-01"]) == 1


def test_losing_one_description_keeps_the_fuller_answer(chapter, claude):
    _run(chapter)
    (chapter / "data" / "ch1-s001" / "describe" / "003-1.json").unlink()
    assert _run(chapter) == 3
    assert len(claude) == 1
    assert _seen(chapter)["suggestions"]["char-01"][0]["shots"] == [1, 3]


def test_a_cast_with_no_looks_leaves_every_movie_out(chapter, claude, capsys):
    write(chapter / "data" / "ch1" / "bible.draft.json", _draft(_entity(full="")))
    assert _run(chapter) == 3
    assert not claude and "movies" not in _seen(chapter)
    assert "ch1-s001: skipped: no character has a look to match" in capsys.readouterr().out


def test_one_damaged_person_is_asked_about_alone(chapter, claude):
    write(chapter / "data" / "ch1" / "bible.draft.json",
          _draft(_entity(), _entity("char-02", "A guard in black mail.", "Bram")))  # fmt: skip
    _run(chapter)
    bad = {"shots": [0, 1], "level": "likely"}
    _edit(chapter, lambda d: d["movies"]["ch1-s001"]["people"].update({"char-02": bad}))
    claude.answers = [{"people": []}]
    _run(chapter)
    assert [p["id"] for p in claude[1][1]["people"]] == ["char-02"]
    assert _seen(chapter)["suggestions"]["char-01"][0]["shots"] == [1, 3]


def test_a_damaged_movie_answer_keeps_its_rows_until_it_is_asked_again(chapter, claude):
    _run(chapter)
    had = _seen(chapter)["suggestions"]
    _edit(chapter, lambda d: d["movies"].update({"ch1-s001": "x"}))
    claude.answers = [claude_writer.Limit("usage limit")]
    assert _run(chapter) == 3
    assert _seen(chapter)["suggestions"] == had


def test_text_that_cannot_be_written_is_dropped(chapter, claude):
    _run(chapter)
    path = chapter / "data" / "ch1" / "bible.seen.json"
    doc = _seen(chapter)
    person = doc["movies"]["ch1-s001"]["people"]["char-01"]
    doc["movies"]["ch1-s001"]["people"]["\ud800"] = person
    doc["suggestions"]["\ud800"] = [EVENT]
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert _run(chapter) == 0
    assert list(_seen(chapter)["suggestions"]) == ["char-01"]


def test_an_odd_id_in_the_answer_or_the_cast_is_ignored(chapter, claude):
    odd = _entity("char-02")
    del odd["id"]
    write(chapter / "data" / "ch1" / "bible.json",
          {**_draft(_entity(), odd), "draft_sha256": hashlib.sha256(
              (chapter / "data" / "ch1" / "bible.draft.json").read_bytes()).hexdigest()})  # fmt: skip
    claude.answers = [{"people": [{"id": ["a"], "shots": [1], "sure": True}]}]
    assert _run(chapter) == 0
    assert _seen(chapter)["suggestions"] == {}


def test_a_scene_that_is_no_longer_a_movie_is_not_added_twice(chapter, claude):
    _run(chapter)
    path = chapter / "data" / "ch1" / "borders.confirmed.json"
    borders = json.loads(path.read_text(encoding="utf-8"))
    next(s for s in borders["scenes"] if s["scene"] == "ch1-s001")["kind"] = "evt"
    write(path, borders)
    for _ in range(2):
        _run(chapter)
        assert len(_seen(chapter)["suggestions"]["char-01"]) == 1
    assert "movies" not in _seen(chapter)
