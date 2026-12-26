"""Recovery after a filing review. Temporary SQLite + Chroma, no external requests."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from threading import Barrier

import httpx
import pytest
from fastapi.testclient import TestClient
from match_cases import AT, KEY, counts, make_db, publish, register
from test_filing_backup import CHECK, QUESTION, evidence
from test_match_jobs import Probe, record

from app import db as storage
from app.db import Database
from app.demo_matches import REPLY
from app.filing_backup import copy_bundle
from app.filing_index import FilingIndex
from app.main import create_app
from app.match_jobs import correction_targets, ensure_match
from app.match_recovery import Recovery, failed_targets, retry_failed
from app.match_store import visible_match
from app.rngd import RngdSettings

CFG = RngdSettings(
    "https://example.test/v1", "secret-for-tests", "gen", "embed", 2, 3, daily_limit=12, max_retries=3
)
DOC = ("chip", "report", 2)


def fail(db, key=KEY, version=1):
    def timeout(_):
        raise TimeoutError()

    assert ensure_match(db, *key, lookup=Probe(db, version=version).lookup, generate=timeout) is None
    assert record(db, key)["state"] == "failed"


@pytest.fixture
def db(tmp_path):
    db = make_db(tmp_path)
    assert Probe(db).run()
    register(db, version=2, when="2023-05-01T00:00:00Z")
    assert correction_targets(db, *DOC) == [KEY]
    fail(db, version=2)
    assert correction_targets(db, *DOC) == [] and counts(db) == (1, 0)
    return db


def build(index, version=2):
    index.index_version(
        "chip", "report", version, embed=lambda text: [0, 1] if "Exports" in text else [1, 0]
    )


@pytest.fixture
def index(db):
    with closing(FilingIndex(db, model="embed", dimension=2)) as idx:
        build(idx)
        yield idx


def ledger(db):
    with db.transaction() as c:
        return [tuple(row) for row in c.execute("SELECT task,outcome FROM model_calls ORDER BY id")]


def recover(db, index, target, *, cfg=CFG, reply=REPLY, hook=None):
    def handle(request):
        query = request.url.path.endswith("/embeddings")
        if hook:
            failure = hook(query)
            if failure is not None:
                return failure
        if query:
            return httpx.Response(200, json={"data": [{"embedding": [0, 1]}]})
        assert request.url.path.endswith("/chat/completions")
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(reply)}}]})

    return retry_failed(db, target, index=index, settings=cfg, transport=httpx.MockTransport(handle))


def test_restart_restore_and_two_sources(db, index, tmp_path):
    db = Database(db.path, demo=True)
    assert visible_match(db, *KEY) is None and Probe(db, version=2).run() is None
    with TestClient(create_app(db)) as api:
        assert api.get("/events").status_code == 200
        assert not api.get("/briefings?tickers=CHIP").json()["items"]
        assert api.post("/ask", json=QUESTION).status_code == 503
    (target,) = failed_targets(db)
    assert target.key == KEY and ledger(db) == []
    assert recover(db, index, target) == Recovery("done", "indirect")
    assert not failed_targets(db) and counts(db) == (1, 1)
    assert record(db)["match_id"] == target.match_id
    assert visible_match(db, *KEY).primary.document_version == 2
    assert recover(db, index, target).state == "stale" and len(ledger(db)) == 2
    refs = evidence(db)
    backup = copy_bundle(db.path, tmp_path / "backup", demo=True, check=CHECK)
    restored = Database(
        copy_bundle(backup, tmp_path / "restore", restore=True, demo=True, check=CHECK), demo=True
    )
    assert evidence(restored) == refs and visible_match(restored, *KEY).primary.document_version == 2
    assert ledger(restored) == ledger(db) and failed_targets(restored) == []


def test_current_failures_only_with_cursor_and_company(db, index):
    (first,) = failed_targets(db)
    for i, name in enumerate(["held", "none", "initial", "done"], 2):
        publish(db, i, event_id=name)
        key = (name, 1, "chip")
        if name == "initial":
            fail(db, key, 2)
        else:
            options = {
                "held": {"relation": None, "candidate_numbers": []},
                "none": {"relation": "unrelated", "candidate_numbers": []},
                "done": {},
            }[name]
            Probe(db, version=2, **options).run(key)
    assert failed_targets(db, company_id="cars") == []
    assert failed_targets(db, company_id="chip", limit=1) == [first]
    (extra,) = failed_targets(db, after_id=first.match_id)
    assert extra.key == ("initial", 1, "chip")
    assert failed_targets(db, after_id=extra.match_id) == []
    publish(db, 6, "update")
    assert failed_targets(db) == [extra]
    assert recover(db, index, first).state == "stale" and ledger(db) == []


@pytest.mark.parametrize(
    "opts", [{"limit": 0}, {"limit": 101}, {"limit": True}, {"after_id": -1}, {"after_id": False}]
)
def test_bad_cursor(db, opts):
    with pytest.raises(ValueError):
        failed_targets(db, **opts)


@pytest.mark.parametrize("limit", [0, 1])
def test_not_enough_for_query_and_generation(db, index, limit):
    (target,) = failed_targets(db)
    assert recover(db, index, target, cfg=replace(CFG, daily_limit=limit)).state == "limited"
    assert failed_targets(db) == [target] and not ledger(db)


def test_last_slot_taken_during_search(db, index):
    cfg = replace(CFG, daily_limit=2)

    def other(query):
        assert query
        assert db.reserve_call(
            cfg.quota_scope, *cfg.window(storage.time_of()), 2, {"task": "other", "model": "model"}
        )

    (target,) = failed_targets(db)
    assert recover(db, index, target, cfg=cfg, hook=other).state == "limited"
    assert len(ledger(db)) == 2 and ledger(db)[1] == ("other", "started")
    assert counts(db) == (1, 0)


@pytest.mark.parametrize("fail_query", [True, False])
def test_daily_cap_includes_timeouts_and_survives_reopen(db, index, fail_query, monkeypatch):
    def timeout(query):
        if query == fail_query:
            raise httpx.ReadTimeout("private")

    for _ in range(2):
        (target,) = failed_targets(db)
        assert recover(db, index, target, hook=timeout).state == "failed"
        assert recover(db, index, target).state == "stale"
        db = Database(db.path, demo=True)
    (current,) = failed_targets(db)
    assert recover(db, index, current).state == "limited"
    assert len(ledger(db)) == (2 if fail_query else 4)
    assert [state for _, state in ledger(db)].count("timeout") == 2
    assert counts(db) == (1, 0)
    now = storage.time_of()
    original = storage.time_of
    monkeypatch.setattr(
        storage,
        "time_of",
        lambda value=None: original(value) if value is not None else now + timedelta(days=1),
    )
    assert recover(db, index, current).state == "done"


@pytest.mark.parametrize(
    "relation,state", [("unrelated", "done"), (None, "held"), ("invalid", "failed")]
)
def test_unresolved_or_unrelated_never_revives_evidence(db, index, relation, state):
    (target,) = failed_targets(db)
    result = recover(db, index, target, reply=REPLY | {"relation": relation, "candidate_numbers": []})
    assert result.state == state
    assert bool(failed_targets(db)) == (state == "failed")
    assert counts(db) == (1, 0) and visible_match(db, *KEY) is None


@pytest.mark.parametrize("stage", ["query", "generate"])
@pytest.mark.parametrize("change", ["revision", "document"])
def test_intervening_change_discards_work(db, index, stage, change):
    def intervene(query):
        if query == (stage == "query"):
            if change == "revision":
                publish(db, 2, "update")
            else:
                register(db, version=3, when=AT)

    (target,) = failed_targets(db)
    assert recover(db, index, target, hook=intervene).state == "stale"
    assert counts(db) == (1, 0) and record(db)["state"] == "failed"
    assert len(ledger(db)) == (1 if stage == "query" else 2)
    if change == "document":
        build(index, 3)
        (current,) = failed_targets(db)
        assert recover(db, index, current).state == "done"
        assert visible_match(db, *KEY).primary.document_version == 3
    else:
        assert not failed_targets(db)


def test_old_index_never_falls_back(db):
    with closing(FilingIndex(db, model="embed", dimension=2)) as index:
        build(index, 1)
        (target,) = failed_targets(db)
        assert recover(db, index, target).state == "failed"
        assert len(ledger(db)) == 1 and counts(db) == (1, 0)
        build(index)
        assert recover(db, index, failed_targets(db)[0]).state == "done"
        assert visible_match(db, *KEY).primary.document_version == 2


@pytest.mark.parametrize("ok", [True, False])
def test_concurrent_selection_attempted_once(db, index, ok):
    gate = Barrier(5, timeout=15)
    (target,) = failed_targets(db)

    def run(_):
        gate.wait()
        return recover(db, index, target, reply=REPLY if ok else {}).state

    with ThreadPoolExecutor(max_workers=5) as pool:
        states = list(pool.map(run, range(5)))
    assert states.count("stale") == 4 and states.count("done" if ok else "failed") == 1
    assert len(ledger(db)) == 2


def test_bad_configuration_and_stale_target_spend_nothing(db, index):
    (target,) = failed_targets(db)
    for cfg in (replace(CFG, dimension=3), replace(CFG, embedding_model="other")):
        with pytest.raises(ValueError):
            recover(db, index, target, cfg=cfg)
    assert recover(db, index, replace(target, match_id=target.match_id + 1)).state == "stale"
    assert not ledger(db)


def test_independent_budget_per_match_and_count_abandoned_attempts(db, index):
    (target,) = failed_targets(db)
    for _ in range(2):
        assert db.reserve_call(
            CFG.quota_scope,
            *CFG.window(storage.time_of()),
            CFG.daily_limit,
            {"task": f"embed.recovery.{target.match_id}", "model": "embed"},
        )
    assert recover(db, index, target).state == "limited"
    publish(db, 2, event_id="next")
    fail(db, ("next", 1, "chip"), 2)
    (other,) = failed_targets(db, after_id=target.match_id)
    assert recover(db, index, other).state == "done"
    assert failed_targets(db) == [target] and len(ledger(db)) == 4


def test_reservation_limits_are_atomic_across_connections(db):
    barrier = Barrier(6, timeout=15)

    def reserve(_):
        conn = Database(db.path, demo=True)
        barrier.wait()
        return conn.reserve_call(
            CFG.quota_scope,
            *CFG.window(storage.time_of()),
            12,
            {"task": "embed.recovery.1", "model": "embed"},
            minimum_remaining=2,
            task_limit=2,
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        slots = list(pool.map(reserve, range(6)))
    assert sum(s is not None for s in slots) == len(ledger(db)) == 2


def test_future_filing_ignored_and_order_kept(db, index):
    register(db, version=3, when="2023-11-01T00:00:00Z")
    build(index, 3)

    def inspect(request):
        payload = json.loads(request.content)
        if request.url.path.endswith("embeddings"):
            return httpx.Response(200, json={"data": [{"embedding": [0, 1]}]})
        prompt = payload["messages"][0]["content"]
        assert "Exports chip v2" in prompt and "Exports chip v3" not in prompt
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(REPLY | {"candidate_numbers": [2, 1]})}}]
            },
        )

    (target,) = failed_targets(db)
    assert (
        retry_failed(db, target, index=index, settings=CFG, transport=httpx.MockTransport(inspect)).state
        == "done"
    )
    assert [(p.part_id, p.document_version) for p in visible_match(db, *KEY).paragraphs] == [
        ("business-01", 2),
        ("risk-01", 2),
    ]


def test_sql_failure_rolls_back_and_quota_is_kept(db, index):
    import sqlite3

    (target,) = failed_targets(db)
    with db.transaction(write=True) as c:
        c.execute("""CREATE TRIGGER prevent_restore BEFORE INSERT ON match_evidence
                     BEGIN SELECT RAISE(ABORT,'rollback'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="rollback"):
        recover(db, index, target)
    assert failed_targets(db) == [target] and counts(db) == (1, 0) and len(ledger(db)) == 2
    with db.transaction(write=True) as c:
        c.execute("DROP TRIGGER prevent_restore")
    assert recover(db, index, target).state == "done"
    assert counts(db) == (1, 1) and len(ledger(db)) == 4
