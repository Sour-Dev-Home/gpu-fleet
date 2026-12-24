"""Use asks when the scene changed since its draft was made or last used (ADR 0147), through the HTTP route, on
ch1-s001. Invented text only."""

import json
from pathlib import Path

import pytest
from fleet_review import editor, files, listen, pass2review, pass2rules
from test_editor import (  # noqa: F401  (keep_every_cue: autouse fixture)
    URL,
    failed_file,
    keep_every_cue,
    model_pass2,
    saved,
    start,
    texts,
    use,
)
from test_listen import make_client, room  # noqa: F401  (fixtures)

PAGE = "/api/scene/ch1-s001/pass2v2"
SCENE = "ch1-s001"
SEEN = "pass2-draft.seen.json"
BOATS = {"card": {"brief": "Boats at rest."}}


def folder(room) -> Path:  # noqa: F811
    return room / SCENE


def machine(room) -> Path:  # noqa: F811
    return folder(room) / listen.MACHINE


def files_in(room) -> dict:  # noqa: F811
    return {p.name: p.read_bytes() for p in folder(room).iterdir() if p.is_file()}


def state(c) -> dict:
    return c.get(URL).json()


def act(c, action, **body):
    return c.post(URL, json={"action": action, **body})


def ok(c, action, **body) -> dict:
    r = act(c, action, **body)
    assert r.status_code == 200, r.text
    return r.json()


def try_use(c, **body):
    return act(c, "use", base=state(c)["draft_sha"], **body)


def asks(c):
    """Use answers 409 with the reason and writes nothing."""
    r = try_use(c)
    assert r.status_code == 409 and r.json()["detail"] == editor.CHANGED_SINCE, r.text


def used(c) -> dict:
    return use(c, saved(c))


def save_over(c, p, over) -> dict:
    return ok(c, "save", base=p["draft_sha"], entries=texts(p["draft"], over))


def again(c) -> dict:
    return ok(c, "again", base=state(c)["draft_sha"])


def page_entries(room, over=None) -> list[dict]:  # noqa: F811
    doc = json.loads(machine(room).read_bytes())
    return [{"id": e["id"], "brief": e["brief"], "full": e["full"]}
            | ({"importance": e["importance"]} if e["type"] in pass2rules.PROPOSES else {})
            | (over or {}).get(e["id"], {})
            for e in doc["entries"]]  # fmt: skip


def on_page(c, room, action="review", over=None) -> list[int]:  # noqa: F811
    """Save on the scene's Pass 2 page; the ids of the rows it logged."""
    r = c.post(PAGE, json={"action": action, "texts": page_entries(room, over)})
    assert r.status_code == 200, r.text
    return r.json()["recorded"]


def script_change(room, words="A heron stands on the old stone step.") -> bytes:  # noqa: F811
    doc = json.loads(machine(room).read_bytes())
    next(e for e in doc["entries"] if e["id"] == "silent:1")["brief"] = words
    listen.write_json_atomic(machine(room), doc)
    return machine(room).read_bytes()


def split_by_script(room) -> bytes:  # noqa: F811
    """One cue more than the skeleton has, as ch1-s001 was split by hand."""
    doc = json.loads(machine(room).read_bytes())
    at = next(i for i, e in enumerate(doc["entries"]) if e["id"] == "silent:2")
    doc["entries"].insert(at + 1, {**doc["entries"][at], "id": "silent:3"})
    listen.write_json_atomic(machine(room), doc)
    return machine(room).read_bytes()


# ---- 1 to 5: what must ask ----


def test_a_correction_taken_back_in_history_after_start_again_makes_use_ask(make_client, room):  # noqa: F811
    c = make_client()
    used(c)
    ids = on_page(c, room, over=BOATS)
    assert again(c)["draft"]["entries"][0]["brief"] == "Boats at rest."
    for i in ids:
        assert c.post(f"/api/correction/{i}/revert").status_code == 200
    asks(c)


@pytest.mark.parametrize("origin", ["blank", "failed", "model"])
def test_a_new_draft_over_hand_work_asks_after_the_draft_file_was_deleted(
    make_client,  # noqa: F811
    room,  # noqa: F811
    origin,
):
    c = make_client()
    raw = model_pass2(room, c)
    machine(room).unlink()
    used(c)
    (folder(room) / listen.DRAFT).unlink()
    if origin == "model":
        ok(c, "stop")
        machine(room).write_bytes(raw)  # pass 2 ran again
    if origin == "failed":
        # the helper starts and deletes a draft of its own
        failed_file(room, c)
    p = ok(c, "start", **{"from": origin})
    if origin != "model":
        save_over(c, p, BOATS)
    asks(c)


def test_a_model_file_approved_by_save_with_no_edits_makes_use_ask(make_client, room):  # noqa: F811
    c = make_client()
    model_pass2(room, c)
    save_over(c, ok(c, "start", **{"from": "model"}), BOATS)
    assert state(c)["changed"] is False
    on_page(c, room)
    asks(c)


def test_after_stop_using_a_split_scene_can_be_put_back(make_client, room):  # noqa: F811
    c = make_client()
    used(c)
    split = split_by_script(room)
    p = state(c)
    assert p["again"]["why"] == editor.SPLIT
    r = act(c, "again", base=p["draft_sha"])
    assert r.status_code == 409 and r.json()["detail"] == editor.SPLIT
    ok(c, "stop")
    asks(c)
    p = state(c)
    name = next(v["name"] for v in p["versions"] if v["hand"])
    ok(c, "put-back", name=name, state=p["state"])
    assert machine(room).read_bytes() == split


def test_after_stop_using_a_new_model_answer_can_be_started_from(make_client, room):  # noqa: F811
    c = make_client()
    raw = model_pass2(room, c)
    machine(room).unlink()
    used(c)
    ok(c, "stop")
    machine(room).write_bytes(raw)
    p = again(c)
    assert p["draft"]["started_from"] == "pass2" and p["again"]["why"] is None
    r = try_use(c)
    # the stopped hand file is not in this draft, so Use asks once and can be confirmed
    assert r.status_code == 409, r.text
    assert try_use(c, anyway=p["state"]).status_code == 200


def test_an_unfinished_review_on_the_model_s_file_does_not_forget_the_set_aside_hand_file(
    make_client,  # noqa: F811
    room,  # noqa: F811
):
    c = make_client()
    raw = model_pass2(room, c)
    machine(room).unlink()
    used(c)
    ok(c, "stop")
    machine(room).write_bytes(raw)
    on_page(c, room, "draft", BOATS)
    asks(c)
    (folder(room) / listen.DRAFT).unlink()
    save_over(c, ok(c, "start", **{"from": "blank"}), BOATS)
    asks(c)


# ---- 6: one Undo rule ----


def scene_with_a_kept_version(c) -> dict:
    """In use twice: a hand file in place, an earlier one set aside, the draft as used."""
    return use(c, save_over(c, used(c), BOATS))


def do(c, action) -> tuple[str, dict]:
    """Run one action that carries an Undo: (the Undo's action, its body)."""
    p = state(c)
    if action == "use":
        p = save_over(c, p, {"card": {"brief": "Nets dry."}})
        return "undo-use", use(c, p)["result"]
    if action == "stop":
        return "undo-stop", ok(c, "stop")["result"]
    if action == "put-back":
        name = p["versions"][0]["name"]
        return "undo-put-back", ok(c, "put-back", name=name, state=p["state"])["result"]
    return "undo-again", again(c)["result"]


@pytest.mark.parametrize("action", ["use", "stop", "put-back", "again"])
def test_the_same_undo_sent_twice_is_refused(make_client, room, action):  # noqa: F811
    c = make_client()
    scene_with_a_kept_version(c)
    if action == "again":
        save_over(c, state(c), {"card": {"brief": "Nets dry."}})
    undo, body = do(c, action)
    ok(c, undo, **body)
    before = files_in(room)
    r = act(c, undo, **body)
    assert r.status_code == 409 and "nothing undone" in r.json()["detail"], r.text
    assert files_in(room) == before


@pytest.mark.parametrize("action", ["use", "put-back", "again"])
def test_an_undo_after_a_page_correction_is_refused(make_client, room, action):  # noqa: F811
    c = make_client()
    scene_with_a_kept_version(c)
    undo, body = do(c, action)
    on_page(c, room, over={"card": {"brief": "Gulls rest."}})
    before = files_in(room)
    r = act(c, undo, **body)
    assert r.status_code == 409 and "nothing undone" in r.json()["detail"], r.text
    assert files_in(room) == before


@pytest.mark.parametrize("action", ["use", "stop", "put-back", "again"])
def test_an_undo_restores_what_was_there_and_the_next_use_asks(make_client, room, action):  # noqa: F811
    c = make_client()
    scene_with_a_kept_version(c)
    if action == "again":
        save_over(c, state(c), {"card": {"brief": "Nets dry."}})
    was = machine(room).read_bytes()
    draft = (folder(room) / listen.DRAFT).read_bytes()
    undo, body = do(c, action)
    ok(c, undo, **body)
    assert machine(room).read_bytes() == was
    if action != "use":
        assert (folder(room) / listen.DRAFT).read_bytes() == draft
    asks(c)


def test_undo_of_start_again_is_refused_once_the_new_draft_was_used_or_changed(make_client, room):  # noqa: F811
    c = make_client()
    used(c)
    script_change(room)
    body = again(c)["result"]
    p = state(c)
    use(c, p)
    assert act(c, "undo-again", **body).status_code == 409
    script_change(room, "A gull sits on the step.")
    body = again(c)["result"]
    save_over(c, state(c), BOATS)
    assert act(c, "undo-again", **body).status_code == 409


@pytest.mark.parametrize(
    ("action", "body"),
    [
        ("put-back", {"name": "../pass2.hand.json"}),
        ("put-back", {"name": "pass2.json"}),
        ("put-back", {"name": "pass2-draft.json"}),
        ("undo-use", {"kept": "../x.json"}),
        ("undo-stop", {"kept": None}),
        ("undo-put-back", {"kept": "pass2.json"}),
        ("undo-again", {"kept": "pass2.json", "sha": "0"}),
    ],
)
def test_a_name_that_is_not_a_kept_file_is_400(make_client, room, action, body):  # noqa: F811
    c = make_client()
    used(c)
    before = files_in(room)
    r = act(c, action, state=state(c)["state"], **body)
    assert r.status_code == 400, r.text
    assert files_in(room) == before


# ---- 7: a failure at any write point ----


class Failing:
    """The nth change to the folder (a replace, or an unlink of a file) raises; counted from 1."""

    def __init__(self, monkeypatch, nth: int):
        self.left, self.hit = nth, False
        replace, unlink = files.replace, Path.unlink

        def failing_replace(src, dst):
            self.step()
            replace(src, dst)

        def failing_unlink(path, missing_ok=False):
            if path.suffix != ".tmp" and path.exists():
                self.step()
            unlink(path, missing_ok=missing_ok)

        monkeypatch.setattr(files, "replace", failing_replace)
        monkeypatch.setattr(Path, "unlink", failing_unlink)

    def step(self):
        self.left -= 1
        if self.left == 0:
            self.hit = True
            raise OSError("held by another program")


def hand_bytes(room) -> set[bytes]:  # noqa: F811
    out = set()
    for name, raw in files_in(room).items():
        if not name.endswith(".json"):
            continue
        doc = json.loads(raw)
        if doc.get("producer") == "hand" and doc.get("based_on"):
            out.add(raw)
    return out


ACTIONS = ["use", "stop", "put-back", "again", "undo-use", "undo-stop", "undo-put-back",
           "undo-again", "start"]  # fmt: skip


def prepared(c, room, action):  # noqa: F811
    """A scene where Use would not ask, and the request that will fail."""
    scene_with_a_kept_version(c)
    if action.startswith("undo-"):
        if action == "undo-again":
            script_change(room)
        name = action.removeprefix("undo-")
        if name == "use":
            failed_file(room, c) if not (folder(room) / listen.DRAFT).exists() else None
        undo, body = do(c, name)
        return undo, body
    p = state(c)
    if action == "use":
        p = save_over(c, p, {"card": {"brief": "Nets dry."}})
        # pass 2's failed answer is moved aside too
        (folder(room) / editor.FAILED).write_text(
            json.dumps({"schema": editor.FAILED_SCHEMA, "entries": [], "key": "k"}), "utf-8"
        )
        return action, {"base": p["draft_sha"]}
    if action == "put-back":
        return action, {"name": p["versions"][0]["name"], "state": p["state"]}
    if action == "again":
        return action, {"base": p["draft_sha"]}
    if action == "start":
        (folder(room) / listen.DRAFT).unlink()
        return action, {"from": "blank"}
    return action, {}


@pytest.mark.parametrize("action", ACTIONS)
def test_a_failed_write_anywhere_leaves_use_asking_and_loses_no_hand_file(
    make_client,  # noqa: F811
    room,  # noqa: F811
    monkeypatch,
    action,
):
    c = make_client()
    what, body = prepared(c, room, action)
    snapshot = files_in(room)
    for nth in range(1, 20):
        for p in folder(room).iterdir():
            if p.is_file() and p.name not in snapshot:
                p.unlink()
        for name, raw in snapshot.items():
            (folder(room) / name).write_bytes(raw)
        had = hand_bytes(room)
        with monkeypatch.context() as m:
            failing = Failing(m, nth)
            r = act(c, what, **body)
        if not failing.hit:
            assert r.status_code == 200 and nth > 1, r.text
            return
        assert r.status_code == 500, r.text
        assert had <= set(files_in(room).values()), f"write {nth} lost a hand-made file"
        if files_in(room) == snapshot and what != "start":
            continue  # even the first write failed (the seen file's removal): nothing happened to ask about
        if not (folder(room) / listen.DRAFT).exists():  # Start failed before the draft
            ok(c, "start", **{"from": "blank"})
        p = state(c)
        if p["draft"]["entries"][0]["brief"]:
            asks(c)
        else:  # a blank draft has problems of its own: the page still says it asks
            assert p["changed"] is True
    pytest.fail("the action kept writing")


# ---- 8 and 9 ----


def test_a_file_changed_by_a_script_asks_and_an_edit_does_not_free_it(make_client, room):  # noqa: F811
    c = make_client()
    used(c)
    changed = script_change(room)
    before = files_in(room)
    asks(c)
    assert files_in(room) == before
    assert state(c)["changed"] is True and state(c)["in_use"] is False
    save_over(c, state(c), BOATS)
    asks(c)
    assert machine(room).read_bytes() == changed


@pytest.mark.parametrize("raw", [None, b"", b"{", b"[]", b"{}", "folder"])
def test_no_or_a_damaged_seen_file_asks(make_client, room, raw):  # noqa: F811
    c = make_client()
    used(c)
    path = folder(room) / SEEN
    path.unlink()
    if raw == "folder":
        path.mkdir()
    elif raw is not None:
        path.write_bytes(raw)
    asks(c)
    assert state(c)["changed"] is True and state(c)["in_use"] is False


def test_anyway_with_an_old_token_is_refused(make_client, room):  # noqa: F811
    c = make_client()
    used(c)
    script_change(room)
    shown = state(c)["state"]
    changed = script_change(room, "A gull sits on the step.")
    before = files_in(room)
    r = try_use(c, anyway=shown)
    assert r.status_code == 409 and r.json()["detail"] == editor.RELOAD
    assert files_in(room) == before
    assert try_use(c, anyway=state(c)["state"]).status_code == 200
    assert machine(room).read_bytes() != changed and changed in files_in(room).values()
    assert state(c)["changed"] is False and state(c)["in_use"] is True


def test_a_page_save_landing_during_use_is_not_vouched_for(make_client, room, store, monkeypatch):  # noqa: F811
    c = make_client()
    used(c)
    p = save_over(c, state(c), BOATS)
    real = files.replace

    def then_a_page_save(src, dst):
        real(src, dst)
        if dst.name == listen.MACHINE:
            sha = editor.sha_of(dst)
            value = {"entries": {"card": {"brief": "Gulls rest."}}}
            store.add(SCENE, pass2review.DRAFT_T, "set", value, based_on=sha)

    monkeypatch.setattr(files, "replace", then_a_page_save)
    use(c, p)
    monkeypatch.setattr(files, "replace", real)
    asks(c)


# ---- 10 ----


def test_the_normal_flow_asks_nothing(make_client, room):  # noqa: F811
    c = make_client()
    p = start(c)
    assert p["changed"] is False
    p = use(c, save_over(c, p, {}))
    on_page(c, room)  # the plain Save the maintainer does after Use
    p = state(c)
    assert p["changed"] is False and p["in_use"] is True
    p = save_over(c, p, BOATS)
    assert p["changed"] is False
    assert use(c, p)["changed"] is False


def test_a_first_draft_from_the_model_asks_nothing(make_client, room):  # noqa: F811
    c = make_client()
    model_pass2(room, c)
    on_page(c, room, "draft", BOATS)
    p = ok(c, "start", **{"from": "model"})
    assert p["draft"]["entries"][0]["brief"] == "Boats at rest." and p["changed"] is False
    use(c, p)


def test_a_scene_with_nothing_to_lose_never_asks(make_client, room):  # noqa: F811
    c = make_client()
    p = saved(c)
    (folder(room) / SEEN).unlink()
    assert state(c)["changed"] is False
    use(c, p)


# ---- Start again, Put back, the kept versions ----


def test_start_again_takes_the_file_and_its_page_corrections_and_keeps_the_old_draft(
    make_client,  # noqa: F811
    room,  # noqa: F811
):
    c = make_client()
    used(c)
    script_change(room)
    on_page(c, room, over=BOATS)
    old = (folder(room) / listen.DRAFT).read_bytes()
    p = again(c)
    briefs = {e["id"]: e["brief"] for e in p["draft"]["entries"]}
    assert briefs["card"] == "Boats at rest."
    assert briefs["silent:1"] == "A heron stands on the old stone step."
    assert (folder(room) / p["result"]["kept"]).read_bytes() == old
    assert p["changed"] is False
    use(c, p)


def test_the_kept_versions_are_listed_and_say_when_their_corrections_are_hidden(make_client, room):  # noqa: F811
    c = make_client()
    used(c)
    on_page(c, room, over=BOATS)
    ok(c, "stop")
    [v] = state(c)["versions"]
    assert v["name"] == "pass2.hand.json" and v["hand"] is True and v["hidden"] is False
    assert len(v["date"]) == 16  # for display: YYYY-MM-DD HH:MM
    model_pass2_bytes = json.loads((folder(room) / v["name"]).read_bytes())
    listen.write_json_atomic(machine(room), {**model_pass2_bytes, "key": "other"})
    on_page(c, room, over={"card": {"brief": "Gulls rest."}})
    listed = {x["name"]: x for x in state(c)["versions"]}
    assert listed["pass2.hand.json"]["hidden"] is True


def test_the_version_in_place_is_not_listed_and_cannot_be_put_back(make_client, room):  # noqa: F811
    c = make_client()
    used(c)
    p = ok(c, "stop")
    ok(c, "undo-stop", **p["result"])
    p = state(c)
    assert p["versions"] == []
    r = act(c, "put-back", name="pass2.hand.json", state=p["state"])
    assert r.status_code == 409, r.text


def test_put_back_needs_the_state_the_page_showed_and_leaves_the_draft(make_client, room):  # noqa: F811
    c = make_client()
    scene_with_a_kept_version(c)
    p = state(c)
    name = p["versions"][0]["name"]
    assert act(c, "put-back", name=name, state="0" * 64).status_code == 409
    draft = (folder(room) / listen.DRAFT).read_bytes()
    ok(c, "put-back", name=name, state=p["state"])
    assert (folder(room) / listen.DRAFT).read_bytes() == draft
    asks(c)


def test_a_reviewed_model_file_is_never_replaced_among_the_kept_ones(make_client, room):  # noqa: F811
    c = make_client()
    first = model_pass2(room, c)
    on_page(c, room)  # approved with no edits
    p = saved(c)
    ok(c, "use", base=p["draft_sha"], anyway=state(c)["state"])
    second = json.dumps({**json.loads(first), "key": "k2"}, indent=1).encode()
    machine(room).write_bytes(second)
    ok(c, "use", base=state(c)["draft_sha"], anyway=state(c)["state"])
    assert first in files_in(room).values() and second in files_in(room).values()


@pytest.mark.parametrize("action", ["use", "stop", "put-back", "again"])
def test_an_unreadable_pass2_is_never_overwritten(make_client, room, action):  # noqa: F811
    c = make_client()
    scene_with_a_kept_version(c)
    p = state(c)
    name = p["versions"][0]["name"]
    machine(room).write_bytes(b"{")
    before = files_in(room)
    body = {"use": {"base": p["draft_sha"]}, "again": {"base": p["draft_sha"]},
            "put-back": {"name": name, "state": p["state"]}, "stop": {}}[action]  # fmt: skip
    r = act(c, action, **body)
    assert r.status_code >= 400, r.text
    assert files_in(room) == before
