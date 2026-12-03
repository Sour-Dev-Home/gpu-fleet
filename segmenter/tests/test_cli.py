import hashlib
import json

import pytest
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
