import json

import httpx
import pytest
from fleet_worker.pass2 import bundle, cli, config


@pytest.fixture(autouse=True)
def _gate_passes(
    monkeypatch,
):  # these tests run whole chapters; the guard has its own tests (ADR 0134)
    monkeypatch.setattr(
        "fleet_worker.pass2.refscore.gate", lambda data, chapter, **_: (True, "passed")
    )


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
    answer = {
        "entries": [
            {
                "id": "orientation",
                "brief": "x" * (config.defaults()["orientation_brief_cap"] + 1),
                "full": "y",
            }
        ]
    }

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


def _run_fixture(tmp_path, **kw):
    from fleet_worker.pass2 import bundle, config
    from pass2_fixtures import make_chapter

    make_chapter(tmp_path / "data", tmp_path / "table", **kw)
    ch = bundle.load_chapter(tmp_path / "data", "ch1", tmp_path / "table")
    inp = bundle.build_scene(ch, tmp_path / "data", "ch1-s002", config.defaults(), 15.0)
    entries = []
    for e in inp.skeleton:
        a = {"id": e["id"], "brief": "A courier waits.", "full": "A courier in a red scarf waits."}
        if e["type"] in ("box", "silent"):
            a["importance"] = "detail"
        entries.append(a)
    return {"entries": entries}


def test_run_writes_pass2_json_and_one_log_line_and_prints_no_dialogue(
    tmp_path, monkeypatch, capsys
):
    from fleet_worker.packaged import load_model_lock

    ((name, digest),) = load_model_lock("pass2/models.lock").items()
    answer = _run_fixture(tmp_path)

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": name, "digest": "sha256:" + digest}]}
            )
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion", "vision"]})
        done = {"message": {"content": json.dumps(answer)}, "done": True, "done_reason": "stop"}
        return httpx.Response(200, text=json.dumps(done))

    monkeypatch.setattr(
        cli,
        "_client",
        lambda url, limit=900.0: httpx.Client(base_url=url, transport=httpx.MockTransport(handler)),
    )
    data = tmp_path / "data"
    argv = [
        "run",
        "--writer",
        "local",
        "--data",
        str(data),
        "--chapter",
        "ch1",
        "--table",
        str(tmp_path / "table"),
    ]
    assert cli.main(argv) == 0
    doc = json.loads((data / "ch1-s002" / "pass2.json").read_text(encoding="utf-8"))
    assert doc["model"] == name and doc["model_digest"] == digest
    lines = (data / "review" / "pass2-runs.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["status"] == "written"
    assert "Morning came late" not in capsys.readouterr().out


def test_a_leftover_scene_is_skipped_by_name_and_the_other_scenes_still_run(
    tmp_path, monkeypatch, capsys
):
    from fleet_worker.packaged import load_model_lock

    ((name, digest),) = load_model_lock("pass2/models.lock").items()
    answer = _run_fixture(tmp_path, leftover=True)

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": name, "digest": "sha256:" + digest}]}
            )
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion", "vision"]})
        done = {"message": {"content": json.dumps(answer)}, "done": True, "done_reason": "stop"}
        return httpx.Response(200, text=json.dumps(done))

    monkeypatch.setattr(
        cli,
        "_client",
        lambda url, limit=900.0: httpx.Client(base_url=url, transport=httpx.MockTransport(handler)),
    )
    data = tmp_path / "data"
    argv = [
        "run",
        "--writer",
        "local",
        "--data",
        str(data),
        "--chapter",
        "ch1",
        "--table",
        str(tmp_path / "table"),
    ]
    assert cli.main(argv) == 0
    assert (data / "ch1-s002" / "pass2.json").exists()
    assert "ch1-x001: skipped: a leftover scene" in capsys.readouterr().out
    rows = [
        json.loads(x)
        for x in (data / "review" / "pass2-runs.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert {(r["scene"], r["status"]) for r in rows} == {
        ("ch1-s002", "written"),
        ("ch1-x001", "skipped"),
    }


def test_run_asks_with_the_scenes_context_tier_and_logs_it(tmp_path, monkeypatch):
    from fleet_worker.packaged import load_model_lock

    ((name, digest),) = load_model_lock("pass2/models.lock").items()
    answer = _run_fixture(tmp_path)
    sent = []

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": name, "digest": "sha256:" + digest}]}
            )
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion", "vision"]})
        sent.append(json.loads(request.content)["options"]["num_ctx"])
        done = {"message": {"content": json.dumps(answer)}, "done": True, "done_reason": "stop"}
        return httpx.Response(200, text=json.dumps(done))

    monkeypatch.setattr(
        cli,
        "_client",
        lambda url, limit=900.0: httpx.Client(base_url=url, transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(bundle, "num_ctx_for", lambda version, payload, note="": 32768)
    data = tmp_path / "data"
    argv = [
        "run",
        "--writer",
        "local",
        "--data",
        str(data),
        "--chapter",
        "ch1",
        "--table",
        str(tmp_path / "table"),
    ]
    assert cli.main(argv) == 0
    assert sent == [32768]
    row = json.loads((data / "review" / "pass2-runs.jsonl").read_text(encoding="utf-8"))
    assert row["num_ctx"] == 32768


def test_run_refuses_a_remote_model_host_without_the_flag(tmp_path, capsys):
    argv = ["run", "--writer", "local", "--data", str(tmp_path), "--chapter", "c", "--table", str(tmp_path),
            "--ollama-url", "http://example.com:11434"]  # fmt: skip
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    assert e.value.code == 2
    assert "not a loopback or private-network host" in capsys.readouterr().err


def test_a_skipped_scene_is_logged_with_status_skipped(tmp_path, monkeypatch, capsys):
    from fleet_worker.packaged import load_model_lock

    ((name, digest),) = load_model_lock("pass2/models.lock").items()
    _run_fixture(tmp_path)

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": name, "digest": "sha256:" + digest}]}
            )
        return httpx.Response(200, json={"capabilities": ["completion", "vision"]})

    monkeypatch.setattr(
        cli,
        "_client",
        lambda url, limit=900.0: httpx.Client(base_url=url, transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(bundle, "build_scene", lambda *a, **k: bundle.Skip("ch1-s002", "no shots"))
    argv = [
        "run",
        "--data",
        str(tmp_path / "data"),
        "--chapter",
        "ch1",
        "--table",
        str(tmp_path / "table"),
    ]
    assert cli.main(argv) == 0
    lines = (
        (tmp_path / "data" / "review" / "pass2-runs.jsonl").read_text(encoding="utf-8").splitlines()
    )
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["status"] == "skipped" and row["scene"] == "ch1-s002" and row["first_codes"] == []
    assert "no shots" not in lines[0]


def test_a_failed_tmp_write_leaves_no_tmp_and_the_old_file(tmp_path, monkeypatch):
    from pathlib import Path

    from fleet_worker.pass2 import run

    out = tmp_path / "pass2.json"
    out.write_text("old", encoding="utf-8")
    real = Path.write_text

    def partial(self, *a, **k):
        real(self, "half", encoding="utf-8")
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", partial)
    with pytest.raises(OSError):
        run._write_atomic(out, {"a": 1})
    monkeypatch.undo()
    assert out.read_text(encoding="utf-8") == "old" and not list(tmp_path.glob("*.tmp"))
