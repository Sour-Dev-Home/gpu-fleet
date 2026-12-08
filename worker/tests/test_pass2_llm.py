import itertools
import json

import httpx
import pytest
from fleet_worker.pass2 import llm
from fleet_worker.smoke import ModelServerUnavailable


def server(handler):
    return httpx.Client(base_url="http://ollama", transport=httpx.MockTransport(handler))


def test_ask_sends_think_false_the_schema_the_options_and_the_payload():
    seen = {}

    def handler(request):
        if request.url.path == "/api/chat":
            seen.update(json.loads(request.content))
            body = [
                {"message": {"content": '{"entries": []}'}, "done": False},
                {
                    "message": {"content": ""},
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 900,
                },
            ]
            return httpx.Response(200, text="\n".join(json.dumps(x) for x in body))
        return httpx.Response(404)

    # _chat reads the clock at the start and after every chunk: 0.0 first, then a steady 2.5
    ticks = itertools.chain([0.0], itertools.repeat(2.5))
    reply = llm.ask(
        server(handler), "m:1", "pass2-v2", {"scene": "demo_002"}, clock=lambda: next(ticks)
    )
    assert reply.text == '{"entries": []}' and reply.seconds == 2.5 and reply.prompt_tokens == 900
    assert seen["think"] is False and seen["format"]["required"] == ["entries"]
    assert seen["options"]["use_mmap"] is False and seen["options"]["num_ctx"] == 16384
    assert '"scene":"demo_002"' in seen["messages"][0]["content"]


def test_ask_with_num_ctx_overrides_only_the_context_size():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        done = {"message": {"content": "{}"}, "done": True, "done_reason": "stop"}
        return httpx.Response(200, text=json.dumps(done))

    llm.ask(server(handler), "m:1", "pass2-v3", {"scene": "s"}, num_ctx=32768)
    assert seen["options"]["num_ctx"] == 32768
    assert seen["options"]["use_mmap"] is False and seen["options"]["num_predict"] == 4096


def test_a_repair_note_is_appended_after_the_input():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        done = {
            "message": {"content": "{}"},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 1,
        }
        return httpx.Response(200, text=json.dumps(done))

    llm.ask(
        server(handler),
        "m:1",
        "pass2-v2",
        {},
        note="your previous output was invalid: $.entries[0].brief cap",
    )
    assert seen["messages"][0]["content"].endswith(
        "your previous output was invalid: $.entries[0].brief cap"
    )


def test_served_digest_refuses_a_thinking_edition():
    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": "m:1", "digest": "sha256:" + "a" * 64}]}
            )
        return httpx.Response(200, json={"capabilities": ["completion", "thinking"]})

    with pytest.raises(ModelServerUnavailable, match="Thinking edition"):
        llm.served_digest(server(handler), "m:1")


def test_loaded_vram_reports_size_and_size_vram_from_ps():
    def handler(request):
        return httpx.Response(200, json={"models": [{"name": "m:1", "size": 10, "size_vram": 8}]})

    assert llm.loaded_vram(server(handler), "m:1") == {"size": 10, "size_vram": 8}
