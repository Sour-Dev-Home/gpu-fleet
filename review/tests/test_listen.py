"""The listening room's data and routes (ADR 0054). Invented lines, names and text only."""

import hashlib
import json

import pytest
from conftest import BASE, PORT, TOKEN
from fastapi.testclient import TestClient
from fleet_review import listen
from fleet_review.app import create_app
from fleet_review.media import Media

SHA = "a" * 64
LINES = [
    {"scene": "ch1-s001", "event": "e01_006_001", "order": 1, "t": 2.0, "end": 4.0, "score": 0.9},
    {"scene": "ch1-s001", "event": "e01_006_001", "order": 2, "t": 6.0, "end": 8.5, "score": 0.9},
    {"scene": "ch1-s002", "event": "e01_007_001", "order": 1, "t": 12.0, "end": 14.0, "score": 0.9},
    {"scene": "ch1-s002", "event": "e01_007_001", "order": 3, "t": 21.0, "end": 23.0, "score": 0.5},
]
ROWS = [
    {"scene": "e01_006_001", "source": "movie", "order": 1, "text": "The tide is turning early.", "voice": None, "label": "tam", "speakerName": "Tam"},
    {"scene": "e01_006_001", "source": "movie", "order": 2, "text": "Then we row before it does.", "voice": None, "label": "wren", "speakerName": "Wren"},
    {"scene": "e01_007_001", "source": "evt", "order": 1, "text": "The lamp is lit for the night.", "voice": True, "label": "tam", "speakerName": "Tam"},
    {"scene": "e01_007_001", "source": "evt", "order": 2, "text": "A quiet line nobody says aloud.", "voice": False, "label": "tam", "speakerName": "Tam"},
    {"scene": "e01_007_001", "source": "evt", "order": 3, "text": "Bring the cart round to the gate.", "voice": True, "label": "wren", "speakerName": "Wren"},
    {"scene": "e01_008_001", "source": "evt", "order": 1, "text": "Mind the step.", "voice": True, "label": "pell", "speakerName": "Pell"},
]  # fmt: skip
# pass 2's names.json shape: Tam's box reads "Lamplighter" until line 2 of ch1-s002 shows the name; Wren is shown
# in ch1-s001, an earlier scene, so from the start of ch1-s002.
NAMES = {
    "chapter": "ch1",
    "speakers": [
        {"speaker": "Tam", "box": "Lamplighter", "forms": [], "shown_from": {"scene": "ch1-s002", "order": 2}},
        {"speaker": "Wren", "box": "???", "forms": [], "shown_from": {"scene": "ch1-s001", "order": 2}},
    ],
}  # fmt: skip
PAYLOAD_KEYS = {
    "scene", "event", "kind", "chapter", "start", "end", "table", "lines", "unplaced", "shots", "draft",
    "draft_error", "machine", "machine_error", "corrected", "config", "cps", "rate", "model", "pass2_built",
    "cues", "notes", "clip_start",
}  # fmt: skip


def manifest(*shots: tuple[float, float]) -> str:
    """One piece per shot: (start, length)."""
    head = "shot\tpiece\tstart\tlength\tfile\tsha256\n"
    return head + "".join(
        f"{n:03d}\t1\t{a:.3f}\t{b:.3f}\tshots/{SHA}.mp4\t{SHA}\n"
        for n, (a, b) in enumerate(shots, 1)
    )


@pytest.fixture
def room(data):
    (data / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": LINES}), encoding="utf-8"
    )
    (data / "ch1" / "names.json").write_text(json.dumps(NAMES), encoding="utf-8")
    for scene, shots in (
        ("ch1-s001", [(0.0, 3.0), (3.0, 4.0), (7.0, 3.0)]),
        ("ch1-s002", [(10.0, 5.0), (15.0, 5.0), (20.0, 10.0)]),
    ):
        (data / scene).mkdir()
        (data / scene / "manifest.tsv").write_text(manifest(*shots), encoding="utf-8")
    (data / "table").mkdir()
    (data / "table" / "script-table.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in ROWS), encoding="utf-8"
    )
    return data


@pytest.fixture
def make_client(room, store):
    def make(table: bool = True, cues=None) -> TestClient:
        app = create_app(
            room,
            TOKEN,
            PORT,
            store=store,
            media=Media(room, run=lambda argv: None),
            table=room / "table" if table else None,
            cues=cues,
        )
        c = TestClient(app, base_url=BASE, raise_server_exceptions=False)
        assert c.get(f"/?t={TOKEN}", follow_redirects=False).status_code == 303
        return c

    return make


def texts() -> dict:
    return {
        "summary": {
            "brief": "A lamp burns over a quiet yard.",
            "full": "A single lamp burns over a quiet yard while carts wait by the wall.",
        },
        "lines": [
            {"event": "e01_007_001", "order": 1, "brief": "A cart rolls in.",
             "full": "A cart rolls in through the gate and stops by the lamp."},
            {"event": "e01_007_001", "order": 3, "brief": "The gate swings shut.",
             "full": "The gate swings shut behind the cart."},
        ],
    }  # fmt: skip


CREATE = {"action": "create"}
DRAFT_URL = "/api/scene/ch1-s002/draft"


def test_payload_for_an_in_engine_scene(make_client):
    r = make_client().get("/api/scene/ch1-s002/listen")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    p = r.json()
    assert set(p) == PAYLOAD_KEYS
    assert (p["kind"], p["start"], p["clip_start"], p["end"], p["table"], p["pass2_built"]) == (
        "evt", 10.0, 10.0, 30.0, True, False,
    )  # fmt: skip
    assert [
        (x["order"], x["speaker"], x["label"], x["occurrence"], x["voiced"]) for x in p["lines"]
    ] == [
        (1, "Lamplighter", "tam", 1, True),
        (3, "Wren", "wren", 1, True),
    ]
    assert p["unplaced"] == [
        {"event": "e01_007_001", "order": 2, "label": "tam", "speaker": "Tam", "voiced": False,
         "text": "A quiet line nobody says aloud."}
    ]  # fmt: skip
    assert p["shots"] == [
        {"shot": 1, "start": 10.0},
        {"shot": 2, "start": 15.0},
        {"shot": 3, "start": 20.0},
    ]
    assert p["draft"] is None and p["machine"] is None and p["corrected"] is None
    assert p["cps"] == 15.0 and p["config"]["snap_t"] == 1.0
    assert "window_close_stops_reading" in p["model"] and p["cues"] == []


def test_payload_clip_start_is_the_scene_start_snapped_to_the_proxy_grid(make_client, room, store):
    # ADR 0056: the preview's t=0 is the start floored to the 0.5 s grid; pass 2's start stays put.
    from fleet_review.sources import load_scenes

    sha = load_scenes(room)[1].sha256
    store.add("ch1-s002", "border.start", "set", 10.3, based_on=sha)
    p = make_client().get("/api/scene/ch1-s002/listen").json()
    assert (p["start"], p["clip_start"]) == (10.3, 10.0)


def test_speaker_names_come_from_names_json_only(make_client, room):
    (room / "ch1" / "names.json").unlink()
    p = make_client().get("/api/scene/ch1-s002/listen").json()
    assert [x["speaker"] for x in p["lines"]] == [None, None]
    assert [u["speaker"] for u in p["unplaced"]] == [None]
    assert any("names.json" in n for n in p["notes"])


def test_names_json_is_read_in_pass2s_shape(make_client, room):
    old = {"chapter": "ch1", "speakers": [{"speaker": "Tam", "forms": [], "shown_at": None}]}
    (room / "ch1" / "names.json").write_text(json.dumps(old), encoding="utf-8")
    r = make_client().get("/api/scene/ch1-s002/listen")
    assert r.status_code == 500 and "shown_from" in r.text


@pytest.mark.parametrize(
    "speaker",
    [
        {"speaker": "", "box": "???", "forms": [], "shown_from": None},
        {"speaker": " ", "box": "???", "forms": [], "shown_from": None},
        {"speaker": "Tam", "box": "???", "forms": [""], "shown_from": None},
    ],
)
def test_names_json_refuses_an_empty_name(make_client, room, speaker):
    """An empty guarded name would match every text, so the file is malformed, not read."""
    doc = {"chapter": "ch1", "speakers": [speaker]}
    (room / "ch1" / "names.json").write_text(json.dumps(doc), encoding="utf-8")
    r = make_client().get("/api/scene/ch1-s002/listen")
    assert r.status_code == 500 and "a speaker is" in r.text


def test_occurrence_counts_only_the_lines_the_recording_played():
    run = [
        {"scene": "s1", "event": "e1", "order": 1, "t": 1.0, "end": 2.0, "score": 0.9},
        {"scene": "s1", "event": "e1", "order": 4, "t": 5.0, "end": 6.0, "score": 0.9},
    ]
    rows = [
        {"scene": "e1", "source": "evt", "order": o, "text": "Invented.", "voice": v, "label": "tam",
         "speakerName": "Tam"}
        for o, v in ((1, True), (2, False), (3, True), (4, True))
    ]  # fmt: skip
    placed, unplaced = listen.scene_lines(run, "s1", "e1", rows)
    assert [(x["order"], x["occurrence"]) for x in placed] == [(1, 1), (4, 2)]
    assert [u["order"] for u in unplaced] == [2, 3]  # unvoiced, and an untaken branch
    assert all("occurrence" not in u for u in unplaced)


def test_without_the_table_unplaced_orders_are_inferred_and_nobody_is_named(make_client):
    p = make_client(table=False).get("/api/scene/ch1-s002/listen").json()
    assert p["table"] is False and [x["speaker"] for x in p["lines"]] == [None, None]
    assert [x["occurrence"] for x in p["lines"]] == [None, None]
    assert p["unplaced"] == [
        {
            "event": "e01_007_001",
            "order": 2,
            "label": None,
            "speaker": None,
            "voiced": None,
            "text": None,
        }
    ]
    assert any("--table" in n for n in p["notes"])


def test_a_scene_without_lines_json_still_plays(make_client, room):
    (room / "ch1" / "lines.json").unlink()
    c = make_client()
    p = c.get("/api/scene/ch1-s002/listen").json()
    assert p["lines"] == [] and "no segmenter run yet" in p["notes"]
    r = c.post(DRAFT_URL, json=CREATE)
    assert r.status_code == 409 and "lines.json" in r.json()["detail"]


def test_a_scene_whose_lines_are_all_unplaced(make_client, room):
    (room / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": LINES[:2]}), encoding="utf-8"
    )
    c = make_client()
    p = c.get("/api/scene/ch1-s002/listen").json()
    assert p["lines"] == [] and [u["order"] for u in p["unplaced"]] == [1, 2, 3]
    doc = c.post(DRAFT_URL, json=CREATE).json()["draft"]
    assert doc["lines"] == [] and doc["flags"] == []


@pytest.mark.parametrize("method, path", [
    ("get", "/api/scene/nope/listen"),
    ("post", "/api/scene/nope/draft"),
    ("post", "/api/scene/nope/pass2"),
])  # fmt: skip
def test_routes_refuse_a_scene_that_does_not_exist(make_client, method, path):
    c = make_client()
    r = c.get(path) if method == "get" else c.post(path, json=CREATE)
    assert r.status_code == 404


def test_create_draft_joins_shots_to_lines(make_client, room):
    c = make_client()
    r = c.post(DRAFT_URL, json=CREATE)
    assert r.status_code == 200, r.text
    doc = json.loads((room / "ch1-s002" / "pass2-draft.json").read_text(encoding="utf-8"))
    assert doc == r.json()["draft"]
    assert (doc["scene"], doc["producer"], doc["kind"], doc["snap_t"]) == (
        "ch1-s002",
        "hand",
        "evt",
        1.0,
    )
    assert doc["summary"] == {"brief": "", "full": ""}
    assert [
        (e["order"], e["shots"], e["label"], e["occurrence"], e["brief"]) for e in doc["lines"]
    ] == [
        (1, [2], "tam", 1, ""),
        (3, [3], "wren", 1, ""),
    ]
    assert doc["flags"] == [{"flag": "join-low", "reasons": [
        "line e01_007_001:3 scores 0.50, under 0.6",
        "shot 3 starts 0.00 s from line e01_007_001:3's boundary",
    ]}]  # fmt: skip
    assert c.post(DRAFT_URL, json=CREATE).status_code == 409, "a draft is never overwritten"


def test_create_draft_needs_the_shots_and_takes_no_other_fields(make_client, room):
    c = make_client()
    assert c.post(DRAFT_URL, json={"action": "create", "snap_t": 2}).status_code == 400
    (room / "ch1-s002" / "manifest.tsv").unlink()
    r = c.post(DRAFT_URL, json=CREATE)
    assert r.status_code == 409 and "manifest.tsv" in r.json()["detail"]


def test_save_draft_writes_the_texts_atomically(make_client, room):
    c = make_client()
    c.post(DRAFT_URL, json=CREATE)
    r = c.post(DRAFT_URL, json={"action": "save", **texts()})
    assert r.status_code == 200, r.text
    doc = json.loads((room / "ch1-s002" / "pass2-draft.json").read_text(encoding="utf-8"))
    assert (
        doc["summary"] == texts()["summary"] and doc["lines"][1]["brief"] == "The gate swings shut."
    )
    assert doc["lines"][1]["shots"] == [3], "code owns the shots; an edit changes text only"
    assert [p.name for p in (room / "ch1-s002").iterdir() if p.name.endswith(".tmp")] == []


def test_a_hand_draft_may_keep_a_text_empty(make_client):
    c = make_client()
    c.post(DRAFT_URL, json=CREATE)
    t = texts()
    t["lines"][0]["full"] = ""
    assert c.post(DRAFT_URL, json={"action": "save", **t}).status_code == 200


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda t: t["summary"].update(brief="x" * 121), "summary brief is 121 characters; the cap is 120"),
        (lambda t: t["lines"][0].update(brief="Tam lifts the lamp."), "names Tam, whom the game has not shown yet"),
        (lambda t: t["lines"][1].update(full="Bring the cart round to the gate, now."), "repeats 6 or more words"),
        (lambda t: t["lines"].pop(), "missing entry: e01_007_001:3"),
        (lambda t: t["lines"][0].update(colour="red"), "unknown: colour"),
    ],
    ids=["over cap", "unshown name", "script run", "missing entry", "unknown line key"],
)  # fmt: skip
def test_save_draft_refuses_and_leaves_the_file(make_client, room, change, message):
    c = make_client()
    c.post(DRAFT_URL, json=CREATE)
    before = (room / "ch1-s002" / "pass2-draft.json").read_bytes()
    t = texts()
    change(t)
    r = c.post(DRAFT_URL, json={"action": "save", **t})
    assert r.status_code == 400 and message in r.json()["detail"]
    assert (room / "ch1-s002" / "pass2-draft.json").read_bytes() == before


def test_save_draft_refuses_unknown_body_keys(make_client):
    c = make_client()
    c.post(DRAFT_URL, json=CREATE)
    r = c.post(DRAFT_URL, json={"action": "save", **texts(), "colour": "red"})
    assert r.status_code == 400 and "unknown keys: colour" in r.json()["detail"]
    assert c.post(DRAFT_URL, json={"action": "publish"}).status_code == 400


def test_save_draft_without_the_table_explains(make_client):
    c = make_client(table=False)
    c.post(DRAFT_URL, json=CREATE)
    r = c.post(DRAFT_URL, json={"action": "save", **texts()})
    assert r.status_code == 400 and "start fleet-review with --table" in r.json()["detail"]


def test_a_draft_file_with_unknown_keys_is_reported_not_served(make_client, room):
    c = make_client()
    c.post(DRAFT_URL, json=CREATE)
    path = room / "ch1-s002" / "pass2-draft.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["colour"] = "red"
    path.write_text(json.dumps(doc), encoding="utf-8")
    p = c.get("/api/scene/ch1-s002/listen").json()
    assert p["draft"] is None and "unknown keys: colour" in p["draft_error"]
    r = c.post(DRAFT_URL, json={"action": "save", **texts()})
    assert r.status_code == 409 and "unknown keys: colour" in r.json()["detail"]


def test_a_movie_draft_flags_a_brief_longer_than_its_gap(make_client):
    c = make_client()
    doc = c.post("/api/scene/ch1-s001/draft", json=CREATE).json()["draft"]
    assert [(e["order"], e["shots"], e["at"], e["gap"]) for e in doc["lines"]] == [
        (1, [2], 4.0, 2.0),
        (2, [3], 8.5, 1.5),
    ]
    assert doc["firstLineAt"] == 2.0 and doc["flags"] == []
    t = {
        "summary": {"brief": "A boat waits at a grey shore.",
                    "full": "A small boat waits at a grey shore under low cloud."},
        "lines": [
            {"event": "e01_006_001", "order": 1,
             "brief": "Oars dip and lift as the boat noses out past the moored rafts.",
             "full": "Oars dip and lift as the boat noses out past the moored rafts."},
            {"event": "e01_006_001", "order": 2, "brief": "Ashore.", "full": "The shore falls away behind."},
        ],
    }  # fmt: skip
    r = c.post("/api/scene/ch1-s001/draft", json={"action": "save", **t})
    assert r.status_code == 200, r.text
    (flag,) = r.json()["draft"]["flags"]
    assert flag["flag"] == "gap-overflow" and len(flag["reasons"]) == 1
    assert flag["reasons"][0].startswith("line e01_006_001:1: the brief needs ")
    assert flag["reasons"][0].endswith("the gap is 2.0 s less a 0.5 s margin")


def test_speech_rate_is_written_then_read_with_the_fallback(make_client, room):
    c = make_client()
    body = {"voice": "Test voice", "rate_setting": 1.0,
            "samples": [{"chars": 30, "seconds": 2.0}, {"chars": 12, "seconds": 1.0}]}  # fmt: skip
    r = c.post("/api/speech-rate", json=body)
    want = {"voice": "Test voice", "rate_setting": 1.0, "chars_per_s": 14.0, "samples": 2}
    assert r.json() == want
    path = room / "review" / "speech-rate.json"
    assert json.loads(path.read_text(encoding="utf-8")) == want
    assert c.get("/api/scene/ch1-s002/listen").json()["cps"] == 14.0
    path.unlink()
    assert c.get("/api/scene/ch1-s002/listen").json()["cps"] == 15.0


OK_SAMPLE = [{"chars": 10, "seconds": 1.0}]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"voice": "v", "rate_setting": 1.0, "samples": []},
        {"voice": "v", "rate_setting": 1.0, "samples": [{"chars": 0, "seconds": 1.0}]},
        {"voice": "v", "rate_setting": 1.0, "samples": [{"chars": 10, "seconds": -1.0}]},
        {"voice": "v", "rate_setting": 50, "samples": OK_SAMPLE},
        {"voice": "", "rate_setting": 1.0, "samples": OK_SAMPLE},
        {"voice": "v", "rate_setting": 1.0, "samples": OK_SAMPLE, "extra": 1},
    ],
)
def test_speech_rate_refuses_bad_bodies(make_client, room, body):
    assert make_client().post("/api/speech-rate", json=body).status_code == 400
    assert not (room / "review" / "speech-rate.json").exists()


def test_save_t_writes_the_local_config(make_client, room):
    c = make_client()
    assert c.post("/api/pass2-config", json={"snap_t": 1.25}).json()["snap_t"] == 1.25
    path = room / "review" / "pass2-config.json"
    assert json.loads(path.read_text(encoding="utf-8")) == {"snap_t": 1.25}
    assert c.get("/api/scene/ch1-s002/listen").json()["config"]["snap_t"] == 1.25
    bad_bodies = (
        {"snap_t": 9}, {"snap_t": "1"}, {"snap_t": True}, {"snap_t": 1.0, "low_score": 1}, {"T": 1.0}, {},
    )  # fmt: skip
    for bad in bad_bodies:
        assert c.post("/api/pass2-config", json=bad).status_code == 400, bad


def test_a_local_config_with_an_unknown_key_is_a_pipeline_problem(make_client, room):
    (room / "review" / "pass2-config.json").write_text('{"T": 1.0}', encoding="utf-8")
    r = make_client().get("/api/scene/ch1-s002/listen")
    assert r.status_code == 500 and "unknown keys: T" in r.text


@pytest.mark.parametrize(
    ("local", "says"), [("[1.0]", "not a JSON object"), ('{"T": 1.0}', "unknown keys: T")]
)
def test_save_t_writes_nothing_over_a_bad_local_config(make_client, room, local, says):
    path = room / "review" / "pass2-config.json"
    path.write_text(local, encoding="utf-8")
    r = make_client().post("/api/pass2-config", json={"snap_t": 1.5})
    assert r.status_code == 500 and says in r.text
    assert path.read_text(encoding="utf-8") == local


def test_a_local_config_may_set_any_known_key_and_save_t_keeps_it(make_client, room):
    path = room / "review" / "pass2-config.json"
    path.write_text('{"low_score": 0.5}', encoding="utf-8")
    c = make_client()
    cfg = c.get("/api/scene/ch1-s002/listen").json()["config"]
    assert (cfg["low_score"], cfg["snap_t"]) == (0.5, 1.0)
    c.post("/api/pass2-config", json={"snap_t": 1.5})
    assert json.loads(path.read_text(encoding="utf-8")) == {"low_score": 0.5, "snap_t": 1.5}


def write_machine(room, brief: str = "A lamp burns over a quiet yard.") -> dict:
    """An invented pass2.json, written with indent=1 so its bytes differ from json.dumps(doc)."""
    doc = {
        "scene": "ch1-s002", "kind": "evt", "key": "k", "model": "test-model",
        "model_digest": "sha256:" + "0" * 64, "prompt_version": "pass2-v1", "flags": [],
        "producer": "fleet-pass2", "names_sha256": "1" * 64,
        "summary": {"brief": brief, "full": "A single lamp burns over a quiet yard."},
        "lines": [
            {"event": "e01_007_001", "order": 1, "label": "tam", "occurrence": 1, "shots": [2],
             "brief": "A cart rolls in.", "full": "A cart rolls in and stops."},
            {"event": "e01_007_001", "order": 3, "label": "wren", "occurrence": 1, "shots": [3],
             "brief": "The gate shuts.", "full": "The gate shuts behind the cart."},
        ],
    }  # fmt: skip
    (room / "ch1-s002" / "pass2.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return doc


def test_pass2_edits_go_to_the_corrections_log(make_client, room, store):
    doc = write_machine(room)
    file_sha = hashlib.sha256((room / "ch1-s002" / "pass2.json").read_bytes()).hexdigest()
    c = make_client()
    r = c.post("/api/scene/ch1-s002/pass2", json={"action": "save", **texts()})
    assert r.status_code == 200, r.text
    corr = store.effective("ch1-s002", "pass2")
    assert (corr.kind, corr.based_on, corr.producer) == ("set", file_sha, "test-model")
    p = c.get("/api/scene/ch1-s002/listen").json()
    assert p["corrected"] == corr.value and p["machine"] == doc
    on_disk = json.loads((room / "ch1-s002" / "pass2.json").read_text(encoding="utf-8"))
    assert on_disk == doc, "pass2.json is never written"
    write_machine(room, brief="A different lamp.")
    p = c.get("/api/scene/ch1-s002/listen").json()
    assert p["corrected"] is None and any("pass 2 ran again" in n for n in p["notes"])


def test_accepting_pass2_as_is_records_a_confirm(make_client, room, store):
    doc = write_machine(room)
    r = make_client().post(
        "/api/scene/ch1-s002/pass2", json={"action": "save", **listen.texts_of(doc)}
    )
    assert r.status_code == 200 and store.effective("ch1-s002", "pass2").kind == "confirm"


def test_a_pass2_edit_keeps_its_reason_in_the_corrections_log(make_client, room, store):
    write_machine(room)
    body = {"action": "save", **texts(), "reason": "the cart is a wagon"}
    assert make_client().post("/api/scene/ch1-s002/pass2", json=body).status_code == 200
    assert store.effective("ch1-s002", "pass2").reason == "the cart is a wagon"


def test_a_pass2_edit_refuses_unknown_keys(make_client, room, store):
    write_machine(room)
    body = {"action": "save", **texts(), "note": "x"}
    r = make_client().post("/api/scene/ch1-s002/pass2", json=body)
    assert r.status_code == 400 and r.json()["detail"] == "unknown keys: note"
    assert store.effective("ch1-s002", "pass2") is None


def test_pass2_edits_need_pass2_json_and_refuse_empty_text(make_client, room):
    c = make_client()
    assert (
        c.post("/api/scene/ch1-s002/pass2", json={"action": "save", **texts()}).status_code == 404
    )
    write_machine(room)
    t = texts()
    t["lines"][0]["full"] = ""
    r = c.post("/api/scene/ch1-s002/pass2", json={"action": "save", **t})
    assert r.status_code == 400 and "full is empty" in r.json()["detail"]


def test_cue_files_are_served_from_the_allow_list_only(make_client, tmp_path):
    cues = tmp_path / "cues"
    cues.mkdir()
    (cues / "detail.wav").write_bytes(b"RIFF\x00\x00\x00\x00WAVE")
    (cues / "notes.txt").write_text("not a cue", encoding="utf-8")
    c = make_client(cues=cues)
    assert c.get("/api/scene/ch1-s002/listen").json()["cues"] == ["detail.wav"]
    r = c.get("/media/cue/detail.wav")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert c.get("/media/cue/notes.txt").status_code == 404
    assert c.get("/media/cue/..%2Fdetail.wav").status_code == 404


def test_the_listen_page_is_served_and_404_for_an_unknown_scene(make_client):
    c = make_client()
    r = c.get("/scene/ch1-s002/listen")
    assert r.status_code == 200 and "id=entries-body" in r.text
    assert c.get("/scene/nope/listen").status_code == 404
