import json
from pathlib import Path
from types import SimpleNamespace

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
            "refs": ["1:1", "2:1", "3:1", "4:1", "5:1"],  # every person ref (bible-v3)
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


def _named(payload=None, note=None):
    return {
        "matches": [],
        "new": [{**_NEW["new"][0], "label": "Ilse", "full": "A courier.", "speaker": None}],
    }


def test_a_named_label_gets_three_repairs_then_the_only_scene_is_lost(tmp_path):
    ch = _chapter(tmp_path)
    notes = []

    def ask(payload, note):
        notes.append(note)
        return _named()

    with pytest.raises(bible.BibleError) as e:
        bible.run_bible(ch, tmp_path / "data", ask, "m:1", "d" * 64, config.defaults())
    assert len(notes) == bible.BIBLE_ATTEMPTS == 4
    assert "$.entities[0].label name" in notes[1] and "Ilse" not in "".join(
        notes
    )  # codes, never text
    assert {p["code"] for p in e.value.problems} == {"no-answer", "name"}
    assert any(p["path"].startswith("ch1-s002 ") for p in e.value.problems)  # says which scene


def test_a_scene_that_stays_invalid_is_skipped_and_the_next_scene_still_counts(
    tmp_path, monkeypatch
):
    ch = _two_scenes(tmp_path, monkeypatch)
    calls = []

    def ask(payload, note):
        calls.append(note)
        return _named() if len(calls) <= bible.BIBLE_ATTEMPTS else _NEW

    doc = bible.run_bible(ch, tmp_path / "data", ask, "m:1", "d" * 64, config.defaults())
    (lost,) = doc["skipped"]
    assert lost["scene"] == "ch1-s002" and lost["reason"] == "invalid" and lost["codes"] == ["name"]
    assert [e["appearances"][0]["scene"] for e in doc["entities"]] == ["ch1-s003"]


def _everyone(payload):
    """A valid answer for whatever part it is asked: every person ref in the courier, new or matched."""
    people = [r for r in payload["refs"] if not r.endswith(":place")]
    if payload["bible"]:
        return {"matches": [{"entity": payload["bible"][0]["id"], "refs": people}], "new": []}
    return {"matches": [], "new": [{**_NEW["new"][0], "refs": people}]}


def test_a_big_scene_is_asked_in_parts_and_a_lost_part_keeps_the_others(tmp_path, monkeypatch):
    ch = _chapter(tmp_path)  # one scene, shots 1-5, one person each
    monkeypatch.setattr(bible, "BIBLE_CHUNK_PEOPLE", 2)
    seen = []

    def ask(payload, note):
        seen.append(sorted(payload["refs"]))
        shots = {s["shot"] for s in payload["shots"]}
        if shots == {3, 4}:  # the middle part always puts a name in the label
            people = [r for r in payload["refs"] if not r.endswith(":place")]
            return {"matches": [], "new": [{**_named()["new"][0], "refs": people}]}
        return _everyone(payload)

    doc = bible.run_bible(ch, tmp_path / "data", ask, "m:1", "d" * 64, config.defaults())
    assert all(sum(not r.endswith(":place") for r in refs) <= 2 for refs in seen)
    assert len(seen) == 1 + bible.BIBLE_ATTEMPTS + 1  # parts [1,2], [3,4] x4, [5]
    (lost,) = doc["skipped"]
    assert lost["shots"] == [3, 4] and lost["codes"] == ["name"] and lost["first_codes"] == ["name"]
    placed = sorted(n for e in doc["entities"] for a in e["appearances"] for n in a["shots"])
    assert placed == [1, 2, 5]


def test_a_repair_succeeding_on_the_last_attempt_keeps_the_scene(tmp_path):
    ch = _chapter(tmp_path)
    calls = []

    def ask(payload, note):
        calls.append(note)
        return _NEW if len(calls) == bible.BIBLE_ATTEMPTS else _named()

    doc = bible.run_bible(ch, tmp_path / "data", ask, "m:1", "d" * 64, config.defaults())
    assert doc["skipped"] == [] and len(doc["entities"]) == 1


_LONG = "A very long courier description that goes on. " * 6  # 270 chars, over the 200 cap


def _too_long(label="the courier"):
    return {"matches": [], "new": [{**_NEW["new"][0], "label": label, "full": _LONG}]}


def test_the_repair_note_tells_the_model_the_cap(tmp_path):
    ch = _chapter(tmp_path)
    notes = []

    def ask(payload, note):
        notes.append(note)
        return _too_long()

    with pytest.raises(bible.BibleError):
        bible.run_bible(ch, tmp_path / "data", ask, "m:1", "d" * 64, config.defaults())
    assert "the cap is 200" in notes[1] and "char-01 full is" in notes[1]
    assert "courier description" not in notes[1]  # the message holds lengths, never text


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


def _two_scenes(tmp_path, monkeypatch):
    """The fixture chapter plus a second scene ch1-s003 that reuses s002's payload."""
    ch = _chapter(tmp_path)
    ch.scenes.append({"scene": "ch1-s003", "event": "demo_002", "start": 100.0, "end": 115.0})
    real = bible.scene_payload
    monkeypatch.setattr(bible, "scene_payload", lambda c, d, scene: real(c, d, "ch1-s002"))
    monkeypatch.setattr(bundle, "load_chapter", lambda *a, **k: ch)
    return ch


def _failing_after(n, retryable=True):
    calls = []

    def ask(payload, note):
        calls.append(note)
        if len(calls) > n:
            raise JobFailed("timeout", "over the limit", retryable)
        return _NEW

    return ask


def test_a_retryable_failure_skips_the_scene_and_the_draft_records_it(tmp_path, monkeypatch):
    ch = _two_scenes(tmp_path, monkeypatch)
    doc = bible.run_bible(
        ch, tmp_path / "data", _failing_after(1), "m:1", "d" * 64, config.defaults()
    )
    assert doc["skipped"] == [{"scene": "ch1-s003", "reason": "timeout"}]
    assert [e["id"] for e in doc["entities"]] == ["char-01"]


def test_a_scene_over_the_context_budget_is_skipped_as_too_long_without_a_model_call(
    tmp_path, monkeypatch
):
    ch = _two_scenes(tmp_path, monkeypatch)
    small = {**config.OPTIONS[bible.ROLLING_VERSION], "num_ctx": 300, "num_predict": 100}
    monkeypatch.setitem(config.OPTIONS, bible.ROLLING_VERSION, small)
    calls = []
    skipped = []
    real = bundle.estimate

    def estimate(version, payload, note=""):
        out = real(version, payload, note)
        if out[0] is False:
            skipped.append(out)
        return out

    monkeypatch.setattr(bible, "estimate", estimate)
    with pytest.raises(bible.BibleError) as e:  # every scene too long: nothing answered
        bible.run_bible(
            ch,
            tmp_path / "data",
            lambda p, n: calls.append(n) or _NEW,
            "m:1",
            "d" * 64,
            config.defaults(),
        )
    assert calls == [] and {p["code"] for p in e.value.problems} == {"no-answer"}
    assert len(skipped) == len(ch.scenes) and all(s[1] > s[2] == 200 for s in skipped)


def test_a_too_long_scene_is_recorded_with_numbers_when_another_scene_answers(
    tmp_path, monkeypatch
):
    ch = _two_scenes(tmp_path, monkeypatch)
    real = bundle.estimate
    monkeypatch.setattr(
        bible,
        "estimate",
        lambda v, p, n="": (False, 9000, 8000) if len(p["bible"]) else real(v, p, n),
    )
    doc = bible.run_bible(
        ch, tmp_path / "data", lambda p, n: _NEW, "m:1", "d" * 64, config.defaults()
    )
    assert doc["skipped"] == [
        {"scene": "ch1-s003", "reason": "too_long", "tokens": 9000, "budget": 8000}
    ]


def test_a_scene_that_fits_the_budget_calls_the_model(tmp_path):
    ch = _chapter(tmp_path)
    calls = []
    bible.run_bible(
        ch,
        tmp_path / "data",
        lambda p, n: calls.append(n) or _NEW,
        "m:1",
        "d" * 64,
        config.defaults(),
    )
    assert len(calls) == 1


def test_the_bible_context_fits_the_longest_chapter_1_scene(tmp_path):
    # ch1-s007 needs ~15,500 prompt tokens plus num_predict
    o = config.OPTIONS[bible.ROLLING_VERSION]
    assert o["num_ctx"] == 24576 and o["num_ctx"] - o["num_predict"] > 15500
    assert config.OPTIONS["bible-v1"]["num_ctx"] == 8192


def test_no_failure_gives_an_empty_skipped_list(tmp_path):
    ch = _chapter(tmp_path)
    doc = bible.run_bible(
        ch, tmp_path / "data", lambda p, n: _NEW, "m:1", "d" * 64, config.defaults()
    )
    assert doc["skipped"] == []


def test_a_non_retryable_failure_stops_the_run(tmp_path, monkeypatch):
    ch = _two_scenes(tmp_path, monkeypatch)
    with pytest.raises(JobFailed):
        bible.run_bible(
            ch,
            tmp_path / "data",
            _failing_after(1, retryable=False),
            "m:1",
            "d" * 64,
            config.defaults(),
        )


def test_every_scene_failing_is_a_bible_error_not_an_empty_draft(tmp_path):
    ch = _chapter(tmp_path)
    with pytest.raises(bible.BibleError) as e:
        bible.run_bible(
            ch, tmp_path / "data", _failing_after(0), "m:1", "d" * 64, config.defaults()
        )
    assert {p["code"] for p in e.value.problems} == {"no-answer"}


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
