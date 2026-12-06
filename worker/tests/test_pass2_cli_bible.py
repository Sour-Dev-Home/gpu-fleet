"""fleet-pass2 bible: the answers file, --lore and --evt-dir (ADR 0072 amendment, ADR 0076). No model: ask is faked."""

import json

import pytest
from evt_fixtures import EXTRA, PERSON, build_evt, camera, cmd, place
from fleet_worker.pass2 import cli, llm
from pass2_fixtures import make_chapter


def _args(tmp_path, *more):
    return ["bible", "--data", str(tmp_path / "data"), "--chapter", "ch1", "--table", str(tmp_path / "table"),
            "--model", "m:1", "--no-frames", *more]  # fmt: skip


@pytest.fixture
def seen(tmp_path, monkeypatch):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    sent = []

    def ask(_client, _model, version, payload, *, note="", **_k):
        sent.append((version, payload))
        n = payload["speaker"][-2:]
        picks = [{"candidate": c["id"], "ref": c["people"][0]["ref"] if c["people"] else None}
                 for c in payload["candidates"]]  # fmt: skip
        full = {
            "01": "A courier in a red scarf.",
            "02": "A tall guard in grey mail and a dented helmet.",
        }[n]
        return llm.Reply(
            json.dumps({"picks": picks, "label": f"the courier {n}", "full": full}), 0.0, 1, "stop"
        )

    monkeypatch.setattr(cli.llm, "served_digest", lambda *_: "d" * 64)
    monkeypatch.setattr(cli.llm, "ask", ask)
    return sent


def test_the_run_writes_every_speakers_answer_beside_the_draft(tmp_path, seen):
    assert cli.main(_args(tmp_path)) == 0
    out = tmp_path / "data" / "ch1"
    answers = json.loads((out / "bible.answers.json").read_text(encoding="utf-8"))
    assert answers["schema"] == "bible-answers-v1" and answers["prompt_version"] == "bible-sf4"
    assert answers["model"] == "m:1" and answers["chapter"] == "ch1"
    assert sorted(answers["answers"]) == ["char-01", "char-02"]
    assert answers["answers"]["char-01"]["answer"]["label"] == "the courier 01"
    assert answers["answers"]["char-01"]["attempts"] == [[]]
    assert (out / "bible.draft.json").is_file()


def test_lore_is_read_at_runtime_and_reaches_the_model_without_names(tmp_path, seen):
    lore = tmp_path / "lore.json"
    lore.write_text(json.dumps({"groups": [{"id": "g1", "name": "Zorbs", "looks": "small", "misread": [],
                                            "lookalike": True}]}), encoding="utf-8")  # fmt: skip
    assert cli.main(_args(tmp_path, "--lore", str(lore))) == 0
    assert seen and all(p["glossary"] == [{"id": "g1", "looks": "small", "misread": [], "lookalike": True}]
                        for _, p in seen)  # fmt: skip
    assert "Zorbs" not in str(seen)


def test_no_lore_option_means_no_glossary(tmp_path, seen):
    assert cli.main(_args(tmp_path)) == 0
    assert all("glossary" not in p for _, p in seen)


def test_a_bad_lore_file_stops_before_any_call(tmp_path, seen, capsys):
    lore = tmp_path / "lore.json"
    lore.write_text("[]", encoding="utf-8")
    assert cli.main(_args(tmp_path, "--lore", str(lore))) == 1
    assert "lore" in capsys.readouterr().err and seen == []


def _evt_dir(tmp_path):
    """A folder as the extractor leaves it: the event file in nested folders, upper-case extension."""
    objects = [(1, PERSON, 7), (2, PERSON, 8), (3, EXTRA, 5)]
    commands = [cmd("MSD_", 0, 1, place(0, 0, 0)), cmd("MSD_", 0, 2, place(300, 0, 0)),
                cmd("Msg_", 60), cmd("Msg_", 330), cmd("CSD_", 60, data=camera((0, 100, 500))),
                cmd("CSD_", 270, data=camera((300, 100, 500)))]  # fmt: skip
    folder = tmp_path / "extracted" / "COMMON" / "event" / "chapter01"
    folder.mkdir(parents=True)
    (folder / "demo_002.EVT").write_bytes(build_evt(objects, commands))
    return tmp_path / "extracted"


def test_evt_dir_finds_each_evt_scenes_file_and_adds_staging(tmp_path, seen):
    assert cli.main(_args(tmp_path, "--evt-dir", str(_evt_dir(tmp_path)))) == 0
    first = seen[0][1]["candidates"][0]["staging"]
    assert first["on_stage"] == ["spk-01", "spk-02"] and first["likely"] == ["spk-01"]


def test_a_scene_whose_evt_is_not_in_the_folder_is_unchanged(tmp_path, seen):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert cli.main(_args(tmp_path, "--evt-dir", str(empty))) == 0
    assert all("staging" not in c for _, p in seen for c in p["candidates"])


def test_a_rerun_refuses_to_overwrite_the_draft_without_replace(tmp_path, seen, capsys):
    # final review I3: a new draft orphans every review edit and click made on the old one
    assert cli.main(_args(tmp_path)) == 0
    draft = tmp_path / "data" / "ch1" / "bible.draft.json"
    before, calls = draft.read_bytes(), len(seen)
    capsys.readouterr()
    assert cli.main(_args(tmp_path)) == 2
    err = capsys.readouterr().err
    assert "--replace" in err and "edit" in err and "click" in err
    assert draft.read_bytes() == before and len(seen) == calls  # nothing asked, nothing written


def test_replace_keeps_the_old_draft_under_its_hash(tmp_path, seen):
    import hashlib

    assert cli.main(_args(tmp_path)) == 0
    folder = tmp_path / "data" / "ch1"
    old = (folder / "bible.draft.json").read_bytes()
    (folder / "bible.draft.json").write_bytes(
        old + b" "
    )  # a different draft than the next run writes
    old = (folder / "bible.draft.json").read_bytes()
    kept = folder / f"bible.draft.{hashlib.sha256(old).hexdigest()[:12]}.json"
    assert cli.main(_args(tmp_path, "--replace")) == 0
    assert kept.read_bytes() == old
    assert (folder / "bible.draft.json").read_bytes() != old


def test_replace_does_not_overwrite_an_already_kept_copy(tmp_path, seen):
    import hashlib

    assert cli.main(_args(tmp_path)) == 0
    folder = tmp_path / "data" / "ch1"
    old = (folder / "bible.draft.json").read_bytes()
    kept = folder / f"bible.draft.{hashlib.sha256(old).hexdigest()[:12]}.json"
    kept.write_bytes(b"the copy made earlier")
    assert cli.main(_args(tmp_path, "--replace")) == 0
    assert kept.read_bytes() == b"the copy made earlier"
    assert (folder / "bible.draft.json").is_file()


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:11434",
        "http://localhost:11434",
        "http://[::1]:11434",
        "http://10.0.0.5:11434",
        "http://172.16.4.2:11434",
        "http://192.168.1.20:11434",
        "http://169.254.3.4:11434",
        "http://gpu-box.local:11434",
    ],
)
def test_a_loopback_or_private_model_url_is_allowed(tmp_path, seen, url):
    # final review M12: frames and derived text stay on the maintainer's machines by default
    assert cli.main(_args(tmp_path, "--ollama-url", url)) == 0


@pytest.mark.parametrize(
    "url",
    [
        "http://8.8.8.8:11434",
        "https://ollama.example.com",
        "http://172.32.0.1:11434",
        "http://gpu-box:11434",
    ],
)
@pytest.mark.parametrize("cmd", ["bible", "spike-run"])
def test_any_other_model_host_needs_allow_remote_model(tmp_path, seen, capsys, url, cmd):
    args = (
        _args(tmp_path, "--ollama-url", url)
        if cmd == "bible"
        else ["spike", "run", "--bundles", str(tmp_path), "--out", str(tmp_path / "o"), "--model", "m:1",
              "--ollama-url", url]
    )  # fmt: skip
    with pytest.raises(SystemExit) as e:
        cli.main(args)
    assert e.value.code == 2 and seen == []
    err = capsys.readouterr().err
    assert "--allow-remote-model" in err and "leave the maintainer's machines" in err
    if cmd == "bible":
        assert cli.main([*args, "--allow-remote-model"]) == 0


def test_a_corrupt_evt_stops_the_run_with_a_message(tmp_path, seen, capsys):
    folder = tmp_path / "extracted"
    folder.mkdir()
    (folder / "demo_002.EVT").write_bytes(b"junk")
    assert cli.main(_args(tmp_path, "--evt-dir", str(folder))) == 1
    assert "demo_002.EVT" in capsys.readouterr().err and seen == []
