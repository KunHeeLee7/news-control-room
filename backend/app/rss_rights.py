"""Local experiment policy, not a copyright determination. Default deny."""

from dataclasses import dataclass

from .rss_parse import Headline, valid_article
from .rss_sources import Use, source_for
from .rss_tick import QUERIES, Story


@dataclass(frozen=True, slots=True)
class Rights:
    aggregate: bool = False
    store_title: bool = False
    display_title: bool = False
    model: bool = False
    attributed_feed: bool = False


def rights(channel: str, item: Story | Headline, *, enabled: frozenset[str]) -> Rights:
    """A discovery feed is never an original publisher, even for the same hostname."""
    if not isinstance(enabled, frozenset) or channel not in enabled:
        return Rights()
    if channel in QUERIES and isinstance(item, Story):
        return Rights(aggregate=True)
    if not isinstance(item, Headline) or item.source_key != channel:
        return Rights()
    source = source_for(channel, Use.FETCH, enabled=enabled)
    if source is None:
        return Rights()
    # Revalidate the reviewed path even when a caller constructs a Headline itself.

    if item.publisher != source.publisher or not valid_article(channel, source, item.url):
        return Rights()
    return Rights(
        True,
        source.allows(Use.STORE_TITLE),
        source.allows(Use.DISPLAY_TITLE),
        source.allows(Use.EXTERNAL_MODEL),
        source.allows(Use.ATTRIBUTED_FEED),
    )
