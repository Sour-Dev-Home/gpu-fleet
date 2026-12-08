import json

from fleet_worker.pass2 import cli, score


def _e(id_, speaker, shots, cands=None, also=None):
    e = {"id": id_, "kind": "character", "label": "x", "full": "y", "speaker": speaker,
         "appearances": [{"scene": s, "shots": sorted(v)} for s, v in shots.items()],
         "candidates": [{"scene": s, "shot": n, "line": "e:1"} for s, n in (cands or [])]}  # fmt: skip
    if also:
        e["also_speakers"] = also
    return e


GOLD = {"entities": [
    _e("char-01", "Gallica", {"s2": [3], "s5": [3]}),
    _e("char-02", "Russell", {"s8": [1, 2, 3, 4]}),
    _e("char-03", "Ilse", {}),  # confirmed: never on screen
]}  # fmt: skip
CANDS = {
    "Gallica": [("s2", 1), ("s2", 2), ("s2", 3), ("s5", 3)],
    "Russell": [("s8", 1), ("s8", 2), ("s8", 3), ("s8", 4)],
    "Ilse": [("s9", 1)],
}


def test_a_draft_equal_to_the_gold_scores_one():
    draft = {"entities": [_e(g["id"], g["speaker"], {a["scene"]: a["shots"] for a in g["appearances"]},
                             CANDS[g["speaker"]]) for g in GOLD["entities"]]}  # fmt: skip
    r = score.score(draft, GOLD)
    assert (r["precision"], r["recall"], r["f1"]) == (1.0, 1.0, 1.0)
    assert r["speakers_exact"] == 3 and r["speakers_missing"] == 0


def test_wrong_picks_are_false_positives_and_a_skipped_speaker_counts_as_missed():
    draft = {"entities": [_e("char-01", "Gallica", {"s2": [1, 2, 3]}, CANDS["Gallica"]),
                          _e("char-03", "Ilse", {}, CANDS["Ilse"])],  # Russell skipped
             "skipped": [{"entity": "char-02"}]}  # fmt: skip
    r = score.score(draft, GOLD)
    rows = {x["gold"]: x for x in r["rows"]}
    assert (rows["char-01"]["tp"], rows["char-01"]["fp"], rows["char-01"]["fn"]) == (1, 2, 1)
    assert rows["char-02"]["draft"] is None and rows["char-02"]["fn"] == 4
    assert (r["tp"], r["fp"], r["fn"]) == (1, 2, 5)
    assert r["speakers_exact"] == 1 and r["speakers_missing"] == 1  # Ilse: unseen in both


def test_recall_counts_only_shots_the_model_could_pick_and_reports_the_rest():
    # the reviewer added s5:3 for Gallica, which was not one of the draft's candidates
    draft = {"entities": [_e("char-01", "Gallica", {"s2": [3]}, [("s2", 1), ("s2", 3)])]}
    r = score.score(draft, {"entities": [GOLD["entities"][0]]})
    row = r["rows"][0]
    assert (row["tp"], row["fp"], row["fn"], row["outside"]) == (1, 0, 0, 1)


def test_a_place_me_cards_appearances_are_not_picks():
    # final review M6: an ADR 0080 card lists every candidate as an appearance; code picked none of them
    card = {**_e("char-02", "Russell", {"s8": [1, 2, 3, 4, 5]}, CANDS["Russell"] + [("s8", 5)]),
            "needs_place": True}  # fmt: skip
    r = score.score({"entities": [card]}, {"entities": [GOLD["entities"][1]]})
    row = r["rows"][0]
    assert (row["tp"], row["fp"], row["fn"]) == (0, 0, 4) and row["unpicked"] is True
    assert "place-me" in score.report(r)


def test_a_merged_gold_entity_matches_the_draft_by_any_of_its_speakers():
    gold = {"entities": [_e("char-01", "Gallica", {"s2": [3]}, also=["Fairy"])]}
    draft = {"entities": [_e("char-07", "Fairy", {"s2": [3]}, [("s2", 3)])]}
    assert score.score(draft, gold)["rows"][0]["draft"] == "char-07"


def test_the_cli_prints_ids_and_counts_never_names(tmp_path, capsys):
    (tmp_path / "g.json").write_text(json.dumps(GOLD), encoding="utf-8")
    draft = {"entities": [_e("char-01", "Gallica", {"s2": [3]}, CANDS["Gallica"])]}
    (tmp_path / "d.json").write_text(json.dumps(draft), encoding="utf-8")
    assert (
        cli.main(
            ["bible-score", "--draft", str(tmp_path / "d.json"), "--gold", str(tmp_path / "g.json")]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "char-01" in out and "precision" in out and "Gallica" not in out and "Russell" not in out


def test_seen_appearances_are_not_counted_as_outside_cast_misses():
    # ADR 0097: a seen shot the reviewer confirmed is no line's shot, so it is no cast-stage miss
    gold = _e("char-01", "Gallica", {"s2": [3]}, [])
    gold["appearances"] = [{"scene": "s2", "shots": [3], "via": "spoken"},
                           {"scene": "s2", "shots": [7], "via": "seen"}]  # fmt: skip
    draft = {"entities": [_e("char-01", "Gallica", {"s2": [3]}, [("s2", 3)])]}
    row = score.score(draft, {"entities": [gold]})["rows"][0]
    assert (row["tp"], row["fp"], row["fn"], row["outside"]) == (1, 0, 0, 0)
