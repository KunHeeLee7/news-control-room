"""Create a self-contained snapshot of the five UI fixtures. No live network."""

import json
from datetime import timedelta
from pathlib import Path

from .db import CARD_FIELDS, DEMO, Database, stamp, tick, time_of


def seed(path=DEMO, now=None):
    db = Database(path, demo=True)
    cards = json.loads(Path(__file__).with_name("demo.json").read_text(encoding="utf-8"))
    now = time_of(now)
    shift = now - time_of("2026-12-24T07:00:00+09:00")
    with db.transaction(True) as c:
        existing = c.execute("SELECT id,created_at FROM events").fetchall()
        if existing:
            if {row["id"] for row in existing} != {e["id"] for e in cards}:
                raise ValueError("Unexpected demo contents")
            # Rebase only the original demo without discarding user data.
            if now - time_of(existing[0]["created_at"]) < timedelta(hours=12):
                return db
            if c.execute("SELECT count(*) FROM event_versions").fetchone()[0] != len(cards):
                raise ValueError("Demo was modified. Use another demo path.")
            at = tick(c, now)
            for row in existing:
                eid = row["id"]
                delta = now - time_of(row["created_at"])
                for table in ("events", "articles", "event_updates"):
                    key = "id" if table == "events" else "event_id"
                    rows = c.execute(
                        f"SELECT id,published_at FROM {table} WHERE {key}=?", (eid,)
                    ).fetchall()
                    for item in rows:
                        c.execute(
                            f"UPDATE {table} SET published_at=? WHERE id=?",
                            (stamp(time_of(item["published_at"]) + delta), item["id"]),
                        )
                c.execute(
                    "UPDATE events SET created_at=?,changed_at=?,index_state='pending' WHERE id=?",
                    (at, at, eid),
                )
                snapshot = dict(c.execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone())
                c.execute(
                    "UPDATE event_versions SET changed_at=?,snapshot_json=? WHERE event_id=?",
                    (at, json.dumps(snapshot, ensure_ascii=False), eid),
                )
            c.execute("UPDATE articles SET collected_at=?,index_state='pending'", (at,))
            c.execute("UPDATE sources SET last_success_at=?", (at,))
            return db
        at = tick(c, now)
        for e in cards:
            published = time_of(e["published_at"]) + shift
            eid = e["id"]
            fields = {k: e[k] for k in CARD_FIELDS if k != "importance_reason"}
            fields.update(
                id=eid,
                status=e["status"],
                published_at=stamp(published),
                created_at=at,
                changed_at=at,
                compare_title=e["compare_title"],
                compare_json=json.dumps(e["compare"], ensure_ascii=False),
                example_question=e.get("example_question"),
                importance_reason="시연용 중요도",
                reliability=e["reliability"],
                buzz=e["buzz"],
                verification="official",
                verification_reason="시연용 공식 링크",
            )
            c.execute(
                f"INSERT INTO events ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})",
                tuple(fields.values()),
            )
            for kind, links in [("official", e["updates"]), ("news", e["related"])]:
                for n, link in enumerate(links):
                    pub = link.get("source") or link["publisher"]
                    c.execute(
                        """INSERT INTO sources(name,kind,feed_url,interval_min,last_success_at)
                        VALUES(?,?,?,?,?) ON CONFLICT(name) DO NOTHING""",
                        (
                            pub,
                            kind,
                            "https://example.org/demo/" + pub,
                            1 if kind == "official" else 15,
                            at,
                        ),
                    )
                    sid = c.execute("SELECT id FROM sources WHERE name=?", (pub,)).fetchone()[0]
                    title = link.get("title_ko", e["title_ko"])
                    date = stamp(published - timedelta(days=28 * n if kind == "official" else 0))
                    aid = c.execute(
                        """INSERT INTO articles(source_id,source_kind,event_id,url,publisher,
                        title,title_ko,priority,published_at,collected_at,relation,state)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,'done')""",
                        (
                            sid,
                            kind,
                            eid,
                            link["url"],
                            pub,
                            title,
                            title,
                            len(links) - n,
                            date,
                            at,
                            "중복" if kind == "news" else "신규" if n else e["status"],
                        ),
                    ).lastrowid
                    if kind == "official":
                        label = link["label"].split(" · ")[-1] if " · " in link["label"] else "발표"
                        c.execute(
                            "INSERT INTO event_updates(event_id,article_id,change_ko,published_at) VALUES (?,?,?,?)",
                            (eid, aid, label, date),
                        )
                        if n == 0:
                            # The mock supplies today's card only, not earlier revisions.
                            snapshot = dict(
                                c.execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone()
                            )
                            c.execute(
                                """INSERT INTO event_versions(event_id,revision,article_id,action,snapshot_json,changed_at)
                                VALUES (?,1,?,'create',?,?)""",
                                (eid, aid, json.dumps(snapshot, ensure_ascii=False), at),
                            )
    return db


if __name__ == "__main__":
    db = seed()
    lists = db.load_lists()
    print(db.path, {k: len(lists[k]) for k in ("fresh", "past", "major")})
