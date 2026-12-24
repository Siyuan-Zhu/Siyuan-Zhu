"""Where the photograph lies on an upright window, and how much of a thing it shows there. The numbers were worked out from composed.css by hand; tests/test_composed_browser holds the same reckoning against the
page in a browser."""
import pytest

from src.site_publish.composition import read
from src.site_publish.in_view import LEAST, cut_away, share, upright
from tests.test_composed_browser.make_site import PAGES

WORD = 4, .7, .2   # how wide and how high the word is at size 1, and how far it hangs below its line


@pytest.mark.parametrize("name, window, picture, seen", [
    ("on it", (390, 844), (-197, 0, 587, 523), (0, 523)),             # paper: .38 of the height is the strip
    ("foot", (390, 844), (-252, 0, 642, 596), (0, 596)),              # .96 of the word's line, which stands at .735
    ("head", (390, 844), (-230, 181, 620, 748), (181, 748)),          # under the word and its sentence, down to the bar
    ("side", (820, 1180), (-214, 0, 1034, 833), (0, 833)),
    ("small, on it", (390, 844), (-326, 115, 560, 706), (0, 844)),     # the middle of the cut at .3, the word's foot at .64
    ("small, over", (390, 844), (-360, 143, 906, 987), (0, 844)),     # its thing begins at .37
    ("drawing", (820, 1180), (-249, 0, 1000, 833), (0, 833)),         # a tablet has the word under it
])
def test_where_it_lies(name, window, picture, seen):
    lies, shown = upright(read(PAGES[name]), *window, 1.5, *WORD)
    assert ([round(side) for side in lies], [round(shown[1]), round(shown[3])]) == (list(picture), list(seen))


def test_a_share_is_never_told_as_large_as_what_is_needed():
    page = read(PAGES["small, over"])
    thing = page.keep[0]
    picture, window = (0, 0, 1000, 1000), (0, 0, 1000 * (thing[0] + .2 * (LEAST["upright"] - .004)), 1000)
    [reason] = cut_away(page, picture, window, "upright", "a phone")
    assert share(thing, picture, window) == pytest.approx(.246) and "only 24%" in reason.what and reason.needed == "25%"
