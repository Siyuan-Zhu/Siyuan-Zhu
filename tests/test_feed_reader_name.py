"""The sites the engine reads see a generic name, not the owner's."""
import asyncio

import httpx
import pytest

from src.zeitgeist import collectors

FEEDS = {"feeds": [{"id": "writer", "url": "https://writer.test/feed", "tier": "O1", "bucket": "ORBIT", "type": "rss"}]}
CALLS = {
    "feeds": lambda: collectors.fetch_all_curated_feeds(FEEDS),
    "feeds, async": lambda: asyncio.run(collectors.fetch_all_curated_feeds_async(FEEDS)),
    "world scouts": lambda: collectors.fetch_macro_scout_signals(),
}


@pytest.mark.parametrize("call", CALLS)
def test_every_request_carries_the_generic_name(monkeypatch, call):
    seen = []

    def answer(request):
        seen.append(request.headers["user-agent"])
        return httpx.Response(200, text="<rss></rss>")

    for name in ("Client", "AsyncClient"):
        real = getattr(httpx, name)
        monkeypatch.setattr(httpx, name, lambda real=real, **options: real(transport=httpx.MockTransport(answer), **options))
    CALLS[call]()
    assert seen and set(seen) == {"feed-reader/1.0"}
