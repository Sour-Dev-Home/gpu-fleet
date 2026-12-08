"""The render chunk context (render-chunk-v1, ADR 0094): what one blender-v1 job renders."""

import json

import pytest
from fleet_worker.render.chunk import (
    MAX_FRAMES,
    BadChunk,
    Chunk,
    check_scene_name,
    encode_chunk,
    parse_chunk,
    split_frames,
)  # fmt: skip


def raw(**over) -> bytes:
    doc = {"schema": "render-chunk-v1", "start": 1, "end": 10, "blend": "scene.blend"} | over
    return json.dumps({k: v for k, v in doc.items() if v is not ...}).encode()


def test_a_valid_context_parses():
    assert parse_chunk(raw()) == Chunk(1, 10, "scene.blend")
    assert parse_chunk(raw(scene="Overlay")) == Chunk(1, 10, "scene.blend", "Overlay")


def test_encoding_is_canonical_so_one_range_has_one_hash():
    assert encode_chunk(Chunk(1, 10, "scene.blend")) == (
        b'{"blend":"scene.blend","end":10,"schema":"render-chunk-v1","start":1}'
    )
    assert encode_chunk(Chunk(1, 10, "scene.blend", "Overlay")) == (
        b'{"blend":"scene.blend","end":10,"scene":"Overlay","schema":"render-chunk-v1","start":1}'
    )
    for c in (Chunk(5, 9, "a/b.blend"), Chunk(0, 0, "x.blend", "S 1")):
        assert parse_chunk(encode_chunk(c)) == c


@pytest.mark.parametrize(
    "over",
    [
        {"start": -1}, {"start": 11}, {"end": 1 + MAX_FRAMES}, {"start": True}, {"end": "10"},
        {"start": 99_999, "end": 100_000}, {"schema": "render-chunk-v2"}, {"extra": 1}, {"blend": ...},
    ],
)  # fmt: skip
def test_bad_ranges_and_fields_are_refused(over):
    with pytest.raises(BadChunk):
        parse_chunk(raw(**over))


@pytest.mark.parametrize(
    "blend",
    [
        "../x.blend",
        "/abs.blend",
        "C:/x.blend",
        "a\\b.blend",
        "scene.txt",
        "",
        "a//b.blend",
        "./x.blend",
    ],
)
def test_a_blend_path_outside_the_archive_is_refused(blend):
    with pytest.raises(BadChunk):
        parse_chunk(raw(blend=blend))


@pytest.mark.parametrize("scene", ["", "-P evil.py", "a/b", "a\\b", "x" * 64, "tab\there", 3])
def test_a_scene_that_is_not_a_plain_name_is_refused(scene):
    with pytest.raises(BadChunk):
        parse_chunk(raw(scene=scene))
    with pytest.raises(BadChunk):
        check_scene_name(scene)


def test_not_json_is_refused():
    with pytest.raises(BadChunk):
        parse_chunk(b"\xff")


def test_frames_split_into_chunks():
    assert split_frames(1, 25, 10) == [(1, 10), (11, 20), (21, 25)]
    assert split_frames(5, 5, 10) == [(5, 5)]


@pytest.mark.parametrize("args", [(10, 1, 5), (1, 10, 0), (1, 10, MAX_FRAMES + 1), (-1, 5, 2)])
def test_bad_splits_are_refused(args):
    with pytest.raises(ValueError):
        split_frames(*args)
