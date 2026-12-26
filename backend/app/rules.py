"""Event candidate matching and scoring. Article counts do not prove independent sourcing."""

import re
import unicodedata
from datetime import datetime, timedelta


def topic_key(value):
    """Missing metadata is unknown, never a positive match."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("Expected text metadata")
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split()) or None


def title_matcher(title):
    """Score headlines for candidate retrieval only, never decide the event."""

    def tokens(value):
        return re.findall(r"\d+(?:\.\d+)+|[^\W_]+", topic_key(value) or "")

    query = tokens(title)
    words = set(query)

    def match(value):
        if not value or not query:
            return 0
        other = tokens(value)
        if query == other:
            return 1
        shared = words.intersection(other)
        # Numeric fragments alone should not turn a country name into a match.
        if sum(any(ch.isalpha() for ch in word) for word in shared) < 2:
            return 0
        return len(shared) / len(words.union(other))

    return match


def place(event, now):
    age = now - datetime.fromisoformat(event["published_at"])
    if age < timedelta(0):
        return "hidden", False
    recent = age < timedelta(hours=24)
    slot = "hidden" if event["importance"] < 3 else ("new" if recent else "past")
    major = (
        event["importance"] >= 4 and event["reliability"] >= 0.5 and event["verification"] != "conflict"
    )
    return slot, major


def score(articles, now):
    official = False
    times = {}
    for a in articles:
        if a["source_kind"] == "official":
            official = True
            continue
        key = a["origin_key"] or a["title_key"] or " ".join(a["title"].casefold().split())
        dt = datetime.fromisoformat(a["published_at"])
        times[key] = min(dt, times.get(key, dt))
    count = len(times)
    reliability = 1.0 if official else 0.8 if count >= 4 else 0.5 if count >= 2 else 0.2
    hours = [(now - t).total_seconds() / 3600 for t in times.values()]
    total = sum(0 <= h < 24 for h in hours)
    recent = sum(0 <= h < 6 for h in hours)
    before = sum(6 <= h < 12 for h in hours)
    buzz = (min(total / 10, 1) + min(recent / max(before, 1) / 2, 1)) / 2
    return (
        reliability,
        buzz,
        ("official" if official else "checking"),
        ("공식 발표 원문 연결" if official else f"제목·인용 중복 제외 {count}건, 독립 출처 확인 필요"),
    )
