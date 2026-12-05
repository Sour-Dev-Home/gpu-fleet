import hashlib
import json

import pytest
from conftest import fake_cut, write_chapter
from fleet_segment import cli
from fleet_segment.edges import Edges
from fleet_segment.transcribe import Segment


def argv(tmp_path, cmd="run", chapter="ch1", source="missing.mkv", *extra):
    return [
        cmd,
        "--data",
        str(tmp_path),
        "--chapter",
        chapter,
        "--source",
        str(tmp_path / source),
        "--table",
        str(tmp_path),
        *extra,
    ]


def test_bad_input_exits_2_with_one_sentence(tmp_path, capsys):
    code = cli.main(argv(tmp_path))
    assert code == 2
    err = capsys.readouterr().err
    assert err.startswith("fleet-segment: ") and err.count("\n") == 1


def test_bad_chapter_exits_2_naming_the_cause(tmp_path, capsys):
    (tmp_path / "v.mkv").write_bytes(b"x")
    code = cli.main(argv(tmp_path, "calibrate", "one", "v.mkv"))
    assert code == 2
    assert "chapter must look like ch1" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("extra", "word"), [(["--max-hours", "0"], "max-hours"), (["--from", "-1"], "--from")]
)
def test_bad_numbers_exit_2(tmp_path, capsys, extra, word):
    code = cli.main(argv(tmp_path, "run", "ch1", "v.mkv", *extra))
    assert code == 2 and word in capsys.readouterr().err


def test_malformed_calibration_exits_2(tmp_path, capsys):
    (tmp_path / "v.mkv").write_bytes(b"x")
    (tmp_path / "ch1").mkdir()
    (tmp_path / "ch1" / "calibration.json").write_text("[1]")
    code = cli.main(argv(tmp_path, "run", "ch1", "v.mkv"))
    assert code == 2
    assert capsys.readouterr().err.startswith("fleet-segment: ")


def _successful_run(tmp_path, make_table, monkeypatch) -> list[str]:
    (tmp_path / "v.mkv").write_bytes(b"x")
    (tmp_path / "ch1").mkdir()
    (tmp_path / "ch1" / "calibration.json").write_text('{"fps": 30, "delay": 0, "fallback": false}')
    table = make_table()
    heard = [Segment(10.0, 13.0, "the lantern is lit"), Segment(15.0, 18.0, "SECRET words here")]
    monkeypatch.setattr(
        cli, "whisper", lambda model: lambda src, start, chunk: heard if start == 0 else []
    )
    monkeypatch.setattr(cli, "detect", lambda v, lo, hi: Edges((), ()))
    monkeypatch.setattr(cli, "duration", lambda v: 1300.0)
    a = argv(tmp_path, "run", "ch1", "v.mkv")
    a[a.index("--table") + 1] = str(table)
    return a


def test_success_prints_counts_and_no_game_text(tmp_path, capsys, make_table, monkeypatch):
    assert cli.main(_successful_run(tmp_path, make_table, monkeypatch)) == 0
    out = capsys.readouterr().out
    assert '"scenes": 2' in out and "SECRET" not in out and "lantern" not in out


def test_run_writes_report_json_identical_to_stdout(tmp_path, capsys, make_table, monkeypatch):
    assert cli.main(_successful_run(tmp_path, make_table, monkeypatch)) == 0
    out = capsys.readouterr().out
    text = (tmp_path / "ch1" / "report.json").read_text(encoding="utf-8")
    assert text == out
    report = json.loads(text)
    assert report["chapter"] == "ch1"
    assert report["source_sha256"] == hashlib.sha256(b"x").hexdigest()
    assert {"vs_confirmed", "runtime_s", "lines_aligned", "not_found"} <= set(report)
    assert "SECRET" not in text and "lantern" not in text


def _shots_tools(monkeypatch, calls):
    monkeypatch.setattr(cli, "detect", lambda v, lo, hi: Edges((), (14.5,)))
    monkeypatch.setattr(cli, "fps", lambda v: 30.0)
    monkeypatch.setattr(cli, "cut_clip", fake_cut(calls))


def test_shots_prints_counts_and_skips_unconfirmed(tmp_path, capsys, monkeypatch):
    write_chapter(tmp_path)
    _shots_tools(monkeypatch, [])
    assert cli.main(["shots", "--data", str(tmp_path), "--chapter", "ch1"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["scenes"][0]["scene"] == "ch1-s001" and report["scenes"][0]["pieces"] == 3
    assert report["skipped"] == [{"scene": "ch1-s002", "reason": "not confirmed in fleet-review"}]
    assert "runtime_s" in report
    assert (tmp_path / "ch1-s001" / "manifest.tsv").is_file()


def test_shots_scene_flag_limits_the_run(tmp_path, capsys, monkeypatch):
    write_chapter(tmp_path)
    _shots_tools(monkeypatch, [])
    args = ["shots", "--data", str(tmp_path), "--chapter", "ch1", "--scene", "ch1-s002"]
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)["scenes"] == []
    assert not (tmp_path / "ch1-s001").exists()


@pytest.mark.parametrize("chapter", ["one", "ch1"])
def test_shots_input_problems_exit_2_with_one_sentence(tmp_path, capsys, monkeypatch, chapter):
    _shots_tools(monkeypatch, [])  # ch1 has no borders files here
    assert cli.main(["shots", "--data", str(tmp_path), "--chapter", chapter]) == 2
    err = capsys.readouterr().err
    assert err.startswith("fleet-segment: ") and err.count("\n") == 1
