import json
from pathlib import Path

import pytest
from fleet_worker.pass2 import config

REVIEW_COPY = Path(__file__).parents[2] / "review" / "src" / "fleet_review" / "pass2-config.json"


def test_defaults_hold_every_key_and_the_spec_caps():
    cfg = config.defaults()
    assert set(cfg) == set(config.CONFIG_KEYS)
    # ADR 0096: orientation brief 120 -> 160 and box full 200 -> 260; the 8B model's texts ran just over on ch1
    assert config.caps_of("orientation", cfg) == (160, 400)
    assert config.caps_of("box", cfg) == (120, 260)
    assert config.caps_of("silent", cfg) == (100, 200)
    assert config.caps_of("choice", cfg) == (120, 200)
    assert config.caps_of("card", cfg) == (150, 400)
    assert config.caps_of("recap", cfg) == (200, 600)
    assert (cfg["silent_min"], cfg["silent_shot_min"]) == (6.0, 2.0)
    assert (cfg["bible_label_cap"], cfg["bible_full_cap"]) == (40, 200)


def test_the_bible_prompt_states_the_character_caps_the_config_enforces():
    import re

    from fleet_worker.packaged import load_prompt, load_schema

    assert config.BIBLE_VERSION == "bible-sf5"
    cfg = config.defaults()
    nums = [
        int(n) for n in re.findall(r"under (\d+) characters", load_prompt(config.BIBLE_VERSION))
    ]
    assert nums == [cfg["bible_label_cap"], cfg["bible_full_cap"]]
    props = load_schema(config.BIBLE_VERSION)["properties"]
    assert (props["label"]["maxLength"], props["full"]["maxLength"]) == tuple(nums)
    assert config.BIBLE_VERSION in config.OPTIONS


def test_the_data_folders_file_overrides_only_its_keys(tmp_path):
    (tmp_path / "review").mkdir()
    (tmp_path / "review" / "pass2-config.json").write_text('{"snap_t": 1.5}', encoding="utf-8")
    cfg = config.load_config(tmp_path)
    assert cfg["snap_t"] == 1.5 and cfg["silent_min"] == 6.0


def test_an_unknown_key_is_refused_not_ignored(tmp_path):
    (tmp_path / "review").mkdir()
    (tmp_path / "review" / "pass2-config.json").write_text('{"silent_mn": 5}', encoding="utf-8")
    with pytest.raises(ValueError, match="unknown keys: silent_mn"):
        config.load_config(tmp_path)


def test_the_rooms_own_keys_in_the_shared_file_are_ignored(tmp_path):
    # final review I5: <data>/review/pass2-config.json is the room's file too; its v1 keys are not pass 2's
    (tmp_path / "review").mkdir()
    (tmp_path / "review" / "pass2-config.json").write_text(
        '{"summary_before_line1": true, "summary_brief_cap": 90, "snap_t": 1.5}', encoding="utf-8"
    )
    cfg = config.load_config(tmp_path)
    assert (
        cfg["snap_t"] == 1.5
        and "summary_before_line1" not in cfg
        and "summary_brief_cap" not in cfg
    )


def test_the_room_only_keys_are_exactly_the_rooms_keys_pass2_lacks():
    if not REVIEW_COPY.is_file():
        pytest.skip("the review package is not beside the worker (an sdist build)")
    room = json.loads(REVIEW_COPY.read_text(encoding="utf-8"))
    assert set(room) - set(config.CONFIG_KEYS) == set(config.ROOM_ONLY)


def test_the_rooms_copy_holds_every_pass2_key_with_the_same_value():
    if not REVIEW_COPY.is_file():
        pytest.skip("the review package is not beside the worker (an sdist build)")
    room = json.loads(REVIEW_COPY.read_text(encoding="utf-8"))
    mine = config.defaults()
    assert {k: room.get(k) for k in mine} == mine


def test_speech_rate_falls_back_to_the_provisional_rate():
    cfg = config.defaults()
    assert config.speech_cps(None, cfg) == 15.0
    assert config.speech_cps({"chars_per_s": 21.5}, cfg) == 21.5
    assert config.speech_cps({"chars_per_s": True}, cfg) == 15.0
