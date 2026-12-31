"""Pass 2 written by Sonnet through Claude Code on the maintainer's subscription (ADR 0106): one isolated `claude -p`
call per ask, with no tools and the answer schema enforced. The local writer is llm.ask (Ollama); both get the same
prompt, checks, trimming and retries from run.run_scene."""

import dataclasses
import json
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable

from .. import limits
from ..describe import _LIMIT, child_env
from ..loop import JobFailed
from ..packaged import load_schema
from .bundle import SceneInput, _first_run_word, drop_script_sentences
from .llm import content_of
from .rules import has_run, script_runs, words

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


def _is_subtitle(text: str, lines: list[list[str]]) -> bool:
    """An on-screen text that is the game's dialogue, whole or in part: it shares 3 words in a row with a line, is a
    piece of one (2 words or more), or holds a whole line ("Courier: Wait."). One word alone can be a sign."""
    w = words(text)
    for line in lines:
        n = len(w) if len(w) == 2 else 3
        grams = {tuple(line[i : i + n]) for i in range(len(line) - n + 1)}
        if len(w) >= 2 and any(tuple(w[i : i + n]) in grams for i in range(len(w) - n + 1)):
            return True
        if line and any(w[i : i + len(line)] == line for i in range(len(w) - len(line) + 1)):
            return True
    return False


def without_game_lines(inp: SceneInput, n: int) -> SceneInput:
    """The scene without the game's own lines (ADR 0106). The bundle's dialogue words are already empty (ADR 0105),
    but pass 1's notes can repeat a subtitle. Subtitles go from the on-screen texts, and any sentence of the notes,
    the card or the bible that holds a script run of n words goes, also when the run spans line breaks or list items.
    A quote shorter than n words inside a sentence is not found."""
    runs = script_runs(inp.checks.script, n)
    lines = [words(line) for line in inp.checks.script]

    def clean(x):
        if isinstance(x, str):
            kept = drop_script_sentences(x, runs, n) if has_run(x, runs, n) else x
            return (
                drop_script_sentences(" ".join(kept.split()), runs, n)
                if has_run(kept, runs, n)
                else kept
            )
        if isinstance(x, list):
            out = [c for v in x if (c := clean(v)) != "" or v == ""]
            if out and all(isinstance(v, str) for v in out):
                while (start := _first_run_word(" ".join(out), runs, n)) is not None:
                    seen = 0
                    for i, v in enumerate(out):
                        seen += len(words(v))
                        if start < seen:
                            del out[i]
                            break
            return out
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items()}
        return x

    shots = [
        {
            **s,
            "on_screen_text": [
                t for t in s.get("on_screen_text", []) if not _is_subtitle(t, lines)
            ],
        }
        for s in inp.bundle["shots"]
    ]
    bundle = {
        **inp.bundle,
        "shots": clean(shots),
        "card": clean(inp.bundle.get("card")),
        "bible": clean(inp.bundle["bible"]),
        "dialogue": [{**d, "text": ""} for d in inp.bundle["dialogue"]],
    }
    older = without_game_lines(inp.every_line, n) if inp.every_line else None
    return dataclasses.replace(inp, bundle=bundle, every_line=older)


def _args(version: str) -> list[str]:
    schema = {k: v for k, v in load_schema(version).items() if k != "$comment"}
    return ["-p", "--model", MODEL, "--tools", "", "--safe-mode", "--strict-mcp-config", "--no-session-persistence",
            "--output-format", "stream-json", "--verbose", "--json-schema", json.dumps(schema)]  # fmt: skip


def _result(stdout: str) -> dict | None:
    """The stream's last `result` event: the same document `--output-format json` printed alone."""
    doc = None
    for line in stdout.split("\n"):  # not splitlines: JSON text may hold U+2028 and the like
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict) and ev.get("type") == "result":
            doc = ev
    return doc


def ask(
    version: str,
    payload: dict,
    note: str = "",
    run: Callable = subprocess.run,
    timeout: int = TIMEOUT,
) -> Reply:
    """Raises Limit on the usage limit and JobFailed (codes only, never text) on any other failed call."""
    exe = "claude"
    if run is subprocess.run:
        found = shutil.which("claude")
        if found is None:
            raise JobFailed("model_error", "claude is not on PATH", False)
        exe = found
    with tempfile.TemporaryDirectory() as tmp:  # an empty folder: no project instructions load
        try:
            proc = run([exe, *_args(version)], cwd=tmp, input=content_of(version, payload, note), capture_output=True,
                       text=True, encoding="utf-8", errors="replace", env=child_env(), timeout=timeout, check=False)  # fmt: skip
        except subprocess.TimeoutExpired:
            raise JobFailed("timeout", "claude call timed out", True) from None
    limits.report(proc.stdout or "")  # the subscription's 5-hour and weekly readings (ADR 0111)
    doc = _result(proc.stdout or "")
    if not isinstance(doc, dict) or doc.get("is_error") or doc.get("subtype") != "success":
        said = f"{doc.get('result', '') if isinstance(doc, dict) else ''}\n{proc.stderr or ''}"
        if _LIMIT.search(said):
            raise Limit("usage limit")
        raise JobFailed("model_error", f"claude exit {proc.returncode}", True)
    answer = doc.get("structured_output")
    usage = doc.get("usage") if isinstance(doc.get("usage"), dict) else {}
    counts = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")  # fmt: skip
    tokens = sum(v for k in counts if isinstance(v := usage.get(k), int))
    used = next(
        (m for m in doc.get("modelUsage") or {} if MODEL in m), ""
    )  # a helper model may be listed too
    return Reply(
        answer if isinstance(answer, dict) else None,
        (doc.get("duration_ms") or 0) / 1000,
        tokens,
        used if _MODEL_ID.fullmatch(used) else MODEL,
    )
