"""The scene editor's drafts and actions (ADR 0100), on ch1-s001, the fixtures' movie scene. Invented text only:
Tam is not shown in ch1-s001 (test_listen.NAMES), so naming Tam is a hard problem."""

import json
import os
from pathlib import Path

import pytest
from fleet_review import editor, listen, pass2rules
from fleet_review.sources import SourceError
from test_listen import make_client, room  # noqa: F401  (fixtures)

GOLDEN_FAILED = Path(__file__).parent / "golden" / "pass2v2" / "failed-v1.json"

URL = "/api/scene/ch1-s001/edit"
IDS = ["card", "silent:1", "silent:2", "recap"]


@pytest.fixture(autouse=True)
def keep_every_cue(room):  # noqa: F811
    """These tests are about drafts, not about merging: the fixture scene's two short gaps stay two cues (ADR 0114)."""
    (room / "review").mkdir(exist_ok=True)
    (room / "review" / "pass2-config.json").write_text('{"cue_min_chars": 0}', encoding="utf-8")


def start(c, origin="blank"):
    r = c.post(URL, json={"action": "start", "from": origin})
    assert r.status_code == 200, r.text
    return r.json()


def texts(doc, over=None) -> list[dict]:
    """An answer for the draft's entries with invented texts; over: {id: fields} to change one entry."""
    out = []
    for e in doc["entries"]:
        a = {"id": e["id"], "brief": "Gulls wheel over the pier.",
             "full": "Gulls wheel low over the wooden pier at dusk."}  # fmt: skip
        if e["type"] == "silent":
            a["importance"] = "detail"
        out.append(a | (over or {}).get(e["id"], {}))
    return out


def merged(p, over=None) -> list[dict]:
    return [{**e, **{k: v for k, v in a.items() if k != "id"}}
            for e, a in zip(p["draft"]["entries"], texts(p["draft"], over), strict=True)]  # fmt: skip


def model_pass2(room, c) -> bytes:  # noqa: F811  (room: the fixture's folder)
    """An invented pass 2 answer for ch1-s001 written as pass2.json from a blank draft's skeleton; its bytes."""
    p = start(c)
    (room / "ch1-s001" / listen.DRAFT).unlink()
    doc = {"schema": "pass2-v2", "scene": "ch1-s001", "kind": "movie", "key": "k", "model": "m:1",
           "model_digest": "d", "prompt_version": "pass2-v4", "names_sha256": "n", "bible_sha256": "b",
           "checks": p["checks"], "flags": p["draft"]["flags"], "entries": merged(p)}  # fmt: skip
    if "firstLineAt" in p["draft"]:
        doc["firstLineAt"] = p["draft"]["firstLineAt"]
    raw = json.dumps(doc, indent=1).encode()
    (room / "ch1-s001" / listen.MACHINE).write_bytes(raw)
    return raw


def failed_file(room, c, over=None) -> dict:  # noqa: F811
    p = start(c)
    (room / "ch1-s001" / listen.DRAFT).unlink()
    doc = {"schema": "pass2-failed-v1", "scene": "ch1-s001", "kind": "movie", "key": "k",
           "prompt_version": "pass2-v4", "model": "m:1", "entries": merged(p, over),
           "problems": [{"id": "silent:1", "code": "name"}]}  # fmt: skip
    (room / "ch1-s001" / editor.FAILED).write_text(json.dumps(doc), encoding="utf-8")
    return doc


EVT_URL = "/api/scene/ch1-s002/edit"


def evt_texts(doc, over=None) -> list[dict]:
    """Invented texts for an in-engine draft: importance on every type that proposes one (box and silent)."""
    out = []
    for e in doc["entries"]:
        a = {"id": e["id"], "brief": "Gulls wheel over the pier.",
             "full": "Gulls wheel low over the wooden pier at dusk."}  # fmt: skip
        if e["type"] in pass2rules.PROPOSES:
            a["importance"] = "detail"
        out.append(a | (over or {}).get(e["id"], {}))
    return out


def evt_saved(c, over=None) -> dict:
    r = c.post(EVT_URL, json={"action": "start", "from": "blank"})
    assert r.status_code == 200, r.text
    p = r.json()
    r = c.post(
        EVT_URL,
        json={"action": "save", "base": p["draft_sha"], "entries": evt_texts(p["draft"], over)},
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_only_a_leftover_scene_has_no_editor(make_client):  # noqa: F811
    c = make_client()
    assert c.get("/api/scene/nope/edit").status_code == 404
    assert c.get(EVT_URL).status_code == 200 and c.get("/scene/ch1-s002/edit").status_code == 200


def test_an_in_engine_draft_is_built_from_the_in_engine_skeleton(make_client, room):  # noqa: F811
    c = make_client()
    p = c.post(EVT_URL, json={"action": "start", "from": "blank"}).json()
    d = p["draft"]
    assert (d["kind"], d["producer"], d["started_from"]) == ("evt", "hand", "blank")
    assert d["entries"][0]["type"] == "orientation"
    assert {e["type"] for e in d["entries"]} <= {"orientation", "box", "silent", "choice"}
    assert p["scene"]["kind"] == "evt"


def test_in_engine_save_and_use_apply_the_in_engine_rules(make_client, room):  # noqa: F811
    c = make_client()
    three = "Gulls wheel over the pier. Boats rock in the swell. A bell rings far off."
    p = evt_saved(
        c, {"orientation": {"full": three}}
    )  # a setup of three sentences: hard (ADR 0115)
    r = c.post(EVT_URL, json={"action": "use", "base": p["draft_sha"]})
    assert r.status_code == 400 and "setup" in r.json()["detail"]
    assert not (room / "ch1-s002" / listen.MACHINE).exists()
    # a movie's cue rule is not an in-engine rule: a one-word silent brief is no fragment here
    (room / "ch1-s002" / listen.DRAFT).unlink()
    c.post(EVT_URL, json={"action": "start", "from": "blank"})
    d = json.loads((room / "ch1-s002" / listen.DRAFT).read_text(encoding="utf-8"))
    quiet = {e["id"]: {"brief": "Gulls."} for e in d["entries"] if e["type"] == "silent"}
    assert quiet, "the fixture scene has a quiet moment"
    mv = saved(c, {"silent:1": {"brief": "Gulls."}})  # on a movie cue the same brief is a fragment
    assert "fragment" in {x["code"] for x in mv["problems"]}
    p = evt_saved_again(
        c, room, {"orientation": {"full": "Gulls wheel low over the pier."}, **quiet}
    )
    assert c.post(EVT_URL, json={"action": "use", "base": p["draft_sha"]}).status_code == 200


def evt_saved_again(c, room, over):  # noqa: F811
    (room / "ch1-s002" / listen.DRAFT).unlink()
    return evt_saved(c, over)


def test_every_kind_the_reference_set_may_hold_can_be_used(make_client, room):  # noqa: F811
    """The guard (ADR 0136): ADR 0134's reference set holds movie and in-engine scenes, so Use must write a hand-made
    pass2.json for both, with the inputs record and the file it replaced kept."""
    c = make_client()
    assert set(pass2rules.KIND_TYPES) == {
        "movie",
        "evt",
    }  # the kinds a pass 2 scene has: each has an editor
    assert all(editor.has_editor(k) for k in pass2rules.KIND_TYPES)
    for scene, kind, url in (("ch1-s001", "movie", URL), ("ch1-s002", "evt", EVT_URL)):
        r = c.post(url, json={"action": "start", "from": "blank"})
        assert r.status_code == 200, (kind, r.text)
        d = r.json()["draft"]
        answers = evt_texts(d)
        if kind == "movie":
            answers = texts(d)
        r = c.post(url, json={"action": "save", "base": r.json()["draft_sha"], "entries": answers})
        assert r.status_code == 200, (kind, r.text)
        r = c.post(url, json={"action": "use", "base": r.json()["draft_sha"]})
        assert r.status_code == 200, (kind, r.text)
        doc, _ = listen.load_machine(room / scene)
        assert (doc["producer"], doc["kind"]) == ("hand", kind)
        assert doc["based_on"] and isinstance(doc["inputs_sha256"], str)
        assert r.json()["in_use"] is True


def test_start_blank_builds_the_skeleton_and_never_overwrites(make_client, room):  # noqa: F811
    c = make_client()
    p = start(c)
    d = p["draft"]
    assert (d["schema"], d["producer"], d["started_from"], d["kind"]) == (
        "pass2-v2",
        "hand",
        "blank",
        "movie",
    )
    assert [e["id"] for e in d["entries"]] == IDS
    assert all(e["brief"] == "" and e["full"] == "" for e in d["entries"])
    assert json.loads((room / "ch1-s001" / listen.DRAFT).read_text(encoding="utf-8")) == d
    assert p["draft_sha"] == editor.sha_of(room / "ch1-s001" / listen.DRAFT)
    r = c.post(URL, json={"action": "start", "from": "blank"})
    assert r.status_code == 409 and "already has a draft" in r.json()["detail"]


def test_start_from_the_model_copies_its_texts_and_checks(make_client, room):  # noqa: F811
    c = make_client()
    assert (
        c.post(URL, json={"action": "start", "from": "model"}).status_code == 409
    )  # no pass2.json yet
    raw = model_pass2(room, c)
    model = json.loads(raw)
    p = start(c, "model")
    assert p["draft"]["started_from"] == "model" and p["draft"]["checks"] == model["checks"]
    assert [(e["brief"], e["full"]) for e in p["draft"]["entries"]] == [
        (e["brief"], e["full"]) for e in model["entries"]
    ]
    assert (room / "ch1-s001" / listen.MACHINE).read_bytes() == raw, (
        "starting never touches pass2.json"
    )


def test_start_from_the_failed_answer_lays_its_texts_on_the_skeleton(make_client, room):  # noqa: F811
    c = make_client()
    assert (
        c.post(URL, json={"action": "start", "from": "failed"}).status_code == 409
    )  # no failed file
    failed_file(room, c, {"silent:1": {"brief": "Tam rows out to the pier."}})
    p = start(c, "failed")
    by = {e["id"]: e for e in p["draft"]["entries"]}
    assert (
        p["draft"]["started_from"] == "failed"
        and by["silent:1"]["brief"] == "Tam rows out to the pier."
    )
    assert by["silent:1"]["importance"] == "detail"
    assert any(
        (x["id"], x["code"], x["field"]) == ("silent:1", "name", "brief") for x in p["problems"]
    )


def test_a_failed_answer_on_other_entries_is_refused(make_client, room):  # noqa: F811
    c = make_client()
    doc = failed_file(room, c)
    doc["entries"] = doc["entries"][:2]
    (room / "ch1-s001" / editor.FAILED).write_text(json.dumps(doc), encoding="utf-8")
    r = c.post(URL, json={"action": "start", "from": "failed"})
    assert r.status_code == 409 and editor.FAILED in r.json()["detail"]
    assert not (room / "ch1-s001" / listen.DRAFT).exists()


def test_the_payload_offers_only_the_sources_there_are(make_client, room):  # noqa: F811
    c = make_client()
    p = c.get(URL).json()
    assert p["draft"] is None and p["sources"] == {"model": False, "failed": False}
    assert p["scene"] == {"id": "ch1-s001", "chapter": "ch1", "kind": "movie", "start": 0.0, "end": 10.0,
                          "clip_start": 0.0}  # fmt: skip
    failed_file(room, c)
    model_pass2(room, c)
    assert c.get(URL).json()["sources"] == {"model": True, "failed": True}


def test_save_writes_the_texts_and_keeps_hard_problems(make_client, room):  # noqa: F811
    c = make_client()
    p = start(c)
    body = {"action": "save", "base": p["draft_sha"],
            "entries": texts(p["draft"], {"silent:1": {"brief": "Tam rows out to the pier."}})}  # fmt: skip
    r = c.post(URL, json=body)
    assert r.status_code == 200, r.text
    saved = json.loads((room / "ch1-s001" / listen.DRAFT).read_text(encoding="utf-8"))
    assert {e["id"]: e["brief"] for e in saved["entries"]}[
        "silent:1"
    ] == "Tam rows out to the pier."
    got = r.json()
    assert got["draft_sha"] == editor.sha_of(room / "ch1-s001" / listen.DRAFT) != p["draft_sha"]
    assert any(
        (x["id"], x["code"], x["field"]) == ("silent:1", "name", "brief") for x in got["problems"]
    )


def test_save_with_an_old_hash_is_refused_and_leaves_the_file(make_client, room):  # noqa: F811
    c = make_client()
    p = start(c)
    path = room / "ch1-s001" / listen.DRAFT
    first = {"action": "save", "base": p["draft_sha"], "entries": texts(p["draft"])}
    assert c.post(URL, json=first).status_code == 200
    raw = path.read_bytes()
    second = {"action": "save", "base": p["draft_sha"],
              "entries": texts(p["draft"], {"card": {"brief": "A pier."}})}  # fmt: skip
    r = c.post(URL, json=second)
    assert r.status_code == 409 and r.json()["detail"] == editor.CHANGED
    assert path.read_bytes() == raw


def test_save_refuses_a_shape_problem_and_a_bad_importance(make_client, room):  # noqa: F811
    c = make_client()
    p = start(c)
    path = room / "ch1-s001" / listen.DRAFT
    raw = path.read_bytes()
    short = {"action": "save", "base": p["draft_sha"], "entries": texts(p["draft"])[:3]}
    r = c.post(URL, json=short)
    assert r.status_code == 400 and "recap has no text" in r.json()["detail"]
    bad = {"action": "save", "base": p["draft_sha"],
           "entries": texts(p["draft"], {"silent:1": {"importance": "maybe"}})}  # fmt: skip
    assert c.post(URL, json=bad).status_code == 400
    empty = {"action": "save", "base": p["draft_sha"],
             "entries": texts(p["draft"], {"silent:1": {"importance": None, "brief": ""}})}  # fmt: skip
    assert c.post(URL, json=empty).status_code == 200, (
        "a draft may keep a text empty and importance unset"
    )
    assert path.read_bytes() != raw


def test_unknown_actions_and_keys_are_400(make_client):  # noqa: F811
    c = make_client()
    assert c.post(URL, json={"action": "publish"}).status_code == 400
    r = c.post(URL, json={"action": "start", "from": "blank", "colour": "red"})
    assert r.status_code == 400 and "colour" in r.json()["detail"]
    assert c.post(URL, json={"action": "start", "from": "elsewhere"}).status_code == 400


def test_a_v1_draft_is_reported_not_opened(make_client, room):  # noqa: F811
    c = make_client()
    v1 = {"scene": "ch1-s001", "kind": "movie", "producer": "hand", "snap_t": 1.0, "flags": [],
          "summary": {"brief": "", "full": ""}, "lines": []}  # fmt: skip
    (room / "ch1-s001" / listen.DRAFT).write_text(json.dumps(v1), encoding="utf-8")
    p = c.get(URL).json()
    assert p["draft"] is None and "migrate-drafts" in p["draft_error"]
    assert c.post(URL, json={"action": "start", "from": "blank"}).status_code == 409


def test_the_payload_carries_the_checks_and_the_problems_use_would_find(make_client):  # noqa: F811
    c = make_client()
    start(c)
    p = c.get(URL).json()
    assert "Tam" in p["checks"]["guarded"] and p["checks"]["script"]
    assert {x["code"] for x in p["problems"]} >= {"empty", "importance"}
    assert p["in_use"] is False and p["hand"] is False and p["no_script"] is False
    assert {"patterns", "allowed"} == set(p["scaffolding"])
    # the page's Save and over-cap rules come from the server, so the two cannot drift (final review T9-2)
    assert p["save_refuses"] == sorted(editor.SAVE_REFUSES) and p["soft"] == sorted(editor.SOFT)


def test_use_without_the_script_table_is_refused_when_the_draft_has_no_checks(make_client, room):  # noqa: F811
    # final review I2: a blank or failed draft's script-run check needs the table; without it Use would store a
    # hand-made pass2.json whose copied-dialogue check passed on an empty script
    c = make_client(table=False)
    p = saved(c)
    assert p["no_script"] is True
    r = c.post(URL, json={"action": "use", "base": p["draft_sha"]})
    assert r.status_code == 400 and r.json()["detail"] == pass2rules.NO_SCRIPT
    assert not (room / "ch1-s001" / listen.MACHINE).exists()


def test_a_draft_started_from_the_model_keeps_its_checks_and_needs_no_table(make_client, room):  # noqa: F811
    model_pass2(room, make_client())
    c = make_client(table=False)
    p = start(c, "model")
    assert p["no_script"] is False and p["draft"]["checks"]["script"]
    assert use(c, p)["in_use"] is True


def test_a_failed_answer_left_behind_by_a_later_run_is_treated_as_absent(make_client, room):  # noqa: F811
    c = make_client()
    failed_file(room, c)
    model_pass2(room, c)
    d = room / "ch1-s001"
    machine = json.loads((d / listen.MACHINE).read_text(encoding="utf-8"))
    machine["key"] = "newer"  # a later run cached or wrote a scene under another key
    (d / listen.MACHINE).write_text(json.dumps(machine), encoding="utf-8")
    old = (d / listen.MACHINE).stat().st_mtime - 100
    os.utime(d / editor.FAILED, (old, old))
    assert c.get(URL).json()["sources"]["failed"] is False
    r = c.post(URL, json={"action": "start", "from": "failed"})
    assert r.status_code == 409 and "no failed answer" in r.json()["detail"]
    new = (d / listen.MACHINE).stat().st_mtime + 100  # a failure after that pass2.json is current
    os.utime(d / editor.FAILED, (new, new))
    assert c.get(URL).json()["sources"]["failed"] is True
    assert c.post(URL, json={"action": "start", "from": "failed"}).status_code == 200


def saved(c, over=None) -> dict:
    """A started blank draft saved with the invented texts; the response."""
    p = start(c)
    r = c.post(
        URL, json={"action": "save", "base": p["draft_sha"], "entries": texts(p["draft"], over)}
    )
    assert r.status_code == 200, r.text
    return r.json()


def use(c, p) -> dict:
    r = c.post(URL, json={"action": "use", "base": p["draft_sha"]})
    assert r.status_code == 200, r.text
    return r.json()


def test_use_refuses_a_draft_with_a_hard_problem_naming_codes_only(make_client, room):  # noqa: F811
    c = make_client()
    p = saved(c, {"silent:1": {"brief": "Tam rows out to the pier."}})
    r = c.post(URL, json={"action": "use", "base": p["draft_sha"]})
    assert r.status_code == 400 and r.json()["detail"] == "the draft still has problems: name"
    assert not (room / "ch1-s001" / listen.MACHINE).exists()


def test_use_refuses_a_silent_entry_without_importance(make_client, room):  # noqa: F811
    c = make_client()
    p = saved(c, {"silent:1": {"importance": None}})
    r = c.post(URL, json={"action": "use", "base": p["draft_sha"]})
    assert r.status_code == 400 and r.json()["detail"] == "the draft still has problems: importance"


def test_use_refuses_a_draft_on_other_entries_than_the_scene_has_now(make_client, room):  # noqa: F811
    c = make_client()
    saved(c)
    path = room / "ch1-s001" / listen.DRAFT
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["entries"] = [e for e in doc["entries"] if e["id"] != "silent:2"]
    listen.write_json_atomic(path, doc)
    sha = editor.sha_of(path)
    r = c.post(URL, json={"action": "use", "base": sha})
    assert r.status_code == 400 and r.json()["detail"] == "the draft still has problems: skeleton"
    assert not (room / "ch1-s001" / listen.MACHINE).exists()


def test_use_writes_the_hand_made_pass2_and_keeps_the_old_one(make_client, room):  # noqa: F811
    c = make_client()
    old = model_pass2(room, c)
    failed_file(room, c)
    (room / "ch1-s001" / listen.DRAFT).unlink(missing_ok=True)
    p = saved(c)
    got = use(c, p)
    d = room / "ch1-s001"
    doc, _ = listen.load_machine(d)
    assert (doc["producer"], doc["model"], doc["key"], doc["prompt_version"], doc["model_digest"]) == (
        "hand", None, None, None, None,
    )  # fmt: skip
    assert doc["based_on"] == p["draft_sha"] and doc["started_from"] == "blank"
    assert "Tam" in doc["checks"]["guarded"]
    assert (d / editor.BEFORE).read_bytes() == old and not (d / editor.FAILED).exists()
    kept = {"kept": editor.BEFORE, "kept_sha": editor.sha_of(d / editor.BEFORE)}
    assert got["result"] == {"state": got["state"], **kept}
    assert got["in_use"] is True and got["hand"] is True


def test_undo_use_restores_the_replaced_file(make_client, room):  # noqa: F811
    c = make_client()
    old = model_pass2(room, c)
    got = use(c, saved(c))
    r = c.post(URL, json={"action": "undo-use", **got["result"]})
    assert r.status_code == 200, r.text
    d = room / "ch1-s001"
    assert (d / listen.MACHINE).read_bytes() == old  # copied back: kept files are never moved
    assert (d / editor.BEFORE).read_bytes() == old and r.json()["in_use"] is False


def test_undo_use_brings_back_the_failed_file_exactly(make_client, room):  # noqa: F811
    c = make_client()
    failed_file(room, c)
    d = room / "ch1-s001"
    (d / listen.DRAFT).unlink(missing_ok=True)
    raw = (d / editor.FAILED).read_bytes()
    got = use(c, saved(c))
    assert not (d / editor.FAILED).exists() and (d / editor.FAILED_ASIDE).read_bytes() == raw
    assert c.post(URL, json={"action": "undo-use", **got["result"]}).status_code == 200
    assert (d / editor.FAILED).read_bytes() == raw and not (d / editor.FAILED_ASIDE).exists()


def test_undo_use_with_no_earlier_pass2_still_brings_back_the_failed_file(make_client, room):  # noqa: F811
    c = make_client()
    failed_file(room, c)
    d = room / "ch1-s001"
    (d / listen.DRAFT).unlink(missing_ok=True)
    raw = (d / editor.FAILED).read_bytes()
    got = use(c, saved(c))
    assert got["result"]["kept"] is None
    assert c.post(URL, json={"action": "undo-use", **got["result"]}).status_code == 200
    assert not (d / listen.MACHINE).exists() and (d / editor.FAILED).read_bytes() == raw


def test_undo_use_keeps_a_failed_file_pass_2_wrote_since(make_client, room):  # noqa: F811
    c = make_client()
    failed_file(room, c)
    d = room / "ch1-s001"
    (d / listen.DRAFT).unlink(missing_ok=True)
    got = use(c, saved(c))
    newer = b'{"schema": "pass2-failed-v1", "newer": true}'
    (d / editor.FAILED).write_bytes(newer)
    assert c.post(URL, json={"action": "undo-use", **got["result"]}).status_code == 200
    assert (d / editor.FAILED).read_bytes() == newer and not (d / editor.FAILED_ASIDE).exists()


def test_a_use_without_a_failed_file_forgets_an_old_aside(make_client, room):  # noqa: F811
    c = make_client()
    d = room / "ch1-s001"
    (d / editor.FAILED_ASIDE).write_bytes(b"{}")  # left by a Use that was never undone
    got = use(c, saved(c))
    assert not (d / editor.FAILED_ASIDE).exists()
    assert c.post(URL, json={"action": "undo-use", **got["result"]}).status_code == 200
    assert not (d / editor.FAILED).exists()


def test_a_state_read_error_after_a_write_is_a_success(make_client, room, monkeypatch):  # noqa: F811
    c = make_client()
    p = start(c)
    real = editor.payload

    def broken(ctx, cfg, cps, store):
        raise SourceError("pass2.json does not parse")

    monkeypatch.setattr(editor, "payload", broken)
    r = c.post(URL, json={"action": "save", "base": p["draft_sha"], "entries": texts(p["draft"])})
    monkeypatch.setattr(editor, "payload", real)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["draft"] is None and body["result"] == {} and "pass2.json" in body["draft_error"]
    saved_doc = json.loads((room / "ch1-s001" / listen.DRAFT).read_text(encoding="utf-8"))
    assert saved_doc["entries"][0]["brief"] == "Gulls wheel over the pier."  # the write happened


def test_the_failed_file_matches_the_shared_golden_file(make_client, room):  # noqa: F811
    # the worker's writer is pinned to the same file (worker/tests/test_pass2_run.py)
    g = json.loads(GOLDEN_FAILED.read_text(encoding="utf-8"))["file"]
    d = room / "ch1-s001"
    (d / editor.FAILED).write_text(json.dumps(g), encoding="utf-8")
    assert editor.read_failed(d) == g
    assert editor.FAILED_SCHEMA == g["schema"] and editor.FAILED == "pass2.failed.json"


def test_undo_use_with_no_earlier_file_removes_the_hand_made_one(make_client, room):  # noqa: F811
    c = make_client()
    got = use(c, saved(c))
    assert got["result"]["kept"] is None
    assert c.post(URL, json={"action": "undo-use", **got["result"]}).status_code == 200
    assert not (room / "ch1-s001" / listen.MACHINE).exists()


def test_undo_use_after_pass2_changed_is_refused(make_client, room):  # noqa: F811
    c = make_client()
    got = use(c, saved(c))
    path = room / "ch1-s001" / listen.MACHINE
    path.write_bytes(path.read_bytes() + b"\n")
    r = c.post(URL, json={"action": "undo-use", **got["result"]})
    assert r.status_code == 409 and "nothing undone" in r.json()["detail"]
    assert (
        c.post(URL, json={"action": "undo-use", "state": "0", "kept": "elsewhere"}).status_code
        == 400
    )


def test_a_second_use_sets_the_first_hand_made_file_aside_and_undo_puts_it_back(make_client, room):  # noqa: F811
    c = make_client()
    old = model_pass2(room, c)
    first = use(c, saved(c))
    d = room / "ch1-s001"
    hand1 = (d / listen.MACHINE).read_bytes()
    body = {"action": "save", "base": first["draft_sha"],
            "entries": texts(first["draft"], {"card": {"brief": "Boats at rest."}})}  # fmt: skip
    p = c.post(URL, json=body).json()
    second = use(c, p)
    assert second["result"]["kept"] == editor.ASIDE
    assert (d / editor.ASIDE).read_bytes() == hand1 and (d / editor.BEFORE).read_bytes() == old
    assert c.post(URL, json={"action": "undo-use", **second["result"]}).status_code == 200
    assert (d / listen.MACHINE).read_bytes() == hand1, "never the stale model file in BEFORE"
    assert (d / editor.BEFORE).read_bytes() == old


def test_stop_using_moves_the_hand_made_file_aside_and_undo_puts_it_back(make_client, room):  # noqa: F811
    c = make_client()
    use(c, saved(c))
    d = room / "ch1-s001"
    hand = (d / listen.MACHINE).read_bytes()
    r = c.post(URL, json={"action": "stop"})
    assert r.status_code == 200, r.text
    assert not (d / listen.MACHINE).exists() and (d / editor.ASIDE).read_bytes() == hand
    assert r.json()["hand"] is False and r.json()["result"] == {
        "state": r.json()["state"],
        "kept": editor.ASIDE,
        "kept_sha": editor.sha_of(d / editor.ASIDE),
    }
    assert c.post(URL, json={"action": "undo-stop", **r.json()["result"]}).status_code == 200
    assert (d / listen.MACHINE).read_bytes() == hand == (d / editor.ASIDE).read_bytes()


def test_stop_using_does_not_restore_the_model_file(make_client, room):  # noqa: F811
    c = make_client()
    model_pass2(room, c)
    use(c, saved(c))
    assert c.post(URL, json={"action": "stop"}).status_code == 200
    assert not (room / "ch1-s001" / listen.MACHINE).exists()


def test_stop_refuses_a_model_file_and_undo_stop_refuses_a_rewritten_scene(make_client, room):  # noqa: F811
    c = make_client()
    model_pass2(room, c)
    r = c.post(URL, json={"action": "stop"})
    assert r.status_code == 409 and r.json()["detail"] == "pass2.json is not hand-made"
    r = c.post(URL, json={"action": "undo-stop", "state": "0" * 64, "kept": editor.ASIDE})
    assert r.status_code == 409 and "nothing undone" in r.json()["detail"]


def test_a_text_over_its_cap_still_becomes_pass2_and_is_flagged(make_client, room):  # noqa: F811
    c = make_client()
    p = saved(
        c,
        {
            "silent:1": {
                "brief": "Gulls wheel over the pier and the old harbour wall. " * 2,
                "full": "Gulls wheel over the pier. " * 6,
            }
        },
    )
    use(c, p)
    doc, _ = listen.load_machine(room / "ch1-s001")
    names = {f["flag"] for f in doc["flags"]}
    assert (
        "over-cap" in names and "gap-overflow" not in names
    )  # a movie cue has no gap to overflow (ADR 0115)


def test_use_drops_a_stale_no_importance_flag_once_every_importance_is_set(make_client, room):  # noqa: F811
    c = make_client()
    saved(c)
    path = room / "ch1-s001" / listen.DRAFT
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["flags"] = [*doc.get("flags", []), {"flag": "no-importance", "reasons": ["silent:1"]}]
    listen.write_json_atomic(path, doc)
    r = c.post(URL, json={"action": "use", "base": editor.sha_of(path)})
    assert r.status_code == 200, r.text
    got, _ = listen.load_machine(room / "ch1-s001")
    assert "no-importance" not in {f["flag"] for f in got["flags"]}


def test_a_review_verdict_saves_on_a_hand_made_pass2(make_client, room):  # noqa: F811
    c = make_client()
    use(c, saved(c))
    r = c.post(
        "/api/scene/ch1-s001/pass2v2", json={"action": "verdicts", "entries": {"card": "correct"}}
    )
    assert r.status_code == 200, r.text
    assert len(r.json()["recorded"]) == 1


def test_one_predicate_says_which_scenes_the_editor_and_the_queue_serve():
    assert (
        editor.has_editor("movie")
        and editor.has_editor("evt")
        and not editor.has_editor("leftover")
    )


def test_the_page_the_api_and_the_queue_agree_on_which_scenes_have_an_editor(make_client, room):  # noqa: F811
    c = make_client()
    (room / "ch1-s002" / editor.FAILED).write_text(
        json.dumps(
            {"schema": editor.FAILED_SCHEMA, "scene": "ch1-s002", "key": "k", "entries": []}
        ),
        encoding="utf-8",
    )  # an in-engine scene with a failed file
    assert c.get("/scene/ch1-s002/edit").status_code == 200
    assert c.get("/api/scene/ch1-s002/edit").status_code == 200
    mine = [
        i for i in c.get("/api/queue").json() if i["scene"] == "ch1-s002" and i["panel"] == "pass2"
    ]
    assert any(i["editable"] and i["url"] == "/scene/ch1-s002/edit" for i in mine)
    assert c.get("/scene/ch1-s001/edit").status_code == 200
