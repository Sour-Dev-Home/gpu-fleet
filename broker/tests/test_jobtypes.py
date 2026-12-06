"""The job-type contract (ADR 0069, spec section 5): a generic manifest (id, file, sha256 in any order; other
columns ignored), record and result layout, with pass 1 as a preset that keeps manifest.tsv, pass1-jobs.json and
pass1/<shot>-<piece>.json byte for byte. A test-only type "toy" proves a new type needs no type-specific code."""

import json
from pathlib import Path

import pytest
from fleet_broker import addressing, enqueue, results
from fleet_broker.jobtypes import PASS1, layout_for
from fleet_broker.manifest import parse_manifest
from test_enqueue_manifest import BODIES, GOLDEN, MODEL, VERSION, Reading, sha
from test_enqueue_transport import _setup
from test_results import FakeS3

TOY_FILES = {"a": b"invented toy input a", "b-2": b"invented toy input b"}


def toy_scene(root: Path, header: str = "note\tfile\tid\tsha256") -> Path:
    """ch1-s007 with a toy manifest: columns out of order and an extra one the transport ignores."""
    d = root / "ch1-s007"
    (d / "in").mkdir(parents=True)
    rows = []
    for item_id, body in TOY_FILES.items():
        (d / "in" / f"{item_id}.bin").write_bytes(body)
        rows.append(f"invented note\tin/{item_id}.bin\t{item_id}\t{sha(body)}")
    text = header + "\n" + "\n".join(rows) + "\n"
    (d / "toy.manifest.tsv").write_text(text, encoding="utf-8")
    return d


def test_layout_names_for_pass1_and_a_new_type():
    assert (PASS1.manifest, PASS1.record, PASS1.results) == (
        "manifest.tsv",
        "pass1-jobs.json",
        "pass1",
    )
    toy = layout_for("toy")
    assert (toy.manifest, toy.record, toy.results) == ("toy.manifest.tsv", "toy-jobs.json", "toy")
    assert layout_for("pass1") is PASS1


@pytest.mark.parametrize("name", ["", "Toy", "1toy", "to-y", "t" * 33, "shots", "review"])
def test_a_bad_type_name_is_refused(name):
    with pytest.raises(ValueError):
        layout_for(name)


def test_the_pass1_preset_reads_todays_manifest_with_shot_piece_ids():
    items = PASS1.read(GOLDEN)
    assert [i.id for i in items] == ["001-1", "002-1", "002-2"]
    assert [i.key for i in items] == [
        {"shot": 1, "piece": 1},
        {"shot": 2, "piece": 1},
        {"shot": 2, "piece": 2},
    ]
    assert [i.sha256 for i in items] == [r.sha256 for r in parse_manifest(GOLDEN)]


def test_a_generic_manifest_has_its_columns_in_any_order_and_extra_ones_ignored(tmp_path):
    d = toy_scene(tmp_path)
    items = layout_for("toy").read(d / "toy.manifest.tsv")
    assert [(i.id, i.path, i.sha256, i.key) for i in items] == [
        ("a", d / "in" / "a.bin", sha(TOY_FILES["a"]), {"id": "a"}),
        ("b-2", d / "in" / "b-2.bin", sha(TOY_FILES["b-2"]), {"id": "b-2"}),
    ]


@pytest.mark.parametrize(
    ("header", "rows", "word"),
    [
        ("file\tsha256", f"in/a.bin\t{'a' * 64}", "missing: id"),
        ("id\tsha256", f"a\t{'a' * 64}", "missing: file"),
        ("id\tfile", "a\tin/a.bin", "missing: sha256"),
        ("id\tfile\tsha256", f"a\tin/a.bin\t{'a' * 64}\na\tin/b.bin\t{'b' * 64}", "repeated"),
        ("id\tfile\tsha256", f"../a\tin/a.bin\t{'a' * 64}", "safe as a file name"),
        ("id\tfile\tsha256", f"A\tin/a.bin\t{'a' * 64}", "safe as a file name"),
        ("id\tfile\tsha256", f"a\t../outside.bin\t{'a' * 64}", "inside the scene folder"),
        ("id\tfile\tsha256", f"a\t/abs.bin\t{'a' * 64}", "inside the scene folder"),
        ("id\tfile\tsha256", "a\tin/a.bin\tnot-hex", "64 lowercase hex"),
        ("id\tfile\tsha256", "a\tin/a.bin", "fields"),
        ("id\tfile\tsha256", "", "no rows"),
    ],
)
def test_a_bad_generic_manifest_is_a_clear_error(tmp_path, header, rows, word):
    path = tmp_path / "toy.manifest.tsv"
    path.write_text(header + "\n" + rows + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=word):
        layout_for("toy").read(path)


def test_the_pass1_record_is_byte_for_byte_what_it_was(monkeypatch, tmp_path):
    d = tmp_path / "ch1-s007"
    (d / "shots").mkdir(parents=True)
    (d / "manifest.tsv").write_text(GOLDEN.read_text(encoding="utf-8"), encoding="utf-8")
    for b in BODIES:
        (d / "shots" / f"{sha(b)}.mp4").write_bytes(b)
    env = _setup(monkeypatch, Reading([]))
    args = [
        "--manifest", str(d / "manifest.tsv"), "--model", MODEL, "--prompt-version", VERSION,
        "--data-class", "footage", "--upload-inputs", "b", "--batch", "a",
    ]  # fmt: skip
    assert enqueue.main(args, env=env) == 0
    rows = [(1, 1, BODIES[0]), (2, 1, BODIES[1]), (2, 2, BODIES[2])]
    expected = {
        "scene": "ch1-s007",
        "jobs": [
            {
                "shot": s,
                "piece": p,
                "job_id": f"a-{enqueue._id_hash(sha(b), MODEL, VERSION)}",
                "input_sha256": sha(b),
                "model": MODEL,
                "prompt_version": VERSION,
                "data_class": "footage",
                "result_key": addressing.result_key(sha(b), MODEL, VERSION),
            }
            for s, p, b in rows
        ],
    }
    assert (d / "pass1-jobs.json").read_bytes() == (json.dumps(expected, indent=1) + "\n").encode()


def test_a_new_type_enqueues_and_fetches_with_its_own_names(monkeypatch, tmp_path, capsys):
    d = toy_scene(tmp_path)
    fake = Reading([])
    env = _setup(monkeypatch, fake)
    args = [
        "--manifest", str(d / "toy.manifest.tsv"), "--job-type", "toy", "--model", MODEL,
        "--prompt-version", "toy-v1", "--data-class", "open", "--upload-inputs", "b", "--batch", "t",
    ]  # fmt: skip
    assert enqueue.main(args, env=env) == 0
    record = json.loads((d / "toy-jobs.json").read_text(encoding="utf-8"))["jobs"]
    assert [e["id"] for e in record] == ["a", "b-2"]
    assert all("shot" not in j for j in fake.posted)
    assert {j["scene"] for j in fake.posted} == {"ch1-s007"}
    assert not (d / "pass1-jobs.json").exists()
    first = record[0]
    objects = {
        f"results/open/{first['result_key']}": json.dumps(
            {"input_sha256": first["input_sha256"], "model": MODEL, "prompt_version": "toy-v1"}
        ).encode()
    }
    (d / "toy").mkdir()
    (d / "toy" / "gone.json").write_bytes(b"{}")  # an id the manifest no longer has
    monkeypatch.setattr(results, "_s3_client", lambda: FakeS3(objects))
    argv = [
        "fetch",
        "--data",
        str(tmp_path),
        "--chapter",
        "ch1",
        "--bucket",
        "b",
        "--job-type",
        "toy",
    ]
    assert results.main(argv, env={}) == 0
    assert (d / "toy" / "a.json").is_file() and not (d / "toy" / "b-2.json").exists()
    assert not (d / "toy" / "gone.json").exists() and not (d / "pass1").exists()
    assert "ch1-s007: 1 done, 1 pending, 0 mismatched" in capsys.readouterr().out


def test_job_type_goes_with_manifest(monkeypatch):
    env = _setup(monkeypatch, Reading([]))
    args = ["--demo", "1", "--data-class", "open", "--job-type", "toy"]
    assert enqueue.main(args, env=env) == 2


def test_fetch_refuses_a_scene_of_another_chapter(tmp_path, capsys):
    argv = [
        "fetch",
        "--data",
        str(tmp_path),
        "--chapter",
        "ch1",
        "--bucket",
        "b",
        "--scene",
        "ch2-s001",
    ]
    assert results.main(argv, env={}) == 2
    assert "--scene" in capsys.readouterr().err


def test_enqueue_refuses_an_unknown_job_type_name(monkeypatch, tmp_path, capsys):
    d = toy_scene(tmp_path)
    env = _setup(monkeypatch, Reading([]))
    args = [
        "--manifest", str(d / "toy.manifest.tsv"), "--job-type", "Bad-Type", "--model", MODEL,
        "--prompt-version", "toy-v1", "--data-class", "open", "--upload-inputs", "b",
    ]  # fmt: skip
    assert enqueue.main(args, env=env) == 2
    err = capsys.readouterr().err
    assert "fleet-enqueue:" in err and "a job type is lowercase" in err
    assert not (d / "Bad-Type-jobs.json").exists()


def test_enqueue_refuses_a_malformed_manifest_row_before_any_job(monkeypatch, tmp_path, capsys):
    d = toy_scene(tmp_path)
    text = (d / "toy.manifest.tsv").read_text(encoding="utf-8")
    (d / "toy.manifest.tsv").write_text(text + "invented note\tin/x.bin\n", encoding="utf-8")
    fake = Reading([])
    env = _setup(monkeypatch, fake)
    args = [
        "--manifest", str(d / "toy.manifest.tsv"), "--job-type", "toy", "--model", MODEL,
        "--prompt-version", "toy-v1", "--data-class", "open", "--upload-inputs", "b",
    ]  # fmt: skip
    assert enqueue.main(args, env=env) == 2
    err = capsys.readouterr().err
    assert "fleet-enqueue: toy.manifest.tsv line 4 has 2 fields, not 4" in err
    assert fake.posted == [] and not (d / "toy-jobs.json").exists()


def test_the_toy_result_is_written_byte_for_byte_under_its_id(monkeypatch, tmp_path):
    d = toy_scene(tmp_path)
    env = _setup(monkeypatch, Reading([]))
    args = [
        "--manifest", str(d / "toy.manifest.tsv"), "--job-type", "toy", "--model", MODEL,
        "--prompt-version", "toy-v1", "--data-class", "open", "--upload-inputs", "b", "--batch", "t",
    ]  # fmt: skip
    assert enqueue.main(args, env=env) == 0
    entry = json.loads((d / "toy-jobs.json").read_text(encoding="utf-8"))["jobs"][1]
    assert entry["id"] == "b-2"
    assert entry["result_key"] == addressing.result_key(sha(TOY_FILES["b-2"]), MODEL, "toy-v1")
    stored = (
        b'{ "input_sha256": "%s", "model": "%s", "prompt_version": "toy-v1", "x": [1,  2] }\n'
        % (entry["input_sha256"].encode(), MODEL.encode())
    )  # odd spacing: a re-serialised copy would differ
    monkeypatch.setattr(
        results, "_s3_client", lambda: FakeS3({f"results/open/{entry['result_key']}": stored})
    )
    argv = [
        "fetch",
        "--data",
        str(tmp_path),
        "--chapter",
        "ch1",
        "--bucket",
        "b",
        "--job-type",
        "toy",
    ]
    assert results.main(argv, env={}) == 0
    assert (d / "toy" / "b-2.json").read_bytes() == stored
    assert not (d / "toy" / "a.json").exists()
