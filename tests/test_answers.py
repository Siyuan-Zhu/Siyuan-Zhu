"""How an answer of a model is read."""
import pytest

from src.site_publish import answers


def test_an_answer_may_stand_in_a_fence_and_needs_exactly_its_keys():
    assert answers.data('```json\n{"same": true}\n```', {"same"}) == {"same": True}
    for text in (None, "", "yes", "[true]", '{"same": true, "why": "x"}', "{}", "[" * 30000):
        with pytest.raises(answers.Broken):
            answers.data(text, {"same"})


def test_a_sentence_keeps_to_one_line_and_loses_its_end_when_it_is_too_long():
    assert answers.line(" The word\nstands\u00a0free. ", "why") == "The word stands free."
    long = answers.line("It opens for whoever waits. " * 12, "why")
    assert len(long) <= answers.LINE and long.startswith("It opens") and not long.endswith(" ")
    assert answers.line("", "struck", empty=True) == ""
    for value in ("", "  ", None, 3, "a\x07b"):
        with pytest.raises(answers.Broken, match="why is one plain sentence"):
            answers.line(value, "why")
