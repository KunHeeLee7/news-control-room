-- Only run via Database.upgrade on a checked copy. Keep article IDs and every existing column.
CREATE TABLE articles_v4 (
 id INTEGER PRIMARY KEY,
 source_id INTEGER NOT NULL, source_kind TEXT NOT NULL,
 event_id TEXT REFERENCES events(id),
 url TEXT NOT NULL UNIQUE CHECK(length(trim(url))>0),
 publisher TEXT NOT NULL, title TEXT NOT NULL, title_ko TEXT,
 body_text TEXT, content_hash TEXT, origin_key TEXT, title_key TEXT, priority INTEGER NOT NULL DEFAULT 0,
 published_at TEXT NOT NULL, collected_at TEXT NOT NULL,
 relation TEXT CHECK(relation IN ('신규','중복','후속')),
 state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','processing','done','failed','excluded')),
 tries INTEGER NOT NULL DEFAULT 0 CHECK(tries>=0),
 lease_until TEXT, next_try_at TEXT, last_error TEXT,
 index_state TEXT NOT NULL DEFAULT 'pending' CHECK(index_state IN ('pending','done','failed')),
 FOREIGN KEY(source_id,source_kind) REFERENCES sources(id,kind),
 CHECK(source_kind='official' OR (body_text IS NULL AND (relation IS NULL OR relation!='후속'))),
 CHECK(state!='excluded' OR (event_id IS NULL AND relation IS NULL AND last_error IS NULL AND next_try_at IS NULL)),
 CHECK(state!='done' OR (event_id IS NOT NULL AND relation IS NOT NULL)),
 CHECK((state='processing')=(lease_until IS NOT NULL)),
 UNIQUE(id,event_id), UNIQUE(id,event_id,source_kind)
);

INSERT INTO articles_v4 SELECT * FROM articles;
DROP TABLE articles;
ALTER TABLE articles_v4 RENAME TO articles;
CREATE INDEX ix_articles_queue ON articles(state,next_try_at,lease_until,id);
CREATE INDEX ix_articles_event ON articles(event_id,published_at DESC);
