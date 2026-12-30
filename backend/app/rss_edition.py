"""Local attributed headlines. No transport, disk, API or model calls."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import timedelta

from .db import time_of
from .rss_parse import Headline
from .rss_rights import rights
from .rss_sources import SOURCES


@dataclass(frozen=True, slots=True)
class Report:
    item: Headline
    revision: int = 1

    @property
    def ai_authored(self):
        # Absence of an AI notice is not evidence of a human byline.
        return True if SOURCES[self.item.source_key].mark_ai_authored else None


@dataclass(frozen=True, slots=True)
class Edition:
    # Each tuple starts with the earliest available report and keeps ALL originals.
    events: tuple[tuple[Report, ...], ...]

    @property
    def top(self):
        return self.events[:5]

    def counts(self):
        sources = Counter(r.item.source_key for event in self.events for r in event)
        return {
            "by_source": dict(sorted(sources.items())),
            "articles": sources.total(),
            "overlap": sources.total() - len(self.events),
            "candidates": len(self.events),
            "top": len(self.top),
        }


def _order(report):
    item = report.item
    return time_of(item.published_at), item.source_key, item.url


# Preserve both parties and every qualifier for the few supported voice changes.
# Never infer a match from the dollar amount, ticker or a shared topic alone.
_AWARD = r"(\$[0-9][0-9,.]{0,21}(?: (?:million|billion|thousand))?)"
_ACTIVE = re.compile(r"(.{1,90} (?:court|jury)) awards " + _AWARD + r" to (.{1,100})")
_PASSIVE = re.compile(r"(.{1,100}) awarded " + _AWARD + r" by (.{1,90} (?:court|jury))")


def _signature(item):
    # Compare only. Never edit a displayed publisher title. Preserve decimals,
    # currencies, negation, quantities, qualifiers and procedural milestones.
    title = " ".join(item.title.split()).replace("’", "'")
    title = re.sub(r"(\$[0-9][0-9,.]*)M\b", r"\1 million", title)
    if len(title) < 28 or len(set(re.findall(r"[a-z]+", title.lower()))) < 5:
        return ("article", item.source_key, item.url)
    text = title.casefold()
    if match := _ACTIVE.fullmatch(text):
        return ("award", match[1], match[2], match[3])
    if match := _PASSIVE.fullmatch(text):
        return ("award", match[3], match[2], match[1])
    return ("title", text)


def edition(cached, feeds, *, enabled, now):
    """Both inputs already resolve article aliases per publisher before grouping."""
    groups = defaultdict(list)
    now = time_of(now)
    for reports, temporary in ((cached, False), (feeds, True)):
        for report in reports:
            item = report.item
            key = item.source_key
            policy = rights(key, item, enabled=enabled)
            allowed = (
                policy.attributed_feed if temporary else policy.store_title and policy.display_title
            )
            if not allowed or SOURCES[key].kind != "news":
                continue
            if now - timedelta(days=1) < time_of(item.published_at) <= time_of(item.received_at) <= now:
                groups[_signature(item)].append(report)
    events = []
    for group in groups.values():
        if len({r.item.source_key for r in group}) != len(group):
            # Multiple distinct links from the same outlet make the match ambiguous.
            events.extend((r,) for r in group)
        else:
            events.append(tuple(sorted(group, key=_order)))

    # Descending instant, ascending deterministic tie-breakers. No database IDs.
    def rank(event):
        instant, key, url = _order(event[0])
        return now - instant, key, url

    events.sort(key=rank)
    return Edition(tuple(events))


@dataclass(frozen=True, slots=True)
class Page:
    """One publisher's latest response. Drop absent entries, including their aliases."""

    reports: tuple[Report, ...] = ()
    aliases: tuple[tuple[str, str, int], ...] = ()

    def refresh(self, key, items, enabled):
        rows = list(self.reports)
        index = {(kind, alias): pos for kind, alias, pos in self.aliases}
        active = {}
        for item in items:
            if not rights(key, item, enabled=enabled).attributed_feed:
                continue
            aliases = (("id", item.item_id), ("url", item.url))
            matches = {index[a] for a in aliases if a in index}
            if len(matches) > 1:
                raise ValueError("conflicting identifiers")
            if not matches:
                pos = len(rows)
                rows.append(Report(item))
            else:
                pos = matches.pop()
                previous = rows[pos]
                old = previous.item
                active.setdefault(pos, len(active))
                if old.updated_at and (item.updated_at or "") < old.updated_at:
                    continue
                changed = (old.title, old.url) != (item.title, item.url)
                original = replace(
                    item,
                    published_at=old.published_at,
                    received_at=old.received_at,
                    publisher_time=old.publisher_time,
                )
                rows[pos] = Report(original, previous.revision + int(changed))
            active.setdefault(pos, len(active))
            for alias in aliases:
                index[alias] = pos
        if len(index) > 12500:  # 25 hourly feeds of 250 entries, two aliases each.
            raise ValueError("too many aliases")
        return Page(
            tuple(rows[i] for i in active),
            tuple((k, a, active[i]) for (k, a), i in index.items() if i in active),
        )
