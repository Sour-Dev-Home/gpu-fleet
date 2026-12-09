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
    assert config.OPTIONS[config.WINDOW_PROMPT] == config.OPTIONS["pass2-v4"]
    assert run.PROMPT == "pass2-v4" and config.WINDOW_PROMPT == "pass2-v4w"
    assert config.WINDOW_BUDGET == 10000
