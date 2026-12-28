"""Healthy only while the API reads its database and the news worker keeps finishing rounds."""

import json
import os
import time
import urllib.request
from pathlib import Path

WORKER = Path(os.environ.get("WORKER_REPORT", "/srv/backend/data/worker.json"))
STUCK = 900  # the same limit as app/service_status.py

with urllib.request.urlopen(
    f"http://127.0.0.1:{os.environ.get('DEPLOY_PORT', '8321')}/health", timeout=5
) as reply:
    assert json.load(reply)["mode"] == "live", "not the live database"
assert time.time() - WORKER.stat().st_mtime < STUCK, "the news worker is silent"
