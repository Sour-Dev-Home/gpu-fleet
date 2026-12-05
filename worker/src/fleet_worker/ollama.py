"""The Ollama client shared by pass 1 and pass 2: a streamed /api/chat call, the startup model check and a small
JSON Schema validator. Imports no PyAV, so pass 2 and its tools run without it."""

import json
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from .loop import JobFailed
from .smoke import ModelServerUnavailable

log = logging.getLogger(__name__)

# --- a small JSON Schema validator ---
# Enough for pass1-v2.json: type, enum, required, properties, additionalProperties: false,
# items, minLength/maxLength, minItems/maxItems. Hand-written so that a message can never quote
# what the model wrote (jsonschema's messages do), which must not reach the broker or the logs.

_TYPES: dict[str, Callable[[Any], bool]] = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, int | float) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def _check(value: Any, schema: Mapping, path: str, out: list[str]) -> None:
    if "type" in schema:
        kinds = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_TYPES[k](value) for k in kinds):
            out.append(f"{path}: expected {' or '.join(kinds)}")
            return
    if "enum" in schema and value not in schema["enum"]:
        out.append(f"{path}: not one of the allowed values")
        return
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            out.append(f"{path}: too short (min {schema['minLength']})")
        if len(value) > schema.get("maxLength", len(value)):
            out.append(f"{path}: too long (max {schema['maxLength']})")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            out.append(f"{path}: too few items (min {schema['minItems']})")
        if len(value) > schema.get("maxItems", len(value)):
            out.append(f"{path}: too many items (max {schema['maxItems']})")
        for i, item in enumerate(value):
            _check(item, schema.get("items", {}), f"{path}[{i}]", out)
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                out.append(f"{path}: missing required property '{key}'")
        if schema.get("additionalProperties") is False and any(k not in props for k in value):
            out.append(f"{path}: unexpected property")  # never the name: it is the model's text
        for key, sub in props.items():
            if key in value:
                _check(value[key], sub, f"{path}.{key}", out)


def validate_doc(doc: Any, schema: Mapping) -> list[str]:
    """The problems with doc against a schema; each a path and a fixed phrase, never a piece of the document."""
    out: list[str] = []
    _check(doc, schema, "$", out)
    return out


# --- the model call ---

_OOM = re.compile(
    r"out of memory|\boom\b|cudamalloc|hipmalloc|unable to allocate|failed to allocate|"
    r"insufficient memory|not enough memory|requires more system memory|"
    # a runner killed by the kernel or the driver is, in practice, memory
    r"runner process has terminated|runner process no longer running",
    re.IGNORECASE,
)


_TOO_LONG = re.compile(
    r"prompt is longer than the context length|exceeds the context length", re.IGNORECASE
)


def _model_failure(status: int, text: str) -> JobFailed:
    """Classify an Ollama error. The detail is the status only: the server's words can echo the
    prompt or the model's output."""
    detail = f"http={status}" if status != 200 else "error in stream"
    if status == 400 and _TOO_LONG.search(text):
        # the same bytes fail the same way; the broker has no too_long reason, so bad_input
        return JobFailed("bad_input", detail, retryable=False)
    return JobFailed("oom" if _OOM.search(text) else "model_error", detail, retryable=True)


@dataclass(frozen=True)
class Answer:
    text: str
    done_reason: str | None  # Ollama's: "stop" is a finished answer, "length" a cut-off one
    prompt_tokens: int | None  # prompt_eval_count: how many prompt tokens the model read
    thinking_chars: int = (
        0  # message.thinking streamed: reasoning a Thinking edition spent tokens on
    )


def _unreadable() -> JobFailed:
    return JobFailed("model_error", "unreadable stream", retryable=True)


def _chat(
    client: httpx.Client,
    body: dict,
    keepalive: Callable[[], None],
    expired: Callable[[], bool],
) -> Answer:
    """One streamed /api/chat call. Raises JobFailed on every failure, including a stream that is
    not the shape Ollama documents (nothing here may raise anything else)."""
    if expired():
        raise JobFailed("timeout", "time limit", retryable=True)
    parts: list[str] = []
    final: dict = {}
    thinking_chars = 0
    try:
        with client.stream("POST", "/api/chat", json=body) as r:
            if r.status_code != 200:
                raise _model_failure(r.status_code, r.read().decode("utf-8", "replace"))
            for line in r.iter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except ValueError:
                    raise _unreadable() from None
                if not isinstance(chunk, dict):
                    raise _unreadable()
                if chunk.get("error"):
                    raise _model_failure(200, str(chunk["error"]))
                message = chunk.get("message") or {}
                content = message.get("content", "") if isinstance(message, dict) else None
                if not isinstance(content, str):
                    raise _unreadable()
                parts.append(content)
                thought = message.get("thinking")
                if isinstance(thought, str):
                    thinking_chars += len(thought)
                keepalive()
                if expired():
                    raise JobFailed("timeout", "time limit", retryable=True)
                if chunk.get("done"):
                    final = chunk
                    break
    except httpx.TimeoutException:
        raise JobFailed("timeout", "model read timeout", retryable=True) from None
    except httpx.TransportError as e:
        raise JobFailed("model_error", f"connection: {type(e).__name__}", retryable=True) from None
    tokens, reason = final.get("prompt_eval_count"), final.get("done_reason")
    return Answer(
        "".join(parts),
        reason if isinstance(reason, str) else None,
        tokens if isinstance(tokens, int) and not isinstance(tokens, bool) else None,
        thinking_chars,
    )


# --- startup check (Q155) ---


def _capabilities(client: httpx.Client, name: str) -> list | None:
    """The capabilities Ollama's /api/show lists for a model; None when it cannot be learned (an
    older Ollama, an error, a body of another shape): the caller allows and logs."""
    try:
        # A short timeout: the model client waits minutes for answers, and a hung /api/show must
        # not hold up startup for that long (it then counts as unknown).
        caps = client.post("/api/show", json={"model": name}, timeout=10).raise_for_status().json()
        caps = caps.get("capabilities") if isinstance(caps, dict) else None
    except (httpx.HTTPError, ValueError):
        return None
    return caps if isinstance(caps, list) else None


def _honours_think_off(client: httpx.Client, name: str) -> bool:
    """One tiny chat with think: false. A hybrid model (qwen3:14b) answers plainly and passes; a
    Thinking-only checkpoint (qwen3-vl:8b, ADR 0042) still reasons and fails. A failed probe is
    unknown and fails too, keeping the old refusal."""
    try:
        body = {
            "model": name,
            "think": False,
            "stream": False,
            "messages": [{"role": "user", "content": "Reply with the word ok."}],
            "options": {"num_predict": 16, "num_ctx": 512, "use_mmap": False},
        }
        msg = client.post("/api/chat", json=body).raise_for_status().json().get("message")
    except (httpx.HTTPError, ValueError, AttributeError):
        return False
    if not isinstance(msg, dict):
        return False
    content = msg.get("content")
    return not msg.get("thinking") and isinstance(content, str) and "<think>" not in content


def check_models(client: httpx.Client, lock: Mapping[str, str]) -> dict[str, str]:
    """Refuse to start unless every model in the lock is on the server with exactly the locked
    digest. Returns name -> digest. Logs the quantization Ollama reports for each."""
    try:
        tags = client.get("/api/tags").raise_for_status().json()
    except httpx.HTTPError as e:
        raise ModelServerUnavailable(
            f"fleet-worker: model server at {client.base_url} unreachable ({e!r})"
        ) from e
    have = {m["name"]: m for m in tags.get("models", [])}
    for name, wanted in lock.items():
        if name not in have:
            raise ModelServerUnavailable(
                f"fleet-worker: model {name!r} not on the model server; run `ollama pull {name}`"
            )
        got = str(have[name].get("digest", "")).removeprefix("sha256:")
        if got != wanted:
            raise ModelServerUnavailable(
                f"fleet-worker: model {name!r} on the model server has digest {got[:12] or 'none'}, "
                f"but models.lock pins {wanted[:12]}: a different build would give results the "
                "cache cannot tell apart. Pull the pinned build, or update models.lock in a new "
                "prompt version."
            )
        caps = _capabilities(client, name)
        if caps is None:
            log.warning(
                "model %s: Ollama reported no capabilities list; not checking for thinking", name
            )
        elif "thinking" in caps and _honours_think_off(client, name):
            log.info("model %s lists thinking; think: false honoured (probe), allowed", name)
        elif "thinking" in caps:
            raise ModelServerUnavailable(
                f"fleet-worker: model {name!r} is a Thinking edition (capabilities: "
                f"{', '.join(map(str, caps))}): it spends the token budget on reasoning and cuts "
                "off the JSON. Pin the Instruct edition in models.lock instead "
                "(Qwen3-VL: `ollama pull qwen3-vl:8b-instruct`)"
            )
        quant = (have[name].get("details") or {}).get("quantization_level", "unknown")
        log.info("model %s digest %s quantization %s", name, got[:12], quant)
    return {name: str(wanted) for name, wanted in lock.items()}


chat = _chat
capabilities = _capabilities
