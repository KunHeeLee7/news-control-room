"""What the launcher tells the person at the terminal. Read-only, and separate from the API contract."""

import json
import shutil
import time
from datetime import timedelta

import httpx

from .db import LIVE, stamp, time_of
from .fed_feed import FEED
from .sec_watch import UNREACHED
from .storage_policy import WARN
from .us_feeds import FEEDS

SOURCES = {
    FEED: "연준",
    FEEDS["dol"].url: "노동부",
    FEEDS["eia"].url: "에너지정보청",
    FEEDS["wh"].url: "백악관 조치",
    FEEDS["facts"].url: "백악관 설명자료",
}
STUCK = 900


def clock(at):
    if not at:
        return "아직 없음"
    at = time_of(at).astimezone()
    today = at.date() == time_of().astimezone().date()
    return f"{at:%H:%M}" if today else f"{at.month}월 {at.day}일 {at:%H:%M}"


def rounds(worker):
    """Rounds of the current worker only. An older file must not be shown as today's state."""
    try:
        report = json.loads((LIVE.parent / "worker.json").read_text(encoding="utf-8"))
        return report["cycles"] if report["start"] >= worker.began else []
    except (OSError, ValueError, KeyError):
        return []


def settling(worker):
    """A worker proves itself by finishing one round after it started or the computer woke up."""
    if not worker.alive() or time.monotonic() - worker.started >= STUCK:
        return False
    cycles = rounds(worker)
    return not cycles or cycles[-1]["end"] < worker.since


def server_part(url):
    """The screen and a real database read, not only an open port."""
    try:
        with httpx.Client(base_url=url, timeout=3, trust_env=False) as client:
            if all(client.get(path).is_success for path in ("/", "/health")):
                return "정상", "화면과 카드 목록이 응답합니다."
    except httpx.HTTPError:
        pass
    return "오류", "응답하지 않습니다. Ctrl+C로 끄고 다시 실행하세요."


def worker_part(worker, cycles, waiting):
    if not worker.alive():
        return "멈춤", worker.why or "켜는 중입니다."
    quiet = time.monotonic() - worker.started
    if cycles:
        quiet = min(quiet, (time_of() - time_of(cycles[-1]["end"])).total_seconds())
    if quiet > STUCK:
        return "늦음", f"{int(quiet // 60)}분째 소식이 없습니다. 기록: {worker.log}"
    text = f"실행 중입니다. 마지막 확인 {clock(cycles[-1]['end'] if cycles else None)}."
    if waiting:
        return "정상", f"{text} 분석을 기다리는 기사가 {waiting}건 있습니다."
    return "정상", f"{text} 새 발표를 기다립니다."


def key_part(model):
    code = model["trouble"]
    if code in ("http_401", "http_403"):
        return "거절", "서버가 키를 받아 주지 않습니다. backend/.env의 키를 고치고 다시 실행하세요."
    if code:
        return "끊김", f"RNGD에 연결하지 못했습니다. 연결되면 이어서 분석합니다. ({code})"
    return "정상", f"정상입니다. 마지막 응답 {clock(model['answered'])}."


def limit_part(cycle):
    """Say only whether today's share is used up. The remaining number is not useful to a reader."""
    if cycle["stop"] == "budget":
        return (
            "소진",
            f"다 썼습니다. {clock(cycle['budget']['reset'])}부터 이어서 분석합니다. 수집은 계속합니다.",
        )
    return "여유", "여유가 있습니다."


def filing_part(cycles, ready):
    text = f"{ready}개 기업이 준비됐습니다."
    checks = [c for c in cycles if c["maintenance"]]
    index = next(
        (c["maintenance"]["index"] for c in reversed(checks) if "index" in c["maintenance"]), "ready"
    )
    if index != "ready":
        return "부분", "일부를 다시 준비해야 합니다. 그동안 그 기업의 판단은 기다립니다."
    seen = [c for c in checks if "sec" in c["maintenance"] or "sec_error" in c["maintenance"]]
    if not seen:
        return "정상", text
    result = seen[-1]["maintenance"].get("sec", {})
    good = sum(status == "ok" for status in result.values())
    if not result or good < len(result):
        some = f"{good}개 기업만 확인했습니다" if good else "확인하지 못했습니다"
        when = "연결되면 바로" if UNREACHED & set(result.values()) else "6시간 안에"
        return "확인 못 함", f"{text} SEC 새 공시는 {some}. {when} 다시 확인합니다."
    return "정상", f"{text} SEC 새 공시는 {clock(seen[-1]['end'])}에 확인했습니다."


def source_part(row):
    at = clock(row["last_success_at"])
    if row["last_error"]:
        code, _, until = row["last_error"].partition("|")
        return "오류", f"확인하지 못했습니다({code}). 마지막 성공 {at}, 다음 시도 {clock(until)}."
    if not row["last_success_at"]:
        return "처음", "처음 확인하는 중입니다."
    gap = json.loads(row["cursor_value"] or "{}").get("gap")
    if gap and time_of(gap[1]) > time_of() - timedelta(days=30):
        lost = (
            f"{clock(gap[0])}부터 {clock(gap[1])} 사이에 나온 발표는 목록에서 이미 빠졌을 수 있습니다."
        )
        return "빈 구간", f"{at}에 확인했습니다. {lost}"
    return "정상", f"{at}에 확인했습니다."


def space_part():
    if shutil.disk_usage(LIVE.parent).free < WARN:
        return "부족", "2GB보다 적습니다. 512MB보다 적어지면 수집과 분석을 멈춥니다."
    return "여유", "여유가 있습니다."


def look(db, worker, ready, url):
    """One state and one sentence per part. Leave out what the current worker has not checked yet."""
    cycles = rounds(worker)
    with db.transaction() as c:
        sources = c.execute(
            "SELECT feed_url,last_success_at,last_error,cursor_value FROM sources"
        ).fetchall()
        waiting = c.execute(
            "SELECT count(*) FROM articles WHERE state IN ('pending','processing')"
        ).fetchone()[0]
    parts = {"서버": server_part(url), "작업자": worker_part(worker, cycles, waiting)}
    if cycles:
        parts["RNGD 키"] = key_part(cycles[-1]["model"])
        parts["오늘 분석 몫"] = limit_part(cycles[-1])
        parts["공시"] = filing_part(cycles, ready)
    parts |= {SOURCES[s["feed_url"]]: source_part(s) for s in sources if s["feed_url"] in SOURCES}
    return parts | {"저장 공간": space_part()}


def show(parts):
    lines = [f"  {name}: {text}" for name, (_, text) in parts.items()]
    print(f"\n[{clock(stamp())}] 지금 상태", *lines, sep="\n", flush=True)
