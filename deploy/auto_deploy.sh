#!/bin/bash
# Runs on the server every 5 minutes. Replaces the backend when main has a new image,
# and returns to the previous one if the new one does not become healthy.
# It sits next to compose.yaml. Setup and manual rollback: docs/deploy/실행안내.md
set -uo pipefail
cd "$(dirname "$0")" || exit 1
umask 077

REMOTE=${REMOTE:-ghcr.io/kunheelee7/news-control-room-api:main}
LOCAL=${LOCAL:-news-control-room-api}
WAIT=${WAIT:-300}

# The system releases this lock even after a crash.
if [ -z "${LOCKED:-}" ]; then
  LOCKED=1 exec /usr/bin/lockf -s -t 0 .auto_deploy.lock /bin/bash "./$(basename "$0")"
fi
exec >>deploy.log 2>&1

log() { echo "$(date '+%F %T') $*"; }
swap() { docker tag "$1" "$LOCAL:latest" && docker compose --progress quiet up -d --no-build --pull never; }
migrations() { docker run --rm --network none --entrypoint sh "$1" -c 'set -e; cat migrations/*.sql' | shasum -a 256; }

healthy() {
  local end=$((SECONDS + WAIT)) id state
  while [ $SECONDS -lt $end ]; do
    id=$(docker compose ps -q api)
    state=$([ -n "$id" ] && docker inspect -f '{{.State.Health.Status}} {{.RestartCount}}' "$id")
    case $state in
      "healthy "*) return 0 ;;
      "unhealthy "* | *" "[3-9]*) return 1 ;; # keeps crashing
    esac
    sleep 2
  done
  return 1
}

# Someone stopped the service on purpose. Leave it off.
box=$(docker compose ps -q --status running api) && [ -n "$box" ] || exit 0

docker pull -q "$REMOTE" >/dev/null || { log "이미지를 확인하지 못함"; exit 1; }
new=$(docker image inspect -f '{{.Id}}' "$REMOTE") || exit 1
# Try each image once. A failed one must not interrupt the service every 5 minutes,
# and a version put here by hand stays until main changes.
[ "$new" = "$(cat .last_image 2>/dev/null)" ] && exit 0
rev=$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$new")
old=$(docker inspect -f '{{.Image}}' "$box") || exit 1
echo "$new" >.last_image || exit 1
[ "$new" = "$old" ] && exit 0

# An older image cannot open a database that a newer one has upgraded.
if ! before=$(migrations "$old") || ! after=$(migrations "$new") || [ "$before" != "$after" ]; then
  log "$rev 보류: DB 구조가 바뀌었거나 확인하지 못함. 직접 배포하세요"
  exit 1
fi

docker tag "$old" "$LOCAL:previous" && docker tag "$old" "$LOCAL:latest" || exit 1
# From here the service may be down. However this ends, turn it back on.
trap 'docker compose --progress quiet up -d --no-build --pull never' EXIT
trap 'exit 1' HUP INT TERM

# shortcut: backups and old images are never removed, prune them when the disk fills up.
mkdir -p backups
file=backups/auto-$(date +%Y%m%d-%H%M%S).tar.gz
if ! docker compose --progress quiet stop api ||
  ! docker compose --progress quiet run --rm --no-deps -T api sh -c \
    'python -m app.service_snapshot backup data /tmp/save >&2 && tar -C /tmp -czf - save' \
    >"$file" 2>"$file.sha256" ||
  ! tar -tzf "$file" >/dev/null; then
  log "$rev 중단: 백업 실패, 이전 버전을 유지함. $(tail -1 "$file.sha256")"
  rm -f "$file" "$file.sha256"
  exit 1
fi

if swap "$new" && healthy; then
  log "$rev 성공. 백업 $file"
  exit 0
fi
docker compose logs --no-log-prefix --tail 20 api
if swap "$old" && healthy; then
  log "$rev 실패, 이전 버전으로 되돌림. 백업 $file"
else
  log "$rev 실패, 되돌린 버전도 정상이 아님. 직접 확인하세요. 백업 $file"
fi
exit 1
