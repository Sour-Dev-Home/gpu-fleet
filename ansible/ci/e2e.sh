#!/usr/bin/env bash
# The playbook for real (ADR 0036): run site.yml twice against the target started by the `ansible-e2e` CI job and
# fail unless the first run has failed=0, the second changed=0 and failed=0, and the worker is up and stays up.
# Text-only tests passed three bugs that only a real VM showed (PRs #74-#76); this is the real VM.
#
# Needs in the environment: FLEET_HOMELAB_WORKERS (the target's address), ANSIBLE_PRIVATE_KEY_FILE, and the
# worker's inputs (dummies; the broker is unreachable on purpose, the worker retries with backoff and stays up).
set -euo pipefail
cd "$(dirname "$0")/.."
export ANSIBLE_CONFIG="$PWD/ansible.cfg"
export ANSIBLE_NOCOLOR=1
export FLEET_BROKER_URL="${FLEET_BROKER_URL:-https://broker.invalid}"
export FLEET_RESULTS_HOST="${FLEET_RESULTS_HOST:-results.invalid}"
export FLEET_WORKER_TOKEN="${FLEET_WORKER_TOKEN:-ci-dummy-token-not-a-secret-0123456789abcdef}"

host=fleet-hl-1
address=$(python3 -c 'import json,os; print(json.loads(os.environ["FLEET_HOMELAB_WORKERS"])["'"$host"'"])')
target() { ssh -i "$ANSIBLE_PRIVATE_KEY_FILE" -o StrictHostKeyChecking=accept-new -o BatchMode=yes "ansible@$address" "$@"; }

log="$(mktemp)"
play() { # the whole output is shown; the host's PLAY RECAP line is kept in $recap and judged by the caller
  ansible-playbook site.yml 2>&1 | tee "$log" || true
  recap=$(grep -E "^$host +:" "$log" || true)
  echo "recap: ${recap:-<none>}"
}

echo "== run 1: a fresh machine"
play
first=$recap
grep -qE 'unreachable=0 +failed=0 ' <<<"$first" || { echo "FAIL: run 1 did not finish with failed=0"; exit 1; }

echo "== run 2: nothing may change"
play
second=$recap
grep -qE 'changed=0 +unreachable=0 +failed=0 ' <<<"$second" || { echo "FAIL: run 2 must report changed=0 and failed=0"; exit 1; }

# The unit restarts a failing worker after 30 s (RestartSec), so 15 s on, a crash shows as not active or NRestarts>0.
echo "== the worker, 15 s after run 2"
sleep 15
state=$(target sudo systemctl show fleet-worker -p ActiveState -p NRestarts)
echo "$state"
grep -qx 'ActiveState=active' <<<"$state" || { echo "FAIL: fleet-worker is not active"; exit 1; }
grep -qx 'NRestarts=0' <<<"$state" || { echo "FAIL: fleet-worker restarted"; exit 1; }
journal=$(target sudo journalctl -u fleet-worker --no-pager)
grep -q 'worker started' <<<"$journal" || { echo "FAIL: no 'worker started' in the journal"; echo "$journal" | tail -20; exit 1; }
echo "OK: failed=0, then changed=0, and the worker is active with NRestarts=0"
