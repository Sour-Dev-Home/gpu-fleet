import json
import subprocess

import pytest
import test_pass1
from fleet_worker import describe

shot = test_pass1.shot  # a fixture: a 5 s test clip

PROSE = "A figure in a red coat runs toward the camera, then stops and raises a hand."


def stream(reads, text=PROSE, subtype="success", is_error=False, failed=(), sub=()):
    """failed: frame names whose Read came back as an error; sub: frame names a subagent read."""
    lines = [{"type": "system", "subtype": "init"}]
    for parent, names in ((None, reads), ("toolu_sub", sub)):
        calls = [
            {"type": "tool_use", "id": f"{parent}-{n}", "name": "Read",
             "input": {"file_path": f"/tmp/x/{n}"}}
            for n in names
        ]  # fmt: skip
        if not calls:
            continue
        lines.append(
            {"type": "assistant", "message": {"content": calls}, "parent_tool_use_id": parent}
        )
        results = [
            {"type": "tool_result", "tool_use_id": c["id"], "is_error": c["id"].split("-", 1)[1] in failed}
            for c in calls
        ]  # fmt: skip
        lines.append(
            {"type": "user", "message": {"content": results}, "parent_tool_use_id": parent}
        )
    lines.append(
        {
            "type": "result",
            "subtype": subtype,
            "is_error": is_error,
            "result": text,
            "usage": {"input_tokens": 4, "output_tokens": 300},
        }
    )
    return "\n".join(json.dumps(x) for x in lines)


def fake(answers):
    calls = []

    def run(cmd, *, cwd, input, capture_output, text, timeout, check, **kw):
        calls.append({"cmd": cmd, "cwd": cwd, "input": input, **kw})
        names = sorted(p.name for p in __import__("pathlib").Path(cwd).iterdir())
        out = answers.pop(0)(names)
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    return run, calls


def test_a_piece_whose_every_frame_was_read_gets_its_description(shot):
    run, calls = fake([lambda names: stream(names)])
    doc = describe.describe_piece(shot, "ab" * 32, run=run)
    assert (
        doc["text"] == PROSE
        and doc["version"] == "describe-v1"
        and doc["input_sha256"] == "ab" * 32
    )
    assert doc["frame_times"] == sorted(doc["frame_times"]) and len(doc["frame_times"]) >= 2
    cmd = calls[0]["cmd"]
    assert (
        cmd[:2] == ["claude", "-p"]
        and "--model" in cmd
        and cmd[cmd.index("--model") + 1] == "sonnet"
    )
    assert cmd[cmd.index("--allowedTools") + 1] == "Read" and "--strict-mcp-config" in cmd
    assert "Bash" in cmd[cmd.index("--disallowedTools") + 1]


def test_skipped_frames_retry_once_then_fail_without_a_description(shot):
    run, calls = fake([lambda n: stream(n[:2]), lambda n: stream(n[:2])])
    with pytest.raises(describe.Unread) as e:
        describe.describe_piece(shot, "ab" * 32, run=run)
    assert len(calls) == 2 and "2 of" in str(e.value) and "red coat" not in str(e.value)


def test_skipped_frames_then_a_full_read_succeeds(shot):
    run, calls = fake([lambda n: stream(n[:1]), lambda n: stream(n)])
    got = describe.describe_piece(shot, "ab" * 32, run=run)
    assert got["text"] == PROSE and len(calls) == 2
    assert got["usage"] == {"input_tokens": 8, "output_tokens": 600}  # both calls were paid for


@pytest.mark.parametrize("text", ["You've hit your session limit", "You've hit your weekly limit"])
def test_a_usage_limit_raises_limit(shot, text):
    run, _ = fake([lambda n: stream(n, text=text, subtype="error_during_execution", is_error=True)])
    with pytest.raises(describe.Limit):
        describe.describe_piece(shot, "ab" * 32, run=run)


@pytest.mark.parametrize("text", ["   ", "he raises his hand and " * 40])
def test_an_empty_or_looping_answer_is_refused(shot, text):
    run, _ = fake([lambda n: stream(n, text=text), lambda n: stream(n, text=text)])
    with pytest.raises(describe.BadAnswer):
        describe.describe_piece(shot, "ab" * 32, run=run)


def test_the_call_folder_holds_only_the_frames(shot):
    seen = {}

    def answer(names):
        seen["names"] = names
        return stream(names)

    run, _ = fake([answer])
    describe.describe_piece(shot, "ab" * 32, run=run)
    assert seen["names"] and all(n.endswith(".jpg") and n.startswith("f") for n in seen["names"])


def test_the_cli_skips_finished_pieces_and_stops_on_a_limit(tmp_path, shot, monkeypatch):
    from fleet_worker import describe_cli

    scene = tmp_path / "ch1-s001"
    (scene / "shots").mkdir(parents=True)
    rows = ["shot\tpiece\tstart\tlength\tfile\tsha256"]
    for k in (1, 2, 3):
        (scene / "shots" / f"{k}.mp4").write_bytes(shot.read_bytes())
        rows.append(f"{k:03d}\t1\t0\t5\tshots/{k}.mp4\t{k:064d}")
    (scene / "manifest.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    (scene / "describe").mkdir()
    (scene / "describe" / "001-1.json").write_text(
        json.dumps({"version": "describe-v1", "input_sha256": f"{1:064d}", "text": "x"}),
        encoding="utf-8",
    )
    done = []

    def piece(clip, sha, run=None):
        if sha == f"{3:064d}":
            raise describe.Limit("session limit")
        done.append(sha)
        return {"version": "describe-v1", "input_sha256": sha, "text": "y", "frame_times": [0.2]}

    monkeypatch.setattr(describe, "describe_piece", piece)
    rc = describe_cli.main(["--data", str(tmp_path), "--scene", "ch1-s001"])
    assert rc == 3 and done == [f"{2:064d}"]
    assert (scene / "describe" / "002-1.json").is_file() and not (
        scene / "describe" / "003-1.json"
    ).exists()


def test_looped_flags_exactly_four_repeats_of_a_five_word_run():
    four = " ".join(["a b c d e"] * 4)
    three = " ".join(["a b c d e"] * 3) + " x y z"
    assert describe.looped(four) and not describe.looped(three)


def test_an_over_long_answer_is_refused(shot):
    text = " ".join(f"w{i}" for i in range(2000))  # no repeats, over MAX_CHARS
    assert len(text) > describe.MAX_CHARS and not describe.looped(text)
    run, _ = fake([lambda n: stream(n, text=text), lambda n: stream(n, text=text)])
    with pytest.raises(describe.BadAnswer):
        describe.describe_piece(shot, "ab" * 32, run=run)


def test_a_timeout_is_a_failed_piece_not_a_crash(shot):
    def run(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 600)

    with pytest.raises(describe.DescribeError) as e:
        describe.describe_piece(shot, "ab" * 32, run=run)
    assert not isinstance(e.value, describe.Limit)


def test_a_limit_in_a_normal_result_stops_without_a_retry(shot):
    text = "Claude AI usage limit reached|1760000000"
    run, calls = fake([lambda n: stream([], text=text), lambda n: stream(n)])
    with pytest.raises(describe.Limit):
        describe.describe_piece(shot, "ab" * 32, run=run)
    assert len(calls) == 1


def test_a_limit_on_stderr_without_a_result_raises_limit(shot):
    def run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="You've hit your weekly limit")

    with pytest.raises(describe.Limit):
        describe.describe_piece(shot, "ab" * 32, run=run)


def test_a_context_limit_error_is_not_the_usage_limit(shot):
    run, _ = fake([lambda n: stream(n, text="context limit exceeded", is_error=True)])
    with pytest.raises(describe.BadAnswer) as e:
        describe.describe_piece(shot, "ab" * 32, run=run)
    assert not isinstance(e.value, describe.Limit)


def test_a_description_that_mentions_a_limit_is_written(shot):
    text = "A sign reads speed limit as a car passes."
    run, _ = fake([lambda n: stream(n, text=text)])
    assert describe.describe_piece(shot, "ab" * 32, run=run)["text"] == text


def test_utf8_output_is_decoded_as_utf8_whatever_the_locale(shot):
    import sys

    quote = "”"  # E2 80 9D: 0x9D is undefined in cp1252
    text = f"A sign reads {quote}stop{quote} as a car passes."

    def run(cmd, **kw):
        names = sorted(p.name for p in __import__("pathlib").Path(kw["cwd"]).iterdir())
        data = json.dumps  # raw non-ASCII, as Claude's stream has it
        lines = [
            {"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
                {"type": "tool_use", "id": f"t{i}", "name": "Read", "input": {"file_path": n}}
                for i, n in enumerate(names)]}},
            {"type": "user", "parent_tool_use_id": None, "message": {"content": [
                {"type": "tool_result", "tool_use_id": f"t{i}", "is_error": False}
                for i in range(len(names))]}},
            {"type": "result", "subtype": "success", "is_error": False, "result": text},
        ]  # fmt: skip
        raw = "\n".join(data(x, ensure_ascii=False) for x in lines).encode("utf-8")
        kw.setdefault("encoding", "cp1252")  # what a Windows locale would use
        kw.pop("check", None)
        return subprocess.run(
            [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({raw!r})"],
            check=False,
            **kw,
        )

    assert describe.describe_piece(shot, "ab" * 32, run=run)["text"] == text


def test_a_read_that_came_back_as_an_error_does_not_count(shot):
    run, _ = fake([lambda n: stream(n, failed=n[:1]), lambda n: stream(n, failed=n[:1])])
    with pytest.raises(describe.Unread):
        describe.describe_piece(shot, "ab" * 32, run=run)


def test_a_subagents_reads_do_not_count(shot):
    run, _ = fake([lambda n: stream(n[:2], sub=n[2:]), lambda n: stream(n[:2], sub=n[2:])])
    with pytest.raises(describe.Unread):
        describe.describe_piece(shot, "ab" * 32, run=run)


def test_the_call_cannot_start_subagents_or_search():
    from fleet_worker.describe import _ARGS

    off = _ARGS[_ARGS.index("--disallowedTools") + 1].split(",")
    assert {"Task", "Agent", "Glob", "Grep", "NotebookEdit"} <= set(off)


def test_the_call_gets_no_metered_key_or_admin_token(shot, monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "FLEET_ADMIN_TOKEN"):
        monkeypatch.setenv(k, "secret")
    monkeypatch.setenv("PATH_KEPT", "1")
    run, calls = fake([lambda n: stream(n)])
    describe.describe_piece(shot, "ab" * 32, run=run)
    env = calls[0]["env"]
    assert env["PATH_KEPT"] == "1"
    assert not {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "FLEET_ADMIN_TOKEN"} & set(env)


def test_a_non_success_result_is_not_a_description(shot):
    run, _ = fake([lambda n: stream(n, subtype="error_max_turns")] * 2)
    with pytest.raises(describe.BadAnswer):
        describe.describe_piece(shot, "ab" * 32, run=run)


def test_the_prompt_sent_is_describe_v1_with_the_frame_names_filled(shot):
    from fleet_worker.packaged import load_prompt

    run, calls = fake([lambda n: stream(n)])
    describe.describe_piece(shot, "ab" * 32, run=run)
    sent = calls[0]["input"]
    names = __import__("re").findall(r"f\d+_t[\d.]+\.jpg", sent)  # in order of appearance
    assert names and all(n in sent for n in names)
    assert "{files}" not in sent and "# describe-v1" not in sent
    assert sent == load_prompt("describe-v1").replace("{files}", " ".join(names))


def _scene(tmp_path, shot, clips):
    scene = tmp_path / "ch1-s001"
    (scene / "shots").mkdir(parents=True)
    rows = ["shot\tpiece\tstart\tlength\tfile\tsha256"]
    for k, data in enumerate(clips, 1):
        (scene / "shots" / f"{k}.mp4").write_bytes(data)
        rows.append(f"{k:03d}\t1\t0\t5\tshots/{k}.mp4\t{k:064d}")
    (scene / "manifest.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return scene


def test_a_corrupt_clip_is_a_failed_piece_and_the_run_continues(
    tmp_path, shot, monkeypatch, capsys
):
    from fleet_worker import describe_cli

    scene = _scene(tmp_path, shot, [b"not a video", shot.read_bytes()])
    real = describe.describe_piece

    def piece(clip, sha, run=None):
        if sha == f"{2:064d}":
            return {
                "version": "describe-v1",
                "input_sha256": sha,
                "text": "y",
                "frame_times": [0.2],
            }
        return real(clip, sha)  # the corrupt clip fails inside ffprobe, before any claude call

    monkeypatch.setattr(describe, "describe_piece", piece)
    rc = describe_cli.main(["--data", str(tmp_path), "--scene", "ch1-s001"])
    out = capsys.readouterr().out
    assert rc == 1 and (scene / "describe" / "002-1.json").is_file()
    assert not (scene / "describe" / "001-1.json").exists()
    assert out.strip().splitlines()[-1] == "1 of 2 pieces failed"


def test_a_clean_run_ends_with_a_count_line(tmp_path, shot, monkeypatch, capsys):
    from fleet_worker import describe_cli

    _scene(tmp_path, shot, [shot.read_bytes()])
    monkeypatch.setattr(
        describe,
        "describe_piece",
        lambda clip, sha, run=None: {"version": "describe-v1", "input_sha256": sha, "text": "y"},
    )
    assert describe_cli.main(["--data", str(tmp_path), "--scene", "ch1-s001"]) == 0
    assert capsys.readouterr().out.strip().splitlines()[-1] == "1 of 1 pieces done"


def test_each_finished_piece_is_reported_when_asked(tmp_path, shot, monkeypatch, capsys):
    from fleet_worker import describe_cli

    _scene(tmp_path, shot, [shot.read_bytes()])
    monkeypatch.setattr(
        describe,
        "describe_piece",
        lambda clip, sha, run=None: {"version": "describe-v1", "input_sha256": sha, "text": "y"},
    )
    monkeypatch.setenv("FLEET_PROGRESS", "1")
    argv = ["--data", str(tmp_path), "--scene", "ch1-s001"]
    line = '::progress {"step": "describe", "done": 1, "total": 1, "item": "001-1"}'
    assert describe_cli.main(argv) == 0
    assert capsys.readouterr().out.splitlines().count(line) == 1
    assert describe_cli.main(argv) == 0  # a resumed run counts the pieces it already has
    assert capsys.readouterr().out.splitlines().count(line) == 1
