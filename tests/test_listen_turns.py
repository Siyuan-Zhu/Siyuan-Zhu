"""On a phone the credits are set one of two ways, and bar 1 is drawn one of two ways. The night's date picks each, so a page built twice is the same."""
import datetime
import re

from src.sound.edition import read_night
from src.sound.listen_page import ASSETS, BARS, LINE_WAYS, night_html, turns
from tests.test_listen_page import Files, night, silent

STYLE = (ASSETS / "page.css").read_text("utf-8")
DAYS = [datetime.date(2030, 2, 3) + datetime.timedelta(days=step) for step in range(8)]
YEAR = [datetime.date(2030, 1, 1) + datetime.timedelta(days=step) for step in range(365)]
PHONES = ("@media screen and (max-width:760px)", "@media screen and (max-height:500px)")


def blocks(css):
    """The top-level rules and at-rules of a style sheet, comments taken out."""
    css, found, depth, start = re.sub(r"/\*.*?\*/", "", css, flags=re.S), [], 0, 0
    for at, letter in enumerate(css):
        if letter == "{":
            depth += 1
        elif letter == "}":
            depth -= 1
            if not depth:
                found.append(css[start:at + 1].strip())
                start = at + 1
    return found


def selectors(block):
    """Every selector list of a block, at any depth."""
    return [found.strip() for found in re.findall(r"([^{};]+)\{", block) if not found.strip().startswith("@")]


def parts(listed):
    """A selector list split at its own commas, not at those inside :is() or :not()."""
    found, depth, start = [], 0, 0
    for at, letter in enumerate(listed):
        depth += {"(": 1, ")": -1}.get(letter, 0)
        if letter == "," and not depth:
            found.append(listed[start:at])
            start = at + 1
    return found + [listed[start:]]


def share(days, test):
    return sum(map(test, days)) / len(days)


def test_each_way_comes_about_half_the_nights_and_does_not_follow_the_editions_own_cycles():
    # The edition turns colour on every second night (ordinal % 2) and its device and voice on cycles of 2 and 4 nights (ordinal // 2 % 2).
    # A way of the credits or of bar 1 that followed one of them would always be seen with the same colour or the same device.
    assert turns(DAYS[0]) == turns(DAYS[0]) and len({turns(day) for day in DAYS}) > 1
    for way, place in (("label", 0), ("frame", 1)):
        assert .4 < share(YEAR, lambda day: turns(day)[place] == way) < .6
        for cycle in (lambda day: day.toordinal() % 2, lambda day: day.toordinal() // 2 % 2, lambda day: turns(day)[1 - place] == LINE_WAYS[0]):
            assert .4 < share(YEAR, lambda day: (turns(day)[place] == way) == bool(cycle(day))) < .6


def test_the_page_names_its_way_of_the_credits_and_of_bar_one_by_its_date():
    for template, bar in BARS.items():
        for day in DAYS:
            credits, line = turns(day)
            html = night_html(read_night(night(template, day.isoformat())), Files(), True)
            assert f'data-phone="{credits}"' in html
            assert ('data-line="' in html) == (bar == 1) and (f'data-line="{line}"' in html) == (bar == 1)
            assert html == night_html(read_night(night(template, day.isoformat())), Files(), True)
            quiet = night_html(read_night(silent(template, day.isoformat())), Files(), True)
            assert f'data-phone="{credits}"' in quiet and 'data-line="' not in quiet


def test_each_way_of_the_credits_is_for_phones_and_its_own_nights_only():
    found = [block for block in blocks(STYLE) if "data-phone" in block]
    assert found and all(block.startswith(PHONES) for block in found)
    for way in ("label", "entry"):
        assert any(f'[data-phone="{way}"]' in block for block in found)
    for block in found:
        for listed in selectors(block):
            assert all("[data-phone=" in one for one in parts(listed)), listed


def test_each_way_of_bar_one_touches_bar_one_only():
    found = [block for block in blocks(STYLE) if "data-line" in block]
    for way in ("frame", "track"):
        assert any(f'[data-line="{way}"]' in block for block in found)
    for block in found:
        for listed in selectors(block):
            assert all('[data-bar="1"]' in one and "[data-line=" in one for one in parts(listed)), listed
