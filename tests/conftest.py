"""Keep unit/integration fixtures isolated from the runner's real Issue event."""
import logging
import os

import pytest

from tests import _shard, shaping


def pytest_configure(config):
    # Git with its own defaults, before any fixture starts it: a machine's settings can sign commits or make git miss a change
    # (test_git_in_tests.py).
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    config.addinivalue_line("markers", "needs_shaping: needs raqm; fails instead of skipping when SOUND_REQUIRE_SHAPING=1")


def pytest_collection_modifyitems(config, items):
    kept, dropped = _shard.split(items, os.environ)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept


def pytest_runtest_setup(item):
    if item.get_closest_marker("needs_shaping"):
        from src.sound import drawn
        shaping.settle(drawn.can_shape())


@pytest.fixture(autouse=True)
def logging_is_on_again_after_each_test():
    # A night that ends as timeout leaves logging off until its program ends; the next test must not inherit that.
    yield
    logging.disable(logging.NOTSET)


@pytest.fixture(autouse=True)
def isolate_runner_event(monkeypatch):
    monkeypatch.setenv("ZEITGEIST_OFFLINE_DEMO", "1")
    for flag in ("ZEITGEIST_LIVE_COLLECT", "ZEITGEIST_LIVE_LLM", "ZEITGEIST_LIVE_UNSPLASH"):
        monkeypatch.setenv(flag, "0")
    monkeypatch.setenv("STATE_STORE_BACKEND", "json")
    # Individual adapter/configuration tests explicitly set and mock their boundaries.
    # A staging runner must not leak its namespace, OIDC authority or API keys
    # into fixtures whose default store is deliberately local.
    for name in (
        "GITHUB_ACTIONS", "GITHUB_EVENT_PATH", "ISSUE_NUMBER", "ISSUE_TITLE", "VISITOR_LOGIN",
        "GITHUB_REPOSITORY", "TARGET_REPO_SLUG", "FIRESTORE_COLLECTION_PREFIX",
        "GCP_PROJECT_ID", "GOOGLE_CLOUD_PROJECT", "FIRESTORE_PROJECT_ID", "FIRESTORE_DATABASE_ID",
        "GCP_WIF_PROVIDER", "ACTIONS_ID_TOKEN_REQUEST_URL", "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
        "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_APPLICATION_CREDENTIALS_JSON",
        "FIREBASE_SERVICE_ACCOUNT", "GCP_SA_KEY", "GCP_ACCESS_TOKEN", "FIRESTORE_ACCESS_TOKEN",
        "GEMINI_API_KEY", "BFL_API_KEY", "APIFY_TOKEN", "APIFY_API_TOKEN", "UNSPLASH_ACCESS_KEY",
        "SPEND_POLICY_SHA256",
    ):
        monkeypatch.delenv(name, raising=False)
