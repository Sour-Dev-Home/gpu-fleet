import pytest
from fleet_worker.pass2 import bible

SHOTS = [
    {"shot": 4, "people": [{"appearance": "a"}, {"appearance": "b"}], "setting": "a tavern"},
    {"shot": 5, "people": [{"appearance": "a"}], "setting": "a tavern"},
]


def test_refs_number_people_and_places_per_shot():
    assert bible.refs_of(SHOTS) == {"4:1": 4, "4:2": 4, "4:place": 4, "5:1": 5, "5:place": 5}


def _shots(*people: int) -> list[dict]:
    return [{"shot": i, "people": [{}] * n, "setting": "s"} for i, n in enumerate(people, 1)]


def test_chunks_cut_consecutive_shots_at_the_people_limit_and_keep_dialogue_in_every_part():
    shots = _shots(3, 2, 4, 0, 1, 7)
    payload = {
        "shots": shots,
        "dialogue": ["d"],
        "speakers": ["spk-01"],
        "refs": bible.refs_of(shots),
    }
    parts = bible.chunks(payload, bible.refs_of(shots), limit=5)
    assert [[s["shot"] for s in p["shots"]] for p, _ in parts] == [
        [1, 2],
        [3, 4, 5],
        [6],
    ]  # 6 alone: 7 > 5
    assert all(p["dialogue"] == ["d"] and p["speakers"] == ["spk-01"] for p, _ in parts)
    _, refs = parts[1]
    assert refs == {
        "3:1": 3,
        "3:2": 3,
        "3:3": 3,
        "3:4": 3,
        "3:place": 3,
        "4:place": 4,
        "5:1": 5,
        "5:place": 5,
    }
    assert parts[1][0]["refs"] == refs


def test_a_scene_within_the_limit_is_one_part():
    shots = _shots(3, 2)
    payload = {"shots": shots, "dialogue": [], "speakers": [], "refs": bible.refs_of(shots)}
    assert len(bible.chunks(payload, bible.refs_of(shots), limit=15)) == 1


def test_code_numbers_new_entities_in_order_of_first_appearance():
    answer = {
        "matches": [],
        "new": [
            {
                "refs": ["5:1"],
                "kind": "character",
                "label": "the guard",
                "full": "A guard.",
                "speaker": None,
            },
            {
                "refs": ["4:1", "4:2"],
                "kind": "character",
                "label": "the hooded woman",
                "full": "A woman.",
                "speaker": "spk-01",
            },
            {
                "refs": ["4:place", "5:place"],
                "kind": "place",
                "label": "the tavern",
                "full": "A tavern.",
                "speaker": None,
            },
        ],
    }
    got = bible.merge_answer([], "e01_010", bible.refs_of(SHOTS), answer, {"spk-01": "Speaker One"})
    assert [(e["id"], e["label"]) for e in got] == [
        ("char-01", "the hooded woman"),
        ("place-01", "the tavern"),
        ("char-02", "the guard"),
    ]
    assert (
        got[0]["speaker"] == "Speaker One"
    )  # bible.json holds the names.json speaker, never the call's spk id
    assert got[0]["first"] == {"scene": "e01_010", "shot": 4}
    assert got[0]["appearances"] == [{"scene": "e01_010", "shots": [4]}]


def test_a_match_adds_an_appearance_and_keeps_the_entity():
    so_far = [
        {
            "id": "char-01",
            "kind": "character",
            "label": "the hooded woman",
            "full": "A woman.",
            "speaker": None,
            "first": {"scene": "e01_005", "shot": 2},
            "appearances": [{"scene": "e01_005", "shots": [2]}],
        }
    ]
    got = bible.merge_answer(
        so_far,
        "e01_010",
        bible.refs_of(SHOTS),
        {"matches": [{"entity": "char-01", "refs": ["4:1", "5:1", "4:2"]}], "new": []},
        {},
    )
    assert got[0]["appearances"] == [
        {"scene": "e01_005", "shots": [2]},
        {"scene": "e01_010", "shots": [4, 5]},
    ]


def test_a_person_ref_left_out_is_refused_and_named_but_a_setting_may_be_left_out():
    so_far = [{"id": "char-01", "kind": "character", "label": "l", "full": "f", "speaker": None,
               "first": {"scene": "e01_005", "shot": 2}, "appearances": []}]  # fmt: skip
    with pytest.raises(bible.BibleError) as e:
        bible.merge_answer(so_far, "e01_010", bible.refs_of(SHOTS),
                           {"matches": [{"entity": "char-01", "refs": ["4:1"]}], "new": []}, {})  # fmt: skip
    (p,) = [p for p in e.value.problems if p["code"] == "ref-missing"]
    assert "4:2" in p["message"] and "5:1" in p["message"] and "place" not in p["message"]


def test_a_ref_used_twice_is_one_problem_that_names_the_ref():
    so_far = [{"id": "char-01", "kind": "character", "label": "l", "full": "f", "speaker": None,
               "first": {"scene": "e01_005", "shot": 2}, "appearances": []}]  # fmt: skip
    answer = {"matches": [{"entity": "char-01", "refs": ["4:1", "4:2", "5:1"]}],
              "new": [{"refs": ["4:1", "4:2"], "kind": "character", "label": "x", "full": "y", "speaker": None}]}  # fmt: skip
    with pytest.raises(bible.BibleError) as e:
        bible.merge_answer(so_far, "e01_010", bible.refs_of(SHOTS), answer, {})
    (p,) = [p for p in e.value.problems if p["code"] == "ref-twice"]
    assert "2 refs" in p["message"] and "4:1, 4:2" in p["message"]


def test_an_empty_answer_for_a_scene_with_people_is_refused():
    with pytest.raises(bible.BibleError) as e:
        bible.merge_answer([], "e01_010", bible.refs_of(SHOTS), {"matches": [], "new": []}, {})
    assert "ref-missing" in {p["code"] for p in e.value.problems}


@pytest.mark.parametrize(
    "answer, code",
    [
        ({"matches": [{"entity": "char-01", "refs": ["9:1"]}], "new": []}, "ref"),
        ({"matches": [{"entity": "char-07", "refs": ["4:1"]}], "new": []}, "entity"),
        (
            {
                "matches": [
                    {"entity": "char-01", "refs": ["4:1"]},
                    {"entity": "char-01", "refs": ["4:1"]},
                ],
                "new": [],
            },
            "ref-twice",
        ),
        (
            {
                "matches": [],
                "new": [
                    {
                        "refs": ["4:1"],
                        "kind": "character",
                        "label": "x",
                        "full": "y",
                        "speaker": "spk-09",
                    }
                ],
            },
            "speaker",
        ),
        (
            {
                "matches": [],
                "new": [
                    {
                        "refs": ["4:1"],
                        "kind": "character",
                        "label": "x",
                        "full": "y",
                        "speaker": None,
                        "id": "char-05",
                    }
                ],
            },
            "schema",
        ),
    ],
)
def test_a_bad_answer_is_rejected_with_its_code(answer, code):
    so_far = [
        {
            "id": "char-01",
            "kind": "character",
            "label": "l",
            "full": "f",
            "speaker": None,
            "first": {"scene": "e01_005", "shot": 2},
            "appearances": [{"scene": "e01_005", "shots": [2]}],
        }
    ]
    with pytest.raises(bible.BibleError) as e:
        bible.merge_answer(
            so_far, "e01_010", bible.refs_of(SHOTS), answer, {"spk-01": "Speaker One"}
        )
    assert code in {p["code"] for p in e.value.problems}
