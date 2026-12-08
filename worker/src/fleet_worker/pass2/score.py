"""Score a bible draft against a confirmed bible (ADR 0073): the maintainer's reviewed bible.json is the answer key.

Entities match by speaker (a merged gold entity by any of its speakers). Per matched speaker, over (scene, shot):
tp = picked and in the gold; fp = picked, not in the gold; fn = in the gold and among the draft's candidates, not
picked (what the model could have got); outside = in the gold but never offered as a candidate (a reviewer-added
shot: a cast-stage miss, not a pick miss). A gold speaker with no draft entity (skipped) misses all its shots, and
a place-me card's (`needs_place`, ADR 0080) appearances are not picks: it is reported as unpicked.
Output holds ids and counts only, never names or game text."""

from typing import Any


def _shots(e: dict) -> set[tuple[str, int]]:
    """The shots a line is in: ADR 0097's `seen` appearances come from event data, not lines, so they are no cast
    candidate and no cast-stage miss (a missing `via` is spoken)."""
    return {(a["scene"], int(n)) for a in e.get("appearances", [])
            if a.get("via", "spoken") == "spoken" for n in a["shots"]}  # fmt: skip


def _keys(e: dict) -> set[str]:
    return {s for s in [e.get("speaker"), *e.get("also_speakers", [])] if s}


def _ratio(a: int, b: int) -> float:
    return round(a / b, 3) if b else 1.0


def score(draft: dict, gold: dict) -> dict[str, Any]:
    rows, used = [], set()
    for g in sorted(gold.get("entities", []), key=lambda e: e["id"]):
        keys = _keys(g)
        if not keys:
            continue  # a speakerless gold entity (a split-off half) has nothing to match by
        d = next((e for e in draft.get("entities", []) if _keys(e) & keys), None)
        want = _shots(g)
        if d is None:
            rows.append({"gold": g["id"], "draft": None, "tp": 0, "fp": 0, "fn": len(want), "outside": 0,
                         "exact": False})  # fmt: skip
            continue
        used.add(d["id"])
        # a place-me card (ADR 0080) lists every candidate as an appearance, but code picked none: unpicked
        unpicked = bool(d.get("needs_place"))
        got = set() if unpicked else _shots(d)
        cands = (
            {(c["scene"], int(c["shot"])) for c in d["candidates"]} if "candidates" in d else want
        )
        rows.append({"gold": g["id"], "draft": d["id"], "tp": len(got & want), "fp": len(got - want),
                     "fn": len((want & cands) - got), "outside": len(want - cands),
                     "exact": got == want & cands, "unpicked": unpicked})  # fmt: skip
    tp, fp, fn = (sum(r[k] for r in rows) for k in ("tp", "fp", "fn"))
    p, r = _ratio(tp, tp + fp), _ratio(tp, tp + fn)
    return {
        "precision": p,
        "recall": r,
        "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "outside": sum(x["outside"] for x in rows),
        "speakers": len(rows),
        "speakers_exact": sum(x["exact"] for x in rows),
        "speakers_missing": sum(x["draft"] is None for x in rows),
        "draft_extra": sorted(e["id"] for e in draft.get("entities", []) if e["id"] not in used),
        "rows": rows,
    }


def report(r: dict) -> str:
    lines = [
        (
            f"precision {r['precision']:.3f}  recall {r['recall']:.3f}  f1 {r['f1']:.3f}  "
            f"(tp {r['tp']} fp {r['fp']} fn {r['fn']}, {r['outside']} gold shots never offered)"
        ),
        f"speakers: {r['speakers_exact']}/{r['speakers']} exact, {r['speakers_missing']} missing"
        + (f", draft-only {', '.join(r['draft_extra'])}" if r["draft_extra"] else ""),
    ]
    for x in r["rows"]:
        mark = "=" if x["exact"] else " "
        lines.append(f"{mark} {x['gold']} <- {x['draft'] or 'missing':8} tp {x['tp']:2} fp {x['fp']:2} "
                     f"fn {x['fn']:2} outside {x['outside']}"
                     + (" (place-me card: unpicked)" if x.get("unpicked") else ""))  # fmt: skip
    return "\n".join(lines)
