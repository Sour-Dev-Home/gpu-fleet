"""The chapter story bible (spec section 3, bible-v1): a rolling step, one call per scene in chapter order.
The model matches refs to entities or proposes new ones; code checks the structure, assigns ids and records
appearances; the text rules (bible_problems) and the rolling step (run_bible) follow."""

import copy
import hashlib
import re
from collections.abc import Callable

from ..loop import JobFailed
from ..ollama import validate_doc
from ..packaged import load_schema
from .bundle import Skip, canonical, estimate, scene_shots
from .rules import box_text, guarded_names, key_of, names_in, scaffold_hits, script_runs, words

ROLLING_VERSION = (
    "bible-v3"  # the rolling bible keeps its own prompt and schema until it is removed (ADR 0072)
)
KINDS = {"character": "char", "place": "place"}
_ID = re.compile(r"(char|place)-(\d+)")
# One answer and three repairs per scene: on ch1 (2026-12-04) one repair was not enough for either model (14B
# put 20 refs in two entities; 8B left one person out), and each failure stopped the whole chapter.
BIBLE_ATTEMPTS = 4
BIBLE_CHUNK_PEOPLE = 15  # people per call; see chunks()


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


def _shape_schema() -> dict:
    """The current bible schema without the label/full caps: Ollama's format enforces them while generating, and
    bible_problems reports them with a message that teaches, which a schema error would not."""
    s = copy.deepcopy(load_schema(ROLLING_VERSION))
    for key in ("label", "full"):
        s["properties"]["new"]["items"]["properties"][key].pop("maxLength", None)
    return s


def merge_answer(
    so_far: list[dict], scene: str, refs: dict[str, int], answer: dict, speakers: dict[str, str]
) -> list[dict]:
    """The bible after one scene's answer (bible-v3: matches grouped per entity). speakers: the call's speaker ids
    (spk-NN) -> names.json speaker. Raises BibleError: every ref exists and is used at most once, every person ref
    is used (ref-missing names them; settings may be left out), every matched entity exists, a speaker is one of
    the call's ids or null, and the answer names no id of its own (the schema has no id field)."""
    # Shape only: the code checks the caps from config, with messages that teach.
    problems = [_p("$", "schema", m) for m in validate_doc(answer, _shape_schema())]
    if problems:
        raise BibleError(problems)
    ids = {e["id"] for e in so_far}
    used: set[str] = set()

    twice: list[str] = []

    def take(ref: str, path: str) -> None:
        if ref not in refs:
            problems.append(_p(path, "ref", "no such ref in this scene"))
        elif ref in used and ref not in twice:
            twice.append(ref)
        used.add(ref)

    for i, m in enumerate(answer["matches"]):
        for j, r in enumerate(m["refs"]):
            take(r, f"$.matches[{i}].refs[{j}]")
        if m["entity"] not in ids:
            problems.append(_p(f"$.matches[{i}].entity", "entity", "no such entity in the bible"))
    for i, n in enumerate(answer["new"]):
        for j, r in enumerate(n["refs"]):
            take(r, f"$.new[{i}].refs[{j}]")
        if n["speaker"] is not None and n["speaker"] not in speakers:
            problems.append(
                _p(f"$.new[{i}].speaker", "speaker", "not one of the allowed speaker ids")
            )
    if twice:  # one problem naming the refs, not one per array path: the repair note must say which
        problems.append(_p("$", "ref-twice", f"{len(twice)} refs are used more than once, each belongs to "
                           f"exactly one match or new entity: {', '.join(twice[:40])}"))  # fmt: skip
    missing = [r for r in refs if not r.endswith(":place") and r not in used]
    if missing:
        shown = ", ".join(missing[:40]) + (
            f" and {len(missing) - 40} more" if len(missing) > 40 else ""
        )
        problems.append(_p("$", "ref-missing", f"{len(missing)} person refs not used, every one must be "
                           f"matched or in a new entity: {shown}"))  # fmt: skip
    if problems:
        raise BibleError(problems)
    out = copy.deepcopy(so_far)
    by_id = {e["id"]: e for e in out}
    for m in answer["matches"]:
        _appear(by_id[m["entity"]], scene, {refs[r] for r in m["refs"]})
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


def bible_problems(entities: list[dict], guarded: list[str], script: list[str], literals: list[str],
                   cfg: dict) -> list[dict]:  # fmt: skip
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
            if names_in(text, guarded):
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


def scene_payload(ch, data, scene: str) -> tuple[dict, dict[str, int], dict[str, str]] | Skip:
    """One call's input (spec section 3): shots with people and setting, refs numbered by code, the dialogue with
    speaker ids (spk-NN, numbered in names.json order, valid for this call only) and the allowed speaker ids."""
    s = next(x for x in ch.scenes if x["scene"] == scene)
    shots = scene_shots(data, scene, s["start"])
    if isinstance(shots, Skip):
        return shots
    speakers = {f"spk-{i:02d}": sp["speaker"] for i, sp in enumerate(ch.names, 1)}
    ids = {v: k for k, v in speakers.items()}
    order = [x["scene"] for x in ch.scenes]
    rows = sorted((r for r in ch.rows if r["scene"] == s["event"]), key=lambda r: r["order"])
    dialogue = [{"key": key_of(s["event"], r["order"]), "speaker": ids.get(r.get("speakerName")),
                 "speaker_as_shown": box_text(ch.names, order, scene, r.get("speakerName"), r["order"]),
                 "text": r.get("text") if isinstance(r.get("text"), str) else ""} for r in rows]  # fmt: skip
    refs = refs_of(shots)
    payload = {"refs": refs, "shots": [{k: x[k] for k in ("shot", "setting", "people")} for x in shots],
               "dialogue": dialogue, "speakers": sorted(speakers)}  # fmt: skip
    return payload, refs, speakers


def chunks(
    payload: dict, refs: dict[str, int], limit: int | None = None
) -> list[tuple[dict, dict[str, int]]]:
    """A scene's payload cut into runs of consecutive shots with at most `limit` people each (a shot with more
    stays whole), each with its own refs; dialogue and speakers go to every part. One part when it all fits.
    8B and 14B models sort ~15 people per call but lump or drop 46-112 (ch1-s002, s007; 2026-12-04)."""
    limit = limit or BIBLE_CHUNK_PEOPLE
    groups: list[list[dict]] = [[]]
    count = 0
    for shot in payload["shots"]:
        n = len(shot.get("people", []))
        if groups[-1] and count + n > limit:
            groups.append([])
            count = 0
        groups[-1].append(shot)
        count += n
    out = []
    for shots in groups:
        nums = {x["shot"] for x in shots}
        part_refs = {r: v for r, v in refs.items() if v in nums}
        out.append(({**payload, "shots": shots, "refs": part_refs}, part_refs))
    return out


def _ask_part(
    entities, scene, payload, refs, speakers, ask_fn, check
) -> tuple[list[dict], dict | None]:
    """One part's calls: up to BIBLE_ATTEMPTS, each repair note naming the problems. Returns (entities, None) on
    success, or (the entities unchanged, the skip record) when the part is too long, times out or stays invalid."""
    note = ""
    for attempt in range(1, BIBLE_ATTEMPTS + 1):
        call = {
            **payload,
            "bible": [{k: e[k] for k in ("id", "kind", "label", "full")} for e in entities],
        }
        fits, tokens, room = estimate(ROLLING_VERSION, call, note)
        if not fits:  # no model call: Ollama would answer HTTP 400 (numbers only, never text)
            return entities, {
                "scene": scene,
                "reason": "too_long",
                "tokens": tokens,
                "budget": room,
            }
        try:
            answer = ask_fn(call, note)
        except JobFailed as e:
            if not e.retryable:
                raise
            return entities, {"scene": scene, "reason": e.reason}
        try:
            merged = merge_answer(entities, scene, refs, answer, speakers)
            problems = check(merged)
        except BibleError as e:
            problems = e.problems
        if not problems:
            return merged, None
        if attempt == 1:
            first = sorted({p["code"] for p in problems})
        note = "your previous output was invalid: " + "; ".join(
            f"{p['path']} {p['code']}: {p['message']}" for p in problems[:8]
        )
    # the part is lost, not the chapter: its last problems are kept, and the first answer's codes (the last
    # attempt can hide what went wrong first, e.g. an empty answer after a lumped one)
    return entities, {"scene": scene, "reason": "invalid", "codes": sorted({p["code"] for p in problems}),
                      "first_codes": first, "problems": problems[:20]}  # fmt: skip


def run_bible(
    ch, data, ask_fn: Callable[[dict, str], dict], model: str, digest: str, cfg: dict
) -> dict:
    """The rolling bible over the chapter's scenes in time order. ask_fn(payload, note) -> the model's parsed answer
    ({} when it was not valid JSON). A scene with more than BIBLE_CHUNK_PEOPLE people is asked in parts of
    consecutive shots (chunks), each rolling into the next like scenes do; a skip below applies to one part, and
    a part's record adds its first and last shot. Up to BIBLE_ATTEMPTS calls per part, each repair note naming the problems; a
    scene that still breaks the rules is skipped as "invalid" with its codes and problems (messages hold ids,
    lengths and caps, never text) and the run goes on without its entities. A scene whose model call fails with a retryable JobFailed (e.g. a timeout) is skipped and
    recorded in the draft's `skipped` ([{scene, reason}]); a scene whose prompt (with the bible so far) does not
    fit num_ctx is skipped the same way as too_long, with its estimated tokens and the budget, before any call; the run keeps the entities so far. A non-retryable
    JobFailed propagates; every scene skipped is a BibleError (code no-answer). A scene without shot input also
    stops the run."""
    entities: list[dict] = []
    skipped: list[dict] = []
    inputs = []
    answered = False
    guarded = guarded_names(
        [r["speakerName"] for r in ch.rows if isinstance(r.get("speakerName"), str)], ch.names
    )
    for s in ch.scenes:
        got = scene_payload(ch, data, s["scene"])
        if isinstance(got, Skip):
            raise BibleError([_p("$", "input", f"{got.scene}: {got.reason}")])
        payload, refs, speakers = got
        inputs.append(payload)
        script = [d["text"] for d in payload["dialogue"] if d["text"]]
        literals = (
            [d["key"] for d in payload["dialogue"]] + [s["event"], s["scene"]] + list(speakers)
        )

        def check(m: list[dict], script=script, literals=literals) -> list[dict]:
            return bible_problems(m, guarded, script, literals + [x["id"] for x in m], cfg)

        parts = chunks(payload, refs)
        for part, part_refs in parts:
            entities, skip = _ask_part(
                entities, s["scene"], part, part_refs, speakers, ask_fn, check
            )
            if skip is None:
                answered = True
                continue
            if len(parts) > 1:  # which shots were lost, so the page can say so
                skip["shots"] = [part["shots"][0]["shot"], part["shots"][-1]["shot"]]
            skipped.append(skip)
    if skipped and not answered:
        raise BibleError([_p("$", "no-answer", "no scene answered")]
                         + [{**p, "path": f"{x['scene']} {p['path']}"} for x in skipped for p in x.get("problems", [])])  # fmt: skip
    return {"schema": "bible-v1", "chapter": ch.chapter,
            "inputs_sha256": hashlib.sha256(canonical({"scenes": inputs, "reference": None})).hexdigest(),
            "model": model, "model_digest": digest, "reference": None, "entities": entities,
            "skipped": skipped}  # fmt: skip
