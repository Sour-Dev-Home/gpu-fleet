"""A name revealed in a dropped scene (ADR 0150 item 6). Invented lines only."""

import json

import pytest
from fleet_worker.pass2 import bundle, config
from pass2_fixtures import make_chapter

CFG = config.defaults()


def built(tmp_path, other, *, dropped):
    """ch1-s002 (100-115 s) with `other` described or dropped."""
    data = tmp_path / ("after" if dropped else "before")
    make_chapter(data, data / "table")
    ch = data / "ch1"
    doc = json.loads((ch / "borders.confirmed.json").read_text(encoding="utf-8"))
    if dropped:
        doc["dropped"] = [{k: other[k] for k in ("scene", "start", "end")}]
        doc["dropped"][0]["id"] = doc["dropped"][0].pop("scene")
    else:
        doc["scenes"].append(other)
    (ch / "borders.confirmed.json").write_text(json.dumps(doc), encoding="utf-8")
    names = json.loads((ch / "names.json").read_text(encoding="utf-8"))
    for sp in names["speakers"]:
        sp["shown_from"] = {"scene": other["scene"], "order": 7}
    (ch / "names.json").write_text(json.dumps(names), encoding="utf-8")
    loaded = bundle.load_chapter(data, "ch1", data / "table")
    return bundle.build_scene(loaded, data, "ch1-s002", CFG, 15.0)


@pytest.mark.parametrize(
    ("scene", "start", "known"),
    [("ch1-s001", 80.0, True), ("ch1-s003", 115.0, False)],  # before it, and the chapter's last
)
def test_dropping_the_scene_of_a_reveal_leaves_a_later_scene_as_it_was(
    tmp_path, scene, start, known
):
    other = {"scene": scene, "event": "demo_001", "kind": "evt", "start": start, "end": start + 15}
    before = built(tmp_path, other, dropped=False)
    after = built(tmp_path, other, dropped=True)
    assert (before.bundle["dialogue"][0]["speaker_as_shown"] == "Ilse") is known
    assert after.bundle == before.bundle
    assert bundle.cache_key(after, "d", "pass2-v8") == bundle.cache_key(before, "d", "pass2-v8")
