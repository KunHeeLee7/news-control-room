"""Reproduce the 6.0 baseline in fresh copies of the approved Git tree, offline."""

import io
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

BASELINE = "0b4999588ed1d1eeb1254d1c43f5caefd27e7f90"
ROOT = Path(__file__).resolve().parents[1]


def probe(mode, delay):
    # Run only inside the disposable Git archive. Do not import the working app.
    import time
    from unittest.mock import Mock, patch

    from fastapi.testclient import TestClient

    root = Path.cwd()
    if (
        (root / "data").exists()
        or (root / ".env").exists()
        or root != Path(__file__).resolve().parent
    ):
        raise RuntimeError("Expected empty, isolated backend")

    sys.path.insert(0, str(root))

    from app import main, rngd
    from app.db import LIVE, stamp

    if LIVE.resolve() != root / "data" / "news.sqlite3":
        raise RuntimeError("Unexpected DB path")

    def counts(db):
        tables = (
            "sources",
            "companies",
            "company_documents",
            "articles",
            "events",
            "model_calls",
        )
        with db.transaction() as conn:
            return {
                t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in tables
            }

    def state(db):
        with db.transaction() as conn:
            return tuple(
                conn.execute("SELECT id,state,tries,title FROM articles").fetchone()
            )

    # A dummy key is only used to parse local settings. No real credential or HTTP call.
    if mode == "rngd":
        try:
            rngd.RngdSettings.load(api_key="offline-probe")
        except rngd.RngdError as exc:
            print("key alone:", exc.code)
            assert exc.code == "missing_RNGD_EMBEDDING_DIM"
        else:
            raise AssertionError("Recheck key-only configuration")
        with patch.object(rngd, "ENV_FILE", root / ".env.example"):
            cfg = rngd.RngdSettings.load(api_key="offline-probe")
            print("example settings parsed:", cfg.dimension, cfg.daily_limit)

    def require_json(response, status=200):
        assert response.status_code == status, response.status_code
        return response.json()

    network = Mock()

    def reject_external(event, args):
        if event == "socket.connect":
            address = args[1]
            if isinstance(address, tuple) and address[0] in {"127.0.0.1", "::1"}:
                return
            network()
            raise AssertionError("non-loopback connection")

    sys.addaudithook(reject_external)
    with (
        patch.object(
            rngd.RngdSettings, "load", side_effect=AssertionError("model config")
        ) as settings,
    ):
        if mode == "guide":
            sys.path.insert(0, str(root / "tests"))
            from browser57 import prepare

            with TestClient(main.create_app(prepare(root))) as client:
                health = require_json(client.get("/health"))
                tickers = sorted(
                    c["ticker"] for c in require_json(client.get("/companies"))
                )
                cards = require_json(client.get("/briefings?tickers=CARS,CHIP"))[
                    "items"
                ]
                print(mode, health, tickers, "cards", len(cards))
                assert tickers == ["CARS", "CHIP", "DOWN", "EMPTY", "WAIT"]
                assert health["mode"] == "demo" and len(cards) == 1
                assert not LIVE.exists()
        else:
            factory = main.create_rngd_app if mode == "rngd" else main.create_app
            with TestClient(factory()) as client:
                db = client.app.state.db
                health = require_json(client.get("/health"))
                assert (
                    health["mode"] == "live"
                    and health["filing_search"] == "not_configured"
                )
                assert not any(counts(db).values())
                print(mode, health, counts(db), flush=True)
                assert require_json(client.get("/companies")) == []
                feed = require_json(client.get("/events"))
                assert not any(feed[k] for k in ("fresh", "past", "major", "sources"))
                detail = require_json(client.get("/briefings?tickers=NVDA"), 422)
                assert "지원하지 않는 티커" in detail["detail"][0]["msg"]
                answer = require_json(
                    client.post("/ask", json={"question": "최근 어떤 소식이 있어?"})
                )
                assert answer["event_ids"] == [] and "근거" in answer["answer"]
                print("NVDA=422", answer["answer"], flush=True)
                if mode == "rngd":
                    source = db.source(
                        "offline", "official", "https://example.org/feed", 1
                    )
                    sample = {
                        "url": "https://example.org/probe",
                        "publisher": "offline",
                        "published_at": stamp(),
                        "title": "offline queue probe",
                    }
                    saved = db.save_batch(source, [sample], "first")
                    assert len(saved["new"]) == 1
                    assert db.save_batch(source, [sample]) == {"new": [], "changed": []}
                    changed = db.save_batch(
                        source, [{**sample, "title": "updated"}], "second"
                    )
                    assert changed == {"new": [], "changed": [sample["url"]]}
                    original = state(db)
                    assert original[1:] == ("pending", 0, sample["title"])
                    if delay:
                        time.sleep(delay)
                    require_json(
                        client.get("/events/new", params={"since": feed["checked_at"]})
                    )
                    assert state(db) == original and counts(db)["events"] == 0
                    print("idle seconds", delay, "pending, tries=0, events=0")
            with TestClient(factory()) as reopened:
                db = reopened.app.state.db
                if mode == "rngd":
                    assert state(db) == original
                    with db.transaction() as conn:
                        cursor = conn.execute(
                            "SELECT cursor_value FROM sources"
                        ).fetchone()[0]
                        assert cursor == "second"
                        print("changed URL retained old title, cursor", cursor)
                with db.transaction() as conn:
                    assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
                    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                    assert not conn.execute("PRAGMA foreign_key_check").fetchall()
                assert counts(db)["model_calls"] == 0
                print("reopened", counts(db))
        assert settings.call_count == network.call_count == 0
        print(mode, "baseline reproduced; runtime settings=0 external attempts=0")


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    if len(sys.argv) == 3 and sys.argv[1] in {"default", "guide", "rngd"}:
        probe(sys.argv[1], int(sys.argv[2]))
        return
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--minute", action="store_true", help="Observe the queue for 65 seconds"
    )
    args = parser.parse_args()
    archive = subprocess.check_output(
        ["git", "archive", "--format=zip", BASELINE, "backend"], cwd=ROOT
    )
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("FURIOSA", "RNGD", "PYTHON"))
    }
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        # Exercise the existing live experiment's preflight, never its --run option.
        with tempfile.TemporaryDirectory(prefix="audit60-preflight-") as temp:
            z.extractall(temp)
            backend = Path(temp) / "backend"
            assert not (backend / "data").exists()
            result = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", "-m", "app.live57"],
                cwd=backend,
                env=env,
                check=False,
                capture_output=True,
                encoding="utf-8",
            )
            print(
                "5.7-E preflight:", result.returncode, result.stdout.strip(), flush=True
            )
            assert (
                result.returncode == 1 and "existing_ledger_required" in result.stdout
            )
        for mode in ("default", "guide", "rngd"):
            with tempfile.TemporaryDirectory(prefix="audit60-") as temp:
                z.extractall(temp)
                backend = Path(temp) / "backend"
                script = backend / "_probe.py"
                script.write_bytes(Path(__file__).read_bytes())
                subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        "-B",
                        "-X",
                        "utf8",
                        str(script),
                        mode,
                        "65" if args.minute else "0",
                    ],
                    cwd=backend,
                    env=env,
                    check=True,
                )
    print("6.0 baseline reproduced. This is not a service readiness test.")


if __name__ == "__main__":
    main()
