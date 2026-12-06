"""The bible's text rules (spec section 3) and the error both bible steps raise. The rolling bible that first
lived here (one call per scene, bible-v1..v3) was removed when the speaker-first bible replaced it (ADR 0072); its
prompts and schemas stay as history."""

from collections.abc import Collection

from .rules import names_in, scaffold_hits, script_runs, words

# One answer and three repairs per speaker: on ch1 (2026-12-04) one repair was not enough for either model (14B
# put 20 refs in two entities; 8B left one person out), and each failure stopped the whole chapter.
BIBLE_ATTEMPTS = 4


class BibleError(Exception):
    def __init__(self, problems: list[dict]):
        super().__init__(f"{len(problems)} problem(s)")
        self.problems = problems


def _p(path: str, code: str, message: str) -> dict:
    return {"path": path, "code": code, "message": message}


def bible_problems(entities: list[dict], guarded: list[str], script: list[str], literals: list[str],
                   cfg: dict, exact: Collection[str] = ()) -> list[dict]:  # fmt: skip
    """Spec section 3's text rules: label and full non-empty and within caps, no guarded name (names attach only
    through speaker), no script run of script_run_words words, no scaffolding, labels unique (case-folded)."""
    out, labels = [], set()
    n = int(cfg["script_run_words"])
    runs = script_runs(script, n)
    for i, e in enumerate(entities):
        for k, cap in (("label", cfg["bible_label_cap"]), ("full", cfg["bible_full_cap"])):
            path, text = f"$.entities[{i}].{k}", e[k].strip()
            if not text:
                out.append(_p(path, "empty", f"{e['id']} {k} is empty"))
                continue
            if len(text) > cap:
                out.append(
                    _p(path, "cap", f"{e['id']} {k} is {len(text)} characters; the cap is {cap}")
                )
            if names_in(text, guarded, exact):
                out.append(_p(path, "name", f"{e['id']} {k} holds a name"))
            w = words(text)
            if any(tuple(w[j : j + n]) in runs for j in range(len(w) - n + 1)):
                out.append(_p(path, "script-run", f"{e['id']} {k} repeats script words"))
            if scaffold_hits(text, literals, []):
                out.append(_p(path, "scaffold", f"{e['id']} {k} holds scaffolding"))
        label = e["label"].strip().casefold()
        if label and label in labels:
            out.append(
                _p(
                    f"$.entities[{i}].label",
                    "label-twice",
                    f"{e['id']}: another entity has this label",
                )
            )
        labels.add(label)
    return out
