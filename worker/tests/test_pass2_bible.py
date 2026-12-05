import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fleet_worker.loop import JobFailed
from fleet_worker.pass2 import bible, cli, config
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


_LONG = "A very long courier description that goes on. " * 6  # 270 chars, over the 200 cap


def test_the_cli_prints_each_problem_message_without_entity_text(tmp_path, monkeypatch, capsys):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    monkeypatch.setattr(cli.llm, "served_digest", lambda c, m: "d" * 64)

    class Reply:
        text = json.dumps(
            {"picks": [{"candidate": "c1", "ref": "c1:1"}], "label": "Ilse", "full": _LONG}
        )

    monkeypatch.setattr(cli.llm, "ask", lambda *a, **k: Reply())
    assert cli.main(_bible_args(tmp_path)) == 1
    err = capsys.readouterr().err
    assert "bible failed: ['cap', 'name', 'no-answer']" in err
    assert "char-01 $.entities[0].full cap: char-01 full is" in err and "the cap is 200" in err
    assert "courier description" not in err and "Ilse" not in err


def _bible_args(tmp_path):
    return [
        "bible", "--data", str(tmp_path / "data"), "--chapter", "ch1",
        "--table", str(tmp_path / "table"), "--model", "m:1", "--no-frames",
    ]  # fmt: skip


def _draft(tmp_path):
    return tmp_path / "data" / "ch1" / "bible.draft.json"


def _fake_llm(monkeypatch, fail_after=None):
    monkeypatch.setattr(cli.llm, "served_digest", lambda c, m: "d" * 64)
    calls = []

    def ask(client, model, version, payload, **k):
        calls.append(1)
        if fail_after is not None and len(calls) > fail_after:
            raise JobFailed("timeout", "over the limit", True)
        picks = [
            {"candidate": c["id"], "ref": c["people"][0]["ref"]} for c in payload["candidates"]
        ]
        label = f"the courier {payload['speaker'][-2:]}"  # labels stay unique
        # distinct per speaker: the same text twice is a copy (speaker_bible.copied)
        full = {
            "01": "A courier in a red scarf.",
            "02": "A tall guard in grey mail and a dented helmet.",
        }
        reply = {"picks": picks, "label": label, "full": full[payload["speaker"][-2:]]}
        return SimpleNamespace(text=json.dumps(reply))

    monkeypatch.setattr(cli.llm, "ask", ask)


def test_the_cli_exits_3_after_writing_a_draft_with_a_skipped_speaker(
    tmp_path, monkeypatch, capsys
):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    _fake_llm(monkeypatch, fail_after=1)
    assert cli.main(_bible_args(tmp_path)) == 3
    doc = json.loads(_draft(tmp_path).read_text("utf-8"))
    assert doc["skipped"] == [{"scene": "ch1-s002", "entity": "char-02", "reason": "timeout"}]
    assert "ch1-s002 char-02: skipped, timeout" in capsys.readouterr().err


def test_the_cli_writes_nothing_and_exits_1_when_no_speaker_answered(tmp_path, monkeypatch, capsys):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    _fake_llm(monkeypatch, fail_after=0)
    assert cli.main(_bible_args(tmp_path)) == 1
    assert not _draft(tmp_path).exists()
    assert "no speaker answered" in capsys.readouterr().err


def test_a_model_that_is_not_served_is_a_clean_exit_1(tmp_path, monkeypatch, capsys):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)

    def digest(c, m):
        raise JobFailed("model_error", "model is not on the server", False)

    monkeypatch.setattr(cli.llm, "served_digest", digest)
    assert cli.main(_bible_args(tmp_path)) == 1
    assert not _draft(tmp_path).exists()
    assert "model failed" in capsys.readouterr().err


def test_the_cli_writes_the_draft_once_with_the_hash_of_its_inputs(tmp_path, monkeypatch):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    monkeypatch.setattr(cli.llm, "served_digest", lambda c, m: "d" * 64)

    _fake_llm(monkeypatch)
    args = ["bible", "--data", str(tmp_path / "data"), "--chapter", "ch1"]
    args += ["--table", str(tmp_path / "table"), "--model", "m:1", "--no-frames"]
    assert cli.main(args) == 0
    doc = json.loads((tmp_path / "data" / "ch1" / "bible.draft.json").read_text("utf-8"))
    assert doc["schema"] == "bible-v1" and doc["model"] == "m:1" and doc["reference"] is None
    assert [e["id"] for e in doc["entities"]] == ["char-01", "char-02"]
    assert len(doc["inputs_sha256"]) == 64
