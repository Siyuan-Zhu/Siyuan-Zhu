"""Past nights for the art director's test: an older one takes the place of one that can not be made again."""
from __future__ import annotations

import json
from unittest import mock

import pytest

from scripts import page_director_nights as nights


class Hands:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    map = staticmethod(map)


@pytest.mark.parametrize("bad,made,code", [({"2030-01-08"}, ["2030-01-05", "2030-01-06", "2030-01-07", "2030-01-09"], 0), ({f"2030-01-0{day}" for day in range(1, 8)}, ["2030-01-08", "2030-01-09"], 1)])
def test_the_newest_nights_that_can_be_made_are_taken(tmp_path, bad, made, code):
    days = [f"2030-01-0{day}" for day in range(1, 10)]

    def rebuilt(job):
        if job[0] not in bad:
            (job[4] / job[0]).mkdir()
        return job[0]
    with mock.patch.object(nights, "published", return_value={day: ("commit", {}) for day in days}), mock.patch.object(nights, "ProcessPoolExecutor", Hands), \
            mock.patch.object(nights, "rebuilt", rebuilt), mock.patch.object(nights, "git", return_value=json.dumps({"entries": [{"date": day} for day in days]}).encode()):
        assert nights.main([str(tmp_path / "out"), "--before", "2030-01-10", "--nights", "4"]) == code
    assert sorted(folder.name for folder in (tmp_path / "out").iterdir()) == made
