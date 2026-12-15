"""Pass 2 written by Sonnet through Claude Code on the maintainer's subscription (ADR 0106): one isolated `claude -p`
call per ask, with no tools and the answer schema enforced. The local writer is llm.ask (Ollama); both get the same
prompt, checks, trimming and retries from run.run_scene."""

import dataclasses
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable

from ..describe import _DROP_ENV, _LIMIT
from ..loop import JobFailed
from ..packaged import load_schema
from .bundle import SceneInput, drop_script_sentences
from .llm import content_of
from .rules import script_runs, words

MODEL = "sonnet"
DIGEST = "claude-code/sonnet"  # Claude has no weights digest; this keeps its cache apart from a local model's
TIMEOUT = 900
_MODEL_ID = re.compile(r"claude-[a-z0-9.\-]{1,60}")


class Limit(Exception):
    """The subscription's usage limit: stop the chapter; a re-run resumes at the first unwritten scene."""


@dataclasses.dataclass(frozen=True)
class Reply:
    answer: dict | None  # None when the call gave no object of the schema's shape
    seconds: float
    tokens: int  # input, cache and output together: what counts against the subscription
    model: str  # what the alias resolved to


def without_game_lines(inp: SceneInput, n: int) -> SceneInput:
    """The scene without the game's own lines (ADR 0106). The bundle's dialogue words are already empty (ADR 0105),
    but pass 1's notes can repeat a subtitle. A sentence holding a script run of n words goes, and so does an
    on-screen text that is a whole script line. A shorter quote inside a sentence is not found."""
    runs = script_runs(inp.checks.script, n)
    whole = {tuple(words(line)) for line in inp.checks.script} - {()}

    def clean(x):
        if isinstance(x, str):
            return drop_script_sentences(x, runs, n) if x.strip() else x
        if isinstance(x, list):
            return [c for v in x if (c := clean(v)) != "" or v == ""]
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items()}
        return x

    shots = [
        {
            **s,
            "on_screen_text": [
                t for t in s.get("on_screen_text", []) if tuple(words(t)) not in whole
            ],
        }
        for s in inp.bundle["shots"]
    ]
    bundle = {
        **inp.bundle,
        "shots": clean(shots),
        "card": clean(inp.bundle.get("card")),
        "dialogue": [{**d, "text": ""} for d in inp.bundle["dialogue"]],
    }
    return dataclasses.replace(inp, bundle=bundle)


def _args(version: str) -> list[str]:
    schema = {k: v for k, v in load_schema(version).items() if k != "$comment"}
    return ["-p", "--model", MODEL, "--tools", "", "--safe-mode", "--strict-mcp-config", "--no-session-persistence",
            "--output-format", "json", "--json-schema", json.dumps(schema)]  # fmt: skip


def ask(version: str, payload: dict, note: str = "", run: Callable = subprocess.run) -> Reply:
    """Raises Limit on the usage limit and JobFailed (codes only, never text) on any other failed call."""
    exe = "claude"
    if run is subprocess.run:
        found = shutil.which("claude")
        if found is None:
            raise JobFailed("model_error", "claude is not on PATH", False)
        exe = found
    # never the metered API (a key here would bill it) and never the broker's admin token
    env = {k: v for k, v in os.environ.items() if k not in _DROP_ENV}
    with tempfile.TemporaryDirectory() as tmp:  # an empty folder: no project instructions load
        try:
            proc = run([exe, *_args(version)], cwd=tmp, input=content_of(version, payload, note), capture_output=True,
                       text=True, encoding="utf-8", errors="replace", env=env, timeout=TIMEOUT, check=False)  # fmt: skip
        except subprocess.TimeoutExpired:
            raise JobFailed("timeout", "claude call timed out", True) from None
    try:
        doc = json.loads(proc.stdout or "")
    except ValueError:
        doc = None
    if not isinstance(doc, dict) or doc.get("is_error") or doc.get("subtype") != "success":
        said = f"{doc.get('result', '') if isinstance(doc, dict) else ''}\n{proc.stderr or ''}"
        if _LIMIT.search(said):
            raise Limit("usage limit")
        raise JobFailed("model_error", f"claude exit {proc.returncode}", True)
    answer = doc.get("structured_output")
    usage = doc.get("usage") if isinstance(doc.get("usage"), dict) else {}
    counts = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")  # fmt: skip
    tokens = sum(v for k in counts if isinstance(v := usage.get(k), int))
    used = next(iter(doc.get("modelUsage") or {}), "")
    return Reply(
        answer if isinstance(answer, dict) else None,
        (doc.get("duration_ms") or 0) / 1000,
        tokens,
        used if _MODEL_ID.fullmatch(used) else MODEL,
    )
