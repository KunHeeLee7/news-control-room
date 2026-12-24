-- news-control-room | fresh SQLite DB only | migration 001
PRAGMA foreign_keys=ON;
PRAGMA journal_mode=WAL;
PRAGMA busy_timeout=5000;
BEGIN IMMEDIATE;

CREATE TABLE sources (
 id INTEGER PRIMARY KEY,
 name TEXT NOT NULL UNIQUE,
 kind TEXT NOT NULL CHECK(kind IN ('official','news')),
 feed_url TEXT NOT NULL UNIQUE,
 interval_min INTEGER NOT NULL CHECK(interval_min>0),
 enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
 cursor_value TEXT, last_success_at TEXT, last_error TEXT,
 UNIQUE(id,kind)
);

CREATE TABLE events (
 id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(id))>0),
 status TEXT NOT NULL CHECK(status IN ('신규','후속')),
 country TEXT, institution TEXT, indicator TEXT, period_key TEXT, release_stage TEXT,
 title_ko TEXT NOT NULL, summary_ko TEXT NOT NULL,
 key_label TEXT NOT NULL, key_value TEXT NOT NULL,
 compare_title TEXT NOT NULL DEFAULT '',
 compare_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(compare_json) AND json_type(compare_json)='array'),
 why_ko TEXT NOT NULL, good_ko TEXT NOT NULL, worry_ko TEXT NOT NULL,
 example_question TEXT, importance INTEGER NOT NULL CHECK(importance BETWEEN 1 AND 5),
 importance_reason TEXT NOT NULL,
 reliability REAL NOT NULL CHECK(reliability BETWEEN 0 AND 1),
 buzz REAL NOT NULL CHECK(buzz BETWEEN 0 AND 1),
 verification TEXT NOT NULL DEFAULT 'checking' CHECK(verification IN ('checking','official','cross_checked','conflict')),
 verification_reason TEXT NOT NULL DEFAULT '',
 published_at TEXT NOT NULL, changed_at TEXT NOT NULL, created_at TEXT NOT NULL,
 revision INTEGER NOT NULL DEFAULT 1 CHECK(revision>0),
 index_state TEXT NOT NULL DEFAULT 'pending' CHECK(index_state IN ('pending','done','failed'))
);

CREATE TABLE articles (
 id INTEGER PRIMARY KEY,
 source_id INTEGER NOT NULL, source_kind TEXT NOT NULL,
 event_id TEXT REFERENCES events(id),
 url TEXT NOT NULL UNIQUE CHECK(length(trim(url))>0),
 publisher TEXT NOT NULL, title TEXT NOT NULL, title_ko TEXT,
 body_text TEXT, content_hash TEXT, origin_key TEXT, title_key TEXT, priority INTEGER NOT NULL DEFAULT 0,
 published_at TEXT NOT NULL, collected_at TEXT NOT NULL,
 relation TEXT CHECK(relation IN ('신규','중복','후속')),
 state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','processing','done','failed')),
 tries INTEGER NOT NULL DEFAULT 0 CHECK(tries>=0),
 lease_until TEXT, next_try_at TEXT, last_error TEXT,
 index_state TEXT NOT NULL DEFAULT 'pending' CHECK(index_state IN ('pending','done','failed')),
 FOREIGN KEY(source_id,source_kind) REFERENCES sources(id,kind),
 CHECK(source_kind='official' OR (body_text IS NULL AND (relation IS NULL OR relation!='후속'))),
 CHECK(state!='done' OR (event_id IS NOT NULL AND relation IS NOT NULL)),
 CHECK((state='processing')=(lease_until IS NOT NULL)),
 UNIQUE(id,event_id), UNIQUE(id,event_id,source_kind)
);

-- Official links, even if the visible card stays unchanged.
CREATE TABLE event_updates (
 id INTEGER PRIMARY KEY, event_id TEXT NOT NULL REFERENCES events(id),
 article_id INTEGER NOT NULL UNIQUE,
 source_kind TEXT NOT NULL DEFAULT 'official' CHECK(source_kind='official'),
 change_ko TEXT NOT NULL, published_at TEXT NOT NULL,
 FOREIGN KEY(article_id,event_id,source_kind) REFERENCES articles(id,event_id,source_kind)
);

-- Complete card after create, update or promotion. Never append for attach.
CREATE TABLE event_versions (
 event_id TEXT NOT NULL REFERENCES events(id), revision INTEGER NOT NULL CHECK(revision>0),
 article_id INTEGER NOT NULL UNIQUE,
 action TEXT NOT NULL CHECK(action IN ('create','update','promote')),
 snapshot_json TEXT NOT NULL CHECK(json_valid(snapshot_json) AND json_type(snapshot_json)='object'),
 changed_at TEXT NOT NULL, model TEXT, prompt_version TEXT,
 PRIMARY KEY(event_id,revision),
 FOREIGN KEY(article_id,event_id) REFERENCES articles(id,event_id),
 CHECK((revision=1)=(action='create'))
);

-- One row for each actual request attempt, including retries.
CREATE TABLE model_calls (
 id INTEGER PRIMARY KEY, request_id TEXT NOT NULL UNIQUE, quota_scope TEXT NOT NULL,
 article_id INTEGER REFERENCES articles(id), model TEXT NOT NULL, task TEXT NOT NULL,
 started_at TEXT NOT NULL, elapsed_ms INTEGER CHECK(elapsed_ms>=0),
 outcome TEXT NOT NULL DEFAULT 'started' CHECK(outcome IN ('started','ok','error','timeout')),
 error_code TEXT
);
CREATE INDEX ix_events_time ON events(published_at DESC,id);
CREATE INDEX ix_events_changes ON events(changed_at,id);
CREATE INDEX ix_events_topic ON events(indicator,period_key,country);
CREATE INDEX ix_articles_queue ON articles(state,next_try_at,lease_until,id);
CREATE INDEX ix_articles_event ON articles(event_id,published_at DESC);
CREATE INDEX ix_updates_event ON event_updates(event_id,published_at DESC);
CREATE INDEX ix_calls_budget ON model_calls(quota_scope,started_at);
-- One service row. The polling cursor must advance even when there are no cards.
CREATE TABLE service_state (
 id INTEGER PRIMARY KEY CHECK(id=1),
 mode TEXT NOT NULL CHECK(mode IN ('live','demo')),
 watermark TEXT NOT NULL
);
INSERT INTO service_state VALUES(1,'live','1970-01-01T00:00:00.000000Z');
PRAGMA application_id=1313034835;
PRAGMA user_version=1;
COMMIT;
