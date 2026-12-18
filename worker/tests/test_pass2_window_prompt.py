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
    assert config.OPTIONS[config.WINDOW_PROMPT] == config.OPTIONS["pass2-v8"]
    assert run.PROMPT == "pass2-v8" and config.WINDOW_PROMPT == "pass2-v8w"
    assert config.WINDOW_BUDGET == 10000


def test_v5_prompts_add_the_description_paragraph_and_v4_stays_as_it_was():
    for old, new in (("pass2-v4", "pass2-v5"), ("pass2-v4w", "pass2-v5w")):
        assert '"description"' in load_prompt(new) and "stays still" in load_prompt(new)
        assert '"description"' not in load_prompt(old)
    assert config.OPTIONS["pass2-v5w"] == config.OPTIONS["pass2-v4w"]


def test_v6_prompts_add_the_what_happens_paragraph_and_v5_stays_as_it_was():
    for old, new in (("pass2-v5", "pass2-v6"), ("pass2-v5w", "pass2-v6w")):
        assert '"what_happens"' in load_prompt(new) and "their words are not shown" in load_prompt(
            new
        )
        assert '"what_happens"' not in load_prompt(old)
        # v5's text is unchanged except the header, and v6 adds only that paragraph (and its own header)
        body = lambda t: t.split("\n", 2)[2]
        paragraph = (
            load_prompt(new)
            .split('Each entry tied to shots also has "what_happens"')[1]
            .split("\n\n")[0]
        )
        assert body(load_prompt(new)).replace(
            '\n\nEach entry tied to shots also has "what_happens"' + paragraph, ""
        ) == body(load_prompt(old))
    assert config.OPTIONS["pass2-v6"] == config.OPTIONS["pass2-v5"]
    assert config.OPTIONS["pass2-v6w"] == config.OPTIONS["pass2-v5w"]
    assert load_schema("pass2-v6") == load_schema("pass2-v5")
    assert load_schema("pass2-v6w") == load_schema("pass2-v5w")


def test_v7_prompts_add_the_movie_cue_paragraph_and_v6_stays_as_it_was():
    # ADR 0114: a movie cue is one full sentence that fits its gap; in-engine scenes read the same text as v6
    for old, new in (("pass2-v6", "pass2-v7"), ("pass2-v6w", "pass2-v7w")):
        text = load_prompt(new)
        assert "Movie cues:" in text and "Movie cues:" not in load_prompt(old)
        paragraph = text.split("Movie cues:")[1].split("\n\n")[0]
        for need in (
            "one full sentence",
            "who does what",
            "where",
            "fits_chars",
            "at least 4 words",
            "single most important action",
            '"fits_chars" comes first',
        ):
            assert need in paragraph
        body = lambda t: t.split("\n", 2)[2]
        assert body(text).replace("\n\nMovie cues:" + paragraph, "") == body(load_prompt(old))
    assert config.OPTIONS["pass2-v7"] == config.OPTIONS["pass2-v6"]
    assert config.OPTIONS["pass2-v7w"] == config.OPTIONS["pass2-v6w"]
    assert load_schema("pass2-v7") == load_schema("pass2-v6")
    assert load_schema("pass2-v7w") == load_schema("pass2-v6w")


def test_pass_2_runs_v8():
    assert run.PROMPT == "pass2-v8" and config.WINDOW_PROMPT == "pass2-v8w"


def test_v8_prompts_make_the_card_setup_only_and_free_the_cue_from_its_gap_and_v7_stays_as_it_was():
    # ADR 0115: card and orientation are setup (at most two sentences), the recap carries the story, a movie cue is a
    # sentence for its moment because the movie pauses at it; in-engine boxes read as in v7
    for old, new in (("pass2-v7", "pass2-v8"), ("pass2-v7w", "pass2-v8w")):
        text, was = load_prompt(new), load_prompt(old)
        assert "setup only" in text and "at most two sentences" in text and "no outcome" in text
        assert "retells the whole story" in text or "whole story" in text
        cues = text.split("Movie cues:")[1].split("\n\n")[0]
        for need in (
            "pauses",
            "one or two short sentences in the present tense",
            "silence_after",
            "at least 4 words",
            "single most important action",
        ):
            assert need in cues
        for gone in ("fits its gap", "must fit", "fits_chars"):
            assert gone not in cues
        assert "fits_chars" in text  # still told for in-engine entries
        assert "Movie cues:" in was and "pauses" not in was.split("Movie cues:")[1]
    assert config.OPTIONS["pass2-v8"] == config.OPTIONS["pass2-v7"]
    assert config.OPTIONS["pass2-v8w"] == config.OPTIONS["pass2-v7w"]
    assert load_schema("pass2-v8") == load_schema("pass2-v7")
    assert load_schema("pass2-v8w") == load_schema("pass2-v7w")
    assert (
        load_prompt("pass2-v8w")
        .rstrip()
        .endswith(load_prompt("pass2-v7w").rstrip().split("\n\n")[-1])
    )
