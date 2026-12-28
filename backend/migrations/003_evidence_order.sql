-- v2 never persisted the order. Only a single source has unambiguous priority.
ALTER TABLE event_companies ADD COLUMN evidence_count INTEGER
    CHECK (evidence_count IS NULL OR evidence_count BETWEEN 0 AND 100);
ALTER TABLE match_evidence ADD COLUMN evidence_rank INTEGER
    CHECK (evidence_rank IS NULL OR evidence_rank BETWEEN 1 AND 100);

UPDATE event_companies SET evidence_count = (
    SELECT count(*) FROM match_evidence r WHERE r.match_id = event_companies.match_id
);
UPDATE match_evidence SET evidence_rank=1 WHERE match_id IN (
    SELECT match_id FROM event_companies WHERE evidence_count=1
);
CREATE UNIQUE INDEX ix_match_evidence_rank ON match_evidence(match_id, evidence_rank);
