import pytest
from fleet_worker.packaged import load_prompt, load_schema
from fleet_worker.pass2 import config, run


@pytest.mark.parametrize("version", sorted(v for v in config.OPTIONS if v.startswith("pass2-")))
def test_every_pass2_version_has_a_prompt_and_an_answer_schema(version):
    # llm.ask sends load_schema(version) as Ollama's format: a version without one crashes on its first real call
    assert load_prompt(version) and load_schema(version)["required"] == ["entries"]


def test_a_window_answers_in_the_same_shape_as_a_single_call():
    assert load_schema(config.WINDOW_PROMPT) == load_schema(run.PROMPT)


def test_the_window_prompt_is_v4_plus_one_paragraph_about_earlier_entries():
    v4, v4w = load_prompt("pass2-v4"), load_prompt("pass2-v4w")
    assert "earlier_entries" in v4w and "earlier_entries" not in v4
    assert v4w.startswith(
        v4.split("Answer with JSON only")[0]
    )  # v4's text unchanged up to the answer format
    assert v4w.rstrip().endswith(v4.rstrip().split("\n\n")[-1])  # same answer format paragraph last


def test_the_window_prompt_has_v4s_options_and_v4_stays_the_single_call_prompt():
    assert config.OPTIONS[config.WINDOW_PROMPT] == config.OPTIONS["pass2-v5"]
    assert run.PROMPT == "pass2-v5" and config.WINDOW_PROMPT == "pass2-v5w"
    assert config.WINDOW_BUDGET == 10000


def test_v5_prompts_add_the_description_paragraph_and_v4_stays_as_it_was():
    for old, new in (("pass2-v4", "pass2-v5"), ("pass2-v4w", "pass2-v5w")):
        assert '"description"' in load_prompt(new) and "stays still" in load_prompt(new)
        assert '"description"' not in load_prompt(old)
    assert config.OPTIONS["pass2-v5w"] == config.OPTIONS["pass2-v4w"]
