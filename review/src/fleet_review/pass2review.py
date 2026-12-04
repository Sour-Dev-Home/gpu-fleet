"""Pass 2 v2 in the review queue (spec section 8): the pass 2 page's data, importance confirmation, the agreement
metric that decides when the model's importance is trusted, and the queue reasons. Corrections are logged against the
SHA-256 of pass2.json's bytes; a rerun of pass 2 makes them stale (kept in the log, not shown)."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from . import pass2rules
from .state import QueueItem
from .store import Store

TEXTS = "pass2"
IMPORTANCE_T = "pass2.importance"
VERDICT_T = "pass2.verdict"
REFERENCE = "reference-scenes.json"
MIN_N, MIN_RECALL, MIN_KAPPA = 60, 0.95, 0.6  # ADR 0067


def load_v2(scene_dir: Path) -> tuple[dict, str] | None:
    path = scene_dir / "pass2.json"
    if not path.is_file():
        return None
    raw = path.read_bytes()
    doc = json.loads(raw)
    if not isinstance(doc, dict) or doc.get("schema") != "pass2-v2":
        return None  # v1 or a hand draft: not this page's
    return doc, hashlib.sha256(raw).hexdigest()


def reference_scenes(data: Path) -> set[str]:
    path = data / "review" / REFERENCE
    if not path.is_file():
        return set()
    doc = json.loads(path.read_text(encoding="utf-8"))
    return {s for s in doc.get("scenes", []) if isinstance(s, str)}


@dataclass(frozen=True)
class Agreement:
    n: int
    recall: float | None  # of the entries confirmed essential, the share the model marked essential
    kappa: float | None  # Cohen's kappa over both labels
    trusted: bool


def agreement(pairs: list[tuple[str, str]]) -> Agreement:
    """pairs: (model's importance, confirmed importance) per confirmed entry."""
    n = len(pairs)
    conf_ess = sum(c == "essential" for _, c in pairs)
    both = sum(m == c == "essential" for m, c in pairs)
    recall = both / conf_ess if conf_ess else None
    kappa = None
    if n:
        po = sum(m == c for m, c in pairs) / n
        pm, pc = sum(m == "essential" for m, _ in pairs) / n, conf_ess / n
        pe = pm * pc + (1 - pm) * (1 - pc)
        kappa = (po - pe) / (1 - pe) if pe < 1 else None
    trusted = (
        n >= MIN_N
        and recall is not None
        and recall >= MIN_RECALL
        and kappa is not None
        and kappa >= MIN_KAPPA
    )
    return Agreement(n, recall, kappa, trusted)


def agreement_by_model(store: Store, refs: set[str]) -> dict[tuple[str, str], Agreement]:
    """Per (model, prompt version), over the latest live confirmation per reference scene and model: a confirmation
    keeps counting for its model and prompt after pass 2 reruns with another one."""
    latest: dict[tuple[str, str, str], dict] = {}
    for scene in sorted(refs):
        rows = [c for c in store.history(scene) if c.target == IMPORTANCE_T]
        undone = {c.supersedes for c in rows if c.kind == "revert"}
        for c in rows:
            if c.kind != "revert" and c.id not in undone:
                latest[(c.value["model"], c.value["prompt_version"], scene)] = c.value
    pairs: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for (model, prompt, _), v in latest.items():
        pairs.setdefault((model, prompt), []).extend(
            (x["model"], x["confirmed"]) for x in v["entries"].values()
        )
    return {k: agreement(p) for k, p in pairs.items()}


def effective_on(store: Store, scene: str, target: str, sha: str):
    """(the live correction for target if it was made on this pass2.json else None, whether one is stale)."""
    c = store.effective(scene, target)
    if c is None:
        return None, False
    return (c, False) if c.based_on == sha else (None, True)


def importance_value(doc: dict, confirmed: dict[str, str]) -> dict:
    """The correction value; ValueError unless confirmed covers exactly the box and silent ids with valid values."""
    want = {e["id"]: e for e in doc["entries"] if e["type"] in pass2rules.PROPOSES}
    if set(confirmed) != set(want) or any(
        v not in pass2rules.IMPORTANCE for v in confirmed.values()
    ):
        raise ValueError(
            "confirm essential or detail for every box and silent entry, and only those"
        )
    return {
        "model": doc["model"],
        "prompt_version": doc["prompt_version"],
        "entries": {
            i: {"model": want[i].get("importance"), "confirmed": confirmed[i]} for i in sorted(want)
        },
    }


def queue_items(data: Path, scenes, store: Store) -> list[QueueItem]:
    refs = reference_scenes(data)
    trust = agreement_by_model(store, refs)
    out = []
    for s in scenes:
        got = load_v2(data / s.scene)
        if got is None:
            continue
        doc, sha = got
        url = f"/scene/{s.scene}/pass2"
        texts, stale_t = effective_on(store, s.scene, TEXTS, sha)
        imp, stale_i = effective_on(store, s.scene, IMPORTANCE_T, sha)
        if stale_t or stale_i:
            out.append(
                QueueItem(s.scene, "pass2", 3, "stale: pass 2 ran again since your review", url=url)
            )
        trusted = trust.get((doc["model"], doc["prompt_version"]), agreement([])).trusted
        if imp is None and (s.scene in refs or not trusted):
            out.append(QueueItem(s.scene, "pass2", 5, "importance unconfirmed", url=url))
        if texts is None:
            out.append(QueueItem(s.scene, "pass2", 5, "pass 2 not reviewed", url=url))
        for f in doc.get("flags", []):
            out.append(QueueItem(s.scene, "pass2", 4, f"pass 2 {f['flag']}", url=url))
    return out
