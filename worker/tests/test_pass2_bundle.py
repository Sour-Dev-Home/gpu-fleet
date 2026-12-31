import hashlib
import json

import pytest
from fleet_worker.ollama import validate_doc
from fleet_worker.packaged import load_schema
from fleet_worker.pass2 import bundle, config
from pass2_fixtures import make_chapter, write

CFG = config.defaults()


def built(tmp_path, **kw):
    make_chapter(tmp_path / "data", tmp_path / "table", **kw)
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    return ch, bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)


def entry(inp, eid):
    return next(e for e in inp.bundle["entries"] if e["id"] == eid)


def test_a_complete_scene_builds_a_bundle_that_meets_the_schema(tmp_path):
    _, inp = built(tmp_path)
    assert validate_doc(inp.bundle, load_schema("pass2-bundle-v5")) == []
    assert [e["id"] for e in inp.skeleton] == [
        "orientation",
        "box:demo_002:3",
        "silent:1",
        "silent:2",
        "silent:3",
        "choice:demo_002:5",
    ]


def test_every_entry_tells_the_model_its_length_caps(tmp_path):
    # The answer is checked against these caps; a model never told them wrote twice the length on every scene
    # (ch1, 2026-12-08). Each entry carries its own type's caps.
    _, inp = built(tmp_path)
    for e in inp.bundle["entries"]:
        assert e["brief_max"] == CFG[f"{e['type']}_brief_cap"], e["id"]
        assert e["full_max"] == CFG[f"{e['type']}_full_cap"], e["id"]
        # a model plans in words, not characters: the word budget lands under the cap at 7 characters a word
        assert e["brief_words"] == e["brief_max"] // 7 and e["full_words"] == e["full_max"] // 7, e[
            "id"
        ]
    assert validate_doc(inp.bundle, load_schema("pass2-bundle-v5")) == []


def test_dialogue_holds_unplaced_lines_and_the_speaker_as_the_box_shows_it(tmp_path):
    _, inp = built(tmp_path)
    d = {x["key"]: x for x in inp.bundle["dialogue"]}
    assert d["demo_002:3"] == {
        "key": "demo_002:3",
        "speaker_as_shown": "???",
        "text": "",  # ADR 0105: the words are hidden from the model
        "voiced": True,
        "placed": True,
        "t": 2.0,
        "end": 4.0,
    }
    assert d["demo_002:5"]["placed"] is False and "t" not in d["demo_002:5"]
    assert inp.checks.marks == ["???"]


def test_refer_as_is_the_label_before_the_reveal_and_the_name_from_the_reveal_line(tmp_path):
    _, inp = built(tmp_path)
    assert entry(inp, "orientation")["refer_as"] == {"char-01": "the courier"}
    assert entry(inp, "box:demo_002:3")["refer_as"] == {"char-01": "the courier"}
    assert entry(inp, "choice:demo_002:5")["refer_as"] == {"char-01": "Ilse"}


def test_first_here_points_to_the_entry_holding_the_first_shot(tmp_path):
    _, inp = built(tmp_path)
    assert inp.bundle["bible"] == [
        {
            "id": "char-01",
            "label": "the courier",
            "full": "A courier in a red scarf.",
            "first_here": True,
            "first_entry": "box:demo_002:3",
            "shots": [2, 3],
            "via": "spoken",  # ADR 0097: a bible without `via` (ch1's confirmed one) reads as spoken
        }
    ]


def _with_bible(tmp_path, entities):
    make_chapter(tmp_path / "data", tmp_path / "table")
    write(
        tmp_path / "data" / "ch1" / "bible.json",
        {"schema": "bible-v1", "chapter": "ch1", "entities": entities},
    )
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    return bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)


COURIER = {"id": "char-01", "kind": "character", "label": "the courier", "full": "A courier in a red scarf.",
           "speaker": "Ilse", "first": {"scene": "ch1-s002", "shot": 2},
           "appearances": [{"scene": "ch1-s002", "shots": [2], "via": "spoken"}]}  # fmt: skip
GUARD = {"id": "char-02", "kind": "character", "label": "the guard", "full": "A tall guard in grey mail.",
         "speaker": "Cato", "first": {"scene": "ch1-s002", "shot": 4},
         "appearances": [{"scene": "ch1-s002", "shots": [4], "via": "seen"}]}  # fmt: skip


def test_a_character_only_seen_in_the_scene_is_in_the_cast_marked_seen(tmp_path):
    # ADR 0097: a silent character on screen can be named; the model is told they are seen, not heard
    inp = _with_bible(tmp_path, [COURIER, GUARD])
    via = {b["id"]: b["via"] for b in inp.bundle["bible"]}
    assert via == {"char-01": "spoken", "char-02": "seen"}
    assert entry(inp, "orientation")["refer_as"] == {
        "char-01": "the courier",
        "char-02": "the guard",
    }
    guard = next(b for b in inp.bundle["bible"] if b["id"] == "char-02")
    assert guard["first_here"] is True and guard["first_entry"] is not None
    assert validate_doc(inp.bundle, load_schema("pass2-bundle-v5")) == []


def test_a_speaker_with_only_a_seen_appearance_is_spoken_when_a_line_is_theirs(tmp_path):
    # Bram has a line in ch1-s002 but is off camera there: the model must not be told he is silent
    bram = {**GUARD, "speaker": "Bram"}
    also = {**GUARD, "id": "char-03", "speaker": "Nobody", "also_speakers": ["bram"]}
    inp = _with_bible(tmp_path, [COURIER, bram, also])
    assert {b["id"]: b["via"] for b in inp.bundle["bible"]} == {
        "char-01": "spoken", "char-02": "spoken", "char-03": "spoken"}  # fmt: skip


def test_a_character_both_spoken_and_seen_in_a_scene_is_spoken_there(tmp_path):
    both = {**COURIER, "appearances": [*COURIER["appearances"],
                                       {"scene": "ch1-s002", "shots": [4], "via": "seen"}]}  # fmt: skip
    inp = _with_bible(tmp_path, [both])
    assert [b["via"] for b in inp.bundle["bible"]] == ["spoken"]


def test_the_v4_bundle_schema_requires_via_on_every_bible_entry(tmp_path):
    _, inp = built(tmp_path)
    doc = json.loads(json.dumps(inp.bundle))
    del doc["bible"][0]["via"]
    assert validate_doc(doc, load_schema("pass2-bundle-v5")) != []
    doc["bible"][0]["via"] = "heard"
    assert validate_doc(doc, load_schema("pass2-bundle-v5")) != []


def test_a_missing_pass1_result_skips_the_scene_with_its_reason(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    (tmp_path / "data" / "ch1-s002" / "pass1" / "003-1.json").unlink()
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    got = bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)
    assert got == bundle.Skip("ch1-s002", "no pass 1 result for shot 3 piece 1")


def test_a_bundle_too_big_for_the_pinned_context_gets_the_larger_tier_and_no_more():
    o = config.OPTIONS["pass2-v3"]
    per_token = bundle.CHARS_PER_TOKEN_FLOOR

    def sized(tokens: int) -> dict:  # a payload whose estimate is about `tokens`, prompt included
        base = bundle.estimate("pass2-v3", {"x": ""})[1]
        return {"x": "a" * max(0, (tokens - base) * per_token)}

    small = sized(o["num_ctx"] - o["num_predict"] - 50)
    middle = sized(o["num_ctx"] - o["num_predict"] + 50)
    huge = sized(config.MAX_NUM_CTX - o["num_predict"] + 50)
    assert bundle.num_ctx_for("pass2-v3", small) == o["num_ctx"]
    assert bundle.num_ctx_for("pass2-v3", middle) == config.MAX_NUM_CTX
    assert bundle.num_ctx_for("pass2-v3", huge) is None


def test_a_manifest_from_before_pieces_skips_the_scene_and_says_to_cut_it_again(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    (tmp_path / "data" / "ch1-s002" / "manifest.tsv").write_text(
        "shot\tstart\tlength\tsha256\tfile\n001\t100.000\t3.300\tab\tclips/ab.mp4\n",
        encoding="utf-8",
    )
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    got = bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)
    assert got == bundle.Skip(
        "ch1-s002", "manifest.tsv has no piece column (an old cut): run fleet-segment shots again"
    )


@pytest.mark.parametrize(
    "kw, reason",
    [
        ({"bible": False}, "bible not confirmed"),
        ({"names": False}, "names not confirmed"),
        ({"kind_field": False}, "no kind"),
    ],
)
def test_a_chapter_input_missing_stops_with_its_reason(tmp_path, kw, reason):
    make_chapter(tmp_path / "data", tmp_path / "table", **kw)
    with pytest.raises(bundle.ChapterError, match=reason):
        bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")


def test_a_confirmed_leftover_scene_is_kept_apart_and_the_chapter_still_loads(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table", leftover=True)
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    assert [s["scene"] for s in ch.scenes] == ["ch1-s002"]
    assert ch.leftovers == ["ch1-x001"]


@pytest.mark.parametrize("dropped", [[], [{"id": "ch1-s001", "start": 80.0, "end": 100.0}]])
def test_a_character_first_shown_in_a_dropped_scene_is_introduced_in_the_next(tmp_path, dropped):
    # ADR 0150: a dropped scene is never described, so the player was never told who this is
    make_chapter(tmp_path / "data", tmp_path / "table")
    ch1 = tmp_path / "data" / "ch1"
    there = {"scene": "ch1-s001", "shots": [1], "via": "spoken"}
    courier = {**COURIER, "first": {"scene": "ch1-s001", "shot": 1},
               "appearances": [there, *COURIER["appearances"]]}  # fmt: skip
    write(ch1 / "bible.json", {"schema": "bible-v1", "chapter": "ch1", "entities": [courier]})
    doc = json.loads((ch1 / "borders.confirmed.json").read_text(encoding="utf-8"))
    write(ch1 / "borders.confirmed.json", doc | ({"dropped": dropped} if dropped else {}))
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    got = bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0).bundle["bible"][0]
    assert got["first_here"] is bool(dropped)
    assert (got["first_entry"] is not None) is bool(dropped)


def test_a_bible_counts_as_confirmed_only_if_it_matches_its_draft(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    ch_dir = tmp_path / "data" / "ch1"
    draft = ch_dir / "bible.draft.json"
    draft.write_text('{"entities": []}', encoding="utf-8")
    doc = json.loads((ch_dir / "bible.json").read_text(encoding="utf-8"))
    doc["draft_sha256"] = hashlib.sha256(draft.read_bytes()).hexdigest()
    write(ch_dir / "bible.json", doc)
    assert bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table").bible  # matching hash
    draft.write_text('{"entities": [{"id": "newer"}]}', encoding="utf-8")  # a newer draft
    with pytest.raises(bundle.ChapterError, match="bible not confirmed"):
        bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    # a chapter that does not need the bible (the bible pass itself) still loads
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table", need_bible=False)
    assert ch.bible == []


def test_boxes_json_is_used_only_when_its_hash_matches_lines_json(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    ch_dir = tmp_path / "data" / "ch1"
    good = hashlib.sha256((ch_dir / "lines.json").read_bytes()).hexdigest()
    lines = [
        {
            "event": "demo_002",
            "order": 3,
            "box_open": 102.0,
            "box_close": 105.0,
            "box": "detected",
            "reasons": [],
        },
        {
            "event": "demo_002",
            "order": 4,
            "box_open": 111.5,
            "box_close": 113.0,
            "box": "detected",
            "reasons": [],
        },
    ]
    for sha, estimated in (("0" * 64, True), (good, False)):
        write(
            ch_dir / "boxes.json",
            {"chapter": "ch1", "lines_sha256": sha, "lines": lines, "unmatched": []},
        )
        ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
        inp = bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)
        silents = [e for e in inp.skeleton if e["type"] == "silent"]
        assert silents and all(e["estimated"] is estimated for e in silents)
        assert ("silent-unsure" in {f["flag"] for f in inp.flags}) is estimated


def test_editing_the_bible_changes_the_cache_key(tmp_path):
    ch, inp = built(tmp_path)
    before = bundle.cache_key(inp, "d" * 64, "pass2-v2")
    path = tmp_path / "data" / "ch1" / "bible.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["entities"][0]["label"] = "the red-scarfed courier"
    path.write_text(json.dumps(doc), encoding="utf-8")
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    after = bundle.cache_key(
        bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0), "d" * 64, "pass2-v2"
    )
    assert before != after
    assert before == bundle.cache_key(inp, "d" * 64, "pass2-v2")  # and the key is stable


def test_no_choice_data_raises_choice_unknown(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    rows = (
        (tmp_path / "table" / "script-table.jsonl")
        .read_text(encoding="utf-8")
        .replace(', "choice": true', "")
    )
    (tmp_path / "table" / "script-table.jsonl").write_text(rows, encoding="utf-8")
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    inp = bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)
    assert "choice-unknown" in {f["flag"] for f in inp.flags}


def test_a_typed_mark_in_choices_json_makes_an_unplaced_line_a_choice(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    rows = (
        (tmp_path / "table" / "script-table.jsonl")
        .read_text(encoding="utf-8")
        .replace(', "choice": true', "")
    )
    (tmp_path / "table" / "script-table.jsonl").write_text(rows, encoding="utf-8")
    write(
        tmp_path / "data" / "ch1" / "choices.json",
        {"chapter": "ch1", "scenes": {"ch1-s002": {"keys": ["demo_002:5"], "none": False}}},
    )
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    inp = bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)
    assert "choice:demo_002:5" in [e["id"] for e in inp.skeleton]
    assert "choice-unknown" not in {f["flag"] for f in inp.flags}


def test_an_oversized_bundle_is_refused(tmp_path, monkeypatch):
    _, inp = built(tmp_path)
    assert bundle.budget(inp, "pass2-v2")[0] is True
    monkeypatch.setitem(config.OPTIONS, "pass2-v2", {**config.OPTIONS["pass2-v2"], "num_ctx": 4200})
    monkeypatch.setattr(
        bundle, "MAX_NUM_CTX", 4200
    )  # too big for the larger tier as well (ADR 0098)
    ok, tokens = bundle.budget(inp, "pass2-v2")
    assert ok is False and tokens > 100


def test_the_cache_key_follows_the_caps_and_the_model_options_but_not_key_order(
    tmp_path, monkeypatch
):
    ch, inp = built(tmp_path)
    base = bundle.cache_key(inp, "d" * 64, "pass2-v2")
    capped = bundle.build_scene(
        ch, tmp_path / "data", "ch1-s002", {**CFG, "box_brief_cap": CFG["box_brief_cap"] + 1}, 15.0
    )
    assert bundle.cache_key(capped, "d" * 64, "pass2-v2") != base
    shuffled = bundle.build_scene(
        ch, tmp_path / "data", "ch1-s002", dict(reversed(CFG.items())), 15.0
    )
    assert bundle.cache_key(shuffled, "d" * 64, "pass2-v2") == base
    monkeypatch.setitem(
        config.OPTIONS, "pass2-v2", {**config.OPTIONS["pass2-v2"], "num_predict": 1234}
    )
    assert bundle.cache_key(inp, "d" * 64, "pass2-v2") != base


@pytest.mark.parametrize("name", ["bible.json", "choices.json", "bible.draft.json"])
def test_a_malformed_chapter_file_names_itself_and_leaks_no_content(tmp_path, name):
    make_chapter(tmp_path / "data", tmp_path / "table")
    (tmp_path / "data" / "ch1" / name).write_text("SECRET-TEXT {", encoding="utf-8")
    with pytest.raises(bundle.ChapterError, match=f"{name}.*not valid JSON") as e:
        bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    assert "SECRET-TEXT" not in str(e.value)


_SP = {"speaker": "Ilse", "box": "?", "forms": [], "shown_from": None}


@pytest.mark.parametrize(
    "doc",
    [
        {"chapter": "ch1"},  # no speakers
        {"chapter": "ch1", "speakers": {}, "extra": 1},
        {
            "chapter": "ch1",
            "speakers": [{**_SP, "speaker": " "}],
        },  # a blank name is guarded everywhere
        {"chapter": "ch1", "speakers": [{**_SP, "forms": [""]}]},
        {"chapter": "ch1", "speakers": [{**_SP, "colour": "red"}]},
        {"chapter": "ch1", "speakers": [{**_SP, "box": None}]},
        {"chapter": "ch1", "speakers": [{**_SP, "shown_from": {"scene": "ch1-s002"}}]},
        {"chapter": "ch1", "speakers": ["Ilse"]},
    ],
)
def test_names_json_has_the_rooms_shape(tmp_path, doc):
    # final review M3: the same rules as fleet-review's listen.read_names, so a bad file breaks both sides alike
    make_chapter(tmp_path / "data", tmp_path / "table")
    write(tmp_path / "data" / "ch1" / "names.json", doc)
    with pytest.raises(bundle.ChapterError, match=r"names\.json"):
        bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")


def test_a_bible_without_entities_names_the_missing_key(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    write(tmp_path / "data" / "ch1" / "bible.json", {"schema": "bible-v1"})
    with pytest.raises(bundle.ChapterError, match=r"bible\.json.*entities"):
        bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")


def test_an_unknown_scene_id_is_a_chapter_error(tmp_path):
    ch, _ = built(tmp_path)
    with pytest.raises(bundle.ChapterError, match="no scene ch1-s999"):
        bundle.build_scene(ch, tmp_path / "data", "ch1-s999", CFG, 15.0)


def test_refer_as_uses_the_first_linked_name_the_game_has_shown(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    p = tmp_path / "data" / "ch1" / "bible.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["entities"][0]["also_speakers"] = ["Bram"]  # Ilse is not shown at the first box, Bram is
    write(p, doc)
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    inp = bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)
    assert entry(inp, "box:demo_002:3")["refer_as"] == {"char-01": "Bram"}


def test_roles_in_names_json_reach_the_chapter_and_leave_the_guard(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    path = tmp_path / "data" / "ch1" / "names.json"
    doc = json.loads(path.read_text("utf-8"))
    doc["roles"] = ["Bram"]
    path.write_text(json.dumps(doc), "utf-8")
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    assert ch.roles == ["Bram"]
    doc["roles"] = ["Nobody"]
    path.write_text(json.dumps(doc), "utf-8")
    with pytest.raises(bundle.ChapterError, match="roles"):
        bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")


def _with_roles(tmp_path, roles):
    make_chapter(tmp_path / "data", tmp_path / "table")
    path = tmp_path / "data" / "ch1" / "names.json"
    doc = json.loads(path.read_text("utf-8"))
    if roles is not ...:
        doc["roles"] = roles
    path.write_text(json.dumps(doc), "utf-8")
    return bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")


def test_build_scene_guards_a_name_but_not_a_role(tmp_path):
    ch = _with_roles(tmp_path, ["Bram"])
    got = bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0).checks.guarded
    assert "Bram" not in got and "Ilse" in got
    plain = _with_roles(tmp_path, ...)
    assert (
        "Bram" in bundle.build_scene(plain, tmp_path / "data", "ch1-s002", CFG, 15.0).checks.guarded
    )


def test_the_speaker_bible_guard_leaves_a_role_out(tmp_path):
    from fleet_worker.pass2 import speaker_bible

    guarded = speaker_bible._text_rules(_with_roles(tmp_path, ["Bram"]), 1)[3]
    assert "Bram" not in guarded and "Ilse" in guarded
    assert "Bram" in speaker_bible._text_rules(_with_roles(tmp_path, ...), 1)[3]


@pytest.mark.parametrize("bad", ["Bram", {"Bram": 1}, [1], [["Bram"]], None])
def test_names_json_refuses_bad_roles(tmp_path, bad):
    with pytest.raises(bundle.ChapterError, match="roles"):
        _with_roles(tmp_path, bad)


def test_an_unknown_via_in_bible_json_is_refused_naming_the_entity(tmp_path):
    ent = {**COURIER, "appearances": [{"scene": "ch1-s002", "shots": [2], "via": "Spoken"}]}
    make_chapter(tmp_path / "data", tmp_path / "table")
    write(tmp_path / "data" / "ch1" / "bible.json",
          {"schema": "bible-v1", "chapter": "ch1", "entities": [ent]})  # fmt: skip
    with pytest.raises(bundle.ChapterError, match="char-01"):
        bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")


def test_an_appearance_that_is_not_an_object_is_refused_not_a_crash(tmp_path):
    ent = {**COURIER, "appearances": ["ch1-s002"]}
    make_chapter(tmp_path / "data", tmp_path / "table")
    write(tmp_path / "data" / "ch1" / "bible.json",
          {"schema": "bible-v1", "chapter": "ch1", "entities": [ent]})  # fmt: skip
    with pytest.raises(bundle.ChapterError, match="char-01"):
        bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")


def test_each_bible_entry_names_the_scene_shots_it_appears_in_both_kinds(tmp_path):
    both = {**COURIER, "appearances": [{"scene": "ch1-s002", "shots": [2, 3], "via": "spoken"},
                                       {"scene": "ch1-s002", "shots": [5], "via": "seen"},
                                       {"scene": "ch1-s009", "shots": [1]}]}  # fmt: skip
    inp = _with_bible(tmp_path, [both, GUARD])
    assert {b["id"]: b["shots"] for b in inp.bundle["bible"]} == {
        "char-01": [2, 3, 5],
        "char-02": [4],
    }
    assert validate_doc(inp.bundle, load_schema("pass2-bundle-v5")) == []


def _on_screen(tmp_path, texts, shot=2, script=None):
    """Build ch1-s002 with `texts` as one shot's on-screen text; `script` replaces the first line's text."""
    make_chapter(tmp_path / "data", tmp_path / "table")
    obs = json.loads((tmp_path / "data/ch1-s002/pass1/001-1.json").read_text(encoding="utf-8"))
    obs["observation"]["on_screen_text"] = texts
    write(tmp_path / "data/ch1-s002/pass1" / f"{shot:03d}-1.json", obs)
    if script is not None:
        path = tmp_path / "table" / "script-table.jsonl"
        rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
        rows[0]["text"] = script
        path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    inp = bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)
    return next(s for s in inp.bundle["shots"] if s["shot"] == shot)["on_screen_text"]


def test_a_subtitle_is_dropped_from_a_shots_on_screen_text_and_a_sign_stays(tmp_path):
    # ADR 0099 amendment 2: an item holding a script run is a burned-in subtitle
    got = _on_screen(tmp_path, ["Morning came late to the square.", "CLOCK TOWER"])
    assert got == ["CLOCK TOWER"]


def test_an_item_shorter_than_the_run_length_stays_though_it_matches_the_script(tmp_path):
    assert CFG["script_run_words"] == 6
    assert _on_screen(tmp_path, ["came late to the square"]) == ["came late to the square"]


def test_a_run_spanning_two_script_lines_counts(tmp_path):
    got = _on_screen(tmp_path, ["To the square someone left the", "A sign"])
    assert got == ["A sign"]


def test_a_subtitle_matches_through_case_and_apostrophes(tmp_path):
    got = _on_screen(
        tmp_path,
        ["Looks like we're in the clear!", "EXIT"],
        script="looks like we\u2019re in the clear",
    )
    assert got == ["EXIT"]


def write_desc(data, scene, shot, piece, text, version="describe-v1"):
    d = data / scene / "describe"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{shot:03d}-{piece}.json").write_text(
        json.dumps({"version": version, "input_sha256": "0" * 64, "text": text}),
        encoding="utf-8",
    )


def _two_piece_scene(tmp_path):
    sd = tmp_path / "ch1-s002"
    sd.mkdir(parents=True)
    rows = [(1, 1, 100.0, 2.0), (1, 2, 102.0, 2.0), (2, 1, 104.0, 2.0)]
    (sd / "manifest.tsv").write_text(
        "shot\tpiece\tstart\tlength\tfile\tsha256\n"
        + "".join(f"{s:03d}\t{p}\t{t:.3f}\t{n:.3f}\tx.mp4\t{'0' * 64}\n" for s, p, t, n in rows),
        encoding="utf-8",
    )
    for s, p, _, _ in rows:
        write(sd / "pass1" / f"{s:03d}-{p}.json", {"observation": _OBS})
    return tmp_path


_OBS = __import__("pass2_fixtures").OBS


def test_merged_observations_drop_repeated_people_and_actions():
    from fleet_worker.pass2 import bundle

    p = _OBS["people"][0]
    loop = {
        **_OBS,
        "people": [p, {**p, "doing": " WAITING "}, p],
        "actions": ["Waits", "waits ", "waits"],
    }
    merged = bundle._merge_observations([loop, {**_OBS, "actions": ["WAITS", "leaves"]}])
    assert merged["people"] == [p]
    assert merged["actions"] == ["Waits", "leaves"]


def test_a_shot_carries_its_pieces_descriptions_in_order(tmp_path):
    data = _two_piece_scene(tmp_path)
    write_desc(data, "ch1-s002", 1, 1, "A man stands.")
    write_desc(data, "ch1-s002", 1, 2, "He turns and runs.")
    shots = bundle.scene_shots(data, "ch1-s002", 0.0)
    assert shots[0]["description"] == "A man stands.\nHe turns and runs."
    assert shots[1]["description"] == ""


def test_a_piece_without_a_description_gives_an_empty_part_not_an_error(tmp_path):
    data = _two_piece_scene(tmp_path)
    write_desc(data, "ch1-s002", 1, 2, "He runs.")  # piece 1 has none (a run stopped by a limit)
    assert bundle.scene_shots(data, "ch1-s002", 0.0)[0]["description"] == "He runs."


def test_a_wrong_version_or_unreadable_description_contributes_nothing(tmp_path):
    data = _two_piece_scene(tmp_path)
    write_desc(data, "ch1-s002", 1, 1, "Old text.", version="describe-v0")
    (data / "ch1-s002" / "describe" / "001-2.json").write_text("{not json", encoding="utf-8")
    write_desc(data, "ch1-s002", 2, 1, "Kept.")
    shots = bundle.scene_shots(data, "ch1-s002", 0.0)
    assert [s["description"] for s in shots] == ["", "Kept."]


def test_a_description_of_an_earlier_cut_contributes_nothing(tmp_path):
    data = _two_piece_scene(tmp_path)
    f = data / "ch1-s002" / "describe" / "001-1.json"
    write_desc(data, "ch1-s002", 1, 1, "Stale.")
    f.write_text(json.dumps({"version": "describe-v1", "input_sha256": "f" * 64, "text": "Stale."}))
    write_desc(data, "ch1-s002", 1, 2, "Fresh.")
    assert bundle.scene_shots(data, "ch1-s002", 0.0)[0]["description"] == "Fresh."


def test_the_v4_bundle_schema_requires_description_on_every_shot(tmp_path):
    _, inp = built(tmp_path)
    assert validate_doc(inp.bundle, load_schema("pass2-bundle-v5")) == []
    doc = json.loads(json.dumps(inp.bundle))
    del doc["shots"][0]["description"]
    assert validate_doc(doc, load_schema("pass2-bundle-v5")) != []


def test_a_description_sentence_holding_a_script_run_is_dropped_and_the_rest_kept():
    # ADR 0104 amendment: a description that quotes dialogue must not reach the model, or it copies the run back
    # and script-run refuses the answer (s001 opening window, 2026-12-10). Same test as the rule: n script words in a row.
    runs = bundle.script_runs(["the blade is ready for the king tonight"], 6)
    text = (
        "A man stands by the door. He says the blade is ready for the king tonight. He then leaves."
    )
    assert (
        bundle.drop_script_sentences(text, runs, 6) == "A man stands by the door. He then leaves."
    )


def test_a_description_without_a_script_run_is_unchanged_and_multi_line_text_keeps_its_lines():
    runs = bundle.script_runs(["the blade is ready for the king tonight"], 6)
    text = "A man stands by the door.\nA woman turns and walks away."
    assert bundle.drop_script_sentences(text, runs, 6) == text


def test_the_bundle_removes_script_runs_from_descriptions_before_the_model_sees_them(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table")
    shots = bundle.scene_shots(tmp_path / "data", "ch1-s002", 0.0)
    assert shots and all("description" in s for s in shots)
    text = "A girl runs in. She shouts the blade is ready for the king tonight. The door shuts."
    runs = bundle.script_runs(["the blade is ready for the king tonight"], 6)
    assert "blade is ready" not in bundle.drop_script_sentences(text, runs, 6)
    assert "A girl runs in." in bundle.drop_script_sentences(text, runs, 6)


def test_a_script_run_spanning_two_kept_sentences_is_also_removed():
    # each sentence alone is clean, but joined they make the run the rule refuses (found on s001, 2026-12-10)
    runs = bundle.script_runs(["the blade is ready for the king tonight"], 6)
    text = "He says the blade is ready. For the king tonight, he waits."
    out = bundle.drop_script_sentences(text, runs, 6)
    assert not bundle.has_run(out, runs, 6)


def _described(tmp_path, monkeypatch, texts, script=None):
    """Build ch1-s002 with `texts` as shot descriptions (shot -> text); the box entry is made to cover shots 2 and 3."""
    make_chapter(tmp_path / "data", tmp_path / "table")
    for shot, text in texts.items():
        write_desc(tmp_path / "data", "ch1-s002", shot, 1, text)
        f = tmp_path / "data" / "ch1-s002" / "describe" / f"{shot:03d}-1.json"
        f.write_text(  # the fixture's manifest gives shot n the hash n
            json.dumps({"version": "describe-v1", "input_sha256": f"{shot:064x}", "text": text}),
            encoding="utf-8",
        )
    if script is not None:
        path = tmp_path / "table" / "script-table.jsonl"
        rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
        rows[0]["text"] = script
        path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    real = bundle.build_skeleton

    def widened(*a, **kw):
        sk = real(*a, **kw)
        for e in sk["entries"]:
            if e["id"].startswith("box:"):
                e["shots"] = [2, 3]
        return sk

    monkeypatch.setattr(bundle, "build_skeleton", widened)
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    return bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)


def test_an_entry_with_shots_carries_its_own_shots_descriptions_in_order(tmp_path, monkeypatch):
    inp = _described(tmp_path, monkeypatch, {1: "A cat sits.", 2: "A man stands.", 3: "He leaves."})
    assert entry(inp, "box:demo_002:3")["what_happens"] == "A man stands.\nHe leaves."
    assert entry(inp, "orientation")["what_happens"] == "A cat sits."
    assert "what_happens" not in entry(inp, "choice:demo_002:5")  # no shots, no field
    assert validate_doc(inp.bundle, load_schema("pass2-bundle-v5")) == []


def test_what_happens_drops_a_sentence_holding_a_script_run(tmp_path, monkeypatch):
    said = "the blade is ready for the king tonight"
    inp = _described(
        tmp_path,
        monkeypatch,
        {2: f"A man stands. He says {said}. Then he sits.", 3: "He leaves."},
        script=said,
    )
    got = entry(inp, "box:demo_002:3")["what_happens"]
    assert "blade is ready" not in got and "A man stands." in got and got.endswith("He leaves.")


def test_the_model_sees_who_speaks_and_when_but_not_the_words_and_the_rule_keeps_them(tmp_path):
    _, inp = built(tmp_path)
    assert [d["text"] for d in inp.bundle["dialogue"]] == [""] * len(inp.bundle["dialogue"])
    assert (
        inp.bundle["dialogue"][0]["speaker_as_shown"] == "???"
        and inp.bundle["dialogue"][0]["t"] == 2.0
    )
    assert inp.checks.script == [
        "Morning came late to the square.",
        "Someone left the clock tower open.",
        "Wait.",
    ]
    assert inp.checks.marks == ["???"]
    assert validate_doc(inp.bundle, load_schema("pass2-bundle-v5")) == []


def test_a_bundle_with_what_happens_is_sized_by_its_real_text():
    plain = {"entries": [{"id": "a", "shots": [1]}]}
    rich = {"entries": [{"id": "a", "shots": [1], "what_happens": "word " * 9000}]}
    assert bundle.estimate("pass2-v6", rich)[1] > bundle.estimate("pass2-v6", plain)[1] + 10000
    assert bundle.num_ctx_for("pass2-v6", plain) == config.OPTIONS["pass2-v6"]["num_ctx"]
    assert bundle.num_ctx_for("pass2-v6", rich) == config.MAX_NUM_CTX


def test_a_movie_cue_is_told_its_shot_and_silence_as_information_and_no_room(tmp_path):
    # ADR 0115: the pause makes the gap no limit, so the writer gets no room or fits_chars for a movie cue
    make_chapter(tmp_path / "data", tmp_path / "table")
    p = tmp_path / "data" / "ch1" / "borders.confirmed.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["scenes"][0]["kind"] = "movie"
    p.write_text(json.dumps(doc), encoding="utf-8")
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    inp = bundle.build_scene(ch, tmp_path / "data", "ch1-s002", CFG, 15.0)
    cues = [e for e in inp.bundle["entries"] if e["type"] == "silent"]
    assert inp.kind == "movie" and cues
    for e in cues:
        assert {"at", "shot_at", "silence_after"} <= set(e) and not {"room", "fits_chars"} & set(e)
    assert validate_doc(inp.bundle, load_schema("pass2-bundle-v5")) == []
