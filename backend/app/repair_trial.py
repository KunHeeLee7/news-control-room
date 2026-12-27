"""Isolated 6.4 trial: damage only a fresh copy of the verified 6.3 trial, never service data."""

import argparse
import hashlib
import json
import shutil
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import timedelta

from .annual_setup import DIM, MODEL, QUERIES, live_client
from .company_knowledge import load_version
from .db import Database, stamp, time_of
from .filing_index import FilingIndex, IndexUnavailable, _id
from .index_repair import repair
from .rngd_experiment import timer
from .sec_annual import HOME, Problem, record


def require(ok):
    if not ok:
        raise Problem("trial_mismatch")


def clone(folder):
    folder.mkdir(parents=True, exist_ok=False)
    source = HOME / "trial.sqlite3"
    target = folder / "trial.sqlite3"
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as old,
        closing(sqlite3.connect(target)) as new,
    ):
        old.backup(new)
    for name in ("trial.sqlite3.filings", "trial.knowledge.chroma"):
        shutil.copytree(HOME / name, folder / name)
    return Database(target)


def open_copy(db):
    return closing(FilingIndex(db, model=MODEL, dimension=DIM))


def fail(_):
    raise Problem("unexpected_request")


def collect(index, groups):
    hashes = {}
    for parts in groups.values():
        verified, errors = index.inspect_parts(parts)
        require(not errors)
        hashes.update({key: index._digest(v) for key, v in verified.items()})
    require(len(hashes) == index.collection.count() == 2450)
    return hashes


def setup(db, report):
    groups = {}
    companies = json.loads((HOME / "sec" / "manifest.json").read_text(encoding="utf-8"))["companies"]
    for key in QUERIES:
        base = companies[key]
        doc = key.lower() + "-" + base["number"]
        parts = load_version(db, 1, company_id=key.lower(), document_id=doc)
        require(all(p.url == base["url"] and p.published_at == base["accepted"] for p in parts))
        groups[key] = parts
    with open_copy(db) as index:
        require(repair(index, fail, budget=0)["status"] == "ready")
        original = collect(index, groups)
    for model, dim in ((MODEL + "-different", DIM), (MODEL, DIM + 1)):
        try:
            with closing(FilingIndex(db, model=model, dimension=dim)):
                raise Problem("accepted_wrong_config")
        except ValueError as exc:
            require("Embedding configuration changed" in str(exc))
    report["blocked_configurations"] = 2
    with open_copy(db) as index:
        require(collect(index, groups) == original)
        counts = Counter(p.text for p in groups["AAPL"])
        chosen = [p for p in groups["AAPL"] if counts[p.text] == 1][:17]
        keys = [_id(p) for p in chosen]
        vectors = index.collection.get(ids=keys, include=["embeddings"])
        cache = {k: v.tolist() for k, v in zip(vectors["ids"], vectors["embeddings"], strict=True)}
        index.collection.delete(ids=keys[:15])
        index.collection.update(ids=keys[15:16], metadatas=[{"url": "https://example.org/invalid"}])
        index.collection.update(ids=keys[16:], embeddings=[cache[keys[0]]])
        _, errors = index.inspect_parts(groups["AAPL"])
        require(Counter(errors.values()) == {"missing": 15, "evidence": 1, "checksum": 1})
        report["damage"] = dict(Counter(errors.values()))
        try:
            index.search(cache[keys[0]], company_id="aapl", event_at=chosen[0].published_at)
            raise Problem("damaged_visible")
        except IndexUnavailable:
            pass
        for key, parts in groups.items():
            if key != "AAPL":
                require(
                    index.search(cache[keys[0]], company_id=key.lower(), event_at=parts[0].published_at)
                )
        db.check_feed()
        report["unaffected_companies"] = 9
    return groups, original, {p.text: cache[_id(p)] for p in chosen}


def run(live):
    folder = HOME / "repair-trials" / time_of().strftime("%Y%m%dT%H%M%S%fZ")
    out = folder / "result.json"
    db = clone(folder)
    report = {
        "status": "incomplete",
        "live": live,
        "model": MODEL,
        "dimension": DIM,
        "calls": [],
        "hits": {},
    }
    print(out, flush=True)
    try:
        groups, original, cache = setup(db, report)
        print("Verified 10 issuers. Maximum live requests:", 12 if live else 0, flush=True)
        client = live_client() if live else None
        timed = timer(report["calls"])
        report["utc"] = stamp()
        sent = []

        def call(task, invoke, value):
            require(len(report["calls"]) < 12)
            try:
                return timed(task, invoke, value)
            finally:
                if isinstance(value, list):
                    report["calls"][-1]["hashes"] = [
                        hashlib.sha256(t.encode()).hexdigest() for t in value
                    ]
                record(out, report)

        def embed(texts):
            require(texts == list(cache)[len(sent) : len(sent) + len(texts)])
            sent.extend(texts)
            if client:
                return call("repair", client.embed_batch, texts)
            return [cache[t] for t in texts]

        with open_copy(db) as index:
            first = repair(index, embed, budget=1, output=folder / "first.json")
            require(first.get("stop") == "round_budget" and len(sent) == 16)
            report["first_inputs"] = len(sent)
        with open_copy(db) as index:
            plan = repair(index, None, budget=1)
            require(plan["max_calls"] == 1 and sum(r["total"] - r["done"] for r in plan["rows"]) == 1)
            second = repair(index, embed, budget=1, output=folder / "second.json")
            require(second["status"] == "ready" and sent == list(cache))
            report["resume_inputs"] = second["inputs"]
        with open_copy(db) as index:
            final = repair(index, fail, budget=0)
            require(final["status"] == "ready" and final["max_calls"] == 0)
            hashes = collect(index, groups)
            clean = [
                k for parts in groups.values() for p in parts if p.text not in cache for k in [_id(p)]
            ]
            require(len(clean) == 2433 and all(hashes[k] == original[k] for k in clean))
            report.update(unchanged=len(clean), restart_inputs=0)
            for key, parts in groups.items():
                p = parts[0]
                vector = call(key, client.embed, QUERIES[key]) if client else next(iter(cache.values()))
                hits = index.search(vector, company_id=p.company_id, event_at=p.published_at)
                require(hits and all(x in parts for x in hits))
                before = stamp(time_of(p.published_at) - timedelta(microseconds=1))
                require(not index.search(vector, company_id=p.company_id, event_at=before))
                report["hits"][key] = [x.part_id for x in hits]
            require(collect(index, groups) == hashes)
            report["final_rows"] = len(hashes)
        require(len(report["calls"]) == (12 if live else 0))
        report["status"] = "ok"
    finally:
        report["end"] = stamp()
        record(out, report)
        print(report["status"], len(report["calls"]), "requests", out, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--live", action="store_true")
    run(parser.parse_args().live)
