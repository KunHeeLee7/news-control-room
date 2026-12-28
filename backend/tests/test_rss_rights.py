from dataclasses import replace
from datetime import UTC, datetime

import pytest

from app.rss_parse import Headline
from app.rss_rights import Rights, rights
from app.rss_tick import Story

TITLE = Headline(
    "cdw",
    "Capital Data Wire",
    "42",
    "Test",
    "https://capitaldatawire.com/stories/sample",
    "2026-12-28T16:00:00Z",
    None,
    "2026-12-28T16:04:00Z",
)
LINK = Story("42", datetime(2026, 12, 28, 16, tzinfo=UTC), "capitaldatawire.com", "Test", TITLE.url)
ON = frozenset({"curated", "watch", "cdw", "fed_bcreg", "ftc", "doj", "benzinga", "unknown"})


def test_rights_are_not_inherited():
    assert rights("cdw", TITLE, enabled=ON) == Rights(True, True, True, False)
    assert rights("curated", LINK, enabled=ON) == Rights(aggregate=True)
    assert rights("watch", LINK, enabled=ON) == Rights(aggregate=True)
    assert rights("curated", TITLE, enabled=ON) == Rights()
    assert rights("cdw", LINK, enabled=ON) == Rights()
    assert rights("cdw", TITLE, enabled=frozenset()) == Rights()
    assert rights("watch", LINK, enabled="watch") == Rights()


@pytest.mark.parametrize("key", ["ftc", "doj", "benzinga", "unknown", "fed_bcreg"])
def test_not_registered_or_wrong_source(key):
    assert rights(key, TITLE, enabled=ON) == Rights()
    assert rights(key, LINK, enabled=ON) == Rights()


@pytest.mark.parametrize(
    "url",
    [
        "http://capitaldatawire.com/stories/news",
        "https://capitaldatawire.com.evil.com/stories/news",
        "https://capitaldatawire.com/stories/../post",
        "https://capitaldatawire.com/stories/p?secret=1",
    ],
)
def test_do_not_accept_forged_credit(url):
    assert rights("cdw", replace(TITLE, url=url), enabled=ON) == Rights()
    assert rights("cdw", replace(TITLE, publisher="other"), enabled=ON) == Rights()
