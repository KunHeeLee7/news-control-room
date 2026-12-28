"""Prepare, index or independently verify annual business and risk sections."""

import argparse
import json
import math
import os
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from time import monotonic

from dotenv import dotenv_values

from .annual_parts import extract, register
from .db import LIVE, Database, stamp, time_of
from .filing_index import FilingIndex, IndexUnavailable, _id
from .rngd import ENV_FILE, RngdClient, RngdError, RngdSettings, project_key
from .rngd_experiment import DIM, GENERATOR, MODEL, timer
from .sec_annual import COMPANIES, HOME, Problem, capture, record, secret

BATCH = 16
ENDPOINT = "https://endpoint.access.furiosa.dev/v1"
QUERIES = {
    "AAPL": "스마트폰과 부품을 생산하는 해외 공급망의 차질 위험",
    "MSFT": "클라우드 데이터센터의 투자 비용과 전력 수요",
    "NVDA": "중국에 대한 첨단 반도체 수출 허가 제한",
    "AMZN": "온라인 주문 배송과 물류센터 운영 비용",
    "GOOGL": "검색과 온라인 광고 매출에 대한 의존도",
    "META": "개인정보 보호 정책이 맞춤 광고 수익에 미치는 영향",
    "TSLA": "전기차 배터리와 주요 원자재 공급 위험",
    "AMD": "반도체 위탁 생산 업체 의존도와 공급 차질",
    "AVGO": "반도체 제품과 인프라 소프트웨어 사업",
    "NFLX": "영상 콘텐츠 제작과 라이선스 확보 비용",
}


def prepare(db, folder, report, *, manifest=None):
    # A local SEC pause can leave the previous on-disk catalog intact or absent.
    if manifest is None:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    groups = {}
    for key in COMPANIES:
        info = manifest["companies"].get(key, {})
        status = info.get("status", "missing")
        row = report["companies"][key] = {"status": status}
        if status != "saved":
            continue
        try:
            parts = register(db, folder, key, info)
        except (Problem, KeyError, TypeError, ValueError, sqlite3.IntegrityError, OSError) as exc:
            row["status"] = str(exc) if isinstance(exc, Problem) else type(exc).__name__
            continue
        groups[key] = parts
        row.update(
            status="registered",
            doc=parts[0].document_id,
            accepted=parts[0].published_at,
            business=sum(p.section == "Item 1" for p in parts),
            risk=sum(p.section == "Item 1A" for p in parts),
            count=len(parts),
            skipped=info.get("skipped", []),
            raw_sha256=info["sha256"],
        )
        print(key, "registered", len(parts), flush=True)
    return groups


def expected(index, parts, verify=False):
    # Both planning and verification must include corrupt vectors.
    _, errors = index.inspect_parts(parts)
    return len(errors)


def no_call(_):
    raise Problem("unexpected_reembedding")


def verify_one(index, parts, row):
    first = parts[0]
    if expected(index, parts, True):
        raise Problem("incomplete")
    row["reindexed"] = index.index_version(first.company_id, first.document_id, 1, embed=no_call)
    if row["reindexed"]:
        raise Problem("index_changed")
    # Reuse a filing vector for a local round trip. Do not persist news or query vectors.
    part = max(parts, key=lambda p: len(p.text))
    vec = index.collection.get(ids=[_id(part)], include=["embeddings"])["embeddings"][0].tolist()
    hits = index.search(vec, company_id=first.company_id, event_at=first.published_at)
    if part not in hits:
        raise Problem("identity_probe")
    before = stamp(time_of(first.published_at) - timedelta(microseconds=1))
    if any(
        p.document_id == first.document_id
        for p in index.search(vec, company_id=first.company_id, event_at=before)
    ):
        raise Problem("future_evidence")
    row.update(verified=len(parts), probe=part.part_id, before=0, status="verified")


def check_embedding_config():
    """Never let partial environment overrides silently select the fallback model."""
    try:
        values = dotenv_values(ENV_FILE, interpolate=False, encoding="utf-8-sig")
    except (OSError, UnicodeError):
        raise Problem("unreadable_config") from None
    for key, expected_value in (("RNGD_EMBEDDING_MODEL", MODEL), ("RNGD_EMBEDDING_DIM", str(DIM))):
        value = os.environ.get(key, values.get(key, expected_value))
        if not value or value.strip() != expected_value:
            raise Problem("unexpected_configuration")


def live_settings():
    check_embedding_config()
    key = project_key()
    # Default only missing model fields. A partial config can still impose a smaller quota.
    config = RngdSettings.load(
        api_key=key,
        defaults={
            "RNGD_BASE_URL": ENDPOINT,
            "RNGD_MODEL": GENERATOR,
            "RNGD_EMBEDDING_MODEL": MODEL,
            "RNGD_EMBEDDING_DIM": str(DIM),
            "RNGD_TIMEOUT_SECONDS": "60",
        },
    )
    if (config.base_url, config.embedding_model, config.dimension) != (ENDPOINT, MODEL, DIM):
        raise Problem("unexpected_configuration")
    return replace(config, max_retries=0)


def live_client(*, service=False):
    return RngdClient(live_settings(), db=Database(LIVE), purpose="setup" if service else None)


def build(index, groups, report, output, client_factory=live_client):
    calls = report["calls"]
    timed = timer(calls)
    needed = {key: expected(index, parts) for key, parts in groups.items()}
    limit = sum(math.ceil(n / BATCH) + 1 for n in needed.values())
    report["max_requests"] = limit
    record(output, report)
    print("Missing paragraphs", sum(needed.values()), "max requests incl. queries", limit, flush=True)
    if not groups or limit > 200:
        raise Problem("no_input_or_over_budget")
    client = client_factory()

    def send(key, task, invoke, value):
        if len(calls) >= limit:
            raise Problem("session_limit")
        try:
            return timed(task, invoke, value)
        finally:
            calls[-1]["ticker"] = key
            record(output, report)

    for key, parts in groups.items():
        first = parts[0]
        row = report["companies"][key]

        def embed(texts, ticker=key):
            return send(ticker, "paragraphs", client.embed_batch, texts)

        row["added"] = index.index_version(
            first.company_id, first.document_id, 1, embed=no_call, embed_batch=embed, batch_size=BATCH
        )
        verify_one(index, parts, row)
        vec = send(key, "query", client.embed, QUERIES[key])
        hits = index.search(vec, company_id=first.company_id, event_at=first.published_at)
        if not hits or any(
            p.company_id != first.company_id or p.published_at > first.published_at for p in hits
        ):
            raise Problem("query_scope")
        row.update(query=QUERIES[key], hits=[[p.document_id, p.part_id] for p in hits])
        print(key, "indexed", row["added"], "top", hits[0].part_id, "calls", len(calls), flush=True)
        record(output, report)


def anchors(db):
    """Keep the original 10-K even if SEC now lists a newer 10-K or amendment."""
    result = {}
    with db.transaction() as c:
        for company, url, accepted in c.execute(
            "SELECT company_id,url,published_at FROM company_documents "
            "WHERE document_version=1 ORDER BY published_at,doc_id"
        ):
            if company.upper() in COMPANIES:
                result.setdefault(company.upper(), (url, accepted))
    return result


def recover_catalog(db, contact):
    return capture(db.path.parent / "annual/sec", contact, accept=extract, anchors=anchors(db))


def pending_groups(index, groups, report):
    """Refresh references before planning. A missing reference cannot authorize new checksums."""
    pending = {}
    for key, parts in groups.items():
        row = report["companies"][key]
        try:
            index.recover_receipt(parts)
            verified, errors = index.inspect_parts(parts)
            if errors:
                pending[key] = parts
            else:
                index.preserve_receipt(parts, verified)
                row.update(status="verified", added=0, verified=len(parts))
        except (ValueError, LookupError, TypeError, OSError, IndexUnavailable):
            row["status"] = "source_or_receipt_error"
    return pending


def setup(mode, *, service=False, contact=None):
    """Run one pass. The returned report carries the failure code for the caller to explain."""
    home = LIVE.parent / "annual" if service else HOME
    db = Database(LIVE if service else home / "trial.sqlite3")
    manifest = None
    if mode == "run":
        contact = contact or secret("SEC contact email: ")
        if service:
            manifest = recover_catalog(db, contact)
        else:
            manifest = capture(home / "sec", contact, accept=extract)
    report = {
        "utc": stamp(),
        "scope": "service" if service else "trial",
        "model": MODEL,
        "dimension": DIM,
        "batch": BATCH,
        "companies": {},
        "calls": [],
        "mode": mode,
    }
    output = home / ("report-" + time_of().strftime("%Y%m%dT%H%M%S%fZ") + ".json")
    start = monotonic()
    report["status"] = "incomplete"
    try:
        groups = prepare(db, home / "sec", report, manifest=manifest)
        record(output, report)
        if mode != "prepare":
            with closing(FilingIndex(db, model=MODEL, dimension=DIM)) as index:
                if mode == "verify":
                    for key, parts in groups.items():
                        verify_one(index, parts, report["companies"][key])
                else:
                    factory = (lambda: live_client(service=True)) if service else live_client
                    pending = pending_groups(index, groups, report) if service else groups
                    if pending:
                        build(index, pending, report, output, client_factory=factory)
                report["index_rows"] = index.collection.count()
        if len(groups) == len(COMPANIES) and all(
            row["status"] != "source_or_receipt_error" for row in report["companies"].values()
        ):
            report["status"] = "ok"
    except (Problem, RngdError) as exc:
        report["error"] = str(exc)
    finally:
        report["elapsed_ms"] = round((monotonic() - start) * 1000)
        record(output, report)
        print(output, report["status"], report.get("error", ""), len(report["calls"]), "requests")
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group(required=True)
    for flag in ("prepare", "index", "verify", "run"):
        group.add_argument("--" + flag, dest="mode", action="store_const", const=flag)
    p.add_argument("--service", action="store_true", help="Use service DB instead of separate trial")
    args = p.parse_args()
    return int(setup(args.mode, service=args.service)["status"] != "ok")


if __name__ == "__main__":
    raise SystemExit(main())
