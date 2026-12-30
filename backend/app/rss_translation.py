"""Opt-in translation boundary. No publisher currently grants external-model use."""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta

from .db import stamp
from .rss_rights import rights
from .rss_store import as_headline

# Accept only controlled meanings. Off-template output (even a plausible paraphrase)
# keeps the original until the validation vocabulary is reviewed.
DIVIDEND = re.compile(
    r"(?P<company>[A-Z][a-zA-Z0-9.-]*(?: [A-Z][a-zA-Z0-9.-]*){0,4}) "
    r"(?P<action>raises|cuts) quarterly dividend to (?P<amount>\$[0-9]+(?:\.[0-9]+)?)"
)


def validated(title, result):
    match = DIVIDEND.fullmatch(title)
    if not match or not isinstance(result, str):
        return None
    action = "인상" if match["action"] == "raises" else "인하"
    expected = f"{match['company']} 분기 배당금 {match['amount']}로 {action}"
    return expected if result.strip() == expected else None


@dataclass(frozen=True)
class Translator:
    model: Callable[[str], Awaitable[str]]
    take_automatic_budget: Callable[[], bool]
    approved: bool = False
    timeout: float = 5

    def allowed(self, row, enabled):
        permit = rights(row["source"], as_headline(row), enabled=enabled)
        return (
            self.approved
            and row["source"] in enabled
            and permit.display_title
            and permit.model
            and bool(row["fresh"])
            and DIVIDEND.fullmatch(row["title"]) is not None
        )

    def claim(self, cache, enabled, now):
        if not self.approved:
            return None
        with cache.transaction() as c:
            candidates = c.execute(
                """SELECT i.* FROM items i WHERE i.fresh=1
             AND i.published>? AND i.published<=? AND NOT EXISTS (
             SELECT 1 FROM translations t WHERE t.source=i.source AND t.title=i.title)
             ORDER BY i.published DESC""",
                (stamp(now - timedelta(days=1)), stamp(now)),
            )
            for row in candidates:
                if self.allowed(row, enabled):
                    c.execute(
                        "INSERT INTO translations VALUES(?,?,?,NULL)",
                        (row["source"], row["title"], stamp(now)),
                    )
                    return row
        return None

    async def run_one(self, cache, enabled, clock):
        row = await asyncio.to_thread(self.claim, cache, enabled, clock())
        if row is None:
            return "skipped"
        key, title = row["source"], row["title"]
        try:
            if not self.take_automatic_budget():
                # No outbound request. Leave this title eligible for the next budget period.
                with cache.transaction() as c:
                    c.execute("DELETE FROM translations WHERE source=? AND title=?", (key, title))
                return "budget"
            async with asyncio.timeout(self.timeout):
                answer = await self.model(title)
            result = validated(title, answer)
        except Exception:  # noqa: BLE001 - model callbacks must not interrupt collection.
            # Treat ambiguous transport outcomes as spent; never replay a timed-out call.
            return "unavailable"
        if result is None:
            return "invalid"
        with cache.transaction() as c:
            changed = c.execute(
                """UPDATE translations SET result=? WHERE source=? AND title=?
                         AND EXISTS (SELECT 1 FROM items WHERE source=? AND title=? AND fresh=1)""",
                (result, key, title, key, title),
            ).rowcount
        return "translated" if changed else "superseded"
