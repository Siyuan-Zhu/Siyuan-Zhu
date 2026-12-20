"""The engraving of a photograph is asked once for a night and kept for every layout; a drawing that is too slow or takes too much memory is
asked once more at a reduced size; anything else is final. The drawing step is a fake here: what is tested is how it is asked."""
import traceback

import pytest
from PIL import Image

from src.sound import engrave
from src.sound.engrave import Engraver, NoDrawing
from tests.test_engrave import encoded

OWN = "#102030"
DRAWN = object()


def asking(monkeypatch, behave=lambda longest: DRAWN):
    """Put a fake in place of the drawing step. behave(longest) gives the drawing or raises; the list holds the longest side of each call."""
    calls = []

    def draw(photograph, seconds=engrave.SECONDS, own=None, longest=None):
        calls.append(longest)
        return behave(longest)

    monkeypatch.setattr(engrave, "draw_photograph", draw)
    return calls


def slow(longest):
    raise NoDrawing("too_slow")


def test_a_drawing_is_asked_once_however_many_layouts_take_it(monkeypatch):
    calls = asking(monkeypatch)
    engraver = Engraver(b"photograph")
    assert [engraver.drawing(OWN) for _ in range(4)] == [DRAWN] * 4
    assert calls == [None]


def test_the_ink_of_the_page_is_part_of_what_is_asked(monkeypatch):
    calls = asking(monkeypatch)
    engraver = Engraver(b"photograph")
    engraver.drawing(OWN)
    engraver.drawing("#304050")
    engraver.drawing(OWN)
    assert calls == [None, None]


def test_the_reduced_size_is_a_long_side_of_2400():
    assert engrave.REDUCED == 2400


def test_a_drawing_that_is_always_slow_is_asked_twice_and_then_never_again(monkeypatch):
    calls = asking(monkeypatch, slow)
    engraver = Engraver(b"photograph")
    for _ in range(4):
        with pytest.raises(NoDrawing, match="too_slow"):
            engraver.drawing(OWN)
    assert calls == [None, engrave.REDUCED]


def test_a_drawing_that_is_slow_only_at_full_size_is_taken_from_the_retry(monkeypatch):
    calls = asking(monkeypatch, lambda longest: slow(longest) if longest is None else DRAWN)
    engraver = Engraver(b"photograph")
    assert [engraver.drawing(OWN) for _ in range(3)] == [DRAWN] * 3
    assert calls == [None, engrave.REDUCED]


def test_a_drawing_that_takes_too_much_memory_is_asked_once_more_at_a_reduced_size(monkeypatch):
    def behave(longest):
        if longest is None:
            raise NoDrawing("too_much_memory")
        return DRAWN

    calls = asking(monkeypatch, behave)
    assert Engraver(b"photograph").drawing(OWN) is DRAWN and calls == [None, engrave.REDUCED]


def test_the_retry_is_asked_once_and_its_own_failure_is_the_last_word(monkeypatch):
    def behave(longest):
        raise NoDrawing("too_slow" if longest is None else "too_much_memory")

    calls = asking(monkeypatch, behave)
    with pytest.raises(NoDrawing, match="too_much_memory"):
        Engraver(b"photograph").drawing(OWN)
    assert calls == [None, engrave.REDUCED]


@pytest.mark.parametrize("reason", ["child_died", "too_large", "file_too_big", "damaged", "not_a_picture", "one_tone", "noise", "no_strokes", "too_small"])
def test_any_other_reason_is_final_and_asked_once(reason, monkeypatch):
    def behave(longest):
        raise NoDrawing(reason)

    calls = asking(monkeypatch, behave)
    engraver = Engraver(b"photograph")
    for _ in range(3):
        with pytest.raises(NoDrawing, match=reason):
            engraver.drawing(OWN)
    assert calls == [None]


def test_a_fault_that_is_not_a_refusal_is_not_kept(monkeypatch):
    def behave(longest):
        raise OSError("the disk is full")

    calls = asking(monkeypatch, behave)
    engraver = Engraver(b"photograph")
    for _ in range(2):
        with pytest.raises(OSError):
            engraver.drawing(OWN)
    assert calls == [None, None]


def seen_by_the_sheet(monkeypatch, size, longest, form="PNG"):
    """The size of the picture that reaches the sheet when a photograph of this size is drawn with this longest side."""
    seen = []

    def stop(im):
        seen.append(im.size)
        raise NoDrawing("one_tone")

    monkeypatch.setattr(engrave, "sheet", stop)
    with pytest.raises(NoDrawing):
        engrave.draw_here(encoded(Image.new("RGB", size, (90, 90, 90)), form), longest=longest)
    return seen[0]


@pytest.mark.parametrize("form", ["PNG", "JPEG", "WEBP"])
def test_a_picture_longer_than_the_longest_side_is_brought_down_to_it_before_the_sheet(form, monkeypatch):
    assert seen_by_the_sheet(monkeypatch, (1800, 1200), 900, form) == (900, 600)


def test_a_picture_that_is_not_longer_than_the_longest_side_is_left_as_it_is(monkeypatch):
    assert seen_by_the_sheet(monkeypatch, (1800, 1200), 2400) == (1800, 1200)


def test_with_no_longest_side_the_picture_is_left_as_it_is(monkeypatch):
    assert seen_by_the_sheet(monkeypatch, (1800, 1200), None) == (1800, 1200)


def test_each_layout_gets_a_new_error_and_none_holds_the_frames_of_an_earlier_layout(monkeypatch):
    def behave(longest):
        raise NoDrawing("noise", "fine detail 3")

    asking(monkeypatch, behave)
    engraver = Engraver(b"photograph")
    errors = []
    for _ in range(3):
        try:
            engraver.drawing(OWN)
        except NoDrawing as refused:
            errors.append(refused)
    assert len(errors) == 3 and not any(errors[a] is errors[b] for a in range(3) for b in range(a))
    assert all(each.reason == "noise" and each.detail == "fine detail 3" for each in errors)
    for each in errors:
        assert [frame.name for frame in traceback.extract_tb(each.__traceback__)] == [
            "test_each_layout_gets_a_new_error_and_none_holds_the_frames_of_an_earlier_layout", "drawing"]
        assert each.__cause__ is None and each.__context__ is None
    assert all(kept.__traceback__ is None for kept in engraver.kept.values())


def test_a_photograph_that_is_not_longer_than_the_reduced_size_is_not_asked_again(monkeypatch):
    calls = asking(monkeypatch, slow)
    with pytest.raises(NoDrawing, match="too_slow"):
        Engraver(encoded(Image.new("RGB", (engrave.REDUCED, 100), (9, 9, 9)))).drawing(OWN)
    assert calls == [None]


def test_a_photograph_longer_than_the_reduced_size_is_asked_again(monkeypatch):
    calls = asking(monkeypatch, slow)
    with pytest.raises(NoDrawing, match="too_slow"):
        Engraver(encoded(Image.new("RGB", (100, engrave.REDUCED + 1), (9, 9, 9)))).drawing(OWN)
    assert calls == [None, engrave.REDUCED]


def test_a_photograph_whose_size_cannot_be_read_is_asked_again(monkeypatch):
    calls = asking(monkeypatch, slow)
    with pytest.raises(NoDrawing, match="too_slow"):
        Engraver(b"not a picture").drawing(OWN)
    assert calls == [None, engrave.REDUCED]
