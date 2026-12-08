"""Candidate moments for the names page (ADR 0070, spec 4 and 12). Invented names and lines."""

import json
import re

import pytest
from conftest import SCENES, write_borders
from fleet_review import namecands, names
from fleet_review.sources import load_scenes
from fleet_review.store import Store

# ch1 is captured, and its borders put e01_008_001 BEFORE e01_007_001: game order follows the scenes, not the ids
CH1 = [
    {**SCENES[0]},
    {**SCENES[2], "start": 10.0, "end": 30.0},
    {**SCENES[1], "start": 30.0, "end": 50.0},
]
LINES = [
    {"scene": "ch1-s003", "event": "e01_008_001", "order": 1, "t": 12.0, "end": 14.0, "score": 0.9},
    {"scene": "ch1-s002", "event": "e01_007_001", "order": 1, "t": 32.0, "end": 34.0, "score": 0.9},
]
ROWS = [
    {
        "scene": "e01_007_001",
        "order": 1,
        "text": "Wren, don't argue with him.",
        "speakerName": "Pell",
    },
    {"scene": "e01_008_001", "order": 0, "text": "The bridge is out.", "speakerName": "Pell"},
    {"scene": "e01_008_001", "order": 1, "text": "Nobody sent me.", "speakerName": "Wren"},
    {"scene": "e02_003", "order": 34, "text": "Halloway. Wren Halloway.", "speakerName": "Pell"},
    {"scene": "e02_001", "order": 2, "text": "Wrenfield is a town.", "speakerName": "Pell"},
    {"scene": "e02_001", "order": 1, "text": "Ask the ferryman.", "speakerName": "Ferryman"},
    {"scene": "e02_002", "order": 1, "text": "The lamp is Wren's.", "speakerName": "Ferryman"},
]
WREN = {"speaker": "Wren", "box": "the stranger", "forms": ["Halloway"], "kind": "name", "known_from": "unset",
        "decided_by": "maintainer"}  # fmt: skip


@pytest.fixture
def lines(tmp_path):
    write_borders(tmp_path, CH1)
    (tmp_path / "ch1" / "lines.json").write_text(
        json.dumps({"chapter": "ch1", "lines": LINES}), "utf-8"
    )
    scenes = load_scenes(tmp_path)
    captured = {s.event: s.chapter for s in scenes}
    return namecands.game_lines(ROWS, names.chapter_scenes(tmp_path, scenes), captured)


def test_game_order_follows_captured_scenes_then_event_ids_and_marks_uncaptured_approximate(lines):
    got = [(x.event, x.order, x.approximate) for x in lines]
    assert got == [
        ("e01_008_001", 0, False), ("e01_008_001", 1, False), ("e01_007_001", 1, False),
        ("e02_001", 1, True), ("e02_001", 2, True), ("e02_002", 1, True), ("e02_003", 34, True),
    ]  # fmt: skip
    assert lines[1].scene == "ch1-s003" and lines[1].t == 12.0 and lines[3].scene is None


def test_said_matches_whole_words_and_forms_case_insensitively_in_game_order(lines):
    c = namecands.candidates(WREN, lines)
    said = [(x["event"], x["order"]) for x in c["said"]]
    assert said == [
        ("e01_007_001", 1),
        ("e02_002", 1),
        ("e02_003", 34),
    ]  # not "Wrenfield"; "Wren's" counts
    assert c["said"][2]["hits"] == ["Wren", "Halloway"]
    assert c["first"][0]["order"] == 1 and c["first"][0]["event"] == "e01_008_001"


@pytest.mark.parametrize("apostrophe", ["'", "’"])
def test_a_possessive_matches_the_name_with_straight_and_curly_apostrophes(apostrophe):
    ln = namecands.Line(
        (), None, "e9", 1, "Pell", f"That is Wren{apostrophe}s coat.", None, None, None, True
    )
    assert [x["order"] for x in namecands.candidates(WREN, [ln])["said"]] == [1]


def test_a_role_is_freed_only_by_its_exact_speaker_with_no_casefold():
    ln = namecands.Line((), None, "e9", 1, "Pell", "Tell the Ferryman.", None, None, None, True)
    low = namecands.Line((), None, "e9", 2, "Pell", "Ask Then ferryman.", None, None, None, True)
    ferry = {**WREN, "speaker": "Ferryman", "box": "Ferryman", "forms": []}
    own = namecands.Line((), None, "e9", 0, "Ferryman", "Hello.", None, None, None, True)
    assert not namecands.propose_role(ferry, [own, ln])  # mid-sentence, exact case: said as a name
    assert namecands.propose_role(ferry, [own, low])  # lower case "ferryman" does not free the role


def test_a_candidate_carries_up_to_two_earlier_lines_of_its_own_event(lines):
    town = {**WREN, "speaker": "Wrenfield", "forms": []}
    said = namecands.candidates(town, lines)["said"]
    assert said[0]["context"] == [
        {"speaker": "Ferryman", "text": "Ask the ferryman."}
    ]  # same event, one before
    first = namecands.candidates({**WREN, "speaker": "Ferryman", "forms": []}, lines)["first"][0]
    assert (
        first["event"] == "e02_001" and first["context"] == []
    )  # the event's first line: nothing before it
    wren = namecands.candidates({**WREN, "forms": []}, lines)["said"]
    assert wren[0]["context"] == []  # the line before is another event's: not context
    assert wren[2]["approximate"] is True and wren[2]["scene"] is None


def test_up_to_per_said_candidates_then_a_count_of_the_rest(lines):
    c = namecands.candidates(WREN, lines, per=2)
    assert len(c["said"]) == 2 and c["said_more"] == 1
    assert [x["index"] for x in c["said"]] == [0, 1]


def test_the_default_pick_is_the_first_said_else_the_first_line(lines):
    assert namecands.default_pick(namecands.candidates(WREN, lines))["kind"] == "said"
    quiet = {
        **WREN,
        "speaker": "Pell",
        "forms": [],
    }  # nobody says "Pell" (a case-insensitive "ferryman" is said)
    assert namecands.default_pick(namecands.candidates(quiet, lines))["kind"] == "first"
    assert namecands.default_pick({"said": [], "said_more": 0, "first": []}) is None


def test_a_role_is_proposed_when_the_box_is_the_speaker_and_nobody_says_it_as_a_name(lines):
    ferry = {**WREN, "speaker": "Ferryman", "box": "Ferryman", "forms": []}
    assert namecands.propose_role(ferry, lines)  # "Ask the ferryman." is not a name
    pell = {**WREN, "speaker": "Pell", "box": "Pell", "forms": []}
    assert namecands.propose_role(pell, lines)  # nobody says "Pell"
    assert not namecands.propose_role(
        {**WREN, "box": "Wren"}, lines
    )  # "The lamp is Wren's.": said as a name
    assert not namecands.propose_role(
        ferry | {"box": "the boatman"}, lines
    )  # box is not the speaker
    assert not namecands.propose_role(
        ferry | {"decided_by": "maintainer", "known_from": None}, lines
    )


def test_shared_forms_list_every_form_on_two_speakers():
    ada = {**WREN, "speaker": "Ada", "forms": ["halloway"]}
    assert namecands.shared_forms([WREN, ada]) == {"halloway": ["Ada", "Wren"]}


def test_with_table_speakers_adds_an_undecided_row_per_new_speaker_in_game_order(lines):
    got = namecands.with_table_speakers({"speakers": [WREN], "shared_forms": []}, lines)
    assert [r["speaker"] for r in got] == ["Wren", "Pell", "Ferryman"]
    assert got[1] == {"speaker": "Pell", "box": "Pell", "forms": [], "kind": "name", "known_from": "unset",
                      "decided_by": "maintainer"}  # fmt: skip


def test_check_lists_migrated_rows_and_approximate_picks_whose_moment_moved(lines):
    c = namecands.candidates(WREN, lines)
    assert namecands.check_reason({**WREN, "decided_by": "migrated"}, None, c) is not None
    same = {"kind": "said", "index": 0, "event": "e01_007_001", "order": 1, "approximate": True}
    assert namecands.check_reason(WREN, same, c) is None  # captured since, and the same moment
    moved = {**same, "event": "e01_099", "order": 4}
    assert "captured" in namecands.check_reason(WREN, moved, c)
    still = {**same, "index": 2, "event": "e02_003", "order": 34}
    assert namecands.check_reason(WREN, still, c) is None  # its chapter is still uncaptured


def test_page_rows_group_sort_and_describe_each_speaker(lines):
    import hashlib

    ada = {
        **WREN,
        "speaker": "Ada",
        "forms": ["halloway"],
        "known_from": {"event": "e01_008_001", "order": 1},
    }
    tamsin = {
        **WREN,
        "speaker": "Tamsin",
        "forms": [],
        "known_from": None,
        "decided_by": "migrated",
    }
    rec = {"speakers": [tamsin, ada, WREN], "shared_forms": []}
    rows = namecands.page_rows(rec, lines, {}, ["ch1"])
    # ADR 0088: every undecided name is on the card, by first line; a proposed role is a reason, not a group
    assert [r["speaker"] for r in rows] == ["Pell", "Wren", "Ferryman", "Tamsin", "Ada"]
    by = {r["speaker"]: r for r in rows}
    assert [by[s]["group"] for s in ("Wren", "Pell", "Ferryman", "Tamsin", "Ada")] == [
        "card", "card", "card", "check", "decided"]  # fmt: skip
    assert (
        by["Pell"]["proposed_role"]
        and by["Ferryman"]["proposed_role"]
        and not by["Wren"]["proposed_role"]
    )
    assert by["Wren"]["id"] == "sp-" + hashlib.sha256(b"Wren").hexdigest()[:10]
    assert by["Wren"]["shared"] == ["Halloway"] and by["Ada"]["shared"] == ["halloway"]
    assert (
        by["Ada"]["not_in_table"]
        and by["Tamsin"]["not_in_table"]
        and not by["Wren"]["not_in_table"]
    )
    assert by["Pell"]["chapters"] == ["ch1", "ch2"] and by["Ada"]["chapters"] == []
    assert by["Ada"]["first_key"] is None and by["Wren"]["first_key"] == lines[1].key
    assert by["Wren"]["pick"]["kind"] == "said" and by["Wren"]["cands"]["said"]
    assert by["Tamsin"]["check"] == "moment moved"
    assert by["Wren"]["affects"] == ["ch1"] and by["Ferryman"]["affects"] == []
    assert by["Tamsin"]["affects"] == ["ch1"]  # a migrated row is in every captured chapter's view
    assert by["Wren"]["reveal"] == "undecided" and by["Tamsin"]["reveal"] == "never in the game"
    assert by["Ada"]["reveal"] == "ch1 · ch1-s003 · 1 · 0:00:12" and not by["Wren"]["token"]
    marked = namecands.page_rows({**rec, "shared_forms": ["HALLOWAY"]}, lines, {}, ["ch1"])
    assert all(not r["shared"] for r in marked)


def test_a_reveal_at_no_table_line_still_names_its_chapter_event_and_order(lines):
    # a migrated "named from line 1" is order 0, which no table line has
    bram = {
        **WREN,
        "speaker": "Bram",
        "forms": [],
        "known_from": {"event": "e01_006_001", "order": 0},
    }
    rows = namecands.page_rows({"speakers": [bram], "shared_forms": []}, lines, {}, ["ch1"])
    assert next(r for r in rows if r["speaker"] == "Bram")["reveal"] == "ch1 · e01_006_001 · 0"


@pytest.mark.parametrize(
    ("args", "text"),
    [
        (("d1", "d1-s001", "e01_001", 3.4), "d1-s001 at 0:03"),
        (("d1", "d1-s001", "e01_001", None), "d1-s001"),
        (("ch4", None, "e04_012_001", None), "ch4 · e04_012_001"),
        ((None, None, "e9", None), "no chapter · e9"),
    ],
)
def test_at_label_has_no_line_numbers(args, text):
    assert namecands.at_label(*args) == text


def test_describe_change_says_one_line_without_line_text(lines):
    d = namecands.describe_change
    assert re.fullmatch(
        r"Wren: known from ch1-s003 at \d+:\d\d",
        d(
            {
                "action": "decide",
                "speaker": "Wren",
                "known_from": {"event": "e01_008_001", "order": 1},
            },
            lines,
        ),
    )
    assert d(
        {"action": "decide", "speaker": "Wren", "known_from": {"event": "e09_001", "order": 3}},
        lines,
    ) == ("Wren: known from e09_001")
    assert (
        d({"action": "shared", "form": "Halloway", "on": False}, lines)
        == "Halloway: no longer shared on purpose"
    )


@pytest.mark.parametrize("speaker, forms", [
    ("Wren", ["Halloway"]), ("Pell", []), ("Ferryman", []), ("Wren Halloway", []), ("wren", ["HALLOWAY"]),
    ("Nobody", ["???", "lamp"]), ("Wrenfield", []), ("Joker", ["<HERO_NAME>"]),
    # re-review N1: where casefold() and re.IGNORECASE disagree (Turkish İ and ı, U+0345), and plain punctuation
    ("izmir", []), ("İzmir", []), ("Iris", []), ("ırıs", []), ("Bram", []), ("Jean-Luc", []),
    ("Zoë", []), ("Strohl", ["O'Neil"]),
])  # fmt: skip
def test_the_word_index_finds_what_the_full_scan_finds(lines, speaker, forms):
    # the page's one game-wide pass (Task 6 review I2) must give the guards' matcher's answers, not an approximation
    texts = ["The <HERO_NAME> waits.", "Lamp-light, lamp.", "So: ??? then.", "wren-halloway", "İzmir waits.",
             "izmir, then.", "ırıs left.", "IRIS!", "Bramͅ went.", "Jean–Luc and Jean-Lucas.",
             "(Jean-Luc)", "ZOË’s lamp.", "“STROHL.” O’Neil and o'neil."]  # fmt: skip
    extra = [namecands.Line((2, n), "ch9", "e09_001", n, "Pell", t, None, None, None, True)
             for n, t in enumerate(texts)]  # fmt: skip
    every = lines + extra
    index = namecands.SaidIndex(every)
    row = {**WREN, "speaker": speaker, "box": speaker, "forms": forms}
    full = [
        i for i, x in enumerate(every) if namecands.pass2rules._names_in(x.text, [speaker, *forms])
    ]
    assert index.said([speaker, *forms]) == full
    assert namecands.candidates(row, every, index=index) == namecands.candidates(row, every)
    assert namecands.propose_role(row, every, index) == namecands.propose_role(row, every)


def test_the_word_index_equals_the_full_scan_on_random_mixed_script_lines():
    import random

    # re-review N1: seeded, so a failure reproduces. Letters from ASCII, Latin-1, Greek (final sigma), Turkish I,
    # the Kelvin sign, long s and sharp s, with U+0345 and U+0307, and the punctuation names sit next to
    rng = random.Random(1025)
    letters = "aAeEiIkKnNrRsSoOéÉëËßẞσςΣİıKẛͅ_7"
    gaps = [" ", " ", ", ", "-", "–", "'", "’", ". ", "(", ")", "“", "!"]

    def word():
        return "".join(rng.choice(letters) for _ in range(rng.randint(1, 3)))

    forms = sorted({word() for _ in range(150)} | {f"{word()} {word()}" for _ in range(30)})
    texts = [
        "".join(rng.choice(gaps) + word() for _ in range(rng.randint(1, 8))) for _ in range(3000)
    ]
    every = [namecands.Line((1, n), "ch1", "e01_006_001", n, "Pell", t, None, None, None, False)
             for n, t in enumerate(texts)]  # fmt: skip
    index = namecands.SaidIndex(every)
    found = 0
    for i in range(0, len(forms), 2):
        own = forms[i : i + 2]
        full = [n for n, t in enumerate(texts) if namecands.pass2rules._names_in(t, own)]
        assert index.said(own) == full, own
        found += len(full)
    assert found > 1000  # the forms are short enough that the comparison is not between empty lists


def test_the_word_index_trusts_only_characters_the_matcher_folds_the_way_casefold_does():
    import _sre
    import re
    import sys

    # re-review N1, pinned against this Python's Unicode tables (about 1.5 s): a non-ASCII character the index
    # looks up by word (namecands._plain) must be one re.IGNORECASE treats as a plain literal, and no other
    # character that a pattern may hold (ASCII, or any cased one) may fold onto it. A future Unicode update that
    # breaks this fails here.
    every = [chr(i) for i in range(0x80, sys.maxunicode + 1) if not 0xD800 <= i < 0xE000]
    plain = "".join(c for c in every if namecands._plain(c))
    cased = "".join(c for c in every if not namecands._plain(c))
    assert all(x not in plain for x in "İıͅKéσ")
    assert all(x in plain for x in "’–̇名")  # punctuation, uncased marks, CJK stay looked up
    assert not any(
        _sre.unicode_iscased(ord(c)) for c in plain
    )  # the matcher matches them only as themselves
    folding = "[" + re.escape("".join(map(chr, range(0x80))) + cased) + "]"
    assert re.findall(folding, plain, re.IGNORECASE) == []


def test_last_picks_follow_reverts(tmp_path):
    store = Store(tmp_path / "c.db")
    rec = {"speakers": [], "shared_forms": []}
    pick = {"kind": "said", "index": 0, "event": "e01_007_001", "order": 1, "approximate": False}
    a = store.add(names.SCOPE, names.TARGET, "set", {"record": rec, "change": {"action": "decide", "speaker": "Wren",
                  "known_from": {"event": "e01_007_001", "order": 1}, "pick": pick}})  # fmt: skip
    assert namecands.last_picks(store) == {"Wren": pick}
    store.revert(a.id)
    assert namecands.last_picks(store) == {}


def _ln(order, speaker, text, event="e9"):
    return namecands.Line((), None, event, order, speaker, text, None, None, None, True)


def test_a_lower_case_name_counts_as_said_for_candidates(lines):
    ferry = {**WREN, "speaker": "Ferryman", "forms": []}
    c = namecands.candidates(ferry, lines)
    assert [(x["event"], x["order"]) for x in c["said"]] == [("e02_001", 1)]  # "Ask the ferryman."
    assert namecands.default_pick(c)["kind"] == "said"


@pytest.mark.parametrize("text", ["Wren, wait.", "Wren! Stop.", "Where? Wren?"])
def test_a_name_called_out_at_a_sentence_start_is_said_as_a_name(text):
    row = {**WREN, "box": "Wren", "forms": []}
    assert not namecands.propose_role(row, [_ln(1, "Wren", "Hello."), _ln(2, "Pell", text)])


def test_a_sentence_start_word_that_is_not_called_out_is_not_a_name_said():
    row = {**WREN, "box": "Wren", "forms": []}
    assert namecands.propose_role(
        row, [_ln(1, "Wren", "Hello."), _ln(2, "Pell", "Wren is a town.")]
    )


def test_no_role_is_proposed_for_a_speaker_with_no_lines():
    row = {**WREN, "speaker": "Ghost", "box": "Ghost", "forms": []}
    assert not namecands.propose_role(row, [_ln(1, "Pell", "Hello.")])


def test_a_name_only_inside_other_words_is_not_said_and_falls_back_to_the_first_line():
    row = {**WREN, "forms": []}
    ls = [_ln(1, "Wren", "Hi."), _ln(2, "Pell", "Wrenna and Wrenfield.")]
    c = namecands.candidates(row, ls)
    assert c["said"] == [] and namecands.default_pick(c)["kind"] == "first"


def test_an_empty_table_and_a_none_speaker():
    assert namecands.candidates(WREN, []) == {"said": [], "said_more": 0, "first": []}
    assert namecands.with_table_speakers({"speakers": [], "shared_forms": []}, []) == []
    ls = [_ln(1, None, "Hi."), _ln(2, "  ", "Hi.")]
    assert namecands.with_table_speakers({"speakers": [], "shared_forms": []}, ls) == []
    assert namecands.candidates(WREN, ls)["first"] == []


def test_ties_on_the_same_event_and_order_keep_the_table_order():
    rows = [
        {"scene": "e05", "order": 1, "text": "one", "speakerName": "A"},
        {"scene": "e05", "order": 1, "text": "two", "speakerName": "B"},
    ]
    got = namecands.game_lines(rows, {}, {})
    assert [x.text for x in got] == ["one", "two"]


@pytest.mark.parametrize(
    "pick", [{}, {"kind": "said"}, {"approximate": True}, {"approximate": True, "kind": "said"}]
)
def test_check_reason_on_a_malformed_pick_says_so_instead_of_raising(pick, lines):
    c = namecands.candidates(WREN, lines)
    assert "malformed" in namecands.check_reason(WREN, pick, c)


def test_the_queue_link_quotes_the_chapter_like_the_page_does():
    # final review M3: the page's own links use quote(ch); the queue's did not
    v = names.View("ch 1&x", None, "waits for 1: Wren", ("Wren",))
    (item,) = namecands.queue_items({"ch 1&x": v}, {"ch 1&x": "ch1-s001"})
    assert item.url == "/names?filter=undecided&chapter=ch%201%26x"
