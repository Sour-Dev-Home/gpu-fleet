"""Score a pass 2 draft run against the reference set (ADR 0134). The run file holds ids, verdicts and numbers only;
derived text stays in the scene files."""

import hashlib
import json
import random
import re
import statistics
from pathlib import Path

from . import judge, reference
from .rules import cue_has_fragment, cue_too_long
from .run import PROMPT, answer_flags

BAR = {"coverage": 0.90, "false": 0, "fit": 0, "concise": 3, "timely": 4}  # concise 3: ADR 0143
WEIGHT = {"covered": 1.0, "partial": 0.5, "missing": 0.0}
SPOTS = 2
VERDICTS = {
    "coverage": ("covered", "partial", "missing"),
    "claims": ("supported", "unneeded", "false"),
}


def fit_problems(doc: dict, cps: float, margin: float) -> int:
    entries = doc.get("entries", [])
    n = sum(len(f["reasons"]) for f in answer_flags(entries, cps, margin))
    if doc.get("kind") == "movie":
        for e in entries:  # the writer's own movie cue checks (rules.validate_answer)
            if e.get("type") == "silent" and e.get("brief"):
                n += cue_has_fragment(e["brief"]) + cue_too_long(e["brief"])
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


def _tally(cov: dict, claims: dict, fit: int, concise: int, timely: int) -> dict:
    """What the verdicts add up to, and whether the scene meets the bar."""
    coverage = round(sum(WEIGHT[v] for v in cov.values()) / len(cov), 4) if cov else 1.0
    false = sum(1 for v in claims.values() if v == "false")
    short = [v for v in cov.values() if v != "covered"]  # ADR 0143: one partial never fails a scene
    covered = coverage >= BAR["coverage"] or short == ["partial"]
    passed = (covered and false <= BAR["false"] and fit <= BAR["fit"]
              and concise >= BAR["concise"] and timely >= BAR["timely"])  # fmt: skip
    unneeded = sum(1 for v in claims.values() if v == "unneeded")  # reported, never a failure
    return {"coverage": coverage, "false": false, "unneeded": unneeded, "passed": passed}


def scene_score(
    ref: dict, draft: dict | None, answer: dict | None, cps: float, margin: float
) -> dict:
    blank = {"coverage": None, "false": None, "unneeded": None, "concise": None, "timely": None, "dt_median": None,
             "passed": False, "verdicts": {"coverage": {}, "claims": {}}}  # fmt: skip
    if draft is None:
        return {"status": "missing", "fit": 0, **blank}
    fit = fit_problems(draft, cps, margin)
    if answer is None:
        return {"status": "unscored", "fit": fit, **blank}
    cov = {i["ref"]: i["verdict"] for i in answer["coverage"]}
    claims = {i["draft"]: i["verdict"] for i in answer["claims"]}
    return {"status": "scored", **_tally(cov, claims, fit, answer["concise"], answer["timely"]), "fit": fit,
            "concise": answer["concise"], "timely": answer["timely"], "dt_median": _dt_median(ref, draft, cov),
            "verdicts": {"coverage": cov, "claims": claims}}  # fmt: skip


def spot_open(s: dict) -> bool:
    """ADR 0144: a spot check is answered by a yes, or by a no that names the right verdict."""
    if s.get("agree") is True:
        return False
    right = s.get("correct")
    return (
        s.get("agree") is not False
        or right not in VERDICTS.get(s.get("kind"), ())
        or right == s.get("verdict")
    )


def corrected(run: dict) -> dict[str, dict]:
    """ADR 0144: the scenes the maintainer corrected in the spot checks, tallied again with the maintainer's verdicts
    in place of the judge's. The run file keeps both."""
    out = {}
    fixes = [s for s in run.get("spot", []) if s.get("agree") is False and not spot_open(s)]
    for sid in sorted({s["scene"] for s in fixes}):
        scene = run.get("scenes", {}).get(sid) or {}
        if scene.get("status") != "scored":
            continue
        verdicts = {k: dict(scene["verdicts"][k]) for k in VERDICTS}
        for s in fixes:
            if s["scene"] == sid:
                verdicts[s["kind"]][s["id"]] = s["correct"]
        out[sid] = _tally(
            verdicts["coverage"],
            verdicts["claims"],
            scene["fit"],
            scene["concise"],
            scene["timely"],
        )
    return out


def run_passed(run: dict) -> bool:
    fixed = corrected(run)
    if not fixed:
        return run.get("passed") is True
    return all((fixed.get(sid) or s).get("passed") for sid, s in run["scenes"].items())


def _read(path: Path) -> dict | None:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _read_hashed(path: Path) -> tuple[dict | None, str | None]:
    """One read: the hash and the parsed document come from the same bytes."""
    try:
        raw = path.read_bytes()
        doc = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError):
        return None, None
    return (doc, hashlib.sha256(raw).hexdigest()) if isinstance(doc, dict) else (None, None)


TRUST = 0.80
UNRECORDED_WRITER = "sonnet pass2-v8"  # the latest run from before files named one (ADR 0149)
_CHAPTER = re.compile(r"ch\d+")


def _runs(data: Path, chapter: str) -> list[Path]:
    folder = data / chapter / "scores"
    return sorted(folder.glob("*.json")) if folder.is_dir() else []


def latest_run(data: Path, chapter: str) -> dict | None:
    runs = _runs(data, chapter)
    return _read(runs[-1]) if runs else None


def agreement(data: Path, chapter: str) -> float | None:
    """Trust is about the judge, so answers pool across reference versions but only within the current judge
    version; a run file without the field was written by judge-v1 (ADR 0134)."""
    docs = (_read(p) or {} for p in _runs(data, chapter))
    answers = [s["agree"] for d in docs if d.get("judge", "judge-v1") == judge.VERSION
               for s in d.get("spot", []) if isinstance(s.get("agree"), bool)]  # fmt: skip
    return round(sum(answers) / len(answers), 4) if answers else None


def _newest_scored(data: Path) -> str | None:
    """The chapter with the newest score run (run ids are UTC times, so they sort); a backup folder is not one."""
    newest = {
        p.parent.parent.name: p.name
        for p in sorted(data.glob("*/scores/*.json"))
        if _CHAPTER.fullmatch(p.parent.parent.name)
    }
    return max(newest, key=lambda ch: newest[ch], default=None)


def gate(data: Path, chapter: str, writer: str = "sonnet") -> tuple[bool, str]:
    """A chapter with score runs answers for itself. One with none borrows the newest scored chapter's gate, while
    the writer (its model and prompt) is still the one scored there (ADR 0149)."""
    if _runs(data, chapter):
        return _own_gate(data, chapter)
    other = _newest_scored(data)
    if other is None:
        return False, "no score run"
    ok, why = _own_gate(data, other)
    if not ok:
        return False, f"{other}: {why}"
    scored = (latest_run(data, other) or {}).get("writer")
    if scored is None:
        scored = UNRECORDED_WRITER
    if scored != f"{writer} {PROMPT}":
        return False, f"{other} was scored with another writer ({scored})"
    return True, f"passed (scored on {other})"


def _own_gate(data: Path, chapter: str) -> tuple[bool, str]:
    """Shut, never a traceback, when a run file is JSON of the wrong shape (one bad file reaches every chapter that
    borrows it)."""
    try:
        return _judged(data, chapter)
    except (AttributeError, KeyError, TypeError, RecursionError):
        return False, "a score run is damaged"


def _judged(data: Path, chapter: str) -> tuple[bool, str]:
    last = latest_run(data, chapter)
    if last is None:  # gate() only asks about a chapter that has a run file
        return False, "latest run unreadable"
    current = reference.latest(data, chapter)
    if current is None or last.get("reference") != current:
        return False, "reference changed since the latest run"
    if not run_passed(last):
        return False, "latest run not passed"
    if last.get("judge", "judge-v1") != judge.VERSION:
        return False, "latest run scored by an older judge; score again"
    if any(spot_open(s) for s in last.get("spot", [])):
        return False, "spot checks unanswered"
    a = agreement(data, chapter)
    if not last.get("spot") or a is None:
        return False, "no spot checks"
    if a < TRUST:
        return False, f"judge agreement {a:.2f} below {TRUST:.2f}"
    return True, "passed"


def answer_spot(data: Path, chapter: str, run_id: str, index: int, agree: bool,
                correct: str | None = None) -> None:  # fmt: skip
    path = data / chapter / "scores" / f"{run_id}.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    s = doc["spot"][index]
    s["agree"] = agree
    s.pop("correct", None)
    if not agree:
        s["correct"] = correct
    path.write_text(json.dumps(doc, indent=1), encoding="utf-8")


def _descriptions(data: Path, sid: str) -> list[str]:
    out = []
    for p in sorted((data / sid / "describe").glob("*.json")):
        d = _read(p)
        if d and isinstance(d.get("text"), str):
            out.append(d["text"])
    return out


def score_run(data: Path, chapter: str, draft: Path, now: str, cps: float, margin: float,
              judge_fn=None, rng: random.Random | None = None, n: int = 6) -> dict:  # fmt: skip
    judge_fn = judge_fn or judge.judge  # looked up at call time, so a test can swap judge.judge
    rng = rng or random.Random()
    version = reference.latest(data, chapter)
    refs = reference.load(data, chapter, version)
    shas = reference._manifest(data, chapter, version)["scenes"]
    scenes, spot, writers = {}, [], set()
    for sid, ref in sorted(refs.items()):
        d, sha = _read_hashed(draft / sid / "pass2.json")
        if d is not None:
            writers.add(f"{d.get('model')} {d.get('prompt_version')}")
        if d is not None and (
            d.get("producer") == "hand" or sha == shas[sid]["sha256"] or d.get("scene") != sid
        ):  # the reference, or a copy of it, is not a draft
            s = scene_score(ref, None, None, cps, margin)
            s["status"] = "not_a_draft"
        else:
            answer = judge_fn(ref, d, _descriptions(data, sid), n=n) if d is not None else None
            s = scene_score(ref, d, answer, cps, margin)
        scenes[sid] = s
        s["draft_sha256"] = sha
        pool = [
            (k, i, v) for k in ("coverage", "claims") for i, v in sorted(s["verdicts"][k].items())
        ]
        # ADR 0144: one false claim blocks a full run, so the maintainer sees every one, plus the random checks
        false = [p for p in pool if p[2] == "false"]
        rest = [p for p in pool if p[2] != "false"]
        for k, i, v in false + rng.sample(rest, min(SPOTS, len(rest))):
            spot.append({"scene": sid, "kind": k, "id": i, "verdict": v, "agree": None})
    run_id = now.replace(":", "")
    out = {"run": run_id, "reference": version, "judge": judge.VERSION, "at": now,
           "writer": writers.pop() if len(writers) == 1 else "mixed",
           "draft": str(draft.resolve()), "scenes": scenes, "spot": spot,
           "passed": bool(scenes) and all(s["passed"] for s in scenes.values())}  # fmt: skip
    folder = data / chapter / "scores"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{run_id}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out
