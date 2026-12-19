"""A public keyword never holds a part of an account's name. Synthetic accounts only."""

from types import SimpleNamespace

import pytest

from src.zeitgeist import adk_pipeline as pipeline


def _post(owner, *mentions):
    return SimpleNamespace(source_id=f"o2_ig_{owner}", mentioned_handles=list(mentions), title="t", extra={})


def _group(*posts):
    return SimpleNamespace(items=list(posts), cluster_keywords=[])


@pytest.mark.parametrize("keyword", [
    "quietharbor",            # the first part of quietharbor.app
    "quietharbor watch", "Quietharbor", "harbor",
    "mossylanternpodcast", "mossylanternpodcast live", "lantern",
    "fernhill",               # a mention, not the owner
    "fernhill_studio",
])
def test_a_keyword_with_a_part_of_an_account_name_is_dropped(keyword):
    groups = [_group(_post("quietharbor.app", "@Fernhill_Studio")), _group(_post("mossylanternpodcast"))]
    assert pipeline._without_account_parts([keyword, "joy", "see"], groups, "Loom") == ["joy", "see"]


def test_the_accounts_of_every_group_of_the_night_count():
    groups = [_group(), _group(_post("quietharbor.app"))]
    assert pipeline._without_account_parts(["quietharbor"], groups, "Loom") == ["Loom"]


def test_other_keywords_stay_as_they_are_and_in_order():
    groups = [_group(_post("quietharbor.app"))]
    kept = ["nvidia", "Jensen Huang", "chips", "app store"]  # "app" is too short to point to an account
    assert pipeline._without_account_parts(kept, groups, "Loom") == kept
    assert pipeline._without_account_parts([], groups, "Loom") == ["Loom"]


def test_when_the_accounts_cannot_be_read_only_the_word_is_published():
    class Broken:
        @property
        def items(self):
            raise RuntimeError("synthetic")

    assert pipeline._without_account_parts(["joy"], [Broken()], "Loom") == ["Loom"]
