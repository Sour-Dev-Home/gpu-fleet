import json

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
        "scenes": [{"scene": "ch1-s002", "event": "e01_007_001", "start": 10.0, "end": 30.0}],
    }
    card = json.loads((data / "ch1-s002" / "card.json").read_text(encoding="utf-8"))
    assert card["setting"] == "fixed" and len(paths) == 2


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
    assert "1 scene" in capsys.readouterr().out


def test_serve_refuses_a_missing_data_folder(tmp_path, capsys):
    assert cli.main(["serve", "--data", str(tmp_path / "nope"), "--no-browser"]) == 2
