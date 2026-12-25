"""Random sequences of the scene editor's actions and of what happens around it (ADR 0147), seeded, on an invented
scene. The test keeps its own account and asks nothing of editor.py's logic:

- every hand-made or reviewed pass2.json that was in place, unless a script or pass 2 wrote over it, is still in the
  scene's folder, and every text saved on the Pass 2 page is still in the log;
- a Use that succeeds without a yes (anyway) comes after no outside change since its draft was made or last used:
  `dirty` is set by the test itself on each thing it does around the draft;
- a Use is not refused with that question while nothing has happened that ADR 0147 asks after: `calm`, again the
  test's own, is True only after a Use, or a new draft that holds all the work, with nothing since but saves."""

import itertools
import json
import random

from fleet_review import editor, listen, pass2rules
from test_editor import URL, keep_every_cue, model_pass2  # noqa: F401  (autouse fixture)
from test_editor_ask import PAGE, SCENE
from test_listen import make_client, room  # noqa: F401  (fixtures)

SEEDS, STEPS = range(40), 25  # about 20 s
WEIGHTS = {
    "start": 6,
    "save": 3,
    "use": 9,
    "undo": 4,
    "stop": 2,
    "again": 3,
    "put_back": 2,
    "delete_draft": 2,
    "swap_draft": 2,
    "script": 2,
    "model_run": 2,
    "page": 3,
    "revert": 3,
}
FULL = "Gulls wheel low over the wooden pier at dusk."
ASKED = "the scene changed since this draft: reload the page"


class Scene:
    def __init__(self, c, folder, template, fresh, monkeypatch, seen: dict):
        self.c, self.d, self.template, self.fresh = c, folder, template, fresh
        self.monkeypatch, self.seen = monkeypatch, seen  # seen: how often each case was reached
        self.path, self.draft = folder / listen.MACHINE, folder / listen.DRAFT
        self.dirty = self.calm = False
        self.keep: set[bytes] = set()  # hand-made or reviewed files that were in place
        self.said: list[str] = []  # words saved on the Pass 2 page
        self.saved_on: set[bytes] = set()  # files the Pass 2 page ever saved on
        self.saves: list[
            tuple
        ] = []  # the live page saves: (file's bytes, row ids, dirty before, calm before)
        self.quiet = False  # nothing has happened since the last page save
        self.toasts: list[tuple] = []  # (undo action, body): another tab keeps old ones
        self.old_drafts: list[bytes] = []  # copies of drafts, as a backup holds them
        self.own = (
            None  # the draft the editor last left, while nothing outside has happened to the scene
        )
        self.own_flags = (False, False)  # dirty and calm when it was swapped out
        self.events = 0  # things that happened to the scene around the draft

    def get(self) -> dict:
        return self.c.get(URL).json()

    def post(self, action, **body):
        return self.c.post(URL, json={"action": action, **body})

    def raw(self) -> bytes | None:
        return self.path.read_bytes() if self.path.is_file() else None

    def draft_raw(self) -> bytes | None:
        return self.draft.read_bytes() if self.draft.is_file() else None

    def machine(self) -> dict | None:
        return json.loads(self.path.read_bytes()) if self.path.is_file() else None

    def files(self) -> dict:
        return {p.name: p.read_bytes() for p in self.d.iterdir() if p.is_file()}

    def aside(self) -> bool:
        return any(self.d.glob("pass2.hand*.json"))

    def is_hand(self) -> bool:
        doc = self.machine()
        return doc is not None and doc.get("producer") == "hand"

    def hand_work(self) -> bool:
        """What a blank or failed draft cannot hold: hand-made files, and page saves on the file in place."""
        return (
            self.is_hand() or self.aside() or bool(self.saves and self.saves[-1][0] == self.raw())
        )

    def left(self):
        """The editor made or used the draft that is there."""
        self.own = self.draft_raw()
        self.old_drafts.append(self.own)

    def outside(self):
        """Something happened to the scene: a swapped-out draft no longer has seen it as it is."""
        self.calm = self.quiet = False
        self.events += 1
        if self.draft_raw() != self.own:
            self.own = None

    def changed(self):
        self.dirty = True
        self.outside()

    # ---- the editor ----
    def start(self, rng):
        if self.draft.is_file():
            return
        origin = rng.choice(["blank", "blank", "model"])
        lacks = origin == "blank" and self.hand_work()
        holds = not self.aside()
        if origin == "blank":
            holds = holds and not self.is_hand() and self.raw() not in self.saved_on
        if self.post("start", **{"from": origin}).status_code == 200:
            self.dirty, self.calm, self.quiet = lacks, holds, False
            self.left()

    def delete_draft(self, rng):
        self.draft.unlink(missing_ok=True)
        self.calm, self.own = False, None

    def save(self, rng):
        if not self.draft.is_file():
            return
        was = self.draft_raw()
        p = self.get()
        entries = [{"id": e["id"], "brief": e["brief"] or "Gulls wheel over the pier.", "full": e["full"] or FULL}
                   | ({"importance": e["importance"] or "detail"} if e["type"] in pass2rules.PROPOSES else {})
                   for e in p["draft"]["entries"]]  # fmt: skip
        rng.choice(entries)["brief"] = f"Gull {self.fresh()} flies over."
        r = self.post("save", base=p["draft_sha"], entries=entries)
        assert r.status_code == 200, r.text
        self.old_drafts.append(self.draft_raw())
        if was == self.own:
            self.own = self.draft_raw()

    def use(self, rng):
        if not self.draft.is_file():
            return
        p = self.get()
        nothing_there = not self.path.is_file() and not self.aside()
        yes = {"anyway": p["state"]} if rng.random() < 0.25 else {}
        before, dirty, calm = self.files(), self.dirty, self.calm
        landed, events = [], self.events
        with self.monkeypatch.context() as m:
            if rng.random() < 0.2:  # a Save on the Pass 2 page lands while the Use is under way
                real = editor.hand_doc

                def landing(*args):
                    out = real(*args)
                    landed.append(self.page(rng))
                    return out

                m.setattr(editor, "hand_doc", landing)
            r = self.post("use", base=p["draft_sha"], **yes)
        if r.status_code != 200:
            assert self.files() == before, f"a refused Use wrote: {r.text}"
            asked = r.status_code == 409 and r.json()["detail"] == ASKED
            assert not (asked and calm and not yes), "Use asked with nothing to ask about"
            return
        assert yes or nothing_there or not dirty, (
            "Use asked nothing after an outside change to the scene"
        )
        self.seen["silent"] += calm and not yes and not nothing_there
        self.seen["landed"] += any(landed)
        # what landed was saved on the file this Use replaced: the draft does not have it
        self.dirty, self.calm, self.quiet = any(landed), self.events == events, False
        self.left()
        self.toasts.append(("undo-use", r.json()["result"]))

    def _offering_undo(self, undo, r):
        if r.status_code == 200:
            self.toasts.append((undo, r.json()["result"]))
        return r.status_code == 200

    def stop(self, rng):
        if self._offering_undo("undo-stop", self.post("stop")):
            self.changed()

    def put_back(self, rng):
        p = self.get()
        if not p["versions"]:
            return
        name = rng.choice(p["versions"])["name"]
        if self._offering_undo("undo-put-back", self.post("put-back", name=name, state=p["state"])):
            self.changed()

    def again(self, rng):
        if not self.draft.is_file():
            return
        holds = self.is_hand() or not self.aside()
        r = self.post("again", base=self.get()["draft_sha"])
        if self._offering_undo("undo-again", r):
            self.dirty, self.calm, self.quiet = False, holds, False
            self.left()
            if (
                rng.random() < 0.6
            ):  # often Used at once, with the Undo of Start again still up elsewhere
                self.use(rng)

    def undo(self, rng):
        if not self.toasts:
            return
        action, body = rng.choice(self.toasts[-4:])
        if self.post(action, **body).status_code == 200:
            self.changed()

    # ---- around the editor ----
    def swap_draft(self, rng):
        """An older draft is put where the draft is: a kept one renamed back, a restore, a script."""
        current = self.draft_raw()
        others = [d for d in self.old_drafts if d != current]
        if current is None or not others:
            return
        if current == self.own:
            self.own_flags = (self.dirty, self.calm)
        new = rng.choice(others)
        self.draft.write_bytes(new)
        # back to the one the editor left, with nothing else in between, is as it was
        self.dirty, self.calm = self.own_flags if new == self.own else (True, False)
        self.quiet = False
        self.seen["swapped"] += 1

    def script(self, rng):
        doc = self.machine()
        if doc is None:
            return
        self.keep.discard(self.raw())  # the script destroys it, unless a kept copy exists
        rng.choice(doc["entries"])["brief"] = f"Heron {self.fresh()} stands still."
        listen.write_json_atomic(self.path, doc)
        self.changed()

    def model_run(self, rng):
        doc = self.machine()
        if doc is not None and doc.get("producer") == "hand":
            return  # pass 2 never writes over a hand-made file
        self.keep.discard(self.raw())
        new = {**self.template, "entries": [dict(e) for e in self.template["entries"]]}
        for e in new["entries"]:
            e["brief"] = f"Gull {self.fresh()} flies over."
        self.path.write_text(json.dumps(new, indent=1), encoding="utf-8")
        self.changed()

    def page(self, rng) -> bool:
        """Save on the Pass 2 page: a finished or unfinished review with a new text and another importance, or an
        approval with no edits. Whether it left something the draft does not have."""
        doc = self.machine()
        if doc is None:
            return False
        entries = [{"id": e["id"], "brief": e["brief"], "full": e["full"]}
                   | ({"importance": e["importance"]} if e["type"] in pass2rules.PROPOSES else {})
                   for e in doc["entries"]]  # fmt: skip
        kind = rng.choice(["edit", "draft", "approve"])
        if kind != "approve":
            word = f"Boat {self.fresh()}"
            rng.choice(entries)["brief"] = f"{word} drifts past."
            cue = rng.choice([e for e in entries if "importance" in e])
            cue["importance"] = "essential" if cue["importance"] == "detail" else "detail"
            self.said.append(word)
        r = self.c.post(
            PAGE, json={"action": "draft" if kind == "draft" else "review", "texts": entries}
        )
        assert r.status_code == 200, r.text
        ids = r.json()["recorded"]
        if not ids:
            return False
        # an approval changes a model file (it is reviewed now); on a hand-made one it is the normal flow, unless it
        # takes back what an earlier save showed
        lacks = kind != "approve" or doc.get("producer") != "hand"
        self.saves.append((self.raw(), ids, self.dirty, self.calm))
        self.keep.add(self.raw())
        if lacks or self.raw() in self.saved_on:
            self.outside()
        self.saved_on.add(self.raw())
        self.dirty = self.dirty or lacks
        self.quiet = kind != "approve"
        return lacks

    def revert(self, rng):
        """The last page save on the file in place, taken back in History."""
        if not self.saves or self.saves[-1][0] != self.raw():
            return
        _, ids, dirty_before, calm_before = self.saves.pop()
        for i in reversed(ids):
            r = self.c.post(f"/api/correction/{i}/revert")
            assert r.status_code == 200, r.text
        # straight after the save, the scene is as it was; later, something a draft may hold is gone
        quiet = self.quiet
        self.outside()
        self.dirty, self.calm = (dirty_before, calm_before) if quiet else (True, False)

    def check(self, rows):
        if self.is_hand():
            self.keep.add(self.raw())
        assert self.keep <= set(self.files().values()), "a hand-made or reviewed pass2.json is gone"
        logged = json.dumps([c.value for c in rows])
        assert all(w in logged for w in self.said), "a page text is gone"


def test_no_sequence_loses_hand_work_or_uses_over_a_change_without_asking(
    make_client,  # noqa: F811
    room,  # noqa: F811
    store,
    monkeypatch,
):
    c = make_client()
    d = room / SCENE
    model_pass2(room, c)
    template = json.loads((d / listen.MACHINE).read_bytes())
    (d / listen.MACHINE).unlink()
    start = {p.name for p in d.iterdir()} - {"pass2-draft.seen.json"}
    counter = itertools.count(1)
    done, reached = 0, {"silent": 0, "landed": 0, "swapped": 0}
    for seed in SEEDS:
        for p in d.iterdir():
            if p.name not in start:
                p.unlink()
        rng, trail = random.Random(seed), []
        s = Scene(c, d, template, lambda: f"tok{next(counter)}", monkeypatch, reached)
        assert s.post("start", **{"from": "blank"}).status_code == 200
        s.left()
        s.save(rng)
        s.use(rng)
        for _ in range(STEPS):
            name = rng.choices(list(WEIGHTS), list(WEIGHTS.values()))[0]
            trail.append(name)
            try:
                getattr(s, name)(rng)
                s.check(store.history(SCENE))
            except AssertionError as e:
                raise AssertionError(f"seed {seed}, after {' '.join(trail)}: {e}") from e
        done += sum(t[0] == "undo-use" for t in s.toasts)
    assert done > 100, f"the sequences hardly ever reached a Use: {done}"
    assert reached["silent"] > 20 and reached["landed"] > 5 and reached["swapped"] > 20, reached
