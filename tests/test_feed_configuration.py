"""The file type given for a feed decides which reader opens it, so a wrong one loses every post."""

import json
from pathlib import Path

from src.zeitgeist.collectors import fetch_all_curated_feeds

FEEDS = json.loads((Path(__file__).resolve().parents[1] / "config/orbit_sources.json").read_text())["feeds"]
RSS = """<rss version="2.0"><channel><item><title>A story</title><link>https://example.test/a</link>
<pubDate>Thu, 17 Dec 2026 12:00:00 GMT</pubDate></item></channel></rss>"""


def test_the_hacker_news_feed_is_read_as_the_rss_it_sends(monkeypatch):
    class Client:
        def __init__(self, **_): ...
        def __enter__(self): return self
        def __exit__(self, *_): ...
        def get(self, url, **_):
            import httpx
            return httpx.Response(200, text=RSS, request=httpx.Request("GET", url))
    monkeypatch.setattr("src.zeitgeist.collectors.httpx.Client", Client)
    (feed,) = [feed for feed in FEEDS if feed["id"] == "m1_hn_frontpage"]
    assert [row["title"] for row in fetch_all_curated_feeds({"feeds": [feed]})] == ["A story"]


def test_a_feed_names_one_address_and_one_type():
    assert all(feed["url"] == feed["uri"] and feed["type"] == feed["feed_type"] for feed in FEEDS)
