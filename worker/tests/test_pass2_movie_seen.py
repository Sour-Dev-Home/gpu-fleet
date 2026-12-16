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
        def __call__(self, version, payload, note=""):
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
    claude.answers = [JobFailed("timeout", "claude call timed out", True)]
    assert _run(chapter) == 3
    assert len(claude) == 2
    assert "ch1-s001: failed: timeout" in capsys.readouterr().out.splitlines()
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


def test_the_usage_limit_names_the_movies_behind_it_without_asking(chapter, claude, capsys):
    data = chapter / "data"
    shutil.copytree(data / "ch1-s001", data / "ch1-s003")
    path = data / "ch1" / "borders.confirmed.json"
    borders = json.loads(path.read_text(encoding="utf-8"))
    borders["scenes"].append({"scene": "ch1-s003", "event": "demo_003", "kind": "movie", "start": 120.0, "end": 130.0})  # fmt: skip
    write(path, borders)
    claude.answers = [claude_writer.Limit("usage limit")]
    assert _run(chapter) == 3
    assert len(claude) == 1
    assert "ch1-s003: failed: Claude's usage limit" in capsys.readouterr().out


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
