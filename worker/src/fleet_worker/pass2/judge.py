"""The reference-set judge (ADR 0134): one isolated Sonnet call per scene through claude_writer.ask, the answer
checked id by id. Two invalid answers leave the scene unscored (None); an unscored scene never passes."""

import subprocess
from collections.abc import Callable

from . import claude_writer
from .bundle import drop_script_sentences
from .rules import script_runs

VERSION = "judge-v1"


def cues(doc: dict) -> list[dict]:
    out = []
    for e in doc.get("entries", []):
        if not (e.get("brief") or e.get("full")):
            continue
        c = {
            "id": e["id"],
            "type": e.get("type"),
            "brief": e.get("brief", ""),
            "full": e.get("full", ""),
        }
        if isinstance(e.get("at"), (int, float)):
            c["at"] = e["at"]
        out.append(c)
    return out


def payload(ref: dict, draft: dict, descriptions: list[str], n: int = 6) -> dict:
    runs = script_runs(ref.get("checks", {}).get("script", []), n)
    shots = [t for d in descriptions if (t := drop_script_sentences(d, runs, n).strip())]
    return {"reference": cues(ref), "draft": cues(draft), "shots": shots}


def _ids_match(items, key: str, want: list[str]) -> bool:
    got = [i.get(key) for i in items if isinstance(i, dict)]
    if len(got) != len(items) or not all(isinstance(g, str) for g in got):
        return False
    return sorted(got) == sorted(want) and len(set(got)) == len(got)


def valid(answer, ref_ids: list[str], draft_ids: list[str]) -> bool:
    if not isinstance(answer, dict):
        return False
    cov, claims = answer.get("coverage"), answer.get("claims")
    if not (isinstance(cov, list) and isinstance(claims, list)):
        return False
    if not (_ids_match(cov, "ref", ref_ids) and _ids_match(claims, "draft", draft_ids)):
        return False
    if any(i.get("verdict") not in ("covered", "partial", "missing") for i in cov):
        return False
    if any(i.get("verdict") not in ("supported", "unneeded", "false") for i in claims):
        return False
    return all(
        isinstance(answer.get(k), int) and 1 <= answer[k] <= 5 for k in ("concise", "timely")
    )


def judge(
    ref: dict, draft: dict, descriptions: list[str], run: Callable = subprocess.run, n: int = 6
) -> dict | None:
    p = payload(ref, draft, descriptions, n)
    ref_ids, draft_ids = [c["id"] for c in p["reference"]], [c["id"] for c in p["draft"]]
    note = ""
    for _ in range(2):
        answer = claude_writer.ask(VERSION, p, note=note, run=run).answer
        if valid(answer, ref_ids, draft_ids):
            return answer
        note = "Your last answer did not list every reference id once in coverage and every draft id once in claims."
    return None
