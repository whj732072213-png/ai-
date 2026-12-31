#!/bin/bash
cd "$(dirname "$0")"
: > /tmp/node-watchdog-summary.txt
run_one() {
  local f="$1" cap="$2" tag="$3"
  local log="/tmp/wd-${tag}-$(basename "$f").log"
  PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node --test "$f" > "$log" 2>&1 &
  local pid=$!
  ( sleep "$cap"; kill -9 "$pid" 2>/dev/null; echo "TIMEOUT" >> "$log" ) &
  local watcher=$!
  wait "$pid"; local code=$?
  kill "$watcher" 2>/dev/null
  pkill -9 -f "\.pw-browsers" 2>/dev/null
  local pass fail
  pass=$(grep -E '^# pass' "$log" | awk '{print $3}')
  fail=$(grep -E '^# fail' "$log" | awk '{print $3}')
  echo "$tag $f exit=$code pass=${pass:-?} fail=${fail:-?} timeout=$(grep -c TIMEOUT "$log")" | tee -a /tmp/node-watchdog-summary.txt
}
for f in tests/flow.test.mjs tests/locator.test.mjs tests/node-version.test.mjs tests/schema.test.mjs tests/schema-consistency.test.mjs tests/templates.test.mjs; do
  run_one "$f" 420 attempt1
  if ! grep -q "fail=0" <<< "$(tail -1 /tmp/node-watchdog-summary.txt)"; then
    run_one "$f" 420 attempt2
  fi
done
echo "ALL DONE (except runner-integration)" >> /tmp/node-watchdog-summary.txt
