import pytest
from fleet_worker.pass2 import bible

SHOTS = [
    {"shot": 4, "people": [{"appearance": "a"}, {"appearance": "b"}], "setting": "a tavern"},
    {"shot": 5, "people": [{"appearance": "a"}], "setting": "a tavern"},
]


def test_refs_number_people_and_places_per_shot():
    assert bible.refs_of(SHOTS) == {"4:1": 4, "4:2": 4, "4:place": 4, "5:1": 5, "5:place": 5}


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
        {"matches": [{"ref": "5:1", "entity": "char-01"}], "new": []},
        {},
    )
    assert got[0]["appearances"] == [
        {"scene": "e01_005", "shots": [2]},
        {"scene": "e01_010", "shots": [5]},
    ]


@pytest.mark.parametrize(
    "answer, code",
    [
        ({"matches": [{"ref": "9:1", "entity": "char-01"}], "new": []}, "ref"),
        ({"matches": [{"ref": "4:1", "entity": "char-07"}], "new": []}, "entity"),
        (
            {
                "matches": [
                    {"ref": "4:1", "entity": "char-01"},
                    {"ref": "4:1", "entity": "char-01"},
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
