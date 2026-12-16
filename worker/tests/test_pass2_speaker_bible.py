import pytest
from fleet_worker.loop import JobFailed
from fleet_worker.pass2 import bible, bundle, config, speaker_bible
from pass2_fixtures import make_chapter


def _ch(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    return bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table", need_bible=False)


# distinct per speaker: the same text twice is a copy (speaker_bible.copied)
FULLS = {"01": "A courier in a red scarf.", "02": "A tall guard in grey mail and a dented helmet."}


def _good(payload, note):
    """Pick the first person in every candidate; a label from the speaker id so labels stay unique."""
    picks = [{"candidate": c["id"], "ref": c["people"][0]["ref"] if c["people"] else None}
             for c in payload["candidates"]]  # fmt: skip
    n = payload["speaker"][-2:]
    return {"picks": picks, "label": f"the courier {n}", "full": FULLS[n]}


def run(tmp_path, ask, ch=None):
    ch = ch or _ch(tmp_path)
    return speaker_bible.run(ch, tmp_path / "data", ask, "m:1", "d" * 64, config.defaults())


def test_the_protagonist_is_described_first_and_later_calls_see_who_is_already_described(tmp_path):
    # ch1: Gallica is always beside the protagonist, so "the person who repeats" in her shots was him (ADR 0072
    # amendment): the protagonist goes first and every later call is told who the other speakers look like
    ch = _ch(tmp_path)
    ch.names[1]["box"] = "<HERO_NAME>"  # Bram, the second speaker in cast order
    seen = []
    doc = run(tmp_path, lambda p, n: seen.append(p) or _good(p, n), ch)
    assert [p["speaker"] for p in seen] == ["spk-02", "spk-01"]
    assert seen[0]["others"] == []
    assert seen[1]["others"] == [{"label": "the protagonist", "full": FULLS["02"]}]
    assert [e["id"] for e in doc["entities"]] == [
        "char-01",
        "char-02",
    ]  # the document keeps cast order


def test_speakers_with_fewer_candidates_go_first_and_unseen_ones_are_not_offered_as_others(
    tmp_path,
):
    ch = _ch(tmp_path)
    ch.lines.append(
        {**ch.lines[0], "order": 5, "t": 106.6, "end": 107.0}
    )  # Ilse gets a second shot (4)
    ch.rows.append({**ch.rows[0], "order": 5})
    seen = []

    def ask(p, n):
        seen.append(p)
        return {
            **_good(p, n),
            "picks": [{"candidate": c["id"], "ref": None} for c in p["candidates"]],
        }

    run(tmp_path, ask, ch)
    assert [p["speaker"] for p in seen] == ["spk-02", "spk-01"]  # Bram has 1 candidate, Ilse 2
    assert seen[1]["others"] == []  # Bram was seen nowhere: his description names nobody on screen


def test_one_entity_per_speaker_with_picked_shots_and_the_bible_v1_shape(tmp_path):
    doc = run(tmp_path, _good)
    assert doc["method"] == "speaker-first" and doc["schema"] == "bible-v1" and doc["skipped"] == []
    a, b = doc["entities"]
    assert (a["id"], a["speaker"], b["id"], b["speaker"]) == ("char-01", "Ilse", "char-02", "Bram")
    assert a["appearances"] == [{"scene": "ch1-s002", "shots": [2]}] and a["seen"] is True
    assert a["candidates"] == [{"scene": "ch1-s002", "shot": 2, "line": "demo_002:3"}]


def test_the_model_sees_speaker_ids_and_the_box_never_the_name(tmp_path):
    seen = []
    run(tmp_path, lambda p, n: seen.append(p) or _good(p, n))
    assert seen[0]["speaker"] == "spk-01" and seen[0]["box"] == "???"
    assert "Ilse" not in str(seen[0]) and "Bram" not in str(seen)


def test_all_null_picks_keep_the_entity_unseen_without_appearances(tmp_path):
    def none(p, n):
        return {
            **_good(p, n),
            "picks": [{"candidate": c["id"], "ref": None} for c in p["candidates"]],
        }

    e = run(tmp_path, none)["entities"][0]
    assert (
        e["seen"] is False
        and e["appearances"] == []
        and e["first"] == {"scene": "ch1-s002", "shot": 2}
    )


@pytest.mark.parametrize("bad, code", [
    (lambda p: {"candidate": "c9", "ref": None}, "pick-unknown"),
    (lambda p: {"candidate": p["candidates"][0]["id"], "ref": "c9:1"}, "ref-foreign"),
])  # fmt: skip
def test_a_bad_pick_is_repaired_then_only_that_speaker_is_skipped(tmp_path, bad, code):
    notes = []

    def ask(p, n):
        notes.append(n)
        if p["speaker"] == "spk-01":
            return {**_good(p, n), "picks": [bad(p)]}
        return _good(p, n)

    doc = run(tmp_path, ask)
    (s,) = doc["skipped"]
    assert s["entity"] == "char-01" and s["reason"] == "invalid" and code in s["codes"]
    assert len([n for n in notes if n]) == bible.BIBLE_ATTEMPTS - 1
    assert [e["id"] for e in doc["entities"]] == ["char-01", "char-02"]
    blank = doc["entities"][0]  # the reviewer writes it: empty texts block confirm until then
    assert (blank["label"], blank["full"], blank["seen"], blank["appearances"]) == (
        "",
        "",
        False,
        [],
    )
    assert blank["speaker"] == "Ilse" and blank["candidates"] == [
        {"scene": "ch1-s002", "shot": 2, "line": "demo_002:3"}
    ]
    assert blank["first"] == {"scene": "ch1-s002", "shot": 2}


def test_a_candidate_left_out_of_the_picks_counts_as_not_seen_there(tmp_path):
    # ch1: Gallica's answer named 9 of 12 candidates on every attempt; leaving one out says what a null says
    notes = []

    def ask(p, n):
        notes.append(n)
        return {**_good(p, n), "picks": []}

    doc = run(tmp_path, ask)
    assert doc["skipped"] == [] and not any(notes)
    e = doc["entities"][0]
    assert e["seen"] is False and e["appearances"] == [] and len(e["candidates"]) == 1


def test_a_name_in_a_label_is_refused(tmp_path):
    def ask(p, n):
        return {**_good(p, n), "label": "Ilse"} if p["speaker"] == "spk-01" else _good(p, n)

    doc = run(tmp_path, ask)
    assert doc["skipped"][0]["codes"] == ["name"] and "Ilse" not in str(doc["skipped"])


def test_the_protagonist_label_is_set_by_code(tmp_path):
    ch = _ch(tmp_path)
    ch.names[0]["box"] = "<HERO_NAME>"
    e = run(tmp_path, _good, ch)["entities"][0]
    assert e["label"] == "the protagonist"


def test_a_token_speaker_named_protagonist_in_the_table_keeps_the_protagonist_label(tmp_path):
    # ch1: the table's speakerName is "Protagonist" and the box is <HERO_NAME>; that id is a placeholder, not a name
    ch = _ch(tmp_path)
    ch.names[0].update(speaker="Protagonist", box="<HERO_NAME>")
    for r in ch.rows:
        if r.get("speakerName") == "Ilse":
            r["speakerName"] = "Protagonist"
    doc = run(tmp_path, _good, ch)
    assert doc["skipped"] == [] and doc["entities"][0]["label"] == "the protagonist"


def test_a_real_default_name_for_the_hero_stays_guarded(tmp_path):
    # only words inside the stand-in label ("the protagonist") leave the guard; a default name like "Ilse" does not
    ch = _ch(tmp_path)
    ch.names[0]["box"] = "<HERO_NAME>"  # Ilse is the hero's default name here

    def ask(p, n):
        return (
            {**_good(p, n), "label": "Ilse's sister"} if p["speaker"] == "spk-02" else _good(p, n)
        )

    doc = run(tmp_path, ask, ch)
    assert [s["entity"] for s in doc["skipped"]] == ["char-02"] and doc["skipped"][0]["codes"] == [
        "name"
    ]


HERO = (
    "A person with short dark blue hair, wearing a white and grey checkered coat with black straps."
)
COPY = "A man with short dark blue hair, wearing a white and grey checkered cloak and a red hat."
OWN = "A woman in a maroon headscarf carrying a box."
PERSON = "a courier in a red scarf"  # the fixture's pass 1 appearance of every person


def _ratio(a, b):
    from difflib import SequenceMatcher

    return SequenceMatcher(None, a.casefold().split(), b.casefold().split()).ratio()


def _set_appearance(tmp_path, text):
    import json

    for f in (tmp_path / "data" / "ch1-s002" / "pass1").glob("*.json"):
        d = json.loads(f.read_text(encoding="utf-8"))
        d["observation"]["people"][0]["appearance"] = text
        f.write_text(json.dumps(d), encoding="utf-8")


def _none(p, full):
    return {"picks": [{"candidate": c["id"], "ref": None} for c in p["candidates"]],
            "label": f"the courier {p['speaker'][-2:]}", "full": full}  # fmt: skip


def test_the_synthetic_copy_has_the_ch1_shape():
    # ch1 scored 0.67 against the copied card and 0.25 against the picked person: under the old fixed 0.8
    assert 0.6 < _ratio(COPY, HERO) < 0.8 and _ratio(COPY, PERSON) < 0.3


def test_a_description_closer_to_another_speaker_than_to_the_picked_person_is_repaired(tmp_path):
    # ch1-s002 shot 5: pass 1 described the gossip correctly, yet the answer echoed the protagonist's text from
    # `others`; the repair note names the other entity's id, never its text
    notes = []

    def ask(p, n):
        notes.append(n)
        if p["speaker"] == "spk-01":
            return {**_good(p, n), "full": HERO}
        return {**_good(p, n), "full": OWN if n else COPY}

    doc = run(tmp_path, ask)
    assert doc["skipped"] == []
    assert "copied" in notes[2] and "char-01" in notes[2] and "blue" not in notes[2]
    assert doc["entities"][1]["full"] == OWN


def test_a_description_matching_the_picked_person_is_not_a_copy_even_if_it_resembles_another(
    tmp_path,
):
    # the picked person looks like the other speaker's card (same race): closer to its picks than to the card
    ch = _ch(tmp_path)
    _set_appearance(tmp_path, COPY.lower())
    notes = []

    def ask(p, n):
        notes.append(n)
        return {**_good(p, n), "full": HERO if p["speaker"] == "spk-01" else COPY}

    assert run(tmp_path, ask, ch)["skipped"] == [] and notes == ["", ""]


def test_with_no_picked_person_a_copy_needs_0_8(tmp_path):
    notes = []

    def ask(p, n):
        notes.append(n)
        return _none(p, HERO if p["speaker"] == "spk-01" else COPY)  # 0.69: under 0.8

    assert run(tmp_path, ask)["skipped"] == [] and notes == ["", ""]
    near = HERO.replace("short", "cropped")
    notes.clear()

    def ask2(p, n):
        notes.append(n)
        return _none(p, HERO if p["speaker"] == "spk-01" else (OWN if n else near))

    assert run(tmp_path, ask2)["skipped"] == [] and len(notes) == 3 and "copied" in notes[2]


def test_two_short_different_descriptions_are_not_called_copies(tmp_path):
    def ask(p, n):
        full = (
            "A tall man in grey armour."
            if p["speaker"] == "spk-01"
            else "A hooded woman holding a lantern."
        )
        return {**_good(p, n), "full": full}

    assert _ratio("A tall man in grey armour.", "A hooded woman holding a lantern.") < 0.5
    assert run(tmp_path, ask)["skipped"] == []


def test_a_retryable_failure_skips_the_speaker_and_keeps_the_rest(tmp_path):
    def ask(p, n):
        if p["speaker"] == "spk-01":
            raise JobFailed("timeout", "slow", True)
        return _good(p, n)

    doc = run(tmp_path, ask)
    assert doc["skipped"] == [{"scene": "ch1-s002", "entity": "char-01", "reason": "timeout"}]


def test_a_box_holding_the_name_as_a_whole_word_is_not_shown(tmp_path):
    ch = _ch(tmp_path)
    ch.names[0]["box"] = "Ilse?"
    seen = []
    run(tmp_path, lambda p, n: seen.append(p) or _good(p, n), ch)
    assert seen[0]["box"] is None


def _people(tmp_path, shot, looks):
    """Set the pass 1 people of ch1-s002's shot to these appearances (one person each)."""
    import json

    f = tmp_path / "data" / "ch1-s002" / "pass1" / f"{shot:03d}-1.json"
    d = json.loads(f.read_text(encoding="utf-8"))
    d["observation"]["people"] = [{**d["observation"]["people"][0], "appearance": a} for a in looks]
    f.write_text(json.dumps(d), encoding="utf-8")


def test_two_different_people_picked_in_one_shot_are_repaired_then_skipped(tmp_path):
    ch = _ch(tmp_path)
    _people(tmp_path, 2, ["a courier in a red scarf", "a baker in a white apron"])
    notes = []

    def ask(p, n):
        if p["speaker"] != "spk-01":
            return _good(p, n)
        notes.append(n)
        return {
            **_good(p, n),
            "picks": [{"candidate": "c1", "ref": "c1:1"}, {"candidate": "c1", "ref": "c1:2"}],
        }

    (s,) = run(tmp_path, ask, ch)["skipped"]
    assert s["entity"] == "char-01" and "pick-twice" in s["codes"]
    # ch1 sf3: four attempts picked c1:1 and c1:2 in one shot; the note now says the rule, not only the count
    assert "one person per candidate" in notes[1]


@pytest.mark.parametrize(
    "picks, ref",
    [
        ([("c1", "c1:1"), ("c1", None)], "c1:1"),  # ch1 sf4: one entry per person, the others null
        (
            [("c1", None), ("c1", None), ("c1", None)],
            None,
        ),  # ch1 sf4: "none of these" said per person
        ([("c1", "c1:1"), ("c1", "c1:1")], "c1:1"),  # the same person twice says one thing
    ],
)
def test_entries_that_name_at_most_one_person_per_candidate_are_one_pick(tmp_path, picks, ref):
    ch = _ch(tmp_path)
    _people(tmp_path, 2, ["a courier in a red scarf", "a baker in a white apron", "a guard"])

    def ask(p, n):
        if p["speaker"] != "spk-01":
            return _good(p, n)
        return {**_good(p, n), "picks": [{"candidate": c, "ref": r} for c, r in picks]}

    doc = run(tmp_path, ask, ch)
    assert doc["skipped"] == []
    (ilse,) = [e for e in doc["entities"] if e["id"] == "char-01"]
    assert ilse["seen"] is (ref is not None)


def _shared_shot(tmp_path):
    """Bram gets a second line in Ilse's shot (2): Ilse (1 candidate) is described first and picks c1:1 there.
    Bram's own shot (5) shows someone else, so only the exact person is marked."""
    ch = _ch(tmp_path)
    ch.lines.append({**ch.lines[0], "order": 6})
    ch.rows.append({**ch.rows[1], "order": 6})
    _people(tmp_path, 5, ["a tall guard in grey mail"])
    return ch


def test_a_person_an_earlier_speaker_picked_is_marked_in_later_payloads(tmp_path):
    # ch1 sf3: Gallica and the gossip were described from the protagonist's person, who stands beside them; the
    # model saw his description in "others" but not which person in the frame it was
    seen = []
    run(tmp_path, lambda p, n: seen.append(p) or _good(p, n), _shared_shot(tmp_path))
    assert [p["speaker"] for p in seen][:2] == [
        "spk-01",
        "spk-02",
    ]  # then spk-02's repairs (it picks c1:1)
    assert all("described_as" not in x for c in seen[0]["candidates"] for x in c["people"])
    shot2 = [c for c in seen[1]["candidates"] if c["people"] and "described_as" in c["people"][0]]
    assert len(shot2) == 1 and shot2[0]["people"][0]["described_as"] == "the courier 01"


def test_picking_a_person_already_described_is_repaired(tmp_path):
    notes = []

    def ask(p, n):
        if p["speaker"] == "spk-02":
            notes.append(n)
        return _good(p, n)  # picks the first person everywhere, the taken one included

    doc = run(tmp_path, ask, _shared_shot(tmp_path))
    (s,) = doc["skipped"]
    assert s["entity"] == "char-02" and s["codes"] == ["pick-taken"]
    assert "char-01" in notes[1] and "courier" not in notes[1]  # the id, never the description


def test_someone_who_looks_like_a_described_person_in_another_shot_is_marked_but_may_be_picked(
    tmp_path,
):
    # ch1 sf4: the protagonist is in shots where only others speak; there the exact mark never fired. Pass 1's
    # words for one person vary (ch1: at 0.7, 11 of 61 found, 4 others marked), so a look-alike is a hint only.
    seen = []
    doc = run(
        tmp_path, lambda p, n: seen.append(p) or _good(p, n)
    )  # shot 5 shows the same courier text
    (bram,) = [p for p in seen if p["speaker"] == "spk-02"]
    assert bram["candidates"][0]["people"][0]["described_as"] == "the courier 01"
    assert doc["skipped"] == []  # picking them is allowed: the words matched, not the person


def test_someone_who_looks_different_is_not_marked(tmp_path):
    _ch(tmp_path)
    seen = []
    ch = _ch(tmp_path)
    _people(tmp_path, 5, ["a tall guard in grey mail and a dented helmet"])
    run(tmp_path, lambda p, n: seen.append(p) or _good(p, n), ch)
    (bram,) = [p for p in seen if p["speaker"] == "spk-02"]
    assert "described_as" not in bram["candidates"][0]["people"][0]


def test_a_role_box_becomes_the_label_unless_the_guard_refuses_it(tmp_path):
    ch = _ch(tmp_path)
    ch.names[0]["box"] = "Aged Lord"
    assert run(tmp_path, _good, ch)["entities"][0]["label"] == "the aged lord"
    ch = _ch(tmp_path)
    ch.names[0]["box"] = "Aged Lord"
    ch.rows.append({"scene": "demo_002", "order": 99, "speakerName": "Aged Lord", "text": "Hm."})
    assert run(tmp_path, _good, ch)["entities"][0]["label"] == "the courier 01"


def test_a_speaker_over_the_context_budget_is_skipped_without_a_call(tmp_path, monkeypatch):
    monkeypatch.setattr(
        speaker_bible, "estimate", lambda v, p, n, *_: (p["speaker"] != "spk-01", 9999, 100)
    )
    asked = []
    doc = run(tmp_path, lambda p, n: asked.append(p["speaker"]) or _good(p, n))
    assert doc["skipped"] == [
        {
            "scene": "ch1-s002",
            "entity": "char-01",
            "reason": "too_long",
            "tokens": 9999,
            "budget": 100,
        }
    ]
    assert asked == ["spk-02"]


def test_a_non_retryable_failure_stops_the_run(tmp_path):
    def ask(p, n):
        raise JobFailed("model_error", "gone", False)

    with pytest.raises(JobFailed):
        run(tmp_path, ask)


def test_a_token_speaker_is_labelled_by_its_fallback(tmp_path):
    ch = _ch(tmp_path)
    ch.names[0]["speaker"] = "<HERO_NAME>"
    for r in ch.rows:
        if r.get("speakerName") == "Ilse":
            r["speakerName"] = "<HERO_NAME>"
    e = run(tmp_path, _good, ch)["entities"][0]
    assert (e["speaker"], e["label"]) == ("<HERO_NAME>", "the protagonist")


def test_appearances_follow_the_chapter_scene_order_not_the_names(tmp_path):
    import shutil

    ch = _ch(tmp_path)
    data = tmp_path / "data"
    ch.scenes.append({"scene": "ch1-s001", "event": "demo_002", "start": 200.0, "end": 215.0})
    ch.lines.append(
        {
            "scene": "ch1-s001",
            "event": "demo_002",
            "order": 3,
            "t": 202.0,
            "end": 204.0,
            "score": 0.9,
        }
    )
    (data / "ch1-s001").mkdir()
    shutil.copytree(data / "ch1-s002" / "pass1", data / "ch1-s001" / "pass1")
    text = (data / "ch1-s002" / "manifest.tsv").read_text("utf-8").splitlines()
    out = [text[0]]
    for line in text[1:]:
        cols = line.split("\t")
        cols[2] = f"{float(cols[2]) + 100:.3f}"
        out.append("\t".join(cols))
    (data / "ch1-s001" / "manifest.tsv").write_text("\n".join(out) + "\n", encoding="utf-8")
    e = run(tmp_path, _good, ch)["entities"][0]
    assert [a["scene"] for a in e["appearances"]] == ["ch1-s002", "ch1-s001"]


def _staged():
    """An invented EVT for ch1-s002: Ilse (resource 7) and Bram (8) on stage, one extra model (resource 5). Shot 2's
    camera shows Ilse with Bram near its edge; shot 5's shows Bram alone (lines at 2.0 s and 11.0 s)."""
    from evt_fixtures import EXTRA, PERSON, build_evt, camera, cmd, place
    from fleet_worker.pass2 import evt

    return evt.parse(build_evt(
        [(1, PERSON, 7), (2, PERSON, 8), (3, EXTRA, 5)],
        [cmd("MSD_", 0, 1, place(0, 0, 0)), cmd("MSD_", 0, 2, place(300, 0, 0)),
         cmd("Msg_", 60), cmd("Msg_", 330),
         cmd("CSD_", 60, data=camera((0, 100, 500))), cmd("CSD_", 270, data=camera((300, 100, 500)))],
    ))  # fmt: skip


def test_each_candidate_carries_the_scenes_staging_as_speaker_ids_only(tmp_path):
    seen = []
    run_staged = speaker_bible.run(_ch(tmp_path), tmp_path / "data", lambda p, n: seen.append(p) or _good(p, n),
                                   "m:1", "d" * 64, config.defaults(), evts={"ch1-s002": _staged()})  # fmt: skip
    assert run_staged["skipped"] == []
    ilse, bram = seen
    assert ilse["candidates"][0]["staging"] == {"on_stage": ["spk-01", "spk-02"], "likely": ["spk-01"],
                                                "possible": ["spk-02"], "other_actors": 1}  # fmt: skip
    assert bram["candidates"][0]["staging"] == {"on_stage": ["spk-01", "spk-02"], "likely": ["spk-02"],
                                                "possible": ["spk-01"], "other_actors": 1}  # fmt: skip
    text = str(seen)
    assert "Ilse" not in text and "Bram" not in text and "resource" not in text


def test_a_scene_without_an_evt_has_no_staging(tmp_path):
    seen = []
    run(tmp_path, lambda p, n: seen.append(p) or _good(p, n))
    assert all("staging" not in c for p in seen for c in p["candidates"])


def _staged_run(tmp_path, ch=None):
    return speaker_bible.run(ch or _ch(tmp_path), tmp_path / "data", _good, "m:1", "d" * 64, config.defaults(),
                             evts={"ch1-s002": _staged()})  # fmt: skip


def test_the_event_data_suggests_where_each_character_is_seen_but_does_not_speak(tmp_path):
    # ADR 0097. _staged's camera: shots 2-4 likely show Ilse (Bram possible), shot 5 likely Bram (Ilse possible).
    # Ilse speaks in shot 2, Bram in shot 5: a shot where the character speaks is never suggested as seen.
    ilse, bram = _staged_run(tmp_path)["entities"]
    assert ilse["seen_suggestions"] == [
        {"scene": "ch1-s002", "shots": [3, 4, 5], "level": "likely"}
    ]
    assert bram["seen_suggestions"] == [
        {"scene": "ch1-s002", "shots": [2, 3, 4], "level": "possible"}
    ]
    # a suggestion is not an appearance until the reviewer confirms it
    assert ilse["appearances"] == [{"scene": "ch1-s002", "shots": [2]}]
    assert bram["appearances"] == [{"scene": "ch1-s002", "shots": [5]}]


def test_a_shot_where_the_character_speaks_outside_the_candidate_cap_is_still_spoken(tmp_path):
    # the candidate cap (bible_candidates) limits what the model sees, not which shots count as spoken
    import dataclasses

    ch = _ch(
        tmp_path
    )  # Ilse's line 5 placed in shot 4 (7.0 s): with a cap of 1 her one candidate is shot 2
    more = {
        "scene": "ch1-s002",
        "event": "demo_002",
        "order": 5,
        "t": 107.0,
        "end": 108.0,
        "score": 0.9,
    }
    ch = dataclasses.replace(ch, lines=[*ch.lines, more])
    cfg = {**config.defaults(), "bible_candidates": 1}
    doc = speaker_bible.run(
        ch, tmp_path / "data", _good, "m:1", "d" * 64, cfg, evts={"ch1-s002": _staged()}
    )
    ilse = doc["entities"][0]
    assert [c["shot"] for c in ilse["candidates"]] == [2]
    # (the extra line moves the event's clock, so the levels differ from the test above; the shots are the point)
    assert [s["shots"] for s in ilse["seen_suggestions"]] == [[3, 5]]


def test_a_movie_scene_and_a_run_without_event_data_get_no_suggestions(tmp_path):
    import dataclasses

    ch = _ch(tmp_path)
    movie = dataclasses.replace(ch, scenes=[{**s, "kind": "movie"} for s in ch.scenes])
    assert all("seen_suggestions" not in e for e in _staged_run(tmp_path, movie)["entities"])
    assert all("seen_suggestions" not in e for e in run(tmp_path, _good)["entities"])


def _lore(tmp_path, groups=None):
    import json

    path = tmp_path / "lore.json"
    groups = groups or [
        {"id": "g1", "name": "Zorbs", "looks": "small, with long ears", "misread": ["the ears are not wings"],
         "lookalike": True},
        {"id": "g2", "name": "Quills", "looks": "tall, in grey", "misread": [], "lookalike": False},
    ]  # fmt: skip
    path.write_text(json.dumps({"groups": groups}), encoding="utf-8")
    return path


def test_the_glossary_reaches_the_model_without_group_names(tmp_path):
    lore = speaker_bible.load_lore(_lore(tmp_path))
    seen = []
    speaker_bible.run(_ch(tmp_path), tmp_path / "data", lambda p, n: seen.append(p) or _good(p, n), "m:1",
                      "d" * 64, config.defaults(), lore=lore)  # fmt: skip
    assert seen[0]["glossary"] == [
        {
            "id": "g1",
            "looks": "small, with long ears",
            "misread": ["the ears are not wings"],
            "lookalike": True,
        },
        {"id": "g2", "looks": "tall, in grey", "misread": [], "lookalike": False},
    ]
    assert "Zorbs" not in str(seen) and "Quills" not in str(seen)


def test_without_a_glossary_the_payload_has_no_glossary_key(tmp_path):
    seen = []
    run(tmp_path, lambda p, n: seen.append(p) or _good(p, n))
    assert all("glossary" not in p for p in seen)


@pytest.mark.parametrize("doc", ['{"groups": 3}', '{"groups": [{"looks": "x"}]}', "[]", "not json"])
def test_a_malformed_glossary_is_refused(tmp_path, doc):
    path = tmp_path / "lore.json"
    path.write_text(doc, encoding="utf-8")
    with pytest.raises(ValueError, match="lore"):
        speaker_bible.load_lore(path)


def test_the_bible_prompt_is_sf4_and_teaches_sf3s_rules_plus_described_as_and_one_pick_per_candidate():
    from fleet_worker.packaged import load_prompt

    assert config.TEXT_BIBLE_VERSION == "bible-sf4"
    text = load_prompt(config.TEXT_BIBLE_VERSION)
    for word in (
        "glossary",
        "misread",
        "lookalike",
        "staging",
        "unique",
        "described_as",
        "one pick per candidate",
    ):
        assert word in text
    assert config.OPTIONS["bible-sf4"] == config.OPTIONS["bible-sf3"] == config.OPTIONS["bible-sf2"]
    assert (
        load_prompt("bible-sf3") != text
    )  # sf3 stays as it ran, for the 2026-12-05 ch1 run's record


def test_every_speakers_final_answer_and_its_attempts_problem_codes_are_kept(tmp_path):
    def ask(p, n):
        good = _good(p, n)
        if p["speaker"] == "spk-02" and not n:
            return {**good, "picks": [{"candidate": "c9", "ref": None}]}  # no such candidate
        return good

    answers: dict = {}
    doc = speaker_bible.run(
        _ch(tmp_path), tmp_path / "data", ask, "m:1", "d" * 64, config.defaults(), answers=answers
    )
    assert doc["skipped"] == []
    assert answers["char-01"]["speaker"] == "spk-01" and answers["char-01"]["outcome"] == "accepted"
    assert answers["char-01"]["attempts"] == [[]]
    assert answers["char-01"]["answer"]["label"] == "the courier 01"
    assert answers["char-01"]["answer"]["picks"][0]["ref"] == "c1:1"
    assert answers["char-02"]["attempts"] == [["pick-unknown"], []]
    assert answers["char-02"]["answer"]["full"] == FULLS["02"]


def test_a_skipped_speakers_last_answer_and_codes_are_kept_too(tmp_path):
    def ask(p, n):
        if p["speaker"] == "spk-01":
            return {**_good(p, n), "picks": [{"candidate": "c9", "ref": None}]}
        return _good(p, n)

    answers: dict = {}
    doc = speaker_bible.run(
        _ch(tmp_path), tmp_path / "data", ask, "m:1", "d" * 64, config.defaults(), answers=answers
    )
    assert [s["entity"] for s in doc["skipped"]] == ["char-01"]
    assert answers["char-01"]["outcome"] == "skipped"
    assert answers["char-01"]["attempts"] == [["pick-unknown"]] * 4
    assert answers["char-01"]["answer"]["picks"] == [{"candidate": "c9", "ref": None}]


def test_a_speaker_with_no_answer_is_recorded_with_none(tmp_path):
    def ask(p, n):
        if p["speaker"] == "spk-01":
            raise JobFailed("timeout", "slow", True)
        return _good(p, n)

    answers: dict = {}
    speaker_bible.run(
        _ch(tmp_path), tmp_path / "data", ask, "m:1", "d" * 64, config.defaults(), answers=answers
    )
    assert answers["char-01"] == {
        "speaker": "spk-01",
        "outcome": "skipped",
        "attempts": [],
        "answer": None,
    }


def test_a_line_spanning_three_shots_makes_its_middle_shot_spoken_too(tmp_path):
    import dataclasses

    ch = _ch(
        tmp_path
    )  # shots start at 0, 2, 4, 6.5, 9 s: Ilse's line from 3.0 s to 7.0 s covers shots 2, 3, 4
    long = {
        "scene": "ch1-s002",
        "event": "demo_002",
        "order": 5,
        "t": 103.0,
        "end": 107.0,
        "score": 0.9,
    }
    ch = dataclasses.replace(ch, lines=[*ch.lines, long])
    ilse = speaker_bible.run(ch, tmp_path / "data", _good, "m:1", "d" * 64, config.defaults(),
                             evts={"ch1-s002": _staged()})["entities"][0]  # fmt: skip
    suggested = {n for s in ilse["seen_suggestions"] for n in s["shots"]}
    assert not suggested & {2, 3, 4}, suggested  # shot 3 is in the middle of her line


def test_each_speaker_is_reported_by_id_when_asked(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FLEET_PROGRESS", "1")
    run(tmp_path, _good)
    assert capsys.readouterr().out.splitlines() == [
        '::progress {"step": "bible", "done": 0, "total": 2, "item": "char-01"}',
        '::progress {"step": "bible", "done": 1, "total": 2, "item": "char-02"}',
        '::progress {"step": "bible", "done": 2, "total": 2, "item": ""}',
    ]
