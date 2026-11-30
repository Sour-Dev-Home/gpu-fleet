#!/usr/bin/env bash
# The playbook for real (ADR 0037): run site.yml twice against the target started by the `ansible-e2e` CI job and
# fail unless the first run has failed=0, the second changed=0 and failed=0, and the worker is up and stays up.
# Text-only tests passed three bugs that only a real VM showed (PRs #74-#76); this is the real VM.
#
# The judging is in the judge_* functions, which scripts/tests/test_ansible.py sources and feeds canned output:
# a check that is neutralised here fails a test there. Each prints why and returns 1 on a failure.
#
# Needs in the environment: FLEET_HOMELAB_WORKERS (the target's address), ANSIBLE_PRIVATE_KEY_FILE, and the
# worker's inputs (dummies; the broker is unreachable on purpose, the worker retries with backoff and stays up).
set -euo pipefail

host=fleet-hl-1

# judge_recap <run1|run2> <playbook exit code> <the host's PLAY RECAP line>
# Both runs: exit code 0, unreachable=0 failed=0 rescued=0 ignored=0. Run 2 also changed=0.
judge_recap() {
  local run=$1 rc=$2 recap=$3 changed='[0-9]+'
  [[ $run == run1 || $run == run2 ]] || { echo "FAIL: judge_recap: unknown run '$run'"; return 1; }
  [[ $run == run2 ]] && changed=0
  [[ $rc == 0 ]] || { echo "FAIL: $run: ansible-playbook exited with $rc"; return 1; }
  [[ -n $recap ]] || { echo "FAIL: $run: no PLAY RECAP line for $host"; return 1; }
  grep -qE "^$host +: +ok=[0-9]+ +changed=$changed +unreachable=0 +failed=0 +skipped=[0-9]+ +rescued=0 +ignored=0 *$" \
    <<<"$recap" || { echo "FAIL: $run: the recap is not clean (run 2 also needs changed=0): $recap"; return 1; }
}

# judge_service <output of: systemctl show fleet-worker -p ActiveState -p NRestarts>
judge_service() {
  local state=$1
  grep -qx 'ActiveState=active' <<<"$state" || { echo "FAIL: fleet-worker is not active"; return 1; }
  grep -qx 'NRestarts=0' <<<"$state" || { echo "FAIL: fleet-worker restarted"; return 1; }
}

# judge_journal <output of: journalctl -u fleet-worker>
judge_journal() {
  grep -q 'worker started' <<<"$1" || { echo "FAIL: no 'worker started' in the journal"; return 1; }
}

main() {
  cd "$(dirname "$0")/.."
  export ANSIBLE_CONFIG="$PWD/ansible.cfg"
  export ANSIBLE_NOCOLOR=1
  export FLEET_BROKER_URL="${FLEET_BROKER_URL:-https://broker.invalid}"
  export FLEET_RESULTS_HOST="${FLEET_RESULTS_HOST:-results.invalid}"
  # Built at run time, in the token's alphabet and length (32-128 of [A-Za-z0-9_-]): nothing secret-looking is committed.
  FLEET_WORKER_TOKEN="${FLEET_WORKER_TOKEN:-$(printf 'ci-dummy-%s-%032d' "$(date +%s)" 0)}"
  export FLEET_WORKER_TOKEN

  local address log rc recap state journal
  address=$(python3 -c 'import json,os; print(json.loads(os.environ["FLEET_HOMELAB_WORKERS"])["'"$host"'"])')
  target() { ssh -i "$ANSIBLE_PRIVATE_KEY_FILE" -o StrictHostKeyChecking=accept-new -o BatchMode=yes "ansible@$address" "$@"; }
  log="$(mktemp)"
  play() { # the whole output is shown; the playbook's exit code and the host's recap line are kept for the judge
    rc=0
    ansible-playbook site.yml 2>&1 | tee "$log" || rc=${PIPESTATUS[0]}
    recap=$(grep -E "^$host +:" "$log" || true)
    echo "exit code: $rc; recap: ${recap:-<none>}"
  }

  echo "== run 1: a fresh machine"
  play
  judge_recap run1 "$rc" "$recap" || exit 1

  echo "== run 2: nothing may change"
  play
  judge_recap run2 "$rc" "$recap" || exit 1

  # The unit restarts a failing worker after 30 s (RestartSec), so 15 s on, a crash shows as not active or NRestarts>0.
  echo "== the worker, 15 s after run 2"
  sleep 15
  state=$(target sudo systemctl show fleet-worker -p ActiveState -p NRestarts)
  echo "$state"
  judge_service "$state" || exit 1
  journal=$(target sudo journalctl -u fleet-worker --no-pager)
  judge_journal "$journal" || { echo "$journal" | tail -20; exit 1; }
  echo "OK: failed=0, then changed=0, and the worker is active with NRestarts=0"
}

# Sourced (by the tests) it only defines the functions. `if`, not `&&`: a false guard would make `source` fail.
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; fi
