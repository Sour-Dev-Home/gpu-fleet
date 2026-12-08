"""Job inputs cached by sha256 (ADR 0094 amendment): a machine taking several chunks of one scene downloads its
archive once. Every reuse is hash-checked; the least recently used go first past the cap."""

import hashlib
import os

import pytest
from fleet_worker.loop import InputMismatch
from fleet_worker.render.input_cache import DEFAULT_MAX_BYTES, InputCache, max_bytes_from_env

DATA = b"a packed scene"
SHA = hashlib.sha256(DATA).hexdigest()


class Source:
    def __init__(self, data: bytes = DATA) -> None:
        self.data, self.calls = data, 0

    def __call__(self, dest) -> None:
        self.calls += 1
        dest.write_bytes(self.data)


def test_a_second_job_with_the_same_input_does_not_download_again(tmp_path):
    cache, src = InputCache(tmp_path), Source()
    first, second = cache.get(SHA, src), cache.get(SHA, src)
    assert first == second and first.read_bytes() == DATA
    assert src.calls == 1


def test_a_corrupted_entry_is_downloaded_again(tmp_path):
    cache, src = InputCache(tmp_path), Source()
    cache.get(SHA, src).write_bytes(b"bit rot")
    assert cache.get(SHA, src).read_bytes() == DATA
    assert src.calls == 2


def test_bytes_that_do_not_match_are_never_cached(tmp_path):
    with pytest.raises(InputMismatch):
        InputCache(tmp_path).get(SHA, Source(b"something else"))
    assert list(tmp_path.iterdir()) == []


def test_a_failed_download_leaves_no_partial_file(tmp_path):
    def broken(dest):
        dest.write_bytes(b"half")
        raise OSError("cut")

    with pytest.raises(OSError):
        InputCache(tmp_path).get(SHA, broken)
    assert list(tmp_path.iterdir()) == []


def test_the_least_recently_used_inputs_go_first_past_the_cap(tmp_path):
    blobs = [bytes([i]) * 10 for i in range(3)]
    shas = [hashlib.sha256(b).hexdigest() for b in blobs]
    cache = InputCache(tmp_path, max_bytes=25)
    cache.get(shas[0], Source(blobs[0]))
    os.utime(tmp_path / shas[0], (1, 1))
    cache.get(shas[1], Source(blobs[1]))
    os.utime(tmp_path / shas[1], (2, 2))
    cache.get(shas[0], Source(blobs[0]))  # a hit: now the most recently used
    cache.get(shas[2], Source(blobs[2]))  # 30 bytes > 25: the oldest, shas[1], goes
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([shas[0], shas[2]])


def test_the_input_just_fetched_stays_even_over_the_cap(tmp_path):
    assert InputCache(tmp_path, max_bytes=1).get(SHA, Source()).is_file()


@pytest.mark.parametrize("name", ["../x", "A" * 64, "a" * 63])
def test_only_a_sha256_names_an_entry(tmp_path, name):
    with pytest.raises(ValueError):
        InputCache(tmp_path).get(name, Source())


def test_the_cap_comes_from_fleet_input_cache_gb():
    assert max_bytes_from_env({}) == DEFAULT_MAX_BYTES == 5 * 1024**3
    assert max_bytes_from_env({"FLEET_INPUT_CACHE_GB": "2"}) == 2 * 1024**3
    for bad in ("0", "-1", "1.5", "x"):
        with pytest.raises(SystemExit, match="FLEET_INPUT_CACHE_GB"):
            max_bytes_from_env({"FLEET_INPUT_CACHE_GB": bad})
