"""What a visitor would call a page (kinds.py). That the same kind never comes twice in a row is tested where the job holds it: test_site_publish_core.py, test_site_publish_runner.py."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.site_publish.composition import FRAMES
from src.site_publish.kinds import DRAWING, LIGHT, STILL, kind_of


def composed(picture="photograph", moves="nothing", frame="window"):
    return {"pick": "composed", "page": {"picture": {"kind": picture}, "moves": {"kind": moves}, "frame": {"kind": frame}}}


@pytest.mark.parametrize("choice, kind", [
    (composed("drawing", "color"), DRAWING), (composed("drawing", "strokes", "small"), DRAWING), (composed("drawing"), DRAWING),
    ({"pick": "drawn: under"}, DRAWING), ({"pick": "drawn: in the sky", "moves": {"kind": "none"}}, DRAWING),
    (composed(moves="shade"), LIGHT), (composed(moves="shade", frame="paper"), LIGHT),
    (composed(moves="light"), LIGHT), (composed(moves="light", frame="paper"), LIGHT), ({"pick": "space: light"}, LIGHT),
    ({"pick": "space: room", "moves": {"kind": "light", "box": [0, 0, 1, 1]}}, LIGHT), ({"pick": "space: edge", "moves": {"kind": "field"}}, LIGHT),
])
def test_what_happens_on_a_page_is_its_kind_and_not_how_it_is_laid_out(choice, kind):
    assert kind_of(choice) == kind


def test_a_photograph_in_which_nothing_happens_is_known_by_how_it_stands():
    still = {frame: kind_of(composed(frame=frame)) for frame in FRAMES}
    assert still["window"] == still["side"] and len(set(still.values())) == 3 and all(kind.startswith(STILL) for kind in still.values())
    assert kind_of({"pick": "space: aside"}) == kind_of({"pick": "space: facing"}) != kind_of({"pick": "space: corner"})


@pytest.mark.parametrize("choice", [None, [], {}, {"music": True}, {"pick": 3}, {"pick": "somewhere"}, {"pick": "composed"}, {"pick": "composed", "page": []}, {"pick": "composed", "page": {"picture": "drawing"}},
                                    {"pick": "composed", "page": {"picture": {"kind": "photograph"}, "moves": {"kind": {}}, "frame": {"kind": []}}}, composed(["drawing"])])
def test_a_file_that_names_no_page_has_no_kind(choice):
    assert kind_of(choice) is None


def test_every_choice_in_this_repository_has_a_kind():
    files = sorted((Path(__file__).parents[1] / "data/page_choice").glob("*.json"))
    assert files
    for path in files:
        given = json.loads(path.read_text("utf-8"))
        assert (kind_of(given) is None) == ("pick" not in given), path.name
