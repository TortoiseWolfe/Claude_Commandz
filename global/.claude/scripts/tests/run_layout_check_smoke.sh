#!/usr/bin/env bash
# End-to-end smoke for layout_check.py in the REAL headless browser (Docker): serves tests/fixtures/layout_check/ from a throw-away container
# on the host network, then checks that grid.html passes (exit 0), tall_grid.html (a 3-column grid that scrolls past two screens, mostly empty cards) passes and
# one_column.html fails (exit 1), and prints the measured numbers.
# Needs Docker, the Playwright image (LAYOUT_CHECK_IMAGE) and the image named in SERVE_IMAGE (any image with python3). Not part of the default
# suite (CI has no browser): run it after any change to layout_check.py or layout_check_measure.cjs.
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
scripts="$(dirname "$here")"
port="${LAYOUT_CHECK_SMOKE_PORT:-8793}"
serve_image="${SERVE_IMAGE:-hubjobs-ci:2}"
name="layout-check-smoke-$$"
cleanup() { timeout 30 docker rm -f "$name" >/dev/null 2>&1 || true; }
trap cleanup EXIT
timeout 60 docker run -d --rm --name "$name" --network host --cpus 1 --memory 256m -v "$here/fixtures/layout_check:/site:ro" -w /site \
  "$serve_image" python3 -m http.server "$port" --bind 127.0.0.1 >/dev/null || { echo "FAIL could not start the page server"; exit 1; }
for _ in $(seq 1 20); do curl -sf "http://127.0.0.1:$port/grid.html" >/dev/null && break; sleep 0.5; done
fail=0
out="$(python3 -I "$scripts/layout_check.py" "http://127.0.0.1:$port/grid.html" --json 2>&1)"; code=$?
echo "$out"
if [ "$code" -eq 0 ]; then echo "ok   grid.html passes (exit 0)"; else echo "FAIL grid.html should pass, exit $code"; fail=1; fi
out="$(python3 -I "$scripts/layout_check.py" "http://127.0.0.1:$port/tall_grid.html" --json 2>&1)"; code=$?
echo "$out"
if [ "$code" -eq 0 ]; then echo "ok   tall_grid.html passes (exit 0)"; else echo "FAIL tall_grid.html should pass, exit $code"; fail=1; fi
out="$(python3 -I "$scripts/layout_check.py" "http://127.0.0.1:$port/one_column.html" --json 2>&1)"; code=$?
echo "$out"
if [ "$code" -eq 1 ]; then echo "ok   one_column.html fails (exit 1)"; else echo "FAIL one_column.html should fail, exit $code"; fail=1; fi
exit "$fail"
