import dataclasses
import json

import pytest
from fleet_worker.pass2 import bundle, config, rules, window
from pass2_fixtures import make_chapter

CFG = config.defaults()


@pytest.fixture
def inp(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    return bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)
    # evt scene: orientation [1], box:demo_002:3 [2], silent:1 [3], silent:2 [4], silent:3 [5], choice:demo_002:5 []


def base(inp):
    """The estimate of a window with no shots, no entries and no dialogue: the floor every budget must clear."""
    return bundle.estimate(
        config.WINDOW_PROMPT, {**inp.bundle, "shots": [], "entries": [], "dialogue": []}
    )[1]


def tied(skeleton):
    """The ids the shot windows hold: every entry but the start entries (opening call) and the recap."""
    return [e["id"] for e in skeleton if e["type"] not in window.START_TYPES | window.END_TYPES]


def test_a_budget_that_fits_everything_makes_one_window(inp):
    ws = window.plan(inp, CFG, budget=10**6)
    assert len(ws) == 1 and [e["id"] for e in ws[0].entries] == tied(inp.skeleton)


def test_cuts_fall_between_entries_and_every_shot_is_in_exactly_one_window(inp):
    ws = window.plan(inp, CFG, budget=base(inp) + 150)  # about one entry with its shot per window
    assert len(ws) > 1
    ids = [e["id"] for w in ws for e in w.entries]
    assert ids == tied(inp.skeleton)  # every shot-tied entry once, in order
    shots = [
        s for w in ws if w.first_shot is not None for s in range(w.first_shot, w.last_shot + 1)
    ]
    assert shots == [s["shot"] for s in inp.bundle["shots"]]


def test_the_start_entries_get_their_own_opening_call(inp):
    # ADR 0099 amendment (2026-12-09): s001's card named speakers of later lines; it now sees no dialogue at all
    ws = window.plan(inp, CFG, budget=base(inp) + 150)
    assert all(e["type"] not in window.START_TYPES for w in ws for e in w.entries)
    b = window.open_bundle(inp)
    assert [e["id"] for e in b["entries"]] == ["orientation"]
    assert b["dialogue"] == [] and "earlier_entries" not in b
    # the first placed line is at 2.0 s: only shot 1 (0.0 s) starts before it
    assert [s["shot"] for s in b["shots"]] == [1]
    assert ws[0].first_shot == 1  # window 1 still starts at shot 1


def with_dialogue(inp, lines):
    return dataclasses.replace(inp, bundle={**inp.bundle, "dialogue": lines})


def line(key, t=None):
    d = {
        "key": key,
        "speaker_as_shown": "???",
        "voiced": True,
        "placed": t is not None,
        "text": "x",
    }
    return {**d, "t": t, "end": t + 1} if t is not None else d


@pytest.mark.parametrize(
    "lines,shots",
    [
        ([line("a", 7.0)], [1, 2, 3, 4]),  # shots start 0, 2, 4, 6.5, 9
        (
            [line("u"), line("a", 4.0)],
            [1, 2],
        ),  # an unplaced line before is not the first placed one
        ([line("a", 0.0)], [1]),  # a line at 0:00: still shot 1
        ([line("u")], [1]),  # no placed line at all: shot 1 only
        ([], [1]),
    ],
)
def test_the_opening_call_holds_the_shots_before_the_first_placed_line(inp, lines, shots):
    b = window.open_bundle(with_dialogue(inp, lines))
    assert [s["shot"] for s in b["shots"]] == shots and b["dialogue"] == []


def test_a_skeleton_without_start_entries_has_no_opening_call(inp):
    rest = [e for e in inp.skeleton if e["type"] not in window.START_TYPES]
    assert window.open_bundle(dataclasses.replace(inp, skeleton=rest)) is None


def test_an_opening_call_too_big_for_the_largest_context_skips_naming_it(inp, monkeypatch):
    big = "y" * 30_000  # about 10k tokens on the orientation entry alone
    entries = [
        {**x, "refer_as": {"char-01": big}} if x["id"] == "orientation" else x
        for x in inp.bundle["entries"]
    ]
    huge = dataclasses.replace(inp, bundle={**inp.bundle, "entries": entries})
    room = base(inp) + 2000
    monkeypatch.setattr(
        config, "MAX_NUM_CTX", room + config.OPTIONS[config.WINDOW_PROMPT]["num_predict"]
    )
    got = window.plan(huge, CFG, budget=base(inp) + 5)
    assert isinstance(got, bundle.Skip) and "open" in got.reason


def test_a_window_carries_only_the_dialogue_up_to_its_end(inp):
    # ADR 0099 amendment (2026-12-09): no future dialogue. Shots start 0, 2, 4, 6.5, 9.
    lines = [line("a", 2.0), line("u1"), line("b", 5.0), line("u2"), line("c", 11.0)]
    scene = with_dialogue(inp, lines)
    ws = window.plan(scene, CFG, budget=base(inp) + 5)
    keys = [[x["key"] for x in window.bundle_for(scene, w, [])["dialogue"]] for w in ws]
    assert [(w.first_shot, w.last_shot) for w in ws] == [(1, 2), (3, 3), (4, 4), (5, 5)]
    # ends 4.0, 6.5, 9.0, then the last window runs to the end of the scene
    assert keys == [["a"], ["a", "u1", "b"], ["a", "u1", "b"], ["a", "u1", "b", "u2", "c"]]


def _keys_per_window(inp, lines):
    scene = with_dialogue(inp, lines)
    ws = window.plan(scene, CFG, budget=base(inp) + 5)
    assert len(ws) == 4  # shots start 0, 2, 4, 6.5, 9
    return [[x["key"] for x in window.bundle_for(scene, w, [])["dialogue"]] for w in ws]


def test_a_trailing_unplaced_line_reaches_the_last_window_only(inp):
    keys = _keys_per_window(inp, [line("a", 2.0), line("u_end")])
    assert keys == [["a"], ["a"], ["a"], ["a", "u_end"]]


def test_a_scene_with_no_placed_lines_gives_every_line_to_the_last_window_only(inp):
    keys = _keys_per_window(inp, [line("u1"), line("u2")])
    assert keys == [[], [], [], ["u1", "u2"]]


def test_window_costs_count_only_the_dialogue_a_window_is_sent(inp):
    # a long line after the last shot starts: only the last window carries it, so it cannot split the earlier ones
    lines = [line("a", 2.0), {**line("c", 11.0), "text": "y" * 30_000}]
    ws = window.plan(with_dialogue(inp, lines), CFG, budget=base(inp) + 1000)
    assert [ids_of(w) for w in ws] == [
        ["box:demo_002:3", "silent:1", "silent:2"],
        ["silent:3", "choice:demo_002:5"],
    ]


def with_shots(inp, shots: dict[str, list[int]]):
    """The scene with some skeleton entries' shots replaced."""
    sk = [{**e, "shots": shots.get(e["id"], e["shots"])} for e in inp.skeleton]
    return dataclasses.replace(inp, skeleton=sk)


def window_of(ws, entry_id):
    return next(w for w in ws if entry_id in [e["id"] for e in w.entries])


def ids_of(w):
    return [e["id"] for e in w.entries]


def test_an_entry_without_shots_stays_in_seq_order(inp):
    ws = window.plan(inp, CFG, budget=base(inp) + 150)
    w = window_of(ws, "choice:demo_002:5")
    assert w.entries[-1]["id"] == "choice:demo_002:5"
    assert any(e["shots"] for e in w.entries if e["type"] not in window.START_TYPES)


# budget=base+5: every added entry is over budget, so only the rules decide where a window opens


def test_a_shotless_entry_at_the_start_joins_window_1(inp):
    # it brings no shots, so window 1 stays open for the next entry that has some
    ws = window.plan(with_shots(inp, {"box:demo_002:3": []}), CFG, budget=base(inp) + 5)
    assert ids_of(ws[0]) == ["box:demo_002:3", "silent:1"]


def test_a_shotless_entry_in_the_middle_joins_the_window_before_it(inp):
    ws = window.plan(with_shots(inp, {"silent:2": []}), CFG, budget=base(inp) + 5)
    assert ids_of(window_of(ws, "silent:2")) == ["silent:1", "silent:2"]


def test_a_shotless_entry_at_the_end_joins_the_last_window(inp):
    ws = window.plan(inp, CFG, budget=base(inp) + 5)
    assert ids_of(ws[-1]) == ["silent:3", "choice:demo_002:5"]


def test_a_scene_whose_entries_have_no_shots_plans_as_one_window(inp):
    none = with_shots(inp, {e["id"]: [] for e in inp.skeleton})
    ws = window.plan(none, CFG, budget=base(inp) + 5)
    assert len(ws) == 1 and ids_of(ws[0]) == tied(inp.skeleton)


def test_an_entry_whose_shots_fall_before_the_window_joins_it(inp):
    ws = window.plan(with_shots(inp, {"silent:2": [1]}), CFG, budget=base(inp) + 5)
    assert ids_of(window_of(ws, "silent:2")) == ["silent:1", "silent:2"]


def test_window_1_holds_the_first_shot_tied_entry_from_shot_1(inp):
    # the start entries left window 1 for the opening call; window 1 still covers the opening shots
    ws = window.plan(inp, CFG, budget=base(inp) + 5)
    assert ids_of(ws[0]) == ["box:demo_002:3"] and ws[0].first_shot == 1


def test_window_1_closes_only_once_it_holds_an_entry_with_shots(inp):
    # a movie whose first silent entry has no shots: it does not make a window of its own
    movie = movie_of(inp)
    sk = [{**e, "shots": []} if e["id"] == "silent:1" else e for e in movie.skeleton]
    ws = window.plan(dataclasses.replace(movie, skeleton=sk), CFG, budget=base(inp) + 5)
    assert ids_of(ws[0]) == ["silent:1", "silent:2"]
    assert ws[0].first_shot == min(s["shot"] for s in movie.bundle["shots"])
    assert ws[0].last_shot >= 4


def test_recap_is_not_in_any_window(inp):
    recap = {
        **inp.skeleton[-1],
        "id": "recap",
        "type": "recap",
        "shots": [],
        "seq": len(inp.skeleton) + 1,
    }
    with_recap = dataclasses.replace(inp, skeleton=inp.skeleton + [recap])
    ws = window.plan(with_recap, CFG, budget=10**6)
    assert all(e["type"] != "recap" for w in ws for e in w.entries)


def test_an_entry_too_big_for_the_largest_context_skips_the_scene_naming_it(inp, monkeypatch):
    big = "y" * 30_000  # about 10k tokens on the box entry alone
    entries = [
        {**x, "refer_as": {"char-01": big}} if x["id"] == "box:demo_002:3" else x
        for x in inp.bundle["entries"]
    ]
    huge = dataclasses.replace(inp, bundle={**inp.bundle, "entries": entries})
    room = base(inp) + 2000
    monkeypatch.setattr(
        config, "MAX_NUM_CTX", room + config.OPTIONS[config.WINDOW_PROMPT]["num_predict"]
    )
    got = window.plan(huge, CFG, budget=base(inp) + 5)  # window 1 = the box
    assert isinstance(got, bundle.Skip) and "box:demo_002:3" in got.reason


def test_window_bundles_carry_only_their_shots_and_entries_and_the_earlier_entries(inp):
    ws = window.plan(inp, CFG, budget=base(inp) + 150)
    w2 = ws[1]
    earlier = [{"id": "orientation", "brief": "b", "full": "f"}]
    b = window.bundle_for(inp, w2, earlier)
    assert [s["shot"] for s in b["shots"]] == list(range(w2.first_shot, w2.last_shot + 1))
    assert [e["id"] for e in b["entries"]] == [e["id"] for e in w2.entries]
    assert b["earlier_entries"] == earlier
    assert "earlier_entries" not in window.bundle_for(inp, ws[0], [])


def test_the_recap_bundle_has_no_shots_and_every_written_entry(inp):
    written = [{"id": e["id"], "brief": "b", "full": "f", "type": e["type"]} for e in inp.skeleton]
    b = window.recap_bundle(inp, written)
    assert b["shots"] == [] and [e["id"] for e in b["earlier_entries"]] == [
        e["id"] for e in inp.skeleton
    ]
    assert set(b["earlier_entries"][0]) == {"id", "brief", "full"}


def answer_for(b):
    """A valid answer for exactly the entries a call's bundle asks for."""
    out = []
    for e in b["entries"]:
        a = {
            "id": e["id"],
            "brief": "A courier waits by the tower.",
            "full": "A courier in a red scarf waits by the tower.",
        }
        if e["type"] in ("box", "silent"):
            a["importance"] = "detail"
        out.append(a)
    return {"entries": out}


def small(inp):
    return base(inp) + 150


def test_a_split_scene_counts_the_swaps_of_every_call(inp, tmp_path):
    def ask(b, note):  # every entry comes back with brief and full mixed up (ADR 0096 amendment 2)
        ans = answer_for(b)
        for a in ans["entries"]:
            a["brief"], a["full"] = a["full"], a["brief"]
        return ans

    out = tmp_path / "ch1-s002" / "pass2.json"
    got = window.run_split(inp, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    assert got.status == "written" and got.swapped == len(inp.skeleton)


def test_a_split_scene_is_written_as_one_pass2_json(inp, tmp_path):
    asked = []

    def ask(b, note):
        asked.append(b)
        return answer_for(b)

    out = tmp_path / "ch1-s002" / "pass2.json"
    got = window.run_split(inp, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    doc = json.loads(out.read_text(encoding="utf-8"))
    # the opening call, then the shot windows; `windows` counts the shot windows only
    assert got.status == "written" and got.windows == len(asked) - 1 > 1
    assert [e["id"] for e in doc["entries"]] == [e["id"] for e in inp.skeleton]
    assert doc["prompt_version"] == "pass2-v8w" and doc["windows"] == got.windows
    assert doc["key"] == bundle.cache_key(inp, "d" * 64, "pass2-v8w")
    assert asked[0] == window.open_bundle(inp)
    assert (out.parent / "pass2.windows" / "open.json").is_file()
    # window 1 gets no earlier entries from the opening call: the card is not context for silent entries
    assert "earlier_entries" not in asked[1]
    assert [e["id"] for e in asked[2]["earlier_entries"]] == [e["id"] for e in asked[1]["entries"]]


def test_a_failed_opening_call_writes_nothing_and_names_it(inp, tmp_path):
    out = tmp_path / "ch1-s002" / "pass2.json"
    got = window.run_split(
        inp, lambda b, n: None, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp)
    )
    assert got.status == "failed" and got.failed_call == "open" and not out.exists()


def _bad_skeleton(inp, which):
    sk = [dict(e) for e in inp.skeleton]
    if which == "two orientations":
        sk.insert(1, {**sk[0], "id": "orientation:dup", "seq": 2})
        for i, e in enumerate(sk, 1):
            e["seq"] = i
    else:
        sk[2]["seq"] = 9
    return dataclasses.replace(inp, skeleton=sk)


@pytest.mark.parametrize("which,match", [("two orientations", "exactly one"), ("seq off", "seq")])
def test_a_bad_skeleton_raises_before_any_call_or_write(inp, tmp_path, which, match):
    asked = []
    out = tmp_path / "ch1-s002" / "pass2.json"
    bad = _bad_skeleton(inp, which)
    with pytest.raises(rules.SkeletonError, match=match):
        window.run_split(
            bad, lambda b, n: asked.append(b), "m:1", "d" * 64, CFG, 15.0, out, small(inp)
        )
    assert asked == []
    assert not (out.parent / "pass2.windows").exists() and not out.exists()


def test_a_failed_window_writes_nothing_and_keeps_the_old_file(inp, tmp_path):
    out = tmp_path / "ch1-s002" / "pass2.json"
    out.parent.mkdir(parents=True)
    out.write_text('{"old": true}', encoding="utf-8")
    calls = []

    def ask(b, note):
        calls.append(1)
        # window 2 (call 3 after the opening call and window 1, then its repair) never answers JSON
        return None if len(calls) >= 3 else answer_for(b)

    got = window.run_split(inp, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    assert got.status == "failed" and got.failed_call == "w2"
    assert json.loads(out.read_text(encoding="utf-8")) == {"old": True}


def test_a_rerun_resumes_at_the_failed_window(inp, tmp_path):
    out = tmp_path / "ch1-s002" / "pass2.json"
    fail = {"on": True}
    seen = []

    def ask(b, note):
        seen.append(b["entries"][0]["id"])
        if fail["on"] and len(seen) >= 3:  # window 2, after the opening call and window 1
            return None
        return answer_for(b)

    window.run_split(inp, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    fail["on"], seen[:] = False, []
    got = window.run_split(inp, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    assert got.status == "written"
    # the opening call (orientation) and window 1 (the box) came from their caches
    assert "orientation" not in seen and "box:demo_002:3" not in seen


def test_re_answering_an_earlier_id_fails_extra_and_is_repaired(inp, tmp_path):
    notes = []

    def ask(b, note):
        notes.append(note)
        a = answer_for(b)
        if b.get("earlier_entries") and not note:
            e0 = b["earlier_entries"][0]
            a["entries"].append({"id": e0["id"], "brief": "x", "full": "y"})
        return a

    out = tmp_path / "ch1-s002" / "pass2.json"
    got = window.run_split(inp, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    assert got.status == "written" and any("extra" in n for n in notes)


def test_a_scene_without_recap_makes_no_recap_call(inp, tmp_path):
    asked = []
    out = tmp_path / "ch1-s002" / "pass2.json"
    window.run_split(
        inp,
        lambda b, n: asked.append(b) or answer_for(b),
        "m:1",
        "d" * 64,
        CFG,
        15.0,
        out,
        budget=small(inp),
    )
    assert all(b["shots"] or b["entries"][0]["type"] != "recap" for b in asked)
    assert not (out.parent / "pass2.windows" / "recap.json").exists()


def test_a_cached_joined_scene_asks_nothing(inp, tmp_path):
    out = tmp_path / "ch1-s002" / "pass2.json"
    window.run_split(
        inp, lambda b, n: answer_for(b), "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp)
    )
    got = window.run_split(
        inp, lambda b, n: pytest.fail("asked"), "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp)
    )
    assert got.status == "cached"


def movie_of(inp):
    """The fixture as a movie scene: card (no shots), its silent entries, recap (no shots)."""
    silents = [e for e in inp.skeleton if e["type"] == "silent"]
    sk = (
        [{"id": "card", "type": "card", "shots": [], "seq": 1, "importance": "essential"}]
        + [
            # a movie cue has no room since ADR 0115; the fixture's silent entries are in-engine ones, so drop theirs
            {k: v for k, v in e.items() if k not in ("room", "fits_chars", "offset", "estimated")}
            | {"seq": i}
            for i, e in enumerate(silents, 2)
        ]
        + [
            {
                "id": "recap",
                "type": "recap",
                "shots": [],
                "seq": len(silents) + 2,
                "importance": "detail",
            }
        ]
    )
    shape = next(x for x in inp.bundle["entries"] if x["type"] == "silent")
    by = {x["id"]: x for x in inp.bundle["entries"]}
    entries = [
        by[e["id"]] if e["id"] in by else {**shape, "id": e["id"], "type": e["type"], "shots": []}
        for e in sk
    ]
    b = {**inp.bundle, "kind": "movie", "entries": entries}
    return dataclasses.replace(inp, kind="movie", skeleton=sk, bundle=b)


def test_a_movie_recap_is_asked_last_with_every_other_entry(inp, tmp_path):
    movie = movie_of(inp)
    asked = []

    def ask(b, note):
        asked.append(b)
        return answer_for(b)

    out = tmp_path / "ch1-s002" / "pass2.json"
    got = window.run_split(movie, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    assert got.status == "written" and got.windows == len(asked) - 2 > 1  # opening call and recap
    last = asked[-1]
    assert last["shots"] == [] and [e["id"] for e in last["entries"]] == ["recap"]
    assert [e["id"] for e in last["earlier_entries"]] == [
        e["id"] for e in movie.skeleton if e["id"] != "recap"
    ]
    assert "card" in [e["id"] for e in asked[0]["entries"]]
    assert (out.parent / "pass2.windows" / "recap.json").is_file()


def test_a_recap_call_too_big_for_the_largest_context_skips_before_any_call(
    inp, tmp_path, monkeypatch
):
    movie = movie_of(inp)
    big = "y" * 90_000  # about 30k tokens on the recap entry alone; every window stays small
    entries = [
        {**x, "refer_as": {"char-01": big}} if x["id"] == "recap" else x
        for x in movie.bundle["entries"]
    ]
    huge = dataclasses.replace(movie, bundle={**movie.bundle, "entries": entries})
    room = base(inp) + 8000
    monkeypatch.setattr(
        config, "MAX_NUM_CTX", room + config.OPTIONS[config.WINDOW_PROMPT]["num_predict"]
    )
    assert not isinstance(window.plan(movie, CFG, budget=small(inp)), bundle.Skip)
    got = window.plan(huge, CFG, budget=small(inp))
    assert isinstance(got, bundle.Skip) and "recap" in got.reason
    asked = []
    out = tmp_path / "ch1-s002" / "pass2.json"
    res = window.run_split(huge, lambda b, n: asked.append(b), "m:1", "d" * 64, CFG, 15.0, out,
                           budget=small(inp))  # fmt: skip
    assert res.status == "skipped" and "recap" in res.detail and asked == []
    assert not (out.parent / "pass2.windows").exists()


def test_a_failed_window_keeps_the_passed_entries_and_the_failing_answer(inp, tmp_path):
    # ADR 0100: a split scene's failed file holds every passed call's entries and the failing call's last answer
    out = tmp_path / "ch1-s002" / "pass2.json"
    out.parent.mkdir(parents=True)
    calls = []

    def ask(b, note):
        calls.append(1)
        a = answer_for(b)
        if len(calls) >= 3:  # window 2 and its repair: an unknown field is a hard problem
            a["entries"][0]["brief"] = "A lantern swings."
            a["entries"][0]["colour"] = "red"
        return a

    got = window.run_split(inp, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    assert got.status == "failed" and not out.exists()
    doc = json.loads((out.parent / "pass2.failed.json").read_text(encoding="utf-8"))
    assert doc["schema"] == "pass2-failed-v1" and doc["prompt_version"] == config.WINDOW_PROMPT
    assert [e["id"] for e in doc["entries"]] == [e["id"] for e in inp.skeleton]
    briefs = [e["brief"] for e in doc["entries"]]
    assert "A lantern swings." in briefs and "A courier waits by the tower." in briefs
    assert {"field"} <= {p["code"] for p in doc["problems"]}
    assert all(set(p) == {"id", "code"} for p in doc["problems"])


def test_a_written_split_scene_deletes_an_old_failed_file(inp, tmp_path):
    out = tmp_path / "ch1-s002" / "pass2.json"
    out.parent.mkdir(parents=True)
    (out.parent / "pass2.failed.json").write_text("{}", encoding="utf-8")
    got = window.run_split(
        inp, lambda b, n: answer_for(b), "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp)
    )
    assert got.status == "written" and not (out.parent / "pass2.failed.json").exists()


def test_a_split_scene_made_by_hand_is_not_asked(inp, tmp_path):
    out = tmp_path / "ch1-s002" / "pass2.json"
    out.parent.mkdir(parents=True)
    raw = json.dumps({"schema": "pass2-v2", "producer": "hand", "entries": []}).encode()
    out.write_bytes(raw)
    calls = []
    got = window.run_split(
        inp, lambda b, n: calls.append(1) or answer_for(b), "m:1", "d" * 64, CFG, 15.0, out,
        budget=small(inp),
    )  # fmt: skip
    assert got.status == "hand" and calls == [] and out.read_bytes() == raw
    assert not (out.parent / "pass2.windows").exists()


def _old_failed(out, key):
    (out.parent / "pass2.failed.json").write_text(json.dumps({"key": key}), encoding="utf-8")


def test_a_cached_split_scene_drops_a_failed_file_of_another_key(inp, tmp_path):
    out = tmp_path / "ch1-s002" / "pass2.json"
    out.parent.mkdir(parents=True)
    args = ("m:1", "d" * 64, CFG, 15.0, out)
    assert (
        window.run_split(inp, lambda b, n: answer_for(b), *args, budget=small(inp)).status
        == "written"
    )
    _old_failed(out, "old")
    got = window.run_split(inp, lambda b, n: pytest.fail("asked"), *args, budget=small(inp))
    assert got.status == "cached" and not (out.parent / "pass2.failed.json").exists()


def test_a_skipped_split_scene_drops_a_failed_file_of_another_key(inp, tmp_path, monkeypatch):
    out = tmp_path / "ch1-s002" / "pass2.json"
    out.parent.mkdir(parents=True)
    _old_failed(out, "old")
    monkeypatch.setattr(window, "plan", lambda *a, **k: bundle.Skip("ch1-s002", "too big"))
    got = window.run_split(inp, lambda b, n: None, "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "skipped" and not (out.parent / "pass2.failed.json").exists()


def test_a_split_scene_whose_window_is_skipped_drops_a_stale_failed_file(
    inp, tmp_path, monkeypatch
):
    out = tmp_path / "ch1-s002" / "pass2.json"
    out.parent.mkdir(parents=True)
    _old_failed(out, "old")
    monkeypatch.setattr(window.runner, "budget", lambda i, v: (False, 99999))
    got = window.run_split(
        inp, lambda b, n: None, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp)
    )
    assert got.status == "failed" and "too large" in got.detail
    assert not (out.parent / "pass2.failed.json").exists()


def test_a_skipped_split_scene_keeps_a_failed_file_with_the_current_key(inp, tmp_path, monkeypatch):
    out = tmp_path / "ch1-s002" / "pass2.json"
    out.parent.mkdir(parents=True)
    _old_failed(out, bundle.cache_key(inp, "d" * 64, config.WINDOW_PROMPT))
    monkeypatch.setattr(window, "plan", lambda *a, **k: bundle.Skip("ch1-s002", "too big"))
    window.run_split(inp, lambda b, n: None, "m:1", "d" * 64, CFG, 15.0, out)
    assert (out.parent / "pass2.failed.json").exists()


def test_a_hand_made_split_scene_drops_the_failed_file(inp, tmp_path):
    out = tmp_path / "ch1-s002" / "pass2.json"
    out.parent.mkdir(parents=True)
    out.write_text(json.dumps({"producer": "hand", "entries": []}), encoding="utf-8")
    _old_failed(out, "old")
    got = window.run_split(
        inp, lambda b, n: None, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp)
    )
    assert got.status == "hand" and not (out.parent / "pass2.failed.json").exists()


def test_a_split_scene_made_by_hand_during_the_calls_is_not_overwritten(inp, tmp_path):
    out = tmp_path / "ch1-s002" / "pass2.json"
    out.parent.mkdir(parents=True)
    raw = json.dumps({"producer": "hand", "entries": []}).encode()

    def ask(b, note):
        out.write_bytes(raw)
        return answer_for(b)

    got = window.run_split(inp, ask, "m:1", "d" * 64, CFG, 15.0, out, budget=small(inp))
    assert (got.status, got.detail) == ("hand", window.runner.HAND) and out.read_bytes() == raw
