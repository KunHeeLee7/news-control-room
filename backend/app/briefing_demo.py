"""Replay one reviewed filing and one example event in a separate demo session."""

import argparse
import hashlib
import json
import tempfile
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from fastapi.responses import FileResponse

from . import company_knowledge as ck
from .db import Database
from .demo_matches import CANDIDATE, EVENT, fixed_reply
from .filing_index import FilingIndex
from .main import create_app
from .match_jobs import ensure_match

QUERY = [1] + [0] * 15
BIS = "https://www.bis.gov/media/documents/2023.10.17-bis-press-release-acs-sme-rules-final-js.pdf"


def register(db):
    # Read only the pinned snapshot, never open or migrate the source database.
    digest = json.loads(ck.LAYOUT.read_text(encoding="utf-8"))["snapshot_sha256"]
    path = ck.DEMO_PATH.with_name(ck.DEMO_PATH.name + ".filings") / (digest + ".json")
    if not path.is_file():
        raise FileNotFoundError("Prepare the FY2023 snapshot with app.company_knowledge first")
    ck.register_version(
        db,
        version=1,
        published_at=ck.ACCEPTED,
        url=ck.URL,
        parts=tuple(map(tuple, json.loads(path.read_bytes()))),
    )


def publish(db):
    if not db.demo:
        raise ValueError("A separate demo database is required")
    source = db.source("BIS", "official", BIS, 1)
    article = {
        "publisher": "BIS",
        "url": BIS,
        "title": "Advanced computing export controls",
        "published_at": EVENT.published_at,
        "body": EVENT.summary_ko,
    }
    result = db.save_batch(source, [article])
    if result["changed"]:
        raise ValueError("Unexpected BIS example")
    if db.load_event(EVENT.event_id):
        return
    job = db.claim_next()
    if not job or job["article_id"] != EVENT.article_id:
        raise ValueError("Unexpected demo queue")
    card = {
        "title_ko": EVENT.title_ko,
        "summary_ko": EVENT.summary_ko,
        "importance": 3,
        "key_label": "대상",
        "key_value": "첨단 반도체",
        "why_ko": "수출 통제 기준 변경",
        "good_ko": "확인 필요",
        "worry_ko": "제품별 적용 여부 확인 필요",
        "importance_reason": "과거 규제 발표 시연",
    }
    decision = {"action": "create", "relation": "신규", "target_event_id": None, "card": card}
    db.apply_result(job["article_id"], job["tries"], decision, new_id=EVENT.event_id)


def prepare(index):
    db = index.db
    if not db.demo:
        raise ValueError("A separate demo database is required")
    parts = ck.load_version(db, 1)
    target = next(p for p in parts if p.part_id == CANDIDATE.part_id)

    # Fixed test vectors exercise storage and retrieval, never measure semantic quality.
    def embed(text):
        if text == target.text:
            return QUERY
        # Avoid hundreds of identical distractors in the approximate index.
        return [0, *(n - 127.5 for n in hashlib.sha256(text.encode()).digest()[:15])]

    def lookup(**kw):
        hits = index.search(QUERY, limit=1, **kw)
        if hits != [target]:
            raise RuntimeError("Unexpected demo search result")
        return hits

    written = index.index_version(ck.COMPANY, ck.DOC_ID, 1, embed=embed)
    publish(db)
    match = ensure_match(
        db,
        EVENT.event_id,
        EVENT.revision,
        ck.COMPANY,
        lookup=lookup,
        generate=fixed_reply,
        retry_unresolved=True,
    )
    if not match or match.primary != target:
        raise RuntimeError("Expected the reviewed example paragraph")
    return written


def server(index, *, answerer=None):
    def probe():
        hits = index.search(QUERY, company_id=ck.COMPANY, event_at=EVENT.published_at, limit=1)
        return bool(hits and hits[0].part_id == CANDIDATE.part_id)

    app = create_app(index.db, filing_probe=probe, answerer=answerer)
    if answerer is None:

        @app.get("/demo", include_in_schema=False)
        def page():
            return FileResponse(Path(__file__).with_suffix(".html"), media_type="text/html")

    return app


@contextmanager
def session(folder: Path):
    db = Database(folder / "briefing.sqlite3", demo=True)
    register(db)
    index = FilingIndex(db, model="fixture-risk-151-v1", dimension=len(QUERY), folder=folder / "index")
    try:
        prepare(index)
        yield index
    finally:
        index.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", help="Existing demo folder name")
    parser.add_argument("--port", type=int, default=8012)
    args = parser.parse_args()
    root = ck.DEMO_PATH.parent.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if args.resume is None:
        folder = Path(tempfile.mkdtemp(prefix="briefing-", dir=root))
    else:
        folder = (root / args.resume).resolve()
        if (
            folder.parent != root
            or not folder.name.startswith("briefing-")
            or not (folder / "briefing.sqlite3").is_file()
        ):
            parser.error("Expected an existing briefing demo under data/filings")
    print(f"Offline demo. Restart with --resume {folder.name}", flush=True)
    with session(folder) as index:
        uvicorn.run(server(index), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
