import json
from pathlib import Path

import pytest
from fleet_worker.loop import JobFailed
from fleet_worker.pass2 import bible, bundle, cli, config
from pass2_fixtures import make_chapter

GOLDEN = sorted(
    (Path(__file__).parents[2] / "review" / "tests" / "golden" / "pass2v2").glob("bible-*.json")
)


def test_the_golden_files_are_there():
    assert len(GOLDEN) == 5


@pytest.mark.parametrize("path", GOLDEN, ids=lambda p: p.stem)
def test_bible_problems_match_the_golden_file(path):
    c = json.loads(path.read_text(encoding="utf-8"))
    got = bible.bible_problems(
        c["entities"],
        c["guarded"],
        c["script"],
        c["literals"],
        {**config.defaults(), **c["config"]},
    )
    assert sorted((p["path"], p["code"]) for p in got) == sorted(
        (e["path"], e["code"]) for e in c["expect"]
    )


def _chapter(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    return bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table", need_bible=False)


def test_the_payload_gives_refs_dialogue_and_speaker_ids_but_no_bible_names(tmp_path):
    ch = _chapter(tmp_path)
    payload, refs, speakers = bible.scene_payload(ch, tmp_path / "data", "ch1-s002")
    assert speakers == {"spk-01": "Ilse", "spk-02": "Bram"}  # names.json order
    assert refs["2:1"] == 2 and refs["2:place"] == 2
    assert [d["speaker"] for d in payload["dialogue"]] == ["spk-01", "spk-02", "spk-01"]
    assert sorted(payload) == ["dialogue", "refs", "shots", "speakers"]


_NEW = {
    "matches": [],
    "new": [
        {
            "refs": ["2:1"],
            "kind": "character",
            "label": "the courier",
            "full": "A courier in a red scarf.",
            "speaker": "spk-01",
        }
    ],
}


def test_run_bible_rolls_scene_by_scene_and_numbers_ids_in_code(tmp_path):
    ch = _chapter(tmp_path)
    seen = []

    def ask(payload, note):
        seen.append((payload, note))
        return _NEW

    doc = bible.run_bible(ch, tmp_path / "data", ask, "m:1", "d" * 64, config.defaults())
    assert [e["id"] for e in doc["entities"]] == ["char-01"]
    assert doc["entities"][0]["speaker"] == "Ilse" and doc["reference"] is None
    assert seen[0][0]["bible"] == [] and seen[0][1] == ""


def test_a_named_label_gets_one_repair_then_stops_the_run(tmp_path):
    ch = _chapter(tmp_path)
    notes = []

    def ask(payload, note):
        notes.append(note)
        return {
            "matches": [],
            "new": [{**_NEW["new"][0], "label": "Ilse", "full": "A courier.", "speaker": None}],
        }

    with pytest.raises(bible.BibleError) as e:
        bible.run_bible(ch, tmp_path / "data", ask, "m:1", "d" * 64, config.defaults())
    assert len(notes) == 2 and "$.entities[0].label name" in notes[1]
    assert "Ilse" not in notes[1]  # a repair note carries paths and codes, never text
    assert {p["code"] for p in e.value.problems} == {"name"}


def test_a_scene_the_model_fails_is_skipped_and_named_not_fatal(tmp_path):
    ch = _chapter(tmp_path)

    def ask(payload, note):
        raise JobFailed("timeout", "over the limit", True)

    skipped: list[str] = []
    doc = bible.run_bible(
        ch, tmp_path / "data", ask, "m:1", "d" * 64, config.defaults(), skipped=skipped
    )
    assert doc["entities"] == [] and skipped == ["ch1-s002: timeout"]


def test_the_cli_writes_the_draft_once_with_the_hash_of_its_inputs(tmp_path, monkeypatch):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    monkeypatch.setattr(cli.llm, "served_digest", lambda c, m: "d" * 64)

    class Reply:
        text = json.dumps(_NEW)

    monkeypatch.setattr(cli.llm, "ask", lambda *a, **k: Reply())
    args = ["bible", "--data", str(tmp_path / "data"), "--chapter", "ch1"]
    args += ["--table", str(tmp_path / "table"), "--model", "m:1"]
    assert cli.main(args) == 0
    doc = json.loads((tmp_path / "data" / "ch1" / "bible.draft.json").read_text("utf-8"))
    assert doc["schema"] == "bible-v1" and doc["model"] == "m:1" and doc["reference"] is None
    assert [e["id"] for e in doc["entities"]] == ["char-01"]
    assert len(doc["inputs_sha256"]) == 64
