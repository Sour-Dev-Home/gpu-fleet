from fleet_worker.packaged import load_prompt
from fleet_worker.pass2 import config, run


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
