"""One JSON answer from Ollama for pass 2 and the bible (spec section 7): streamed through the worker's client
(fleet_worker.ollama), think off, the answer schema as the format, the version's options."""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from ..ollama import chat, check_models
from ..packaged import load_prompt, load_schema
from ..smoke import ModelServerUnavailable
from .config import OPTIONS


@dataclass(frozen=True)
class Reply:
    text: str
    seconds: float
    prompt_tokens: int | None
    done_reason: str | None


def content_of(version: str, payload: dict, note: str = "") -> str:
    data = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return load_prompt(version) + "\nINPUT:\n" + data + (f"\n\n{note}" if note else "")


def ask(
    client: httpx.Client,
    model: str,
    version: str,
    payload: dict,
    *,
    note: str = "",
    clock: Callable[[], float] = time.monotonic,
    limit: float = 900.0,
) -> Reply:
    """Raises fleet_worker.loop.JobFailed on a model or transport failure (the caller reports codes, never text)."""
    body = {
        "model": model,
        "messages": [{"role": "user", "content": content_of(version, payload, note)}],
        "stream": True,
        "think": False,
        "format": load_schema(version),
        "options": OPTIONS[version],
    }
    t0 = clock()
    answer = chat(client, body, lambda: None, lambda: clock() - t0 > limit)
    return Reply(answer.text, clock() - t0, answer.prompt_tokens, answer.done_reason)


def served_digest(client: httpx.Client, name: str) -> str:
    """The digest the server holds for name, after check_models' refusals (missing model, Thinking edition)."""
    try:
        tags = client.get("/api/tags").raise_for_status().json()
    except httpx.HTTPError as e:
        raise ModelServerUnavailable(
            f"fleet-pass2: model server at {client.base_url} unreachable ({e!r})"
        ) from e
    found = next((m for m in tags.get("models", []) if m.get("name") == name), None)
    if found is None:
        raise ModelServerUnavailable(
            f"fleet-pass2: model {name!r} not on the model server; run `ollama pull {name}`"
        )
    digest = str(found.get("digest", "")).removeprefix("sha256:")
    check_models(client, {name: digest})
    return digest


def loaded_vram(client: httpx.Client, name: str) -> dict:
    """/api/ps for the model: size and size_vram in bytes (size_vram < size means part of it runs on the CPU)."""
    try:
        ps = client.get("/api/ps").raise_for_status().json()
    except (httpx.HTTPError, ValueError):
        return {"size": None, "size_vram": None}
    m = next((x for x in ps.get("models", []) if x.get("name") == name), {})
    return {"size": m.get("size"), "size_vram": m.get("size_vram")}
