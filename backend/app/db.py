"""SQLite storage. One short transaction per call, no network under a DB lock."""

import hashlib
import json
import sqlite3
import threading
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from . import snapshots, storage_policy
from .budgets import remaining
from .rules import title_matcher, topic_key

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / "data/news.sqlite3"
DEMO = ROOT / "data/demo.sqlite3"
KST = timezone(timedelta(hours=9))
APP_ID = snapshots.APP_ID
CARD_FIELDS = (
    "title_ko",
    "summary_ko",
    "key_label",
    "key_value",
    "why_ko",
    "good_ko",
    "worry_ko",
    "importance",
    "importance_reason",
)
TOPIC = ("country", "institution", "indicator", "period_key")
META = (*TOPIC, "release_stage")


class EventCandidates(list):
    """Keep the server's exact lookup parameters even when the result was empty."""

    def __init__(self, rows, params):
        super().__init__(dict(row) for row in rows)
        self.params = params

    def scoped_card(self, card):
        # A late change of scope requires a new lookup, not just a different INSERT.
        result = dict(card)
        for key in ("country", "institution"):
            value = topic_key(card.get(key))
            if value and value != topic_key(self.params[key]):
                raise ValueError(f"Conflicting event metadata: {key}")
            result[key] = self.params[key]
        return result


def time_of(value=None):
    if value is None:
        return datetime.now(UTC)
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if value.tzinfo is None:
        raise ValueError("A timezone is required")
    return value.astimezone(UTC)


def stamp(value=None):
    return time_of(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def local(value):
    return time_of(value).astimezone(KST).isoformat() if value else None


def release_label(published_at, change_ko):
    """API format: '12월 23일 22:30 발표' or '12월 23일 22:30 · 3차 발표'."""
    t = time_of(published_at).astimezone(KST)
    when = f"{t.month}월 {t.day}일 {t:%H:%M}"
    return f"{when} 발표" if change_ko == "발표" else f"{when} · {change_ko}"


def safe_url(value):
    url = urlsplit(value.strip())
    if url.scheme not in ("http", "https") or not url.hostname or url.username is not None:
        raise ValueError("Expected public HTTP(S) URL")
    return url._replace(fragment="").geturl()


def tick(c, now, *, advance=True):
    """Writes must follow the last cursor. Repeated polls need not move past wall time."""
    last = c.execute("SELECT watermark FROM service_state").fetchone()[0]
    floor = time_of(last)
    if advance:
        floor += timedelta(microseconds=1)
    value = stamp(max(time_of(now), floor))
    c.execute("UPDATE service_state SET watermark=?", (value,))
    return value


class InvalidSince(ValueError):
    """An invalid polling cursor, distinct from corrupt stored data."""


class StaleWork(Exception):
    """The lease expired or a different worker has taken over."""


class StaleCandidate(Exception):
    """A newer card was published while the worker evaluated the candidates."""


class Database:
    def __init__(self, path=LIVE, *, demo=False):
        self.path = Path(path).resolve()
        self.demo = demo
        self._batch = threading.local()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            storage_policy.check_space(self.path.parent)
        with closing(self._connect()) as c:
            if (
                c.execute("PRAGMA user_version").fetchone()[0] == 0
                and c.execute("PRAGMA application_id").fetchone()[0] == 0
                and not c.execute("SELECT 1 FROM sqlite_schema").fetchone()
            ):
                c.executescript(snapshots.V1_SQL.read_text(encoding="utf-8"))
                if demo:
                    c.execute("UPDATE service_state SET mode='demo'")
                self.upgrade()
            else:
                snapshots.validate(c, demo=demo)

    def upgrade(self):
        """Upgrade explicitly, keeping every migration in one transaction."""
        # v4 rebuilds the referenced articles table. Disable FK actions on this
        # private connection only. Verify all references before commit, then close it.
        with closing(self._connect()) as c, c:
            c.execute("PRAGMA foreign_keys=OFF")
            c.execute("BEGIN IMMEDIATE")
            version = snapshots.validate(c, demo=self.demo)
            if version == snapshots.LATEST_VERSION:
                return False
            # Rebuilding articles drops its indexes. Preserve user-created indexes
            # alongside the standard queue and event indexes recreated by v4.
            extra_indexes = c.execute(
                """SELECT sql FROM sqlite_schema WHERE type='index' AND tbl_name='articles'
                   AND sql IS NOT NULL AND name NOT IN ('ix_articles_queue','ix_articles_event')"""
            ).fetchall()
            # executescript() would commit before the DDL. Keep the BEGIN IMMEDIATE lock.
            for target, path in snapshots.migrations():
                if target <= version:
                    continue
                statement = ""
                for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        c.execute(statement)
                        statement = ""
                if statement.strip():
                    raise ValueError(f"Incomplete v{target} migration")
                if target == 4:
                    for index in extra_indexes:
                        c.execute(index["sql"])
                c.execute(f"PRAGMA user_version={target}")
                snapshots.validate(c, demo=self.demo)
            snapshots.check_integrity(c)
            return True

    def _connect(self):
        c = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        return c

    @contextmanager
    def batch_connection(self):
        """Reuse the worker thread's handle for one batch, never a transaction."""
        if hasattr(self._batch, "connection"):
            raise RuntimeError("Nested batch")
        with closing(self._connect()) as connection:
            self._batch.connection = connection
            try:
                yield
            finally:
                del self._batch.connection

    @contextmanager
    def transaction(self, write=False):
        if write:
            storage_policy.check_space(self.path.parent)
        handle = getattr(self._batch, "connection", None)
        if handle is not None and not handle.in_transaction:
            with handle:
                handle.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield handle
            return
        with closing(self._connect()) as c, c:
            c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield c

    def source(self, name, kind, feed_url, interval_min):
        with self.transaction(True) as c:
            feed_url = safe_url(feed_url)
            c.execute(
                """INSERT INTO sources(name,kind,feed_url,interval_min) VALUES(?,?,?,?)
                         ON CONFLICT(feed_url) DO NOTHING""",
                (name, kind, feed_url, interval_min),
            )
            row = c.execute("SELECT * FROM sources WHERE feed_url=?", (feed_url,)).fetchone()
            if row["kind"] != kind or row["name"] != name:
                raise ValueError("Source metadata mismatch")
            return row["id"]

    def source_error(self, source_id, code):
        with self.transaction(True) as c:
            if not c.execute("UPDATE sources SET last_error=? WHERE id=?", (code, source_id)).rowcount:
                raise KeyError(source_id)

    def save_batch(self, source_id, items, cursor=None, *, now=None):
        """Store only allowed inputs. A changed URL body is reported, not overwritten."""
        new, changed = [], []
        with self.transaction(True) as c:
            at = stamp(now)
            row = c.execute("SELECT kind FROM sources WHERE id=? AND enabled=1", (source_id,)).fetchone()
            if not row:
                raise KeyError(source_id)
            for item in items:
                if not item.get("published_at") or not item["title"].strip():
                    raise ValueError("Publication time and title are required")
                url = safe_url(item["url"])
                body = item.get("body")
                digest = hashlib.sha256((item["title"] + "\n" + (body or "")).encode()).hexdigest()
                result = c.execute(
                    """INSERT INTO articles(source_id,source_kind,url,publisher,title,title_ko,
                    body_text,content_hash,origin_key,title_key,priority,published_at,collected_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(url) DO NOTHING""",
                    (
                        source_id,
                        row[0],
                        url,
                        item["publisher"],
                        item["title"],
                        item.get("title_ko"),
                        body,
                        digest,
                        item.get("origin_key"),
                        item.get("title_key"),
                        item.get("priority", 0),
                        stamp(item["published_at"]),
                        at,
                    ),
                )
                if result.rowcount:
                    new.append(result.lastrowid)
                elif (
                    c.execute("SELECT content_hash FROM articles WHERE url=?", (url,)).fetchone()[0]
                    != digest
                ):
                    changed.append(url)
            c.execute(
                """UPDATE sources SET cursor_value=coalesce(?,cursor_value),
                        last_success_at=?,last_error=NULL WHERE id=?""",
                (cursor, at, source_id),
            )
        return {"new": new, "changed": changed}

    def claim_next(self, now=None, lease_seconds=300, *, prefer=()):
        """Keep scheduled articles pending without consuming a try before publication."""
        if lease_seconds <= 0:
            raise ValueError("Invalid lease")
        with self.transaction(True) as c:
            at = stamp(now)
            until = stamp(time_of(at) + timedelta(seconds=lease_seconds))
            c.execute(
                """UPDATE articles SET state='failed',lease_until=NULL,last_error='lease_expired'
                       WHERE state='processing' AND lease_until<=? AND tries>=3""",
                (at,),
            )
            order = "published_at,id"
            if prefer:
                # Values come from the company registry. Mentions only affect queue order.
                marks = ",".join("?" for _ in prefer)
                order = f"""EXISTS (SELECT 1 FROM companies co WHERE co.company_id IN ({marks})
                    AND instr(lower(title || ' ' || coalesce(body_text,'')),lower(co.name_en)) > 0)
                    DESC, published_at DESC, id"""
            job = c.execute(
                f"""SELECT * FROM articles WHERE published_at<=? AND (
                    (state='pending' AND (next_try_at IS NULL OR next_try_at<=?))
                    OR (state='processing' AND lease_until<=?)
                ) ORDER BY {order} LIMIT 1""",
                (at, at, at, *prefer),
            ).fetchone()
            if not job:
                return None
            c.execute(
                """UPDATE articles SET state='processing',tries=tries+1,lease_until=?,
                       next_try_at=NULL WHERE id=?""",
                (until, job["id"]),
            )
            return {
                "article_id": job["id"],
                "kind": job["source_kind"],
                "source_id": job["source_id"],
                "publisher": job["publisher"],
                "title": job["title"],
                "published_at": job["published_at"],
                "url": job["url"],
                "body": job["body_text"],
                "tries": job["tries"] + 1,
                "lease_until": until,
            }

    @staticmethod
    def _owned(c, aid, tries, at):
        row = c.execute(
            """SELECT * FROM articles WHERE id=? AND state='processing'
            AND tries=? AND lease_until>?""",
            (aid, tries, at),
        ).fetchone()
        if not row:
            raise StaleWork(aid)
        return row

    def exclude_article(self, article_id, expected_tries, *, now=None):
        """Finish an out-of-scope item without inventing an event or a model error."""
        with self.transaction(True) as c:
            at = stamp(now)
            article = self._owned(c, article_id, expected_tries, at)
            if article["published_at"] > at:
                raise StaleWork(article_id)
            c.execute(
                """UPDATE articles SET state='excluded', lease_until=NULL,
                   last_error=NULL, next_try_at=NULL WHERE id=?""",
                (article_id,),
            )

    def mark_failure(self, article_id, expected_tries, error_code, retry_at=None, *, now=None):
        with self.transaction(True) as c:
            self._owned(c, article_id, expected_tries, stamp(now))
            retry = (
                stamp(retry_at)
                if retry_at and (expected_tries < 3 or error_code == "quota_exhausted")
                else None
            )
            state = "pending" if retry else "failed"
            c.execute(
                """UPDATE articles SET state=?,last_error=?,lease_until=NULL,next_try_at=?
                        WHERE id=?""",
                (state, error_code, retry, article_id),
            )
            return state

    def find_candidates(self, title, *, country=None, institution=None, indicator=None, period_key=None):
        """Return up to five current cards, with no model calls or vector search."""
        with self.transaction() as c:
            return self._rank_candidates(
                c,
                title,
                stamp(),
                country=country,
                institution=institution,
                indicator=indicator,
                period_key=period_key,
            )

    @staticmethod
    def _rank_candidates(c, title, at, *, country, institution, indicator, period_key):
        """Rank either live tables or a frozen pair of evaluation views."""
        params = {
            "country": topic_key(country),
            "institution": topic_key(institution),
            "indicator": topic_key(indicator),
            "period_key": topic_key(period_key),
        }
        # Only fixed column names enter SQL. Unknown fields neither match nor conflict.
        conditions = [
            f"(topic({key}) IS NULL OR topic({key})=:{key})" for key in TOPIC if params[key] is not None
        ]
        where = " AND ".join(conditions) or "1"
        params["now"] = at
        c.create_function("topic", 1, topic_key, deterministic=True)
        c.create_function("headline", 1, title_matcher(title), deterministic=True)
        rows = c.execute(
            f"""WITH ranked AS (
                SELECT id AS event_id, revision, title_ko, summary_ko, published_at,
                       country, institution, indicator, period_key, release_stage,
                       CASE WHEN topic(indicator)=:indicator AND topic(period_key)=:period_key
                                 AND topic(institution)=:institution THEN 3
                            WHEN topic(indicator)=:indicator AND topic(period_key)=:period_key THEN 2
                            WHEN topic(indicator)=:indicator AND topic(institution)=:institution THEN 1
                            ELSE 0 END AS topic_rank,
                       max(headline(e.title_ko), coalesce((
                           SELECT max(max(headline(a.title), headline(a.title_ko)))
                           FROM articles a WHERE a.event_id=e.id AND a.state='done' AND a.published_at<=:now
                       ), 0)) AS title_rank
                FROM events e WHERE e.published_at<=:now AND ({where})
            )
            SELECT * FROM ranked WHERE topic_rank>0 OR title_rank>0
            ORDER BY topic_rank DESC, title_rank DESC, published_at DESC, event_id
            LIMIT 5""",
            params,
        )
        return [dict(row) for row in rows]

    def compare_candidates(
        self,
        published_at,
        *,
        indicator=None,
        period_key=None,
        country=None,
        institution=None,
        days=7,
        limit=20,
    ):
        """Only compare cards within the supplied reporting scope. Missing is not a wildcard."""
        at = time_of(published_at)
        params = {
            "start": stamp(at - timedelta(days=days)),
            "end": stamp(at + timedelta(days=days)),
            "at": stamp(at),
            "indicator": indicator,
            "period": period_key,
            "country": country,
            "institution": institution,
            "limit": limit,
        }
        with self.transaction() as c:
            return self._compare(c, params)

    @staticmethod
    def _compare(c, params):
        c.create_function("topic", 1, topic_key, deterministic=True)
        columns = """SELECT id AS event_id, revision, title_ko, summary_ko, published_at,
                     indicator, period_key, country, institution, release_stage,
                     EXISTS(SELECT 1 FROM event_updates u WHERE u.event_id=events.id) AS has_official"""
        scope = """ FROM events WHERE topic(country) IS topic(:country)
                    AND topic(institution) IS topic(:institution) """
        if params["indicator"] and params["period"]:
            exact = c.execute(
                columns
                + ", 1 AS same_topic"
                + scope
                + """AND indicator=:indicator AND period_key=:period
                     ORDER BY published_at DESC, id LIMIT 1""",
                params,
            ).fetchall()
            if exact:
                return EventCandidates(exact, params)
        rows = c.execute(
            columns
            + ", 0 AS same_topic"
            + scope
            + """AND published_at>=:start AND published_at<=:end
                 AND (:indicator IS NULL OR indicator IS NULL OR indicator=:indicator)
                 AND (:period IS NULL OR period_key IS NULL OR period_key=:period)
                 ORDER BY (:indicator IS NOT NULL AND indicator IS :indicator) DESC,
                          abs(julianday(published_at)-julianday(:at)), id LIMIT :limit""",
            params,
        )
        return EventCandidates(rows, params)

    @staticmethod
    def _same_topic(c, target, topic):
        """Use the same reporting scope when checking concurrent topic assignments."""
        if not topic["indicator"] or not topic["period_key"]:
            return set()
        rows = c.execute(
            "SELECT id, country, institution FROM events WHERE indicator=? AND period_key=? AND id<>?",
            (topic["indicator"], topic["period_key"], target),
        )
        return {
            row["id"]
            for row in rows
            if all(topic_key(row[k]) == topic_key(topic[k]) for k in ("country", "institution"))
        }

    def apply_result(
        self, article_id, expected_tries, decision, now=None, *, new_id=None, candidates=None
    ):
        """Accept a validated decision from the pipeline, not raw LLM output."""
        with self.transaction(True) as c:
            at = stamp(now)
            article = self._owned(c, article_id, expected_tries, at)
            # A worker may hold an old lease or see the clock move back during inference.
            if article["published_at"] > at:
                raise StaleWork(article_id)
            action = decision["action"]
            relation = decision["relation"]
            target = decision.get("target_event_id")
            official = article["source_kind"] == "official"
            incoming = decision.get("card") or {}
            if isinstance(candidates, EventCandidates):
                if candidates.params["at"] != article["published_at"]:
                    raise StaleCandidate(article_id)
                incoming = candidates.scoped_card(incoming)
                # Re-read inside BEGIN IMMEDIATE. Another worker can publish a policy story
                # with no indicator or period while the model is deciding to create a card.
                if action == "create" and self._compare(c, candidates.params) != candidates:
                    raise StaleCandidate(article_id)
            if action == "create":
                if target is not None or relation != "신규":
                    raise ValueError("New article expected")
                target = new_id or uuid4().hex
                if target == "new" or any(x in target for x in "/,#?"):
                    raise ValueError("Invalid event ID")
                prev = None
            else:
                prev = c.execute("SELECT * FROM events WHERE id=?", (target,)).fetchone()
                if not prev:
                    raise KeyError(target)
                if candidates is not None:
                    # Keep the server's original candidate list separate from the decision.
                    chosen = next((item for item in candidates if item["event_id"] == target), None)
                    if chosen is None:
                        raise ValueError("Target outside candidate list")
                    if any(chosen.get(key, prev[key]) != prev[key] for key in ("revision", *TOPIC)):
                        raise StaleCandidate(target)
                for key in TOPIC:
                    before, after = topic_key(prev[key]), topic_key(incoming.get(key))
                    if before and after and before != after:
                        raise ValueError(f"Conflicting event metadata: {key}")
                if relation not in ("중복", "후속") or action not in ("update", "attach", "promote"):
                    raise ValueError("Invalid action")
                if not official and (action != "attach" or relation != "중복"):
                    raise ValueError("Only official releases can revise cards")
                if action == "update" and relation != "후속":
                    raise ValueError("Follow-up expected")
                has_official_card = c.execute(
                    "SELECT 1 FROM event_versions v JOIN articles a ON a.id=v.article_id WHERE v.event_id=? AND a.source_kind='official'",
                    (target,),
                ).fetchone()
                if action == "promote" and has_official_card:
                    raise ValueError("Already based on official release")
                if action == "update":
                    if not has_official_card:
                        # News often carries a later time than the release it reports.
                        action = "promote"
                    elif (
                        len((article["body_text"] or "").strip()) < 600
                        or article["published_at"] < prev["published_at"]
                    ):
                        action = "attach"
            for ref in decision.get("evidence_article_ids", []):
                if ref != article_id and (
                    not prev
                    or not c.execute(
                        "SELECT 1 FROM articles WHERE id=? AND event_id=?", (ref, target)
                    ).fetchone()
                ):
                    raise ValueError("Unrelated evidence")
            topic = {
                key: incoming[key] if topic_key(incoming.get(key)) else prev[key] if prev else None
                for key in TOPIC
            }
            # The first headline often omits the period. Learn it from a later one on the same indicator.
            learns = (
                action == "attach"
                and topic_key(topic["period_key"])
                and not topic_key(prev["period_key"])
                and topic_key(prev["indicator"])
                and prev["indicator"] == incoming.get("indicator")
            )
            if action != "attach" or learns:
                twins = self._same_topic(c, target, topic)
                seen = {
                    item["event_id"]
                    for item in candidates or []
                    if all(item.get(key) == topic[key] for key in ("indicator", "period_key"))
                }
                if candidates is not None and twins - seen:
                    # Another worker gave this topic to a card after the candidates were read.
                    raise StaleCandidate(target)
                learns = learns and not twins
            if action != "attach":
                card = incoming
                data = {k: card[k] for k in CARD_FIELDS}
                if (
                    not all(isinstance(v, str) for k, v in data.items() if k != "importance")
                    or not data["title_ko"].strip()
                ):
                    raise ValueError("Invalid card")
                compare = card.get("compare", [])
                if not isinstance(compare, list) or not all(
                    isinstance(x, dict) and all(isinstance(x.get(k), str) for k in ("label", "value"))
                    for x in compare
                ):
                    raise ValueError("Invalid comparison")
                for key in TOPIC:
                    value = card.get(key)
                    data[key] = value if topic_key(value) else (prev[key] if prev else None)
                data["release_stage"] = card.get(
                    "release_stage", prev["release_stage"] if prev else None
                )
                data.update(
                    compare_title=card.get("compare_title", ""),
                    compare_json=json.dumps(compare, ensure_ascii=False),
                    example_question=card.get("example_question"),
                    status="후속" if action == "update" else "신규",
                    revision=prev["revision"] + 1 if prev else 1,
                    changed_at=tick(c, at),
                    published_at=article["published_at"],
                    index_state="pending",
                )
                if prev:
                    c.execute(
                        "UPDATE events SET " + ",".join(f"{k}=?" for k in data) + " WHERE id=?",
                        (*data.values(), target),
                    )
                else:
                    data.update(id=target, created_at=at, reliability=0.2, buzz=0)
                    c.execute(
                        f"INSERT INTO events ({','.join(data)}) VALUES ({','.join('?' for _ in data)})",
                        tuple(data.values()),
                    )
            elif learns:
                c.execute("UPDATE events SET period_key=? WHERE id=?", (incoming["period_key"], target))
            c.execute(
                """UPDATE articles SET event_id=?,relation=?,state='done',lease_until=NULL,last_error=NULL,
                title_ko=coalesce(?,title_ko) WHERE id=?""",
                (target, relation, decision.get("title_ko"), article_id),
            )
            if official:
                c.execute(
                    """INSERT INTO event_updates(event_id,article_id,change_ko,published_at) VALUES (?,?,?,?)""",
                    (target, article_id, decision.get("change_ko") or "발표", article["published_at"]),
                )
            self._score(c, target, at)
            event = dict(c.execute("SELECT * FROM events WHERE id=?", (target,)).fetchone())
            if action != "attach":
                c.execute(
                    "INSERT INTO event_versions VALUES (?,?,?,?,?,?,?,?)",
                    (
                        target,
                        event["revision"],
                        article_id,
                        action,
                        json.dumps(event, ensure_ascii=False),
                        event["changed_at"],
                        decision.get("model"),
                        decision.get("prompt_version"),
                    ),
                )
            return {
                "event_id": target,
                "action": action,
                "revision": event["revision"],
                "changed_at": event["changed_at"],
            }

    @staticmethod
    def _score(c, eid, now):
        from .rules import score

        rows = c.execute("SELECT * FROM articles WHERE event_id=?", (eid,))
        reliability, buzz, verified, reason = score(rows, time_of(now))
        current = c.execute("SELECT verification FROM events WHERE id=?", (eid,)).fetchone()[0]
        if current in ("conflict", "cross_checked"):
            c.execute("UPDATE events SET buzz=? WHERE id=?", (buzz, eid))
            return
        c.execute(
            """UPDATE events SET reliability=?,buzz=?,verification=?,verification_reason=?
                     WHERE id=?""",
            (reliability, buzz, verified, reason, eid),
        )

    def review(self, event_id, verification, reason, reliability):
        """Persist human evidence review separately from automatic article counts."""
        if (
            verification not in ("conflict", "cross_checked")
            or not reason.strip()
            or not 0 <= reliability < 1
        ):
            raise ValueError("Explicit review needs a reason and a score below 1")
        with self.transaction(True) as c:
            if not c.execute(
                "UPDATE events SET verification=?,verification_reason=?,reliability=? WHERE id=?",
                (verification, reason, reliability, event_id),
            ).rowcount:
                raise KeyError(event_id)

    def clear_review(self, event_id, now=None):
        with self.transaction(True) as c:
            if not c.execute(
                "UPDATE events SET verification='checking' WHERE id=?", (event_id,)
            ).rowcount:
                raise KeyError(event_id)
            self._score(c, event_id, now)

    def refresh_scores(self, now=None):
        with self.transaction(True) as c:
            if c.execute("SELECT mode FROM service_state").fetchone()[0] == "demo":
                return  # Demo scores are fixed, not derived from its few links.
            for row in c.execute(
                "SELECT id FROM events WHERE buzz>0 OR published_at>?",
                (stamp(time_of(now) - timedelta(days=1)),),
            ).fetchall():
                self._score(c, row[0], now)

    @staticmethod
    def _view(c, row, now):
        from .rules import place

        data = dict(row)
        data["compare"] = json.loads(data.pop("compare_json"))
        for k in (
            *META,
            "created_at",
            "changed_at",
            "revision",
            "index_state",
            "verification",
            "verification_reason",
            "importance_reason",
        ):
            data.pop(k)
        data["published_at"] = local(data["published_at"])
        data["place"], data["major"] = place(row, time_of(now))
        data["updates"] = [
            {
                "source": r["name"],
                "label": release_label(r["published_at"], r["change_ko"]),
                "url": r["url"],
            }
            for r in c.execute(
                """SELECT s.name,u.published_at,u.change_ko,a.url FROM event_updates u
                  JOIN articles a ON u.article_id=a.id JOIN sources s ON s.id=a.source_id
                  WHERE u.event_id=? AND u.published_at<=? ORDER BY u.published_at DESC,u.id DESC""",
                (row["id"], now),
            )
        ]
        data["related"] = [
            dict(r)
            for r in c.execute(
                """SELECT publisher,coalesce(title_ko,title) title_ko,url FROM (
            SELECT *,row_number() OVER (PARTITION BY publisher ORDER BY published_at DESC,id DESC) rn
            FROM articles WHERE event_id=? AND source_kind='news' AND published_at<=?)
            WHERE rn=1 ORDER BY priority DESC,published_at DESC,id DESC LIMIT 3""",
                (row["id"], now),
            )
        ]
        return data

    def check_feed(self):
        """Probe the feed tables without changing the notification watermark."""
        with self.transaction() as c:
            c.execute("SELECT id FROM events ORDER BY published_at DESC LIMIT 1").fetchone()
            c.execute("SELECT name, last_error FROM sources LIMIT 1").fetchone()
            c.execute("SELECT id, event_id FROM articles LIMIT 1").fetchone()
            c.execute("SELECT event_id FROM event_updates LIMIT 1").fetchone()
            if c.execute("SELECT watermark FROM service_state WHERE id=1").fetchone() is None:
                raise sqlite3.DatabaseError("Missing feed state")

    def load_event(self, event_id, now=None, *, include_revision=False):
        with self.transaction() as c:
            at = stamp(now)
            row = c.execute(
                "SELECT * FROM events WHERE id=? AND published_at<=?", (event_id, at)
            ).fetchone()
            if row is None:
                return None
            data = self._view(c, row, at)
            if include_revision:
                # Read the revision from the very same row as the displayed body.
                data["revision"] = row["revision"]
            return data

    def load_lists(self, now=None):
        with self.transaction(True) as c:
            at = stamp(now)
            checked = tick(c, at, advance=False)
            cutoff = stamp(time_of(at) - timedelta(hours=24))

            def cards(where, args=(), limit=""):
                return [
                    self._view(c, r, at)
                    for r in c.execute(
                        "SELECT * FROM events WHERE published_at<=? AND "
                        + where
                        + " ORDER BY published_at DESC,id "
                        + limit,
                        (at, *args),
                    )
                ]

            fresh = cards("importance>=3 AND published_at>?", (cutoff,))
            fresh.sort(key=lambda x: (x["major"], x["buzz"]), reverse=True)
            return {
                "checked_at": local(checked),
                "fresh": fresh,
                "past": cards("importance>=3 AND published_at<=?", (cutoff,), "LIMIT 50"),
                "major": cards(
                    "importance>=4 AND reliability>=0.5 AND verification!='conflict'", limit="LIMIT 10"
                ),
                "sources": [
                    {
                        "name": r["name"],
                        "ok": not r["last_error"],
                        "last_success_at": local(r["last_success_at"]),
                    }
                    for r in c.execute("SELECT * FROM sources WHERE enabled=1 ORDER BY id")
                ],
            }

    def changes_since(self, since, now=None):
        if not since:
            raise InvalidSince("since required")
        try:
            start = stamp(since)
        except (ValueError, OverflowError) as exc:
            raise InvalidSince("Invalid polling time") from exc
        with self.transaction(True) as c:
            at = stamp(now)
            checked = tick(c, at, advance=False)
            if start > checked:
                raise InvalidSince("since must not be in the future")
            # Older databases can contain cards written before their publication time.
            # A late import still notifies on change, an early card only on release.
            rows = c.execute(
                """SELECT * FROM events WHERE (changed_at>? OR published_at>?) AND changed_at<=?
                AND published_at>? AND published_at<=? AND importance>=3 ORDER BY changed_at DESC,id""",
                (start, start, checked, stamp(time_of(at) - timedelta(hours=24)), at),
            )
            return {"checked_at": local(checked), "events": [self._view(c, r, at) for r in rows]}

    def resolve_evidence(self, article_id, event_id):
        with self.transaction() as c:
            row = c.execute(
                """SELECT a.publisher,coalesce(a.title_ko,a.title) title,a.url,s.name,u.published_at,u.change_ko
                FROM articles a JOIN sources s ON s.id=a.source_id
                LEFT JOIN event_updates u ON u.article_id=a.id
                WHERE a.id=? AND a.event_id=? AND a.state='done' AND a.published_at<=?""",
                (article_id, event_id, stamp()),
            ).fetchone()
            if not row:
                return None
            if row["change_ko"]:
                source, label = row["name"], release_label(row["published_at"], row["change_ko"])
            else:
                source, label = row["publisher"], row["title"]
            return {"source": source, "label": label, "url": row["url"]}

    def reserve_call(
        self,
        scope,
        start,
        end,
        limit,
        request,
        *,
        now=None,
        minimum_remaining=1,
        task_limit=None,
        purpose=None,
    ):
        """One shared database per actual quota scope. Reserve before calling the model."""
        with self.transaction(True) as c:
            storage_policy.check_usage(self.path)
            at = stamp(now)
            if not stamp(start) <= at < stamp(end):
                raise ValueError("Invalid quota window")
            room = remaining(c, scope, stamp(start), stamp(end), limit, purpose)
            task = request["task"] if purpose is None else f"{purpose}:{request['task']}"
            if type(minimum_remaining) is not int or minimum_remaining < 1:
                raise ValueError("Invalid minimum remaining calls")
            if room < minimum_remaining:
                return None
            # Check and reserve under the same write lock. Even unfinished sends count.
            if task_limit is not None:
                if type(task_limit) is not int or task_limit < 1:
                    raise ValueError("Invalid task limit")
                prior = c.execute(
                    """SELECT count(*) FROM model_calls WHERE quota_scope=? AND task IN (?,?)
                       AND started_at>=? AND started_at<?""",
                    (scope, request["task"], task, stamp(start), stamp(end)),
                ).fetchone()[0]
                if prior >= task_limit:
                    return None
            request_id = uuid4().hex
            c.execute(
                """INSERT INTO model_calls(request_id,quota_scope,article_id,model,task,started_at)
                VALUES(?,?,?,?,?,?)""",
                (request_id, scope, request.get("article_id"), request["model"], task, at),
            )
            return request_id

    def finish_call(self, request_id, outcome, elapsed_ms, error_code=None):
        if outcome not in ("ok", "timeout", "error"):
            raise ValueError(outcome)
        with self.transaction(True) as c:
            if not c.execute(
                """UPDATE model_calls SET outcome=?,elapsed_ms=?,error_code=?
                   WHERE request_id=? AND outcome='started'""",
                (outcome, elapsed_ms, error_code, request_id),
            ).rowcount:
                raise KeyError(request_id)

    def requeue_index(self):
        """After losing Chroma, rebuild from SQLite without re-running card generation."""
        with self.transaction(True) as c:
            c.execute("UPDATE articles SET index_state='pending' WHERE state='done'")
            c.execute("UPDATE events SET index_state='pending'")

    def pending_index(self, limit=50):
        if not 1 <= limit <= 1000:
            raise ValueError(limit)
        with self.transaction() as c:
            rows = c.execute(
                """SELECT 'article' kind,id, event_id,1 revision,published_at,
                     coalesce(nullif(body_text,''),title) document,index_state FROM articles WHERE state='done'
                     AND index_state!='done'
                UNION ALL SELECT 'card',id,id,revision,published_at,title_ko||char(10)||summary_ko,index_state
                     FROM events WHERE index_state!='done'
                ORDER BY index_state DESC,published_at,kind,id LIMIT ?""",
                (limit,),
            )
            return [dict(r) for r in rows]

    def finish_index(self, job, *, ok=True):
        with self.transaction(True) as c:
            args = ("done" if ok else "failed", job["id"])
            if job["kind"] == "card":
                cur = c.execute(
                    "UPDATE events SET index_state=? WHERE id=? AND revision=?", (*args, job["revision"])
                )
            elif job["kind"] == "article":
                cur = c.execute("UPDATE articles SET index_state=? WHERE id=? AND state='done'", args)
            else:
                raise ValueError(job["kind"])
            return bool(cur.rowcount)

    def backup(self, destination):
        return snapshots.copy_verified(self.path, destination, demo=self.demo)

    @classmethod
    def restore(cls, source, destination, *, demo=False):
        """Restore into a new path. Never overwrite the running database."""
        snapshots.copy_verified(source, destination, demo=demo)
        return cls(destination, demo=demo)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Initialize or inspect the news database")
    parser.add_argument("--demo", action="store_true")
    options = parser.parse_args()
    db = Database(DEMO if options.demo else LIVE, demo=options.demo)
    with db.transaction() as conn:
        print(db.path)
        version = snapshots.validate(conn, demo=options.demo)
        print("version", version)
        for table in snapshots.TABLES[version]:
            print(table, conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
        print("integrity", conn.execute("PRAGMA integrity_check").fetchone()[0])
