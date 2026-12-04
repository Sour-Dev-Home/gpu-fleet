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
    key = json.loads((tmp_path / "sheet" / "spike-key.json").read_text(encoding="utf-8"))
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
        lambda url: httpx.Client(base_url=url, transport=httpx.MockTransport(handler)),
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
