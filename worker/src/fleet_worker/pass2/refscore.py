"""Score a pass 2 draft run against the reference set (ADR 0134). The run file holds ids, verdicts and numbers only;
derived text stays in the scene files."""

import json
import random
import statistics
from pathlib import Path

from . import judge, reference
from .rules import is_sentence
from .run import answer_flags

BAR = {"coverage": 0.90, "false": 0, "fit": 0, "concise": 4, "timely": 4}
WEIGHT = {"covered": 1.0, "partial": 0.5, "missing": 0.0}
SPOTS = 2


def fit_problems(doc: dict, cps: float, margin: float) -> int:
    entries = doc.get("entries", [])
    n = sum(len(f["reasons"]) for f in answer_flags(entries, cps, margin))
    if doc.get("kind") == "movie":
        n += sum(
            1
            for e in entries
            if e.get("type") == "silent" and e.get("brief") and not is_sentence(e["brief"])
        )
    return n


def _dt_median(ref: dict, draft: dict, cov: dict) -> float | None:
    at_ref = {
        e["id"]: e["at"] for e in ref.get("entries", []) if isinstance(e.get("at"), (int, float))
    }
    at_draft = {
        e["id"]: e["at"] for e in draft.get("entries", []) if isinstance(e.get("at"), (int, float))
    }
    d = [
        abs(at_ref[i] - at_draft[i])
        for i, v in cov.items()
        if v != "missing" and i in at_ref and i in at_draft
    ]
    return round(statistics.median(d), 2) if d else None


def scene_score(
    ref: dict, draft: dict | None, answer: dict | None, cps: float, margin: float
) -> dict:
    blank = {"coverage": None, "false": None, "concise": None, "timely": None, "dt_median": None,
             "passed": False, "verdicts": {"coverage": {}, "claims": {}}}  # fmt: skip
    if draft is None:
        return {"status": "missing", "fit": 0, **blank}
    fit = fit_problems(draft, cps, margin)
    if answer is None:
        return {"status": "unscored", "fit": fit, **blank}
    cov = {i["ref"]: i["verdict"] for i in answer["coverage"]}
    claims = {i["draft"]: i["verdict"] for i in answer["claims"]}
    coverage = round(sum(WEIGHT[v] for v in cov.values()) / len(cov), 4) if cov else 1.0
    false = sum(1 for v in claims.values() if v == "false")
    passed = (coverage >= BAR["coverage"] and false <= BAR["false"] and fit <= BAR["fit"]
              and answer["concise"] >= BAR["concise"] and answer["timely"] >= BAR["timely"])  # fmt: skip
    return {"status": "scored", "coverage": coverage, "false": false, "fit": fit, "concise": answer["concise"],
            "timely": answer["timely"], "dt_median": _dt_median(ref, draft, cov), "passed": passed,
            "verdicts": {"coverage": cov, "claims": claims}}  # fmt: skip


def _read(path: Path) -> dict | None:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _descriptions(data: Path, sid: str) -> list[str]:
    out = []
    for p in sorted((data / sid / "describe").glob("*.json")):
        d = _read(p)
        if d and isinstance(d.get("text"), str):
            out.append(d["text"])
    return out


def score_run(data: Path, chapter: str, draft: Path, now: str, cps: float, margin: float,
              judge_fn=None, rng: random.Random | None = None) -> dict:  # fmt: skip
    judge_fn = judge_fn or judge.judge  # looked up at call time, so a test can swap judge.judge
    rng = rng or random.Random()
    version = reference.latest(data, chapter)
    refs = reference.load(data, chapter, version)
    scenes, spot = {}, []
    for sid, ref in sorted(refs.items()):
        d = _read(draft / sid / "pass2.json")
        answer = judge_fn(ref, d, _descriptions(data, sid)) if d is not None else None
        s = scenes[sid] = scene_score(ref, d, answer, cps, margin)
        pool = [
            (k, i, v) for k in ("coverage", "claims") for i, v in sorted(s["verdicts"][k].items())
        ]
        for k, i, v in rng.sample(pool, min(SPOTS, len(pool))):
            spot.append({"scene": sid, "kind": k, "id": i, "verdict": v, "agree": None})
    run_id = now.replace(":", "")
    out = {"run": run_id, "reference": version, "at": now, "scenes": scenes, "spot": spot,
           "passed": bool(scenes) and all(s["passed"] for s in scenes.values())}  # fmt: skip
    folder = data / chapter / "scores"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{run_id}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out
