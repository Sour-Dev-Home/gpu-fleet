"""The pass 2 page's words (ADR 0093): the place in words, flags as notes on the text they concern."""

from fleet_review import pass2page as pp


def box(order, label=None, seq=2, event="demo"):
    e = {
        "id": f"box:{event}:{order}",
        "type": "box",
        "event": event,
        "order": order,
        "seq": seq,
        "shots": [],
    }
    return e | ({"label": label} if label else {})


def test_lines_are_numbered_in_scene_order_by_their_boxes_and_what_quiet_moments_follow():
    entries = [
        {"id": "orientation", "type": "orientation", "seq": 1},
        box(6, seq=2),
        {"id": "silent:1", "type": "silent", "seq": 3, "after": "demo:6", "offset": 1.0},
        {"id": "silent:2", "type": "silent", "seq": 4, "after": "demo:7", "offset": 0.5},
        box(8, seq=5),
    ]
    assert pp.line_numbers(entries) == {"demo:6": 1, "demo:7": 2, "demo:8": 3}


def test_the_place_is_said_in_words():
    n = {"demo:6": 1, "demo:7": 2}
    assert pp.place_words({"type": "orientation"}, n) == "Before the first line"
    assert pp.place_words({"type": "card"}, n) == "Before playback"
    assert pp.place_words({"type": "recap"}, n) == "After the movie"
    assert pp.place_words(box(6, label="bram"), n) == "At Bram's line"
    assert pp.place_words(box(7), n) == "At line 2"
    assert pp.place_words({**box(7), "type": "choice"}, n) == "At the choice, line 2"
    assert pp.place_words({"type": "silent", "after": "demo:6", "offset": 1.0}, n) == "After line 1"
    assert pp.place_words({"type": "silent", "after": None, "offset": 1.0}, n) == "At the start"
    assert pp.place_words({"type": "silent", "at": 75.4, "gap": 3.0}, n) == "At 1:15"


def test_flag_notes_match_whole_line_keys():
    doc = {
        "entries": [box(1, seq=2), box(12, seq=3), {"id": "silent:1", "type": "silent", "seq": 4},
                    {"id": "silent:10", "type": "silent", "seq": 5}],
        "flags": [
            {"flag": "join-low", "reasons": ["line demo:12 scores 0.40, under 0.6"]},
            {"flag": "silent-unsure", "reasons": ["silent:1 follow line demo:12: the gap may include ..."]},
            {"flag": "made-up", "reasons": ["line demo:1"]},
        ],
    }  # fmt: skip
    assert pp.flag_notes(doc) == {
        "box:demo:12": ["Pass 2 was not sure which frames go with this line."],
        "silent:1": ["The model was not sure this moment is quiet."],
    }


def test_no_importance_flag_marks_the_entries_it_names():
    doc = {
        "entries": [box(1, seq=2), {"id": "silent:1", "type": "silent", "seq": 3},
                    {"id": "silent:10", "type": "silent", "seq": 4}],
        "flags": [{"flag": "no-importance", "reasons": ["silent:1", "box:demo:1"]}],
    }  # fmt: skip
    note = [pp.FLAG_WORDS["no-importance"]]
    assert pp.flag_notes(doc) == {"box:demo:1": note, "silent:1": note}


def test_gap_overflow_reason_with_a_trailing_colon_lands_on_its_line_not_demo_1():
    doc = {
        "entries": [box(1, seq=2), box(12, seq=3)],
        "flags": [
            {
                "flag": "gap-overflow",
                "reasons": ["line demo:12: the brief needs 3.1 s; the gap is 2.0 s less a 0.3 s margin"],
            }
        ],
    }  # fmt: skip
    assert pp.flag_notes(doc) == {"box:demo:12": ["The brief may run into the next voice."]}


def test_silent_unsure_lands_on_the_silent_texts_never_on_the_box_it_follows():
    doc = {
        "entries": [
            box(12, seq=2),
            {"id": "silent:1", "type": "silent", "seq": 3},
            {"id": "silent:2", "type": "silent", "seq": 4},
            {"id": "silent:10", "type": "silent", "seq": 5},
        ],
        "flags": [
            {
                "flag": "silent-unsure",
                "reasons": ["silent:1, silent:2 follow line demo:12: the gap may include the recorder's wait"],
            }
        ],
    }  # fmt: skip
    note = ["The model was not sure this moment is quiet."]
    assert pp.flag_notes(doc) == {"silent:1": note, "silent:2": note}


def test_progress_line():
    es = [{"id": "a"}, {"id": "b"}]
    assert pp.progress_line(es, {"a": "correct"}) == "1 of 2 have a verdict."
    assert pp.progress_line(es, {"a": "correct", "b": "wrong"}) == "Every text has a verdict."
    assert pp.progress_line([], {}) == "No texts in this draft."


CAPS = {"box_brief_cap": 100, "box_full_cap": 300}


def test_a_seq_that_is_not_a_number_never_reaches_the_html():
    from types import SimpleNamespace

    view = SimpleNamespace(borders=SimpleNamespace(scene="s"))
    e = box(1, seq="1 onclick=x") | {"brief": "b", "full": "f"}
    try:
        html = pp.render(
            view, {"entries": [e], "model": "m", "prompt_version": "p"}, None, None, None, {}, CAPS
        )
    except ValueError:
        return  # failing loudly is the contract
    assert "onclick=x" not in html
