import json

import pytest
from fleet_review import migrate, pass2rules

EVT = {
    "scene": "ch1-s002",
    "kind": "evt",
    "producer": "hand",
    "snap_t": 1.0,
    "flags": [],
    "summary": {"brief": "Morning.", "full": "Morning in a square."},
    "lines": [
        {
            "event": "demo_002",
            "order": 3,
            "label": "a",
            "occurrence": 1,
            "shots": [2],
            "brief": "A satchel.",
            "full": "A satchel on the cobbles.",
        }
    ],
}
MOVIE = {
    "scene": "ch1-s001",
    "kind": "movie",
    "producer": "hand",
    "snap_t": 1.0,
    "flags": [],
    "firstLineAt": 3.0,
    "summary": {"brief": "Dawn.", "full": "Dawn over a harbour."},
    "lines": [
        {
            "event": "demo_001",
            "order": 1,
            "label": "ilse",
            "occurrence": 1,
            "shots": [2],
            "at": 6.2,
            "gap": 1.3,
            "brief": "Gulls wheel over the masts.",
            "full": "Gulls wheel over the masts at dawn.",
        }
    ],
}


def test_an_evt_draft_becomes_orientation_and_box_entries_with_importance_unset():
    got = migrate.convert(EVT)
    assert got["schema"] == "pass2-v2" and got["migrated_from"] == migrate.V1_COPY
    assert [(e["id"], e["type"], e["seq"]) for e in got["entries"]] == [
        ("orientation", "orientation", 1),
        ("box:demo_002:3", "box", 2),
    ]
    assert got["entries"][0]["brief"] == "Morning." and got["entries"][1]["importance"] is None


def test_a_movie_draft_becomes_card_silent_and_an_empty_recap():
    got = migrate.convert(MOVIE)
    assert [e["type"] for e in got["entries"]] == ["card", "silent", "recap"]
    silent = got["entries"][1]
    assert (silent["at"], silent["gap"], silent["room"], silent["after"]) == (
        6.2,
        1.3,
        1.3,
        "demo_001:1",
    )
    assert got["entries"][2]["brief"] == "" and got["firstLineAt"] == 3.0


def test_the_export_rules_refuse_unset_importance_a_draft_allows_it():
    got = migrate.convert(EVT)
    skeleton = [
        {
            k: v
            for k, v in e.items()
            if k not in ("brief", "full") and not (k == "importance" and v is None)
        }
        for e in got["entries"]
    ]
    answer = {
        "entries": [
            {
                k: e[k]
                for k in ("id", "brief", "full", "importance")
                if k in e and (k != "importance" or e["type"] in pass2rules.PROPOSES)
            }
            for e in got["entries"]
        ]
    }
    checks = pass2rules.Checks(guarded=[], shown={}, script=[], literals=[], marks=[])
    cfg = pass2rules.defaults()
    assert pass2rules.validate_answer(answer, "evt", skeleton, checks, cfg, draft=True) == []
    assert {
        p["code"] for p in pass2rules.validate_answer(answer, "evt", skeleton, checks, cfg)
    } == {"importance"}


def test_migrate_keeps_the_v1_file_and_runs_once(tmp_path):
    (tmp_path / "pass2-draft.json").write_text(json.dumps(EVT), encoding="utf-8")
    assert migrate.migrate_scene(tmp_path) == "converted"
    assert json.loads((tmp_path / migrate.V1_COPY).read_text(encoding="utf-8")) == EVT
    assert (
        json.loads((tmp_path / "pass2-draft.json").read_text(encoding="utf-8"))["schema"]
        == "pass2-v2"
    )
    assert migrate.migrate_scene(tmp_path) == "already v2"
    assert migrate.migrate_scene(tmp_path / "nowhere") == "no draft"


@pytest.mark.parametrize(
    "raw",
    [
        b"{not json",
        b"[1, 2]",
        json.dumps(dict(EVT, kind="other")).encode(),
        json.dumps(dict(EVT, surprise=1)).encode(),
        json.dumps({k: v for k, v in EVT.items() if k != "scene"}).encode(),
        json.dumps(dict(MOVIE, lines=[dict(MOVIE["lines"][0], at="soon")])).encode(),
    ],
)
def test_a_corrupt_or_unexpected_v1_file_is_reported_and_left_alone(tmp_path, raw):
    (tmp_path / "pass2-draft.json").write_bytes(raw)
    with pytest.raises(migrate.MigrateError) as e:
        migrate.migrate_scene(tmp_path)
    assert tmp_path.name in str(e.value) and "Traceback" not in str(e.value)
    assert (tmp_path / "pass2-draft.json").read_bytes() == raw
    assert not (tmp_path / migrate.V1_COPY).exists()


def test_the_message_never_quotes_draft_text(tmp_path):
    bad = dict(EVT, surprise="SECRETWORDS")
    (tmp_path / "pass2-draft.json").write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(migrate.MigrateError) as e:
        migrate.migrate_scene(tmp_path)
    assert "SECRETWORDS" not in str(e.value) and "surprise" in str(e.value)


def _texty(doc, pairs):
    """Copy of doc with non-ASCII text and trailing whitespace; pairs are the (brief, full) of the summary, then lines."""
    out = json.loads(json.dumps(doc))
    out["summary"] = {"brief": pairs[0][0], "full": pairs[0][1]}
    for line, (b, f) in zip(out["lines"], pairs[1:], strict=True):
        line["brief"], line["full"] = b, f
    return out


def test_every_v1_text_lands_byte_for_byte_in_the_matching_field():
    evt = _texty(EVT, [("Matin été \n", "Un café — ok  \t"), ("Sac à dos ", "Le sac\nétait là. ")])
    got = {e["id"]: e for e in migrate.convert(evt)["entries"]}
    assert (got["orientation"]["brief"], got["orientation"]["full"]) == tuple(
        evt["summary"].values()
    )
    box = got["box:demo_002:3"]
    assert (box["brief"], box["full"]) == (evt["lines"][0]["brief"], evt["lines"][0]["full"])
    movie = _texty(
        MOVIE, [("Aube é \n", "Port à l'aube — "), ("Mouettes é ", "Au-dessus des mâts\t")]
    )
    got = {e["type"]: e for e in migrate.convert(movie)["entries"]}
    assert (got["card"]["brief"], got["card"]["full"]) == tuple(movie["summary"].values())
    silent = got["silent"]
    assert (silent["brief"], silent["full"]) == (
        movie["lines"][0]["brief"],
        movie["lines"][0]["full"],
    )


def test_a_converted_movie_draft_passes_the_draft_mode_rules():
    got = migrate.convert(MOVIE)
    skeleton = [
        {
            k: v
            for k, v in e.items()
            if k not in ("brief", "full") and not (k == "importance" and v is None)
        }
        for e in got["entries"]
    ]
    answer = {
        "entries": [
            {
                k: e[k]
                for k in ("id", "brief", "full", "importance")
                if k in e and (k != "importance" or e["type"] in pass2rules.PROPOSES)
            }
            for e in got["entries"]
        ]
    }
    checks = pass2rules.Checks(guarded=[], shown={}, script=[], literals=[], marks=[])
    cfg = pass2rules.defaults()
    assert pass2rules.validate_answer(answer, "movie", skeleton, checks, cfg, draft=True) == []


def test_a_crash_between_the_two_writes_reruns_to_converted(tmp_path):
    raw = json.dumps(EVT).encode()
    (tmp_path / "pass2-draft.json").write_bytes(raw)
    (tmp_path / migrate.V1_COPY).write_bytes(raw)  # the copy landed, the conversion did not
    assert migrate.migrate_scene(tmp_path) == "converted"
    assert (tmp_path / migrate.V1_COPY).read_bytes() == raw
    doc = json.loads((tmp_path / "pass2-draft.json").read_text(encoding="utf-8"))
    assert doc["schema"] == "pass2-v2"
    assert migrate.migrate_scene(tmp_path) == "already v2"


@pytest.mark.parametrize("key", ["at", "gap"])
def test_a_null_time_is_malformed_not_a_crash(tmp_path, key):
    bad = dict(MOVIE, lines=[dict(MOVIE["lines"][0], **{key: None})])
    (tmp_path / "pass2-draft.json").write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(migrate.MigrateError) as e:
        migrate.migrate_scene(tmp_path)
    assert tmp_path.name in str(e.value) and key in str(e.value)


def test_a_different_v1_copy_is_never_overwritten(tmp_path):
    (tmp_path / "pass2-draft.json").write_text(json.dumps(EVT), encoding="utf-8")
    (tmp_path / migrate.V1_COPY).write_text("older", encoding="utf-8")
    with pytest.raises(migrate.MigrateError):
        migrate.migrate_scene(tmp_path)
    assert (tmp_path / migrate.V1_COPY).read_text(encoding="utf-8") == "older"
    assert json.loads((tmp_path / "pass2-draft.json").read_text(encoding="utf-8")) == EVT
