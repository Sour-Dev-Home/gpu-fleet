"""Pass 2 v2's provisional numbers (spec sections 3-6). The room keeps the same keys and values in
fleet_review/pass2-config.json (ADR 0055); tests/test_pass2_config.py pins the two together. A T or rate tuned in the
room goes to <data>/review/pass2-config.json and <data>/review/speech-rate.json, which both read."""

import json
import math
from importlib import resources
from pathlib import Path

CONFIG_KEYS = (
    "snap_t", "gap_margin", "fallback_cps", "low_score", "near_boundary", "script_run_words",
    "orientation_brief_cap", "orientation_full_cap", "box_brief_cap", "box_full_cap",
    "silent_brief_cap", "silent_full_cap", "choice_brief_cap", "choice_full_cap",
    "card_brief_cap", "card_full_cap", "recap_brief_cap", "recap_full_cap",
    "silent_min", "silent_shot_min", "cue_min_chars", "bible_label_cap", "bible_full_cap", "bible_candidates",
)  # fmt: skip

# Model options per prompt version: num_ctx and use_mmap=false are the project rule (CLAUDE.md); seed and
# temperature make a run repeatable; num_predict bounds a runaway answer. ADR 0068 pins the 8B and records
# these values (provisionally, until its spike measures the largest bundle).
BIBLE_VERSION = "bible-sf5"  # sf4 (described_as, one pick per candidate) plus one frame per candidate (ADR 0074)
TEXT_BIBLE_VERSION = "bible-sf4"  # what --no-frames runs: sf3 (ADR 0076: staging, glossary, look-alikes) plus described_as
GEOMETRY_BIBLE_VERSION = (
    "bible-sf6"  # a speaker the event data places in frame: the model only describes a crop
)

# ADR 0098: a pass 2 scene too big for its version's num_ctx is asked once at this size instead (ch1-s007, 43 shots,
# estimates ~21,800 tokens). The 8B measured 7.8 GB at 16384; each extra 8192 costs ~1.2 GB of KV cache, so 32768
# is ~10.2 GB on the 16 GB card. Only that scene's calls pay it; every other scene keeps the pinned size.
MAX_NUM_CTX = 32768
WINDOW_BUDGET = (
    10000  # a split scene's window, estimated tokens (ADR 0099: 10k beat 20k on ch1-s001)
)
WINDOW_PROMPT = "pass2-v8w"  # the prompt of a split scene's calls (ADR 0099); single-call scenes keep run.PROMPT

OPTIONS: dict[str, dict] = {
    "pass2-v2": {
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 4096,
        "use_mmap": False,
    },
    "pass2-v3": {  # v2's options; the prompt and bundle name each entry's caps (ADR 0096)
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 4096,
        "use_mmap": False,
    },
    "pass2-v4": {  # v3's options; the bundle marks each cast member's via, seen or spoken (ADR 0097)
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 4096,
        "use_mmap": False,
    },
    "pass2-v4w": {  # v4's options; the prompt adds earlier_entries for a split scene (ADR 0099)
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 4096,
        "use_mmap": False,
    },
    "pass2-v5": {  # v4's options; the bundle adds each shot's prose description (ADR 0104)
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 4096,
        "use_mmap": False,
    },
    "pass2-v5w": {  # v4w's options; the same description paragraph for a split scene (ADR 0104)
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 4096,
        "use_mmap": False,
    },
    "pass2-v6": {  # v5's options; the bundle adds each entry's own what_happens and hides dialogue words (ADR 0105)
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 4096,
        "use_mmap": False,
    },
    "pass2-v6w": {  # v5w's options; the same change for a split scene (ADR 0105)
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 4096,
        "use_mmap": False,
    },
    "pass2-v7": {  # v6's options; the prompt adds the movie cue paragraph (ADR 0114)
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 4096,
        "use_mmap": False,
    },
    "pass2-v7w": {  # v6w's options; the same paragraph for a split scene (ADR 0114)
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 4096,
        "use_mmap": False,
    },
    "pass2-v8": {  # v7's options; the prompt changes the card, the recap and the movie cue (ADR 0115)
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 4096,
        "use_mmap": False,
    },
    "pass2-v8w": {  # v7w's options; the same changes for a split scene (ADR 0115)
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 4096,
        "use_mmap": False,
    },
    "bible-v1": {  # history; kept so old runs stay explainable
        "temperature": 0,
        "seed": 0,
        "num_ctx": 8192,
        "num_predict": 2048,
        "use_mmap": False,
    },
    # ch1-s007 (43 shots) needs ~15,500 prompt tokens: 8192 overflowed, 16384 left room for 14,336. 24576 costs
    # ~1.2 GB more KV cache than 16384 on the 8B (7.8 GB measured at 16384 on the 16 GB card).
    "bible-v2": {
        "temperature": 0,
        "seed": 0,
        "num_ctx": 24576,
        "num_predict": 2048,
        "use_mmap": False,
    },
    # v3 must name every person ref: ch1-s007's 112 refs, grouped, need ~1,500 answer tokens plus the new
    # entities; 4096 leaves room (24576 - 4096 = 20,480 for the ~15,500-token prompt).
    "bible-v3": {
        "temperature": 0,
        "seed": 0,
        "num_ctx": 24576,
        "num_predict": 4096,
        "use_mmap": False,
    },
    # One speaker per call: <=12 candidate shots. ch1's crowded scenes made 12 shots ~7.6k prompt tokens (Gallica),
    # so 16k leaves room for the repair note; 14B at 16k fits the 16 GB card (the rolling bible ran at 24k).
    "bible-sf1": {
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 1024,
        "use_mmap": False,
    },
    # sf1 plus "others" (a few short descriptions): the same budget.
    "bible-sf2": {
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 1024,
        "use_mmap": False,
    },
    # sf2 plus a short glossary and a few ids per candidate (~1.5k characters more): the same budget.
    "bible-sf3": {
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 1024,
        "use_mmap": False,
    },
    # sf3 plus a label on a few people: the same budget.
    "bible-sf4": {
        "temperature": 0,
        "seed": 0,
        "num_ctx": 16384,
        "num_predict": 1024,
        "use_mmap": False,
    },
    # sf4 plus one image per candidate (ADR 0074), up to ~12. Text as sf1 measured: 12 shots ~7.6k tokens. Images:
    # qwen3-vl reads one token per 32x32 px (pass 1 measured ~900 for 1280x720), so a 448x252 frame is ~115; the
    # estimate (bundle.IMAGE_TOKENS) allows 400 each in case the server enlarges small images: 12 x 400 = 4.8k.
    # 7.6k + 4.8k + 1k answer = 13.4k; 24576 leaves room for a repair note and a wider shot list (as bible-v2).
    "bible-sf5": {
        "temperature": 0,
        "seed": 0,
        "num_ctx": 24576,
        "num_predict": 1024,
        "use_mmap": False,
    },
    # Up to 12 crops of at most 448 px at the MEASURED ~1500 tokens each (ADR 0074: 12 images = 19446 prompt tokens)
    # plus a short text (no candidates, no people) and the answer: the same 24576 as sf5.
    "bible-sf6": {
        "temperature": 0,
        "seed": 0,
        "num_ctx": 24576,
        "num_predict": 1024,
        "use_mmap": False,
    },
}

# versions whose prompt reads images (needs a vision model and the source video): sf5 one frame per candidate, sf6 one
# crop of the speaker per geometry candidate
FRAME_VERSIONS = frozenset({"bible-sf5", "bible-sf6"})


# Keys of <data>/review/pass2-config.json that belong to fleet-review's listening room only (its v1 texts): the file
# is shared, so pass 2 ignores them (final review I5) and still refuses any other key it does not know.
ROOM_ONLY = (
    "summary_before_line1",
    "summary_brief_cap",
    "summary_full_cap",
    "line_brief_cap",
    "line_full_cap",
)


def _check(doc, where: str, partial: bool) -> dict:
    if not isinstance(doc, dict):
        raise ValueError(f"{where} is not a JSON object")  # noqa: TRY004 (callers catch ValueError)
    doc = {k: v for k, v in doc.items() if k not in ROOM_ONLY}
    extra = sorted(set(doc) - set(CONFIG_KEYS))
    if extra:
        raise ValueError(f"{where} has unknown keys: {', '.join(extra)}")
    missing = [k for k in CONFIG_KEYS if k not in doc]
    if missing and not partial:
        raise ValueError(f"{where} has missing keys: {', '.join(missing)}")
    for k, v in doc.items():
        if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v) or v < 0:
            raise ValueError(f"{where}: {k} must be a number of 0 or more")
    return doc


def defaults() -> dict:
    raw = (
        resources.files("fleet_worker.pass2")
        .joinpath("pass2-config.json")
        .read_text(encoding="utf-8")
    )
    return _check(json.loads(raw), "pass2-config.json", partial=False)


def load_config(data: Path | None) -> dict:
    cfg = defaults()
    path = data / "review" / "pass2-config.json" if data is not None else None
    if path is not None and path.is_file():
        cfg.update(_check(json.loads(path.read_text(encoding="utf-8")), str(path), partial=True))
    return cfg


def caps_of(type_: str, cfg: dict) -> tuple[int, int]:
    return int(cfg[f"{type_}_brief_cap"]), int(cfg[f"{type_}_full_cap"])


def read_rate(data: Path | None) -> dict | None:
    path = data / "review" / "speech-rate.json" if data is not None else None
    if path is None or not path.is_file():
        return None
    doc = json.loads(path.read_text(encoding="utf-8"))
    return doc if isinstance(doc, dict) else None


def speech_cps(rate: dict | None, cfg: dict) -> float:
    """The measured rate from speech-rate.json, or the provisional one (as fleet_review.pass2rules.speech_cps)."""
    v = (rate or {}).get("chars_per_s")
    if isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v) and v > 0:
        return float(v)
    return float(cfg["fallback_cps"])
