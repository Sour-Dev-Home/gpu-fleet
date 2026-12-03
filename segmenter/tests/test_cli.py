from fleet_segment import cli


def test_bad_input_exits_2_with_one_sentence(tmp_path, capsys):
    code = cli.main(
        [
            "run",
            "--data",
            str(tmp_path),
            "--chapter",
            "ch1",
            "--source",
            str(tmp_path / "missing.mkv"),
            "--table",
            str(tmp_path),
        ]
    )
    assert code == 2
    err = capsys.readouterr().err
    assert err.startswith("fleet-segment: ") and err.count("\n") == 1


def test_bad_chapter_exits_2(tmp_path, capsys):
    (tmp_path / "v.mkv").write_bytes(b"x")
    code = cli.main(
        [
            "calibrate",
            "--data",
            str(tmp_path),
            "--chapter",
            "one",
            "--source",
            str(tmp_path / "v.mkv"),
            "--table",
            str(tmp_path),
        ]
    )
    assert code == 2
