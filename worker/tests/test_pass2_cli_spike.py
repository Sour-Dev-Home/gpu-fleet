import json

import httpx
from fleet_worker.pass2 import cli


def write(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")


def test_check_bundle_accepts_a_valid_bundle_and_names_a_bad_path(tmp_path, capsys):
    good = {
        "scene": "s1",
        "kind": "evt",
        "length": 10.0,
        "shots": [],
        "dialogue": [],
        "bible": [],
        "card": None,
        "choices": [],
        "entries": [{"id": "orientation", "type": "orientation", "shots": [], "refer_as": {}}],
    }
    write(tmp_path / "s1.bundle.json", good)
    assert cli.main(["spike", "check-bundle", str(tmp_path / "s1.bundle.json")]) == 0
    write(tmp_path / "s2.bundle.json", {**good, "kind": "cutscene"})
    assert cli.main(["spike", "check-bundle", str(tmp_path / "s2.bundle.json")]) == 1
    assert "$.kind" in capsys.readouterr().out


def test_seal_writes_the_key_apart_from_the_sheet(tmp_path):
    for model in ("small", "large"):
        write(tmp_path / "runs" / model / "s1.json", {"model": model, "answer": {"entries": []}})
    write(tmp_path / "bundles" / "s1.bundle.json", {"entries": [], "dialogue": []})
    assert (
        cli.main(
            [
                "spike",
                "seal",
                "--runs",
                str(tmp_path / "runs"),
                "--bundles",
                str(tmp_path / "bundles"),
                "--models",
                "small",
                "large",
                "--out",
                str(tmp_path / "sheet"),
            ]
        )
        == 0
    )
    key = json.loads((tmp_path / "key" / "spike-key.json").read_text(encoding="utf-8"))
    assert not (tmp_path / "sheet" / "spike-key.json").exists()
    assert sorted(key["s1"].values()) == ["large", "small"]
    assert "small" not in (tmp_path / "sheet" / "sheet.html").read_text(encoding="utf-8")


def test_bible_reference_is_refused_by_decision(tmp_path, capsys):
    assert (
        cli.main(
            [
                "bible",
                "--data",
                str(tmp_path),
                "--chapter",
                "ch1",
                "--table",
                str(tmp_path),
                "--model",
                "m:1",
                "--reference",
                str(tmp_path / "wiki.txt"),
            ]
        )
        == 2
    )
    assert "ADR 0067" in capsys.readouterr().err


def test_spike_run_writes_one_file_per_model_and_scene_with_the_code_metrics(tmp_path, monkeypatch):
    """The layout `spike seal` reads (<out>/<model tag>/<scene>.json), and each run record carries the
    code-counted numbers the decision uses."""
    bundle = {
        "scene": "s1",
        "kind": "evt",
        "length": 10.0,
        "shots": [],
        "dialogue": [],
        "bible": [],
        "card": None,
        "choices": [],
        "entries": [{"id": "orientation", "type": "orientation", "shots": [], "refer_as": {}}],
    }
    write(tmp_path / "bundles" / "s1.bundle.json", bundle)
    answer = {"entries": [{"id": "orientation", "brief": "x" * 121, "full": "y"}]}

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": "m:1", "digest": "sha256:" + "a" * 64}]}
            )
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion"]})
        if request.url.path == "/api/ps":
            return httpx.Response(
                200, json={"models": [{"name": "m:1", "size": 10, "size_vram": 8}]}
            )
        done = {
            "message": {"content": json.dumps(answer)},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 5,
        }
        return httpx.Response(200, text=json.dumps(done))

    monkeypatch.setattr(
        cli,
        "_client",
        lambda url, limit: httpx.Client(base_url=url, transport=httpx.MockTransport(handler)),
    )
    code = cli.main(
        [
            "spike",
            "run",
            "--bundles",
            str(tmp_path / "bundles"),
            "--out",
            str(tmp_path / "runs"),
            "--model",
            "m:1",
        ]
    )
    assert code == 0
    run = json.loads((tmp_path / "runs" / "m_1" / "s1.json").read_text(encoding="utf-8"))
    assert run["model"] == "m:1" and run["answer"] == answer
    assert run["record"]["size_vram"] == 8
    assert run["record"]["code_metrics"] == {
        "missing": 0,
        "extra": 0,
        "cap_hits": 1,
        "no_fit": 0,
    }


# --- hardening round ---

VALID = {
    "scene": "s1",
    "kind": "evt",
    "length": 10.0,
    "shots": [],
    "dialogue": [],
    "bible": [],
    "card": None,
    "choices": [],
    "entries": [{"id": "orientation", "type": "orientation", "shots": [], "refer_as": {}}],
}


def fake_ollama(chat_calls, answer):
    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": "m:1", "digest": "sha256:" + "a" * 64}]}
            )
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion"]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        chat_calls.append(1)
        done = {"message": {"content": json.dumps(answer)}, "done": True, "done_reason": "stop"}
        return httpx.Response(200, text=json.dumps(done))

    return handler


def run_args(tmp_path, *extra):
    return [
        "spike",
        "run",
        "--bundles",
        str(tmp_path / "bundles"),
        "--out",
        str(tmp_path / "runs"),
        "--model",
        "m:1",
        *extra,
    ]


def test_limit_sets_the_ask_limit_and_the_read_timeout(tmp_path, monkeypatch):
    write(tmp_path / "bundles" / "s1.bundle.json", VALID)
    seen = {}

    def client(url, limit):
        seen["client"] = limit
        return httpx.Client(
            base_url=url, transport=httpx.MockTransport(fake_ollama([], {"entries": []}))
        )

    real_ask, real_client = cli.llm.ask, cli._client

    def ask(*args, **kwargs):
        seen["ask"] = kwargs.get("limit")
        return real_ask(*args, **kwargs)

    monkeypatch.setattr(cli, "_client", client)
    monkeypatch.setattr(cli.llm, "ask", ask)
    assert cli.main(run_args(tmp_path, "--limit", "42")) == 0
    assert seen == {"client": 42.0, "ask": 42.0}
    assert real_client("http://x", 42.0).timeout.read == 42.0


def test_an_invalid_bundle_is_skipped_without_a_model_call(tmp_path, monkeypatch, capsys):
    write(tmp_path / "bundles" / "s1.bundle.json", {**VALID, "kind": "cutscene"})
    calls = []
    monkeypatch.setattr(
        cli,
        "_client",
        lambda url, limit: httpx.Client(
            base_url=url, transport=httpx.MockTransport(fake_ollama(calls, {"entries": []}))
        ),
    )
    assert cli.main(run_args(tmp_path)) == 0
    assert calls == [] and not (tmp_path / "runs").exists()
    out = capsys.readouterr().out
    assert "s1: skipped, invalid bundle" in out and "$.kind" in out


def test_seal_skips_a_scene_with_a_missing_run_and_says_so(tmp_path, capsys):
    for scene in ("s1", "s2"):
        write(tmp_path / "bundles" / f"{scene}.bundle.json", {"entries": [], "dialogue": []})
    write(tmp_path / "runs" / "small" / "s1.json", {"answer": {"entries": []}})
    write(tmp_path / "runs" / "large" / "s1.json", {"answer": {"entries": []}})
    write(tmp_path / "runs" / "small" / "s2.json", {"answer": {"entries": []}})  # large timed out
    args = [
        "spike",
        "seal",
        "--runs",
        str(tmp_path / "runs"),
        "--bundles",
        str(tmp_path / "bundles"),
    ]
    args += ["--models", "small", "large", "--out", str(tmp_path / "sheet")]
    assert cli.main(args) == 0
    key = json.loads((tmp_path / "key" / "spike-key.json").read_text(encoding="utf-8"))
    assert sorted(key) == ["s1"]
    assert "s2: skipped, no run file for large" in capsys.readouterr().out


def test_the_key_goes_beside_the_sheet_by_default_or_where_key_says(tmp_path):
    write(tmp_path / "bundles" / "s1.bundle.json", {"entries": [], "dialogue": []})
    for m in ("qwen3-vl:8b-instruct", "qwen3:30b-a3b-instruct-2507"):
        tag = m.replace(":", "_")
        write(tmp_path / "runs" / tag / "s1.json", {"model": m, "answer": {"entries": []}})
    base = [
        "spike",
        "seal",
        "--runs",
        str(tmp_path / "runs"),
        "--bundles",
        str(tmp_path / "bundles"),
    ]
    base += ["--models", "qwen3-vl:8b-instruct", "qwen3:30b-a3b-instruct-2507"]
    assert cli.main([*base, "--out", str(tmp_path / "sheet")]) == 0
    assert (tmp_path / "key" / "spike-key.json").is_file()
    assert not (tmp_path / "sheet" / "spike-key.json").exists()
    elsewhere = tmp_path / "private" / "k.json"
    assert cli.main([*base, "--out", str(tmp_path / "sheet2"), "--key", str(elsewhere)]) == 0
    assert elsewhere.is_file()
    for sheet in ("sheet", "sheet2"):
        page = (tmp_path / sheet / "sheet.html").read_text(encoding="utf-8").lower()
        for name in ("qwen", "8b-instruct", "30b", "a3b", "qwen3_30b", "instruct"):
            assert name not in page


def test_tally_refuses_unscored_entries_with_a_message_not_a_traceback(tmp_path, capsys):
    write(tmp_path / "bundles" / "s1.bundle.json", VALID)
    write(tmp_path / "key.json", {"s1": {"A": "small", "B": "large"}})
    write(tmp_path / "scores.json", {})
    args = ["spike", "tally", "--key", str(tmp_path / "key.json")]
    args += ["--scores", str(tmp_path / "scores.json"), "--bundles", str(tmp_path / "bundles")]
    assert cli.main([*args, "--incumbent", "small"]) == 1
    assert "unscored" in capsys.readouterr().err


def test_clips_fall_back_to_a_file_uri_when_no_relative_path_exists(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "s1").mkdir(parents=True)
    (data / "s1" / "manifest.tsv").write_text(
        "shot\tpiece\tfile\n1\t0\tshots/a.mp4\n", encoding="utf-8"
    )

    def other_drive(*_a, **_k):
        raise ValueError("path is on mount 'D:', start on mount 'C:'")

    monkeypatch.setattr(cli.os.path, "relpath", other_drive)
    got = cli._clips(data, "s1", tmp_path / "sheet")
    assert got[1].startswith("file:///") and got[1].endswith("/s1/shots/a.mp4")


def test_spike_bible_skips_a_failed_scene_and_keeps_the_rest(tmp_path, monkeypatch, capsys):
    for order, (scene, setting) in enumerate([("e01_001", "a hall"), ("e01_002", "a yard")], 1):
        doc = {
            "order": order,
            "scene": scene,
            "shots": [{"shot": 1, "people": [], "setting": setting}],
            "dialogue": [],
            "speakers": {},
        }
        write(tmp_path / "inputs" / f"{scene}.bible-input.json", doc)
    answer = {
        "matches": [],
        "new": [
            {
                "refs": ["1:place"],
                "kind": "place",
                "label": "a yard",
                "full": "A yard.",
                "speaker": None,
            }
        ],
    }

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": "m:1", "digest": "sha256:" + "a" * 64}]}
            )
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion"]})
        if b"a hall" in request.content:  # the first scene's call fails
            return httpx.Response(500, text="boom")
        done = {"message": {"content": json.dumps(answer)}, "done": True, "done_reason": "stop"}
        return httpx.Response(200, text=json.dumps(done))

    monkeypatch.setattr(
        cli,
        "_client",
        lambda url, limit: httpx.Client(base_url=url, transport=httpx.MockTransport(handler)),
    )
    args = ["spike", "bible", "--inputs", str(tmp_path / "inputs"), "--out", str(tmp_path / "out")]
    assert cli.main([*args, "--model", "m:1"]) == 0
    out = json.loads((tmp_path / "out" / "bible.m_1.json").read_text(encoding="utf-8"))
    assert [e["label"] for e in out["entities"]] == ["a yard"]
    assert "e01_001: skipped, model_error" in capsys.readouterr().out
