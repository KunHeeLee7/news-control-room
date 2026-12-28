# /// script
# requires-python = ">=3.12,<3.14"
# dependencies = []
# ///
"""뉴스 관제실을 설치하고 켠다. 이 폴더에서 uv run start.py를 실행한다.

여기서는 준비물 확인과 설치만 한다. 키, 공시, 서버와 작업자는 backend/app/launch.py가 맡는다.
"""

import argparse
import http.client
import json
import os
import re
import shutil
import signal
import subprocess
import urllib.request
from pathlib import Path
from tempfile import TemporaryFile

HOME = Path(__file__).resolve().parent
BACKEND = HOME / "backend"
FRONTEND = HOME / "frontend"


def stop(why, how):
    raise SystemExit(f"\n멈췄습니다. {why}\n해결 방법: {how}")


def running():
    """이미 켜져 있으면 그 주소. 쓰고 있는 화면 파일을 다시 만들지 않게 설치 전에 확인한다."""
    try:
        url = json.loads((BACKEND / "data/service.json").read_text(encoding="utf-8"))["url"]
        # 회사나 학교의 프록시를 거치지 않고 이 PC에 바로 묻는다.
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with direct.open(url + "/health", timeout=3) as reply:
            return url if b'"mode":"live"' in reply.read() else None
    except (OSError, ValueError, KeyError, http.client.HTTPException):
        return None


def check_folders():
    for folder in (BACKEND, FRONTEND):
        try:
            with TemporaryFile(dir=folder):
                pass
        except OSError:
            stop(
                f"{folder} 폴더가 없거나 쓸 수 없습니다.",
                "저장소 전체를 받았는지, 폴더에 쓰기 권한이 있는지 확인하세요.",
            )


def check_space():
    free = shutil.disk_usage(HOME).free / 1024**3
    if free < (0.5 if (BACKEND / ".venv").exists() else 2):
        stop(
            f"저장 공간이 {free:.1f}GB 남았습니다.",
            "처음 설치할 때는 2GB, 다음부터는 0.5GB 이상 비우세요.",
        )


def tool(name, link):
    # uv run은 자신의 위치를 UV로 알려 준다.
    found = (os.environ.get("UV") if name == "uv" else None) or shutil.which(name)
    return found or stop(f"{name}이 없습니다.", f"{link} 에서 설치하고 새 터미널에서 다시 실행하세요.")


def check_node(node):
    """화면을 만드는 Vite가 요구하는 버전. 20.19 이상의 20번대이거나 22.12 이상이다."""
    done = subprocess.run([node, "--version"], check=False, capture_output=True, text=True)
    version = tuple(map(int, re.findall(r"\d+", done.stdout)[:2]))
    if not ((20, 19) <= version < (21, 0) or version >= (22, 12)):
        stop(
            f"Node.js 버전이 맞지 않습니다. ({done.stdout.strip()})",
            "https://nodejs.org 에서 24 버전을 설치하세요.",
        )


def screen_installed():
    """npm이 설치하고 남긴 목록을 잠금 파일과 비교한다. 다른 운영체제용 선택 항목은 빼고 본다."""
    try:
        have, want = (
            json.loads((FRONTEND / name).read_text(encoding="utf-8"))["packages"]
            for name in ("node_modules/.package-lock.json", "package-lock.json")
        )
    except (OSError, ValueError, KeyError):
        return False
    return all(
        have.get(name, {}).get("version") == info["version"]
        for name, info in want.items()
        if name and not info.get("optional")
    )


def run(command, folder, how, **extra):
    """잘 되면 조용히 지나간다. 실패하면 그 도구가 남긴 오류 아래에 할 일을 적는다."""
    # uv가 이 파일용으로 만든 임시 환경이 backend 설치에 섞이지 않게 한다.
    env = {key: value for key, value in os.environ.items() if key != "VIRTUAL_ENV"} | extra
    if subprocess.run(command, check=False, cwd=folder, env=env).returncode:
        stop("설치하지 못했습니다.", how)


def install(uv, npm):
    again = "인터넷 연결을 확인하고 다시 실행하세요. 받은 데까지 이어서 합니다."
    run([uv, "sync", "--locked", "--quiet"], BACKEND, again)
    npm = [npm, "--no-progress", "--loglevel=error"]
    if not screen_installed():
        run([*npm, "ci", "--include=dev", "--no-audit", "--no-fund"], FRONTEND, again)
    # 화면이 자신을 보내 준 서버에 묻게 만든다. 키는 화면에 넣지 않는다.
    build = [*npm, "run", "build", "--silent", "--", "--logLevel", "error"]
    run(build, FRONTEND, "위 오류를 팀에 알려 주세요.", VITE_API_URL="/")


def port(text):
    if not text.isdecimal() or not 1024 <= int(text) <= 65000:
        raise argparse.ArgumentTypeError("1024에서 65000 사이의 번호를 적으세요.")
    return text


def main():
    parser = argparse.ArgumentParser(description="뉴스 관제실을 설치하고 켭니다.")
    parser.add_argument("--port", type=port, default="8321", help="화면을 열 포트 번호. 기본 8321")
    args = parser.parse_args()
    if url := running():
        print(f"이미 실행 중입니다. 화면 주소: {url}")
        return 0
    print("[1/6] 준비물 확인", flush=True)
    check_folders()
    check_space()
    uv, npm = tool("uv", "https://docs.astral.sh/uv"), tool("npm", "https://nodejs.org")
    check_node(tool("node", "https://nodejs.org"))
    print("[2/6] 설치 확인. 처음에는 몇 분 걸립니다.", flush=True)
    install(uv, npm)
    python = BACKEND / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    command = [python, "-m", "app.launch", "--port", args.port]
    child = subprocess.Popen(command, cwd=BACKEND, env=os.environ | {"PYTHONUTF8": "1"})
    signal.signal(signal.SIGTERM, lambda *_: child.terminate())
    while True:
        try:
            return child.wait()
        except KeyboardInterrupt:
            continue  # 실행 도구도 같은 Ctrl+C를 받아 정리하고 있다. 끝날 때까지 기다린다.


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n중단했습니다. 다시 실행하면 이어서 합니다.")
        raise SystemExit(130) from None
