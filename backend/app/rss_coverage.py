"""Per-response counters for the local worker. No article text leaves the parser."""

from dataclasses import dataclass, field
from datetime import timedelta

from .db import time_of
from .rss_screen import screen

_LICENSE = "{https://capitaldatawire.com/docs/feeds}license"
_TERMS = (
    "Free to republish, in full or in part, with attribution to Capital Data Wire "
    "and a link to the original article. No fees, registration, or permission required."
)


def article_text(node, url: str) -> str:
    """Only the plain-text layout verified on the publisher's own RSS items."""
    for tag, expected in (("author", "Capital Data Wire Newsdesk"), (_LICENSE, _TERMS)):
        values = node.findall(tag)
        if len(values) != 1 or len(values[0]) or (values[0].text or "").strip() != expected:
            return ""
    fields = node.findall("description")
    if len(fields) != 1 or len(fields[0]):
        return ""
    raw = fields[0].text or ""
    if len(raw) > 32768 or "<" in raw or "&lt;" in raw:
        return ""  # No markup, embeds, ads or links to follow. Fall back to the title.
    parts = raw.strip().rsplit("\n\n", 2)
    if (
        len(parts) != 3
        or not parts[1].startswith("This story was written by AI ")
        or parts[2] != f"Originally reported by Capital Data Wire: {url}"
    ):
        return ""
    return parts[0].strip()


@dataclass
class Coverage:
    unique: int = 0
    repeated: int = 0
    published_24h: int = 0
    published_since_check: int | None = None
    title_candidates: int = 0
    bodies: int = 0
    characters: int = 0
    extra_clues: int = 0
    clue_topics: dict[str, int] = field(default_factory=dict)

    def record(self, row, body, previous_success):
        """Count a published row once per response, never as a verified new event."""
        self.unique += 1
        published = time_of(row.published_at)
        if published > time_of(row.received_at) - timedelta(days=1):
            self.published_24h += 1
        if previous_success is not None:
            self.published_since_check = (self.published_since_check or 0) + int(
                published > previous_success
            )
        title = screen(row.title)
        self.title_candidates += int(title.kind == "candidate")
        if not body:
            return
        self.bodies += 1
        self.characters += len(body)
        # A lead can suggest manual review, never change the title verdict or a card.
        if title.kind != "review" or title.topic or len(title.mentions) != 1:
            return
        lead = body.partition("\n")[0].strip()
        if len(lead) > 600:
            return
        hint = screen(lead)
        # Recheck uncertainty and promotion across both inputs using the public screen contract.
        if (
            hint.kind == "candidate"
            and hint.mentions == title.mentions
            and hint.topic
            and screen(f"{row.title}. {lead}").kind == "candidate"
        ):
            self.extra_clues += 1
            key = f"{hint.mentions[0]}/{hint.topic}"
            self.clue_topics[key] = self.clue_topics.get(key, 0) + 1
