"""fleet-pass2 bible --seen: ADR 0097 suggestions beside an existing draft, in bible.seen.json (ADR 0097 amendment,
the bible.placed.json pattern of ADR 0080). No model: the draft run's ask is faked, and --seen must not call it."""

import hashlib
import json

import pytest
from fleet_worker.pass2 import cli
from test_pass2_cli_bible import _args, _evt_dir, seen  # noqa: F401  (the fixture)


def _seen_args(tmp_path, *more):
    return ["bible", "--data", str(tmp_path / "data"), "--chapter", "ch1", "--table", str(tmp_path / "table"),
            "--seen", *more]  # fmt: skip


def _no_model(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("--seen called the model")

    monkeypatch.setattr(cli.llm, "ask", boom)
    monkeypatch.setattr(cli.llm, "served_digest", boom)
    monkeypatch.setattr(cli.llm, "capabilities", boom)


def _old_draft(tmp_path):
    """A draft as ch1's was before ADR 0097: the draft run's output with its suggestions taken out. Returns the
    suggestions the draft run made (by entity id) and the draft's bytes."""
    events = _evt_dir(tmp_path)
    assert cli.main(_args(tmp_path, "--evt-dir", str(events))) == 0
    path = tmp_path / "data" / "ch1" / "bible.draft.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    made = {e["id"]: e.pop("seen_suggestions") for e in doc["entities"] if "seen_suggestions" in e}
    assert made, "the fixture must give the draft run some suggestions"
    path.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    return events, made, path.read_bytes()


def test_seen_writes_the_draft_runs_suggestions_beside_the_draft_and_never_touches_it(
    tmp_path,
    seen,  # noqa: F811
    monkeypatch,
    capsys,
):
    events, made, before = _old_draft(tmp_path)
    _no_model(monkeypatch)
    capsys.readouterr()
    assert cli.main(_seen_args(tmp_path, "--evt-dir", str(events))) == 0
    folder = tmp_path / "data" / "ch1"
    assert (folder / "bible.draft.json").read_bytes() == before
    doc = json.loads((folder / "bible.seen.json").read_text(encoding="utf-8"))
    assert doc == {"schema": "bible-seen-v1", "draft_sha256": hashlib.sha256(before).hexdigest(),
                   "suggestions": made}  # fmt: skip
    assert not (folder / "bible.seen.json.tmp").exists()
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1 and "bible.seen.json" in out[0]
    n = sum(len(v) for v in made.values())
    assert f"{n} " in out[0] and f"{len(made)} " in out[0]


def test_a_seen_rerun_overwrites_the_file(tmp_path, seen, monkeypatch):  # noqa: F811
    events, made, _ = _old_draft(tmp_path)
    _no_model(monkeypatch)
    path = tmp_path / "data" / "ch1" / "bible.seen.json"
    path.write_text('{"schema": "old"}', encoding="utf-8")
    assert cli.main(_seen_args(tmp_path, "--evt-dir", str(events))) == 0
    assert json.loads(path.read_text(encoding="utf-8"))["suggestions"] == made


def test_seen_without_a_draft_refuses(tmp_path, seen, monkeypatch, capsys):  # noqa: F811
    events = _evt_dir(tmp_path)
    _no_model(monkeypatch)
    assert cli.main(_seen_args(tmp_path, "--evt-dir", str(events))) == 1
    assert "bible.draft.json" in capsys.readouterr().err
    assert not (tmp_path / "data" / "ch1" / "bible.seen.json").exists()


@pytest.mark.parametrize("more", [[], ["--placed"], ["--replace"], ["--pick"], ["--no-frames"]])
def test_seen_needs_evt_dir_and_goes_with_no_other_mode(tmp_path, capsys, more):
    args = _seen_args(tmp_path, *more) + ([] if not more else ["--evt-dir", str(tmp_path)])
    with pytest.raises(SystemExit) as e:
        cli.main(args)
    err = capsys.readouterr().err
    assert e.value.code == 2 and "unrecognized" not in err
    assert ("--seen needs --evt-dir" if not more else "--seen cannot go with") in err
