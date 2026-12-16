import json

import pytest
from fleet_review import cli
from fleet_review.export import export
from fleet_review.sources import canonical_sha, load_scenes

CARD = {
    "time_of_day": "day",
    "setting": "s",
    "lighting": "l",
    "recurring_people": [],
    "recurring_objects": [],
}


def test_export_writes_only_reviewed_items(data, store):
    scenes = load_scenes(data)
    for target, value in (("start", 10.0), ("end", 30.0)):
        store.add("ch1-s002", f"border.{target}", "confirm", value, based_on=scenes[1].sha256)
    (data / "ch1-s002").mkdir()
    (data / "ch1-s002" / "card-draft.json").write_text(
        json.dumps({"producer": "p", "frame_times": [], "card": CARD}), encoding="utf-8"
    )
    store.add("ch1-s002", "card", "set", dict(CARD, setting="fixed"), based_on=canonical_sha(CARD))
    paths = export(data, store)
    borders = json.loads((data / "ch1" / "borders.confirmed.json").read_text(encoding="utf-8"))
    assert borders == {
        "chapter": "ch1",
        "scenes": [
            {
                "scene": "ch1-s002",
                "event": "e01_007_001",
                "kind": "evt",
                "start": 10.0,
                "end": 30.0,
            }
        ],
    }
    card = json.loads((data / "ch1-s002" / "card.json").read_text(encoding="utf-8"))
    assert card["setting"] == "fixed" and len(paths) == 2


def test_export_ignores_marks(data, store):
    # ADR 0092: the reviewer's Keep/Drop answers stay in the review store; bible.json and pass 2 never see them
    scenes = load_scenes(data)
    for target, value in (("start", 10.0), ("end", 30.0)):
        store.add("ch1-s002", f"border.{target}", "confirm", value, based_on=scenes[1].sha256)
    before = {p: p.read_bytes() for p in export(data, store)}
    store.add(
        "ch1",
        "bible.marks",
        "set",
        {"char-01": {"ch1-s002:2": "keep"}},
        based_on="x",
        producer="m:1",
    )
    after = {p: p.read_bytes() for p in export(data, store)}
    assert before and after == before


def test_export_writes_movies_and_every_scenes_kind(data, store):
    scenes = load_scenes(data)
    for scene in ("ch1-s001", "ch1-s002"):
        s = next(x for x in scenes if x.scene == scene)
        for k, value in (("start", s.start), ("end", s.end)):
            store.add(scene, f"border.{k}", "confirm", value, based_on=s.sha256)
    assert cli.main(["export", "--data", str(data)]) == 0
    doc = json.loads((data / "ch1" / "borders.confirmed.json").read_text(encoding="utf-8"))
    kinds = {s["scene"]: s["kind"] for s in doc["scenes"]}
    assert kinds == {"ch1-s001": "movie", "ch1-s002": "evt"}


def test_cli_import_and_export(tmp_path, capsys):
    (tmp_path / "src.mkv").write_bytes(b"v")
    d = tmp_path / "ch1-s002"
    d.mkdir()
    (d / "manifest.tsv").write_text("shot\tstart\tlength\n001\t779.333\t62.250\n", encoding="utf-8")
    assert (
        cli.main(
            [
                "import-manifests",
                "--data",
                str(tmp_path),
                "--chapter",
                "ch1",
                "--source",
                "src.mkv",
                "--confirmed",
            ]
        )
        == 0
    )
    assert cli.main(["export", "--data", str(tmp_path)]) == 0
    out = json.loads((tmp_path / "ch1" / "borders.confirmed.json").read_text(encoding="utf-8"))
    assert out["scenes"][0]["end"] == 841.583
    assert "1 chapter border file(s), 0 card file(s)" in capsys.readouterr().out


def test_migrate_drafts_converts_once_then_says_already_v2(data, capsys):
    scene = {
        "scene": "ch1-s002",
        "kind": "evt",
        "producer": "hand",
        "snap_t": 1.0,
        "flags": [],
        "summary": {"brief": "b", "full": "f"},
        "lines": [],
    }
    (data / "ch1-s002").mkdir()
    (data / "ch1-s002" / "pass2-draft.json").write_text(json.dumps(scene), encoding="utf-8")
    (data / "ch1-s001").mkdir()
    (data / "ch1-s001" / "pass2-draft.json").write_text("{broken", encoding="utf-8")
    assert cli.main(["migrate-drafts", "--data", str(data)]) == 1  # one scene skipped
    out = capsys.readouterr()
    assert "ch1-s002: converted" in out.out and "ch1-s001: no draft" not in out.out
    assert "ch1-s001" in out.err and "Traceback" not in out.err
    assert (data / "ch1-s002" / "pass2-draft.v1.json").is_file()
    assert (
        cli.main(["migrate-drafts", "--data", str(data)]) == 1
    )  # the broken scene is still broken
    assert "ch1-s002: already v2" in capsys.readouterr().out
    (data / "ch1-s001" / "pass2-draft.json").unlink()
    assert cli.main(["migrate-drafts", "--data", str(data)]) == 0


def test_serve_refuses_a_missing_data_folder(tmp_path, capsys):
    assert cli.main(["serve", "--data", str(tmp_path / "nope"), "--no-browser"]) == 2


def test_export_failing_mid_write_keeps_the_old_file_and_leaves_no_temp(data, store, monkeypatch):
    from pathlib import Path

    target = data / "ch1" / "borders.confirmed.json"
    target.write_text("OLD", encoding="utf-8")
    before = sorted(p.name for p in (data / "ch1").iterdir())
    real_write = Path.write_text

    def half_then_fail(self, text, *args, **kwargs):
        real_write(self, text[: len(text) // 2], *args, **kwargs)
        raise OSError("disk full mid-write")

    monkeypatch.setattr(Path, "write_text", half_then_fail)
    with pytest.raises(OSError, match="disk full"):
        export(data, store)
    assert target.read_text(encoding="utf-8") == "OLD"
    assert sorted(p.name for p in (data / "ch1").iterdir()) == before


def test_serve_starts_uvicorn_on_loopback_with_a_fresh_token(data, monkeypatch, capsys):
    import re
    import webbrowser

    import uvicorn

    runs: list[dict] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: runs.append(kw))
    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url))

    for _ in range(2):
        assert cli.main(["serve", "--data", str(data), "--no-browser"]) == 0
    out = capsys.readouterr().out
    urls = re.findall(r"^fleet-review: (\S+)$", out, flags=re.MULTILINE)
    assert len(urls) == 2
    for url, kw in zip(urls, runs):
        assert re.fullmatch(r"http://127\.0\.0\.1:\d+/\?t=[A-Za-z0-9_-]{43}", url)
        assert kw["host"] == "127.0.0.1" and url.startswith(f"http://127.0.0.1:{kw['port']}/")
    assert urls[0].split("t=")[1] != urls[1].split("t=")[1]
    assert opened == []


def test_export_skips_a_scene_in_conflict(data, store):
    scenes = load_scenes(data)
    sha = {s.scene: s.sha256 for s in scenes}
    store.add("ch1-s002", "border.start", "confirm", 10.0, based_on=sha["ch1-s002"])
    store.add("ch1-s002", "border.end", "confirm", 30.0, based_on=sha["ch1-s002"])
    store.add("ch1-s003", "border.start", "confirm", 30.0, based_on=sha["ch1-s003"])
    store.add("ch1-s003", "border.end", "confirm", 50.0, based_on=sha["ch1-s003"])
    # Moving s002's end past s003's start makes s003 the conflicted scene (the older correction).
    store.add("ch1-s002", "border.end", "set", 32.0, based_on=sha["ch1-s002"])
    export(data, store)
    borders = json.loads((data / "ch1" / "borders.confirmed.json").read_text(encoding="utf-8"))
    assert [s["scene"] for s in borders["scenes"]] == ["ch1-s002"]
    assert borders["scenes"][0]["end"] == 32.0


def test_serve_passes_the_table_folder_to_the_app(data, tmp_path, monkeypatch):
    import uvicorn
    from fleet_review import app as app_module

    seen: dict = {}
    monkeypatch.setattr(app_module, "create_app", lambda *a, **kw: seen.update(kw) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    table = tmp_path / "table"
    table.mkdir()
    assert cli.main(["serve", "--data", str(data), "--no-browser", "--table", str(table)]) == 0
    assert seen["table"] == table
    assert cli.main(["serve", "--data", str(data), "--no-browser"]) == 0
    assert seen["table"] is None


def test_serve_refuses_a_missing_table_folder(data, tmp_path, capsys):
    code = cli.main(["serve", "--data", str(data), "--no-browser", "--table", str(tmp_path / "no")])
    assert code == 2 and "no table folder" in capsys.readouterr().err


def test_serve_builds_the_chapter_proxies_in_the_background(data, monkeypatch):
    import uvicorn
    from fleet_review.media import Media

    seen: list = []
    monkeypatch.setattr(
        Media, "build_proxies_in_background", lambda self, jobs, on_error=None: seen.append(jobs)
    )
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    assert cli.main(["serve", "--data", str(data), "--no-browser"]) == 0
    assert [(j[0], j[2]) for j in seen[0]] == [(data.resolve() / "src.mkv", (0.0, 100.0))]


def test_serve_starts_without_proxies_when_the_pipeline_file_is_bad(data, monkeypatch, capsys):
    import uvicorn
    from fleet_review.media import Media

    (data / "ch1" / "borders.json").write_text("{", encoding="utf-8")
    seen: list = []
    monkeypatch.setattr(
        Media, "build_proxies_in_background", lambda self, jobs, on_error=None: seen.append(jobs)
    )
    runs: list = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: runs.append(kw))
    assert cli.main(["serve", "--data", str(data), "--no-browser"]) == 0
    assert seen == [[]] and len(runs) == 1
    assert "borders.json" in capsys.readouterr().err


def test_serve_deletes_stale_tmp_files_only(data, monkeypatch):
    import uvicorn

    cache = data / "review" / "cache"
    cache.mkdir(parents=True)
    (cache / "tmp-abc.mp4").write_bytes(b"x")
    (cache / "keep.mp4").write_bytes(b"x")
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    assert cli.main(["serve", "--data", str(data), "--no-browser"]) == 0
    assert not (cache / "tmp-abc.mp4").exists() and (cache / "keep.mp4").exists()


def test_serve_passes_the_cue_folder_to_the_app(data, tmp_path, monkeypatch):
    import uvicorn
    from fleet_review import app as app_module
    from fleet_review.media import Media

    monkeypatch.setattr(
        Media, "build_proxies_in_background", lambda self, jobs, on_error=None: None
    )
    seen: dict = {}
    monkeypatch.setattr(app_module, "create_app", lambda *a, **kw: seen.update(kw) or object())
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    cues = tmp_path / "cues"
    cues.mkdir()
    assert cli.main(["serve", "--data", str(data), "--no-browser", "--cues", str(cues)]) == 0
    assert seen["cues"] == cues
    assert cli.main(["serve", "--data", str(data), "--no-browser"]) == 0
    assert seen["cues"] is None


def _texts():
    return [
        {"id": "orientation", "brief": "Morning.", "full": "Morning in a square."},
        {
            "id": "box:demo_002:3",
            "brief": "A satchel.",
            "full": "A satchel on the cobbles.",
            "importance": "detail",
        },
    ]


def test_export_writes_scene_card_v2_only_from_reviewed_state(data, store):
    from fleet_review import pass2review as pr
    from test_pass2review import DOC

    d = data / "ch1-s002"
    d.mkdir(exist_ok=True)
    (d / "pass2.json").write_text(json.dumps(DOC), encoding="utf-8")
    assert cli.main(["export", "--data", str(data)]) == 0
    assert not (d / "scene-card.json").exists()  # not reviewed: nothing written
    _, sha = pr.load_v2(d)
    store.add("ch1-s002", pr.TEXTS, "confirm", {"entries": _texts()}, based_on=sha)
    store.add(
        "ch1-s002",
        pr.IMPORTANCE_T,
        "set",
        {
            "model": "m:1",
            "prompt_version": "pass2-v2",
            "entries": {"box:demo_002:3": {"model": "detail", "confirmed": "essential"}},
        },
        based_on=sha,
    )
    assert cli.main(["export", "--data", str(data)]) == 0
    card = json.loads((d / "scene-card.json").read_text(encoding="utf-8"))
    assert card["schema"] == "scene-card-v2"
    box = card["entries"][1]
    assert box["importance"] == "essential" and "shots" not in box and "model" not in card


def _reviewed_scene(data, store, texts=True, importance=None, sha=None):
    from fleet_review import pass2review as pr
    from test_pass2review import DOC

    d = data / "ch1-s002"
    d.mkdir(exist_ok=True)
    (d / "pass2.json").write_text(json.dumps(DOC), encoding="utf-8")
    based = sha or pr.load_v2(d)[1]
    if texts:
        store.add("ch1-s002", pr.TEXTS, "confirm", {"entries": _texts()}, based_on=based)
    if importance:
        store.add("ch1-s002", pr.IMPORTANCE_T, "set", importance, based_on=based)
    return d


CONFIRMED = {
    "model": "m:1",
    "prompt_version": "pass2-v2",
    "entries": {"box:demo_002:3": {"model": "detail", "confirmed": "essential"}},
}


def _trust_model(data, store, refs=("ch1-s001",)):
    from test_pass2review import row

    (data / "review").mkdir(exist_ok=True)
    (data / "review" / "reference-scenes.json").write_text(
        json.dumps({"scenes": list(refs)}), encoding="utf-8"
    )
    ents = {f"e{i}": ("essential", "essential") for i in range(18)}
    ents |= {f"d{i}": ("detail", "detail") for i in range(42)}
    store.add("ch1-s001", "pass2.importance", "set", row("m:1", "pass2-v2", ents), based_on="x")


def test_export_refuses_an_unconfirmed_importance_for_an_untrusted_model(data, store, capsys):
    d = _reviewed_scene(data, store)
    assert cli.main(["export", "--data", str(data)]) == 0
    assert not (d / "scene-card.json").exists()
    assert "ch1-s002: scene card refused: importance not confirmed" in capsys.readouterr().out


def test_export_asks_for_no_importance_where_no_text_takes_one(data, store):
    """A scene with only its opening description: the review page has no importance to set, so none is missing."""
    from fleet_review import pass2review as pr
    from test_pass2review import DOC

    d = data / "ch1-s002"
    d.mkdir(exist_ok=True)
    (d / "pass2.json").write_text(json.dumps({**DOC, "entries": DOC["entries"][:1]}), "utf-8")
    sha = pr.load_v2(d)[1]
    store.add("ch1-s002", pr.TEXTS, "confirm", {"entries": _texts()[:1]}, based_on=sha)
    assert cli.main(["export", "--data", str(data)]) == 0
    card = json.loads((d / "scene-card.json").read_text(encoding="utf-8"))
    assert [e["importance"] for e in card["entries"]] == ["essential"]


def test_export_uses_the_model_importance_when_trusted_and_not_a_reference_scene(data, store):
    d = _reviewed_scene(data, store)
    _trust_model(data, store)
    assert cli.main(["export", "--data", str(data)]) == 0
    card = json.loads((d / "scene-card.json").read_text(encoding="utf-8"))
    assert card["entries"][1]["importance"] == "detail"


def test_export_refuses_an_unconfirmed_reference_scene_even_when_trusted(data, store, capsys):
    d = _reviewed_scene(data, store)
    _trust_model(data, store, refs=("ch1-s001", "ch1-s002"))
    assert cli.main(["export", "--data", str(data)]) == 0
    assert not (d / "scene-card.json").exists()
    assert "scene card refused: importance not confirmed" in capsys.readouterr().out


def test_export_ignores_texts_reviewed_on_an_older_pass2_json(data, store):
    d = _reviewed_scene(data, store, importance=CONFIRMED, sha="old-sha")
    assert cli.main(["export", "--data", str(data)]) == 0
    assert not (d / "scene-card.json").exists()


def test_export_never_uses_a_stale_importance_correction(data, store, capsys):
    from fleet_review import pass2review as pr

    d = _reviewed_scene(data, store)
    store.add("ch1-s002", pr.IMPORTANCE_T, "set", CONFIRMED, based_on="old-sha")
    assert cli.main(["export", "--data", str(data)]) == 0
    assert not (d / "scene-card.json").exists()  # untrusted: the stale confirmation does not count
    assert "importance not confirmed" in capsys.readouterr().out
    _trust_model(data, store)
    assert cli.main(["export", "--data", str(data)]) == 0
    card = json.loads((d / "scene-card.json").read_text(encoding="utf-8"))
    assert card["entries"][1]["importance"] == "detail"  # the model's, not the stale "essential"


def test_export_refuses_texts_that_miss_an_entry(data, store, capsys):
    from fleet_review import pass2review as pr

    d = _reviewed_scene(data, store, texts=False, importance=CONFIRMED)
    _, sha = pr.load_v2(d)
    store.add("ch1-s002", pr.TEXTS, "confirm", {"entries": _texts()[:1]}, based_on=sha)
    assert cli.main(["export", "--data", str(data)]) == 0
    assert not (d / "scene-card.json").exists()
    assert (
        "scene card refused: the reviewed texts do not cover every entry" in capsys.readouterr().out
    )


@pytest.mark.parametrize(
    "which, value",
    [
        ("texts", {"entries": "x"}),
        ("texts", {"entries": [{"id": "orientation"}, {"id": "box:demo_002:3"}]}),
        ("importance", {"entries": "x"}),
        ("importance", {"entries": {"box:demo_002:3": "essential"}}),
    ],
)
def test_export_malformed_corrections_are_a_message_not_a_traceback(
    data, store, capsys, which, value
):
    from fleet_review import pass2review as pr

    d = _reviewed_scene(data, store, texts=False)
    _, sha = pr.load_v2(d)
    texts = value if which == "texts" else {"entries": _texts()}
    store.add("ch1-s002", pr.TEXTS, "confirm", texts, based_on=sha)
    if which == "importance":
        store.add("ch1-s002", pr.IMPORTANCE_T, "set", value, based_on=sha)
    assert cli.main(["export", "--data", str(data)]) == 0
    assert not (d / "scene-card.json").exists()
    assert "ch1-s002: scene card refused: " in capsys.readouterr().out


def test_export_refuses_a_card_with_a_wrong_verdict(data, store, capsys):
    from fleet_review import pass2review as pr
    from test_pass2review import DOC

    d = data / "ch1-s002"
    d.mkdir(exist_ok=True)
    (d / "pass2.json").write_text(json.dumps(DOC), encoding="utf-8")
    _, sha = pr.load_v2(d)
    store.add("ch1-s002", pr.TEXTS, "confirm", {"entries": _texts()}, based_on=sha)
    store.add(
        "ch1-s002",
        pr.VERDICT_T,
        "set",
        {"model": "m:1", "prompt_version": "pass2-v2", "entries": {"orientation": "wrong"}},
        based_on=sha,
    )
    assert cli.main(["export", "--data", str(data)]) == 0
    assert not (d / "scene-card.json").exists()
    assert "ch1-s002: scene card refused: an entry is marked wrong" in capsys.readouterr().out


def test_export_a_corrupt_pass2_json_is_a_message_not_a_traceback(data, store, capsys):
    d = data / "ch1-s002"
    d.mkdir(exist_ok=True)
    (d / "pass2.json").write_text("{not json", encoding="utf-8")
    assert cli.main(["export", "--data", str(data)]) == 0
    assert not (d / "scene-card.json").exists()
    assert "ch1-s002: scene card refused: pass2.json unreadable" in capsys.readouterr().out


def test_serve_refuses_a_missing_cue_folder(data, tmp_path, capsys):
    code = cli.main(["serve", "--data", str(data), "--no-browser", "--cues", str(tmp_path / "no")])
    assert code == 2 and "no cue folder" in capsys.readouterr().err


def test_cli_names_migrate_reports_and_refuses_a_second_run(data, capsys):
    from test_names import LINES, ROWS, TODAY, write_table

    (data / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": LINES}), "utf-8"
    )
    (data / "ch1" / "names.json").write_text(json.dumps(TODAY), "utf-8")
    write_table(data, ROWS)
    argv = [
        "names-migrate",
        "--data",
        str(data),
        "--chapter",
        "ch1",
        "--table",
        str(data / "table"),
    ]
    assert cli.main(argv) == 0
    assert "migrated 3 speaker(s) from ch1" in capsys.readouterr().out
    assert cli.main(argv) == 1
    err = capsys.readouterr().err
    assert "exists already" in err and "Traceback" not in err


def _names_argv(data, chapter="ch1", table=None):
    return ["names-migrate", "--data", str(data), "--chapter", chapter,
            "--table", str(table or data / "table")]  # fmt: skip


def _names_setup(data):
    from test_names import LINES, ROWS, TODAY, write_table

    (data / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": LINES}), "utf-8"
    )
    (data / "ch1" / "names.json").write_text(json.dumps(TODAY), "utf-8")
    write_table(data, ROWS)


def _refused(capsys, argv, needle):
    assert cli.main(argv) == 1
    err = capsys.readouterr().err
    assert needle in err and "Traceback" not in err
    return err


def test_cli_names_migrate_unknown_chapter(data, capsys):
    _names_setup(data)
    _refused(capsys, _names_argv(data, "ch99"), "no chapter ch99")


def test_cli_names_migrate_without_names_json(data, capsys):
    _names_setup(data)
    (data / "ch1" / "names.json").unlink()
    _refused(capsys, _names_argv(data), "no ch1/names.json")


def test_cli_names_migrate_missing_table_file(data, capsys):
    _names_setup(data)
    (data / "table" / "script-table.jsonl").unlink()
    _refused(capsys, _names_argv(data), "script table")


def test_cli_names_migrate_bad_table_line_does_not_echo_it(data, capsys):
    _names_setup(data)
    with (data / "table" / "script-table.jsonl").open("a", encoding="utf-8") as f:
        f.write("Ask Wren about the lamps {not json\n")
    err = _refused(capsys, _names_argv(data), "line 5 is not JSON")
    assert "lamps" not in err


def test_cli_names_migrate_malformed_names_json(data, capsys):
    _names_setup(data)
    (data / "ch1" / "names.json").write_text('{"chapter": "ch1"}', "utf-8")
    _refused(capsys, _names_argv(data), "names.json")


def test_cli_names_migrate_refusals_carry_no_line_text(data, capsys):
    from test_names import ROWS

    _names_setup(data)
    assert cli.main(_names_argv(data)) == 0
    capsys.readouterr()
    err = _refused(capsys, _names_argv(data), "exists already")
    assert not any(r["text"] in err for r in ROWS)


def test_cli_names_migrate_rerun_leaves_the_record_byte_identical(data, capsys):
    from fleet_review import names

    _names_setup(data)
    assert cli.main(_names_argv(data)) == 0
    before = names.record_path(data).read_bytes()
    _refused(capsys, _names_argv(data), "exists already")
    assert names.record_path(data).read_bytes() == before
