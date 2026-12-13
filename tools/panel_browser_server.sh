#!/usr/bin/env bash
# Start or stop the Playwright browser server for `make panel-browser` (U7,
# cicd-pipeline.md section 2.1, decision 1B).
#
#   bash tools/panel_browser_server.sh start <PLAYWRIGHT_IMAGE> <port>
#   bash tools/panel_browser_server.sh stop  <PLAYWRIGHT_IMAGE> <port>
#
# The image brings Chromium and every system library it needs. It does not
# ship the playwright Python package, so the server runs the Playwright driver
# of the locked wheel (uv.lock), mounted read-only; the image tag has the same
# Playwright version, so the browser build matches the driver. The container
# uses the host network and listens on 127.0.0.1 only, so the browser reaches
# the test panel on 127.0.0.1 of the host. Tests run on the host and connect
# with `browser_type.connect(ws://127.0.0.1:<port>/)`.
set -euo pipefail

action=${1:-}
image=${2:-}
port=${3:-}
if [[ -z "$action" || -z "$image" || -z "$port" ]]; then
  echo "usage: $0 start|stop <PLAYWRIGHT_IMAGE> <port>" >&2
  exit 2
fi
if [[ ! "$port" =~ ^[0-9]+$ ]]; then
  echo "panel-browser: port must be a number" >&2
  exit 2
fi
name="gateway-panel-browser-${port}"
uv_bin=${UV:-uv}

case "$action" in
  start)
    docker rm -f "$name" >/dev/null 2>&1 || true
    driver=$("$uv_bin" run --locked python -c \
      'import pathlib, playwright; print(pathlib.Path(playwright.__file__).parent / "driver")')
    if [[ ! -x "$driver/node" ]]; then
      echo "panel-browser: Playwright driver not found at $driver (run uv sync --locked)" >&2
      exit 1
    fi
    docker run -d --rm --name "$name" --network host --init --ipc=host --user pwuser \
      -v "$driver":/pw-driver:ro "$image" \
      /pw-driver/node /pw-driver/package/cli.js run-server --host 127.0.0.1 --port "$port" \
      >/dev/null
    for _ in $(seq 1 60); do
      if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
        echo "panel-browser: browser server listening on 127.0.0.1:$port"
        exit 0
      fi
      if ! docker inspect "$name" >/dev/null 2>&1; then
        echo "panel-browser: browser server container exited" >&2
        exit 1
      fi
      sleep 0.5
    done
    echo "panel-browser: browser server did not listen on 127.0.0.1:$port within 30 s" >&2
    docker logs "$name" >&2 || true
    docker rm -f "$name" >/dev/null 2>&1 || true
    exit 1
    ;;
  stop)
    docker rm -f "$name" >/dev/null 2>&1 || true
    ;;
  *)
    echo "usage: $0 start|stop <PLAYWRIGHT_IMAGE> <port>" >&2
    exit 2
    ;;
esac
