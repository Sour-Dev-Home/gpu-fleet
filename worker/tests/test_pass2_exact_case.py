"""Exact-case names in pass 2 (ADR 0086): a name marked exact_case in the chapter view ("More", also an ordinary
word) counts only in its exact spelling. Invented names and lines only."""

import dataclasses
import hashlib
import json
from pathlib import Path

import pytest
from fleet_worker.pass2 import bible, bundle, config, rules, run, speaker_bible
from pass2_fixtures import make_chapter

CFG = config.defaults()
GOLDEN = Path(__file__).parents[2] / "review" / "tests" / "golden" / "pass2v2"


def test_exact_case_forms_are_a_marked_speaker_and_its_forms_sorted():
    view = [{"speaker": "More", "box": "?", "forms": ["Mo"], "shown_from": None, "exact_case": True},
            {"speaker": "Wren", "box": "?", "forms": [], "shown_from": None}]  # fmt: skip
    assert rules.exact_case_forms(view) == ["Mo", "More"]
    assert rules.exact_case_forms(None) == []


@pytest.mark.parametrize(("text", "hits"), [
    ("He needs more time.", []),
    ("The stranger, More, smiles.", ["More"]),
    ("More steps out.", ["More"]),
    ("Ask wren about it.", ["Wren"]),
])  # fmt: skip
def test_a_marked_name_matches_only_its_exact_spelling(text, hits):
    assert rules.names_in(text, ["More", "Wren"], ["More"]) == hits


@pytest.mark.parametrize(("brief", "flagged"), [
    ("He needs more time.", False), ("More steps out.", True), ("A wren sings.", True),
])  # fmt: skip
def test_the_pass2_guard_honours_the_checks_exact_names(brief, flagged):
    c = json.loads((GOLDEN / "validate-v2-valid.json").read_text(encoding="utf-8"))
    c["answer"]["entries"][0]["brief"] = brief
    checks = rules.Checks(**{**c["checks"], "guarded": ["More", "Wren"], "exact": ["More"]})
    got = rules.validate_answer(
        c["answer"], c["kind"], c["skeleton"], checks, {**CFG, **c["config"]}
    )
    assert ("name" in [p["code"] for p in got]) is flagged


def test_the_bible_guard_honours_exact_names():
    e = {"id": "char-01", "kind": "character", "label": "the stranger", "full": "She wants more time.",
         "speaker": None, "first": {"scene": "ch1-s002", "shot": 2},
         "appearances": [{"scene": "ch1-s002", "shots": [2]}]}  # fmt: skip
    assert bible.bible_problems([e], ["More"], [], [], CFG, ["More"]) == []
    assert [p["code"] for p in bible.bible_problems([e], ["More"], [], [], CFG)] == ["name"]


def _built(tmp_path, marked: bool):
    data, table = tmp_path / "data", tmp_path / "table"
    make_chapter(data, table)
    if marked:
        path = data / "ch1" / "names.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["speakers"][0]["exact_case"] = True  # Ilse
        path.write_text(json.dumps(doc), encoding="utf-8")
    ch = bundle.load_chapter(data, "ch1", table)
    return ch, bundle.build_scene(ch, data, "ch1-s002", CFG, 15.0)


def test_the_bundle_builds_exact_from_the_view(tmp_path):
    assert _built(tmp_path / "a", False)[1].checks.exact == []
    ch, inp = _built(tmp_path / "b", True)
    assert inp.checks.exact == ["Ilse"]
    assert speaker_bible._text_rules(ch, 1)[6] == ["Ilse"]


def test_an_empty_exact_leaves_the_cache_key_as_it_was(tmp_path):
    # the key as it was computed before ADR 0086: checks without an `exact` field
    _, inp = _built(tmp_path, False)
    old = {k: v for k, v in dataclasses.asdict(inp.checks).items() if k != "exact"}
    want = hashlib.sha256(bundle.canonical({
        "bundle": inp.bundle, "skeleton": inp.skeleton, "checks": old, "caps": inp.caps,
        "options": config.OPTIONS["pass2-v2"], "model_digest": "d" * 64, "prompt_version": "pass2-v2",
    })).hexdigest()  # fmt: skip
    assert bundle.cache_key(inp, "d" * 64, "pass2-v2") == want


def test_a_marked_name_changes_the_cache_key(tmp_path):
    _, inp = _built(tmp_path, False)
    marked = dataclasses.replace(inp, checks=dataclasses.replace(inp.checks, exact=["Ilse"]))
    assert bundle.cache_key(marked, "d" * 64, "pass2-v2") != bundle.cache_key(
        inp, "d" * 64, "pass2-v2"
    )


def _answer(inp):
    out = []
    for e in inp.skeleton:
        a = {
            "id": e["id"],
            "brief": "A courier waits.",
            "full": "A courier in a red scarf waits by the tower.",
        }
        if e["type"] in ("box", "silent"):
            a["importance"] = "detail"
        out.append(a)
    return {"entries": out}


@pytest.mark.parametrize("marked", [False, True])
def test_pass2_json_stores_exact_only_when_not_empty(tmp_path, marked):
    _, inp = _built(tmp_path, marked)
    out = tmp_path / "pass2.json"
    got = run.run_scene(inp, lambda b, n: _answer(inp), "m:1", "d" * 64, CFG, 15.0, out)
    assert got.status == "written"
    checks = json.loads(out.read_text(encoding="utf-8"))["checks"]
    assert checks.get("exact") == (["Ilse"] if marked else None)
    assert rules.Checks(**checks).exact == (["Ilse"] if marked else [])
