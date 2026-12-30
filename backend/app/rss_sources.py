"""Reviewed RSS sources. Only an explicit source key and a documented use can opt in."""

from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date
from enum import Enum, auto
from types import MappingProxyType
from typing import Literal


class Use(Enum):
    FETCH = auto()
    READ_BODY = auto()
    STORE_TITLE = auto()
    DISPLAY_TITLE = auto()
    EXTERNAL_MODEL = auto()
    ATTRIBUTED_FEED = auto()  # Current RSS only. No storage, API, translation or body access.


@dataclass(frozen=True, slots=True)
class Source:
    publisher: str
    kind: Literal["news", "official"]
    feed_url: str
    article_host: str
    article_path_prefix: str
    interval_minutes: int
    mark_ai_authored: bool
    reviewed_on: date
    evidence: Mapping[Use, str]

    def allows(self, use: Use) -> bool:
        """A missing policy for one use cannot inherit permission from another."""
        policy = self.evidence.get(use)
        return bool(policy and policy.startswith(f"https://{self.article_host}/"))


def _distribution_feed(name: str, host: str) -> Source:
    # Original credit, headline and link must stay together. No article-page access.
    return Source(
        publisher=name,
        kind="news",
        feed_url=f"https://{host}/rss/news/",
        article_host=host,
        article_path_prefix="/news/",
        interval_minutes=60,
        mark_ai_authored=False,
        reviewed_on=date(2026, 12, 29),
        evidence=MappingProxyType(
            {
                Use.FETCH: f"https://{host}/newsfeed/",
                Use.ATTRIBUTED_FEED: f"https://{host}/newsfeed/",
            }
        ),
    )


# No external model use. Body permission covers transient reading only.
SOURCES: Mapping[str, Source] = MappingProxyType(
    {
        "insurance_journal": _distribution_feed("Insurance Journal", "www.insurancejournal.com"),
        "claims_journal": _distribution_feed("Claims Journal", "www.claimsjournal.com"),
        "cdw": Source(
            publisher="Capital Data Wire",
            kind="news",
            feed_url="https://capitaldatawire.com/feeds/main.rss",
            article_host="capitaldatawire.com",
            article_path_prefix="/stories/",
            interval_minutes=5,
            mark_ai_authored=True,
            reviewed_on=date(2026, 12, 29),
            evidence=MappingProxyType(
                {
                    Use.FETCH: "https://capitaldatawire.com/docs/rss",
                    Use.READ_BODY: "https://capitaldatawire.com/copyright",
                    Use.STORE_TITLE: "https://capitaldatawire.com/copyright",
                    Use.DISPLAY_TITLE: "https://capitaldatawire.com/docs/attribution",
                }
            ),
        ),
        "fed_bcreg": Source(
            publisher="Federal Reserve Board",
            kind="official",
            feed_url="https://www.federalreserve.gov/feeds/press_bcreg.xml",
            article_host="www.federalreserve.gov",
            article_path_prefix="/newsevents/pressreleases/bcreg",
            interval_minutes=15,  # Project default, matching the existing monetary feed.
            mark_ai_authored=False,
            reviewed_on=date(2026, 12, 28),
            evidence=MappingProxyType(
                {
                    Use.FETCH: "https://www.federalreserve.gov/feeds/feeds.htm",
                    Use.STORE_TITLE: "https://www.federalreserve.gov/disclaimer.htm",
                    Use.DISPLAY_TITLE: "https://www.federalreserve.gov/disclaimer.htm",
                }
            ),
        ),
    }
)


def source_for(key: str, use: Use, *, enabled: AbstractSet[str] = frozenset()) -> Source | None:
    """Resolve a registered key for one operation. Never interpret a URL as a source."""
    if not isinstance(enabled, AbstractSet) or key not in enabled:
        return None
    source = SOURCES.get(key)
    return source if source and source.allows(use) else None
