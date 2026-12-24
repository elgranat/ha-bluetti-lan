#!/bin/bash
# From Git Bash: copy the integration and its tests to a docker host and run them there without network.
# Needs the image: docker build -t bluetti-lan-test tests (on that host).
# Usage: TEST_HOST=user@host TEST_KEY=~/.ssh/key run-in-image.sh unit | ha [pytest options]
# TEST_DIR and TEST_IMAGE replace the folder and the name of the image on that host.
set -eu
cd "$(dirname "$0")/.."
HOST=${TEST_HOST:?user@host with docker} KEY=${TEST_KEY:?path of the ssh key} PART=$1
shift
WORK=${TEST_DIR:-/tmp/bluetti-lan-test}/$PART IMAGE=${TEST_IMAGE:-bluetti-lan-test}
tar cf - --exclude=__pycache__ custom_components tests |
  ssh -i "$KEY" "$HOST" "rm -rf $WORK && mkdir -p $WORK && tar xf - -C $WORK"
# The unit tests open sockets, which the pytest plugin of Home Assistant forbids: they run with unittest.
RUN="python -m pytest $PART -q --tb=short --show-capture=no --disable-warnings $*"
[ "$PART" = unit ] && RUN="python -m unittest discover -s unit $*"
ssh -i "$KEY" "$HOST" "docker run --rm --memory 1500m --memory-swap 1500m --network none -e PYTHONDONTWRITEBYTECODE=1 -v $WORK:/work:ro \
  -w /work/tests $IMAGE timeout 280 $RUN 2>&1 | tail -60 | cut -c1-240"
