import hashlib
import json
from pathlib import Path

import pytest
from fleet_worker.pass2 import reference


def _scene(data: Path, sid: str, producer="hand", brief="A woman crosses the bridge at dusk."):
    d = data / sid
    d.mkdir(parents=True, exist_ok=True)
    doc = {
        "schema": "pass2-v2",
        "scene": sid,
        "kind": "movie",
        "producer": producer,
        "prompt_version": "pass2-v8",
        "entries": [{"id": "silent:1", "type": "silent", "at": 1.0, "brief": brief, "full": brief}],
        "checks": {"script": ["An invented line of dialogue for the test only."]},
    }
    (d / "pass2.json").write_text(json.dumps(doc), encoding="utf-8")
    return doc


def test_freeze_copies_hand_made_scenes_into_v1_with_a_manifest(tmp_path):
    _scene(tmp_path, "ch1-s001")
    _scene(tmp_path, "ch1-s002")
    assert (
        reference.freeze(tmp_path, "ch1", ["ch1-s001", "ch1-s002"], "2026-12-21T00:00:00Z") == "v1"
    )
    m = json.loads((tmp_path / "ch1/reference/v1/manifest.json").read_text(encoding="utf-8"))
    raw = (tmp_path / "ch1/reference/v1/ch1-s001.json").read_bytes()
    assert m["scenes"]["ch1-s001"] == {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "prompt_version": "pass2-v8",
    }
    assert m["frozen_at"] == "2026-12-21T00:00:00Z"


def test_freeze_refuses_a_model_made_scene(tmp_path):
    _scene(tmp_path, "ch1-s001", producer=None)
    with pytest.raises(reference.RefError, match="not_hand_made:ch1-s001"):
        reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t")
    assert not (tmp_path / "ch1/reference").exists()


def test_a_second_freeze_makes_v2_and_leaves_v1_untouched(tmp_path):
    _scene(tmp_path, "ch1-s001")
    reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t1")
    before = (tmp_path / "ch1/reference/v1/ch1-s001.json").read_bytes()
    _scene(tmp_path, "ch1-s001", brief="A man waits by the gate in the rain.")
    assert reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t2") == "v2"
    assert (tmp_path / "ch1/reference/v1/ch1-s001.json").read_bytes() == before


def test_freezing_with_nothing_changed_is_refused(tmp_path):
    _scene(tmp_path, "ch1-s001")
    reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t1")
    with pytest.raises(reference.RefError, match="unchanged:v1"):
        reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t2")


def test_load_refuses_a_reference_edited_after_freezing(tmp_path):
    _scene(tmp_path, "ch1-s001")
    reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t")
    p = tmp_path / "ch1/reference/v1/ch1-s001.json"
    p.write_text(p.read_text(encoding="utf-8").replace("dusk", "dawn"), encoding="utf-8")
    with pytest.raises(reference.RefError, match="reference_changed:ch1-s001"):
        reference.load(tmp_path, "ch1")


def test_freeze_cli_prints_the_version_only(tmp_path, capsys):
    from fleet_worker.pass2 import cli

    _scene(tmp_path, "ch1-s001")
    assert (
        cli.main(
            [
                "reference",
                "freeze",
                "--data",
                str(tmp_path),
                "--chapter",
                "ch1",
                "--scene",
                "ch1-s001",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "v1" in out and "bridge" not in out


def test_a_crash_while_writing_leaves_no_half_version(tmp_path, monkeypatch):
    _scene(tmp_path, "ch1-s001")

    def boom(self, *a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", boom)
    with pytest.raises(OSError):
        reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t")
    monkeypatch.undo()
    assert reference.latest(tmp_path, "ch1") is None
    assert reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t") == "v1"


def test_a_missing_manifest_is_a_coded_error(tmp_path):
    _scene(tmp_path, "ch1-s001")
    reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t")
    (tmp_path / "ch1/reference/v1/manifest.json").unlink()
    with pytest.raises(reference.RefError, match="manifest_unreadable:v1"):
        reference.load(tmp_path, "ch1", "v1")


def test_a_corrupt_manifest_is_a_coded_error(tmp_path):
    _scene(tmp_path, "ch1-s001")
    reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t")
    (tmp_path / "ch1/reference/v1/manifest.json").write_text("{nope", encoding="utf-8")
    with pytest.raises(reference.RefError, match="manifest_unreadable:v1"):
        reference.load(tmp_path, "ch1")


def test_a_missing_scene_file_is_a_coded_error(tmp_path):
    _scene(tmp_path, "ch1-s001")
    reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t")
    (tmp_path / "ch1/reference/v1/ch1-s001.json").unlink()
    with pytest.raises(reference.RefError, match="reference_missing:ch1-s001"):
        reference.load(tmp_path, "ch1")


def test_load_refuses_a_version_that_escapes_the_reference_folder(tmp_path):
    with pytest.raises(reference.RefError, match="bad_version"):
        reference.load(tmp_path, "ch1", "../..")


def test_the_cli_reports_a_broken_reference_as_a_code_not_a_traceback(tmp_path, capsys):
    from fleet_worker.pass2 import cli

    _scene(tmp_path, "ch1-s001")
    reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t")
    (tmp_path / "ch1/reference/v1/manifest.json").write_text("{nope", encoding="utf-8")
    args = [
        "reference",
        "freeze",
        "--data",
        str(tmp_path),
        "--chapter",
        "ch1",
        "--scene",
        "ch1-s001",
    ]
    assert cli.main(args) == 1
    assert "manifest_unreadable:v1" in capsys.readouterr().err


def test_a_rename_blocked_briefly_is_retried(tmp_path, monkeypatch):
    _scene(tmp_path, "ch1-s001")
    real = Path.rename
    calls = []

    def flaky(self, target):
        calls.append(1)
        if len(calls) <= 2:
            raise PermissionError("held by the indexer")
        return real(self, target)

    monkeypatch.setattr(reference, "_sleep", lambda s: None, raising=False)
    monkeypatch.setattr(Path, "rename", flaky)
    assert reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t") == "v1"
    assert (tmp_path / "ch1/reference/v1/manifest.json").exists()
    assert len(calls) == 3


def test_a_rename_that_never_succeeds_is_a_coded_error_with_no_leftovers(tmp_path, monkeypatch):
    _scene(tmp_path, "ch1-s001")

    def blocked(self, target):
        raise PermissionError("held")

    monkeypatch.setattr(reference, "_sleep", lambda s: None, raising=False)
    monkeypatch.setattr(Path, "rename", blocked)
    with pytest.raises(reference.RefError, match="rename_failed:v1"):
        reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t")
    assert not (tmp_path / "ch1/reference/.tmp-v1").exists()
    assert reference.latest(tmp_path, "ch1") is None


@pytest.mark.parametrize(
    "sid", ["../x", "ch2-s001", "ch1-s", "ch1-s001/../x", "ch1-sx1", "xch1-s001"]
)
def test_freeze_refuses_a_scene_id_outside_the_chapter(tmp_path, sid):
    with pytest.raises(reference.RefError, match="bad_scene:"):
        reference.freeze(tmp_path, "ch1", [sid], "t")
    assert reference.latest(tmp_path, "ch1") is None


def _frozen_manifest(tmp_path, mutate):
    _scene(tmp_path, "ch1-s001")
    reference.freeze(tmp_path, "ch1", ["ch1-s001"], "t")
    path = tmp_path / "ch1/reference/v1/manifest.json"
    m = json.loads(path.read_text(encoding="utf-8"))
    mutate(m)
    path.write_text(json.dumps(m), encoding="utf-8")


def test_load_refuses_a_manifest_scene_id_outside_the_chapter(tmp_path):
    _frozen_manifest(tmp_path, lambda m: m["scenes"].update({"../x": m["scenes"]["ch1-s001"]}))
    with pytest.raises(reference.RefError, match="bad_scene:"):
        reference.load(tmp_path, "ch1")


@pytest.mark.parametrize("bad", ["text", None, {"prompt_version": "pass2-v8"}, {"sha256": 5}])
def test_a_manifest_scene_entry_that_is_not_a_hash_record_is_a_coded_error(tmp_path, bad):
    _frozen_manifest(tmp_path, lambda m: m["scenes"].update({"ch1-s001": bad}))
    with pytest.raises(reference.RefError, match="manifest_unreadable:v1"):
        reference.load(tmp_path, "ch1")
