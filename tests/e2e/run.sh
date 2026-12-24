#!/bin/bash
# From Git Bash: a throwaway Home Assistant with the integration and fake stations on a docker host, without internet.
# Needs the image of ../Dockerfile (bluetti-lan-test) on that host. Publishes no port.
# Usage: TEST_HOST=user@host TEST_KEY=~/.ssh/key run.sh first | second | log | look | clean
#   first: new instance, setup, control, power cut, silent station, reload. There is no cloud here: relaying to it, its loss and
#   return (rows 2-4 of docs/protocol.md, "Local mode", `Cloud connection`) are covered by the unit and ha tests only. second: kill it, start it again, removal.
#   look: keep the stations of `first` alive and print the address of the instance. clean: remove everything.
set -eu
cd "$(dirname "$0")/../.."
HOST=${TEST_HOST:?user@host with docker} KEY=${TEST_KEY:?path of the ssh key} IMAGE=${TEST_IMAGE:-bluetti-lan-test}
W=/tmp/bluetti-lan-e2e
remote() { ssh -i "$KEY" "$HOST" "$@"; }
drive() { remote "docker run --rm --name bluetti-e2e-stations --cap-add NET_ADMIN --memory 300m --network bluetti-e2e -v $W/code:/work:ro -v $W/state:/state $2 $IMAGE \
  python -B /work/tests/e2e/drive.py $1 2>&1"; }
clean() { remote "docker rm -f bluetti-e2e-stations bluetti-e2e-ha >/dev/null 2>&1; docker network rm bluetti-e2e >/dev/null 2>&1
  docker run --rm -v /tmp:/t $IMAGE rm -rf /t/bluetti-lan-e2e"; }

case $1 in
  first)
    clean || true
    tar cf - --exclude=__pycache__ custom_components tests | remote "mkdir -p $W/code $W/config $W/state && tar xf - -C $W/code"
    remote "cp -r $W/code/custom_components $W/config/ && docker network create --internal --subnet 10.237.0.0/24 bluetti-e2e >/dev/null &&
      printf 'frontend:\nconfig:\nhistory:\nlogger:\n  default: warning\n  logs:\n    custom_components.bluetti_lan: info\n' > $W/config/configuration.yaml &&
      docker run -d --name bluetti-e2e-ha --network bluetti-e2e --network-alias ha --memory 1500m --memory-swap 1500m -v $W/config:/config $IMAGE /init >/dev/null"
    drive first "" ;;
  second)
    remote "docker kill bluetti-e2e-ha >/dev/null && docker start bluetti-e2e-ha >/dev/null"
    drive second "" ;;
  look)
    remote "docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' bluetti-e2e-ha"
    drive stations -d ;;
  log) remote "docker logs bluetti-e2e-ha 2>&1" ;;
  clean) clean ;;
esac
