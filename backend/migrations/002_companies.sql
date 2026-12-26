-- Additive migration. The caller owns the transaction and the version change.
CREATE TABLE companies (
    company_id TEXT PRIMARY KEY NOT NULL CHECK(length(trim(company_id)) > 0),
    ticker TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK(length(trim(ticker)) > 0 AND ticker = trim(ticker)),
    name_ko TEXT NOT NULL CHECK(length(trim(name_ko)) > 0),
    name_en TEXT NOT NULL CHECK(length(trim(name_en)) > 0),
    aliases_json TEXT NOT NULL DEFAULT '[]' CHECK(json_valid(aliases_json) AND json_type(aliases_json) = 'array')
);

CREATE TABLE company_documents (
    doc_id TEXT NOT NULL CHECK(length(trim(doc_id)) > 0),
    document_version INTEGER NOT NULL CHECK(typeof(document_version) = 'integer' AND document_version > 0),
    company_id TEXT NOT NULL REFERENCES companies(company_id),
    url TEXT NOT NULL CHECK(length(trim(url)) > 0),
    published_at TEXT NOT NULL CHECK(length(trim(published_at)) > 0),
    content_hash TEXT NOT NULL CHECK(length(trim(content_hash)) > 0),
    PRIMARY KEY(doc_id, document_version),
    UNIQUE(doc_id, document_version, company_id)
);

CREATE TABLE event_companies (
    match_id INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    company_id TEXT NOT NULL REFERENCES companies(company_id),
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','done','held','failed')),
    relation TEXT,
    reason_ko TEXT,
    unknown_ko TEXT,
    judged_at TEXT,
    CHECK((state = 'done' AND relation IS NOT NULL AND relation IN ('direct','indirect','unrelated'))
          OR (state <> 'done' AND relation IS NULL)),
    FOREIGN KEY(event_id, revision) REFERENCES event_versions(event_id, revision),
    UNIQUE(event_id, revision, company_id),
    UNIQUE(match_id, event_id, company_id)
);

-- Repeating event_id and company_id ties BOTH sources to the same judgment.
CREATE TABLE match_evidence (
    match_id INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    company_id TEXT NOT NULL,
    article_id INTEGER NOT NULL,
    doc_id TEXT NOT NULL,
    document_version INTEGER NOT NULL,
    section TEXT NOT NULL CHECK(length(trim(section)) > 0),
    part_id TEXT NOT NULL CHECK(length(trim(part_id)) > 0),
    PRIMARY KEY(match_id, article_id, doc_id, document_version, part_id),
    FOREIGN KEY(match_id, event_id, company_id) REFERENCES event_companies(match_id, event_id, company_id),
    FOREIGN KEY(article_id, event_id) REFERENCES articles(id, event_id),
    FOREIGN KEY(doc_id, document_version, company_id)
        REFERENCES company_documents(doc_id, document_version, company_id)
);
