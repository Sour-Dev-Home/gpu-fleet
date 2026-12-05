import pytest
from fleet_worker.loop import JobFailed
from fleet_worker.pass2 import bible, bundle, config, speaker_bible
from pass2_fixtures import make_chapter


def _ch(tmp_path):
    make_chapter(tmp_path / "data", tmp_path / "table", bible=False)
    return bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table", need_bible=False)


def _good(payload, note):
    """Pick the first person in every candidate; a label from the speaker id so labels stay unique."""
    picks = [{"candidate": c["id"], "ref": c["people"][0]["ref"] if c["people"] else None}
             for c in payload["candidates"]]  # fmt: skip
    n = payload["speaker"][-2:]
    return {"picks": picks, "label": f"the courier {n}", "full": "A courier in a red scarf."}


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
    assert seen[1]["others"] == [{"label": "the protagonist", "full": "A courier in a red scarf."}]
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


def test_the_same_candidate_picked_twice_is_repaired_then_skipped(tmp_path):
    def ask(p, n):
        if p["speaker"] != "spk-01":
            return _good(p, n)
        pick = {"candidate": "c1", "ref": "c1:1"}
        return {**_good(p, n), "picks": [pick, pick]}

    (s,) = run(tmp_path, ask)["skipped"]
    assert s["entity"] == "char-01" and "pick-twice" in s["codes"]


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
        speaker_bible, "estimate", lambda v, p, n: (p["speaker"] != "spk-01", 9999, 100)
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
