"""The chapter story bible (spec section 3, bible-v1): a rolling step, one call per scene in chapter order.
The model matches refs to entities or proposes new ones; code checks the structure, assigns ids and records
appearances. Text rules, files and the step itself are added in Task 5."""

import copy
import re

from ..ollama import validate_doc
from ..packaged import load_schema

KINDS = {"character": "char", "place": "place"}
_ID = re.compile(r"(char|place)-(\d+)")


class BibleError(Exception):
    def __init__(self, problems: list[dict]):
        super().__init__(f"{len(problems)} problem(s)")
        self.problems = problems


def _p(path: str, code: str, message: str) -> dict:
    return {"path": path, "code": code, "message": message}


def refs_of(shots: list[dict]) -> dict[str, int]:
    """The refs code numbers for one scene: '<shot>:<n>' per person (from 1, pass 1's order), '<shot>:place' per
    shot's setting. Value: the shot."""
    out: dict[str, int] = {}
    for s in sorted(shots, key=lambda s: s["shot"]):
        for n, _ in enumerate(s.get("people", []), 1):
            out[f"{s['shot']}:{n}"] = s["shot"]
        out[f"{s['shot']}:place"] = s["shot"]
    return out


def _next_number(entities: list[dict], prefix: str) -> int:
    nums = [
        int(m.group(2)) for e in entities if (m := _ID.fullmatch(e["id"])) and m.group(1) == prefix
    ]
    return max(nums, default=0) + 1


def _appear(e: dict, scene: str, shots: set[int]) -> None:
    for a in e["appearances"]:
        if a["scene"] == scene:
            a["shots"] = sorted(set(a["shots"]) | shots)
            return
    e["appearances"].append({"scene": scene, "shots": sorted(shots)})


def merge_answer(
    so_far: list[dict], scene: str, refs: dict[str, int], answer: dict, speakers: dict[str, str]
) -> list[dict]:
    """The bible after one scene's answer. speakers: the call's speaker ids (spk-NN) -> names.json speaker. Raises
    BibleError: every ref exists and is used at most once, every matched entity exists, a speaker is one of the
    call's ids or null, and the answer names no id of its own (the schema has no id field)."""
    problems = [_p("$", "schema", m) for m in validate_doc(answer, load_schema("bible-v1"))]
    if problems:
        raise BibleError(problems)
    ids = {e["id"] for e in so_far}
    used: set[str] = set()

    def take(ref: str, path: str) -> None:
        if ref not in refs:
            problems.append(_p(path, "ref", "no such ref in this scene"))
        elif ref in used:
            problems.append(_p(path, "ref-twice", "a ref is used more than once"))
        used.add(ref)

    for i, m in enumerate(answer["matches"]):
        take(m["ref"], f"$.matches[{i}].ref")
        if m["entity"] not in ids:
            problems.append(_p(f"$.matches[{i}].entity", "entity", "no such entity in the bible"))
    for i, n in enumerate(answer["new"]):
        for j, r in enumerate(n["refs"]):
            take(r, f"$.new[{i}].refs[{j}]")
        if n["speaker"] is not None and n["speaker"] not in speakers:
            problems.append(
                _p(f"$.new[{i}].speaker", "speaker", "not one of the allowed speaker ids")
            )
    if problems:
        raise BibleError(problems)
    out = copy.deepcopy(so_far)
    by_id = {e["id"]: e for e in out}
    for m in answer["matches"]:
        _appear(by_id[m["entity"]], scene, {refs[m["ref"]]})
    first_shot = [(min(refs[r] for r in n["refs"]), i) for i, n in enumerate(answer["new"])]
    for _, i in sorted(first_shot):
        n = answer["new"][i]
        prefix = KINDS[n["kind"]]
        shots = {refs[r] for r in n["refs"]}
        out.append(
            {
                "id": f"{prefix}-{_next_number(out, prefix):02d}",
                "kind": n["kind"],
                "label": n["label"].strip(),
                "full": n["full"].strip(),
                "speaker": speakers[n["speaker"]] if n["speaker"] is not None else None,
                "first": {"scene": scene, "shot": min(shots)},
                "appearances": [{"scene": scene, "shots": sorted(shots)}],
            }
        )
    return out
