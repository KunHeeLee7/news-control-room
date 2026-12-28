#!/bin/bash
# Real Docker on a Mac, with tiny stand-in images. Uses no key, no data and no network service.
# Each case has its own folder, compose project, tag and volume, and removes them at the end.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(mktemp -d)
id=ncrtest$$

# stand-in: $1 tag, $2 start command, $3 migration, $4 "bad" makes the backup fail
image() {
  mkdir -p "$root/img-$1/migrations"
  echo "$3" >"$root/img-$1/migrations/001.sql"
  printf '#!/bin/sh\n[ "%s" = bad ] && { echo no space >&2; exit 1; }\nmkdir "$5" && cp data/* "$5" && echo sum-ok\n' "$4" >"$root/img-$1/python"
  chmod +x "$root/img-$1/python"
  cat >"$root/img-$1/Dockerfile" <<D
FROM busybox:1.37
WORKDIR /srv
COPY migrations migrations
COPY python /bin/python
LABEL org.opencontainers.image.revision=$1
RUN mkdir data
HEALTHCHECK --interval=1s --retries=2 CMD test -f /tmp/up
CMD ["sh", "-c", "$2"]
D
  docker build -q -t "$id:$1" "$root/img-$1" >/dev/null
}
up='touch /tmp/up; exec sleep 600'
image old "$up" a ok & image new "$up # 2" a ok & image crash "exit 1" a ok &
image sick "exec sleep 600" a ok & image schema "$up # 3" b ok & image nobackup "$up # 4" a bad & wait

# case: name, running image, new image, expected image, expected log
run() {
  local name=$1 dir=$root/$1 fail=0 now
  mkdir "$dir" && cp "$here/auto_deploy.sh" "$dir/"
  cat >"$dir/compose.yaml" <<C
name: $id-$name
services:
  api:
    image: $id-$name
    init: true
    restart: unless-stopped
    stop_grace_period: 1s
    volumes: ["data:/srv/data"]
volumes: {data: {}}
C
  mkdir "$dir/bin"
  # Only the download is replaced.
  printf '#!/bin/sh\n[ "$1" = pull ] && exit 0\nexec %s "$@"\n' "$(command -v docker)" >"$dir/bin/docker"
  chmod +x "$dir/bin/docker"
  docker tag "$id:$2" "$id-$name:latest"
  docker tag "$id:$3" "$id-$name:remote"
  cd "$dir" || exit 1
  docker compose --progress quiet up -d --pull never
  docker compose exec -T api sh -c 'echo card >data/card'
  [ "$name" = stopped ] && docker compose --progress quiet stop
  [ "$name" = manual ] && docker image inspect -f '{{.Id}}' "$id:$3" >.last_image
  go() { PATH="$dir/bin:$PATH" REMOTE="$id-$name:remote" LOCAL="$id-$name" WAIT=20 ./auto_deploy.sh; }
  if [ "$name" = lock ]; then
    lockf -s -t 0 .auto_deploy.lock sleep 4 & sleep 1; go; wait
  else
    go; go # the second run must change nothing
  fi
  now=$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}} {{.State.Status}}' "$(docker compose ps -aq api)")
  [ "$now" = "$4" ] || fail=1
  if [ -n "$5" ]; then [ "$(grep -c "$3 $5" deploy.log)" = 1 ] || fail=1; else [ ! -s deploy.log ] || fail=1; fi
  if [ "$name" != stopped ]; then [ "$(docker compose exec -T api cat data/card)" = card ] || fail=1; fi
  if [ "$name" = ok ]; then
    tar -xzOf backups/auto-*.tar.gz save/card | grep -qx card && grep -qx sum-ok backups/*.sha256 || fail=1
  fi
  [ $fail = 0 ] && echo "PASS $name" || { echo "FAIL $name: $now"; cat deploy.log; }
  docker compose --progress quiet down -v -t 1
  docker rmi "$id-$name:latest" "$id-$name:remote" "$id-$name:previous" >/dev/null 2>&1
  return $fail
}
jobs=()
run ok old new "new running" "성공" & jobs+=($!)
run crash old crash "old running" "실패, 이전 버전으로 되돌림" & jobs+=($!)
run sick old sick "old running" "실패, 이전 버전으로 되돌림" & jobs+=($!)
run schema old schema "old running" "보류" & jobs+=($!)
run backup nobackup new "nobackup running" "중단: 백업 실패" & jobs+=($!)
run same old old "old running" "" & jobs+=($!)
run stopped old new "old exited" "" & jobs+=($!)
run manual old new "old running" "" & jobs+=($!)
run lock old new "old running" "" & jobs+=($!)
bad=0
for j in "${jobs[@]}"; do wait "$j" || bad=1; done
docker rmi "$id":{old,new,crash,sick,schema,nobackup} >/dev/null
rm -rf "$root"
exit $bad
