from __future__ import annotations

import respx
from httpx import Response

from personal_reddit_search.config import Settings
from personal_reddit_search.reddit_client import RedditClient

from .conftest import make_listing, make_t3


def _client(settings: Settings) -> RedditClient:
    return RedditClient(settings, token_provider=lambda: "fake-access-token")


@respx.mock
def test_multi_page_listing_advances_and_terminates(settings: Settings) -> None:
    page1 = make_listing([make_t3(id_="p1"), make_t3(id_="p2")], after="t3_p2")
    page2 = make_listing([make_t3(id_="p3")], after=None)

    route = respx.get("https://oauth.reddit.com/user/testuser/saved")
    route.side_effect = [Response(200, json=page1), Response(200, json=page2)]

    client = _client(settings)
    first = client.get_saved("testuser", limit=100)
    assert [i.reddit_id for i in first.items] == ["p1", "p2"]
    assert first.after == "t3_p2"

    second = client.get_saved("testuser", after=first.after, limit=100)
    assert [i.reddit_id for i in second.items] == ["p3"]
    assert second.after is None


@respx.mock
def test_empty_listing_returns_empty_list_and_no_after(settings: Settings) -> None:
    empty = make_listing([], after=None)
    respx.get("https://oauth.reddit.com/user/testuser/saved").mock(
        return_value=Response(200, json=empty)
    )
    client = _client(settings)
    page = client.get_saved("testuser")
    assert page.items == []
    assert page.after is None
