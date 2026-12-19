#!/usr/bin/env bash
# One command for "is this commit good?": the same checks locally and in CI.
#
#   scripts/check.sh          pre-commit on every file (auto-fixes, then re-checks), then all tests
#   scripts/check.sh tests    tests only (CI runs pre-commit as its own step)
#   scripts/check.sh review-js  only the review pages' JavaScript and browser checks (CI's review-js job)
#
# Tests run in every package with a pyproject.toml, on the oldest supported Python (3.11),
# from the lockfile. Prints one summary line per stage; exits non-zero if anything failed.
# The broker's tests need PostgreSQL: set FLEET_TEST_DATABASE_URL (an admin URL), or this script
# starts a throwaway postgres:18 container and removes it afterwards (needs docker).
set -uo pipefail
cd "$(git rev-parse --show-toplevel)"

PY=3.11
failed=0
mode=${1:-all}

# The review pages' own JavaScript: the Node unit check (Node only), then the checks that start `fleet-review demo`
# (need uv and ffmpeg) and, for the page checks, a headless Microsoft Edge; a few minutes (design-check visits every
# route at two widths in both themes). A page fault the
# maintainer found by hand (2026-12-05: every add reloaded the bible page) had no check wired in here.
# Locally a missing tool skips that check with a note. `review-js` mode (the CI job of that name) fails instead, so
# a runner that lost Edge or ffmpeg cannot go green. In CI the other modes skip this block (the review-js job runs
# it exactly once, on a runner set up for it) unless FLEET_REVIEW_JS=1.
have_edge() {
  local p
  for p in "${EDGE:-}" "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe" \
      "C:/Program Files/Microsoft/Edge/Application/msedge.exe" /usr/bin/microsoft-edge; do
    [ -n "$p" ] && [ -e "$p" ] && return 0
  done
  return 1
}
review_js() {
  local strict=$1 t missing out
  if ! command -v node >/dev/null; then
    if [ -n "$strict" ]; then echo "review js: FAILED (no node)"; failed=1; else echo "review js: skipped (no node)"; fi
    return
  fi
  for t in js-check cleanup-check bible-check names-check design-check browser-check chapter-check listen-check pass2-check editor-check pipeline-check; do
    missing=""
    if [ "$t" != js-check ]; then
      command -v uv >/dev/null || missing="$missing uv"
      command -v ffmpeg >/dev/null || missing="$missing ffmpeg"
      if [ "$t" != cleanup-check ]; then have_edge || missing="$missing Microsoft-Edge"; fi
    fi
    if [ -n "$missing" ]; then
      if [ -n "$strict" ]; then echo "review $t: FAILED (missing:$missing)"; failed=1
      else echo "review $t: skipped (missing:$missing)"; fi
      continue
    fi
    out=$(node "review/tools/$t.mjs" 2>&1)
    if [ $? -eq 0 ]; then echo "review $t: ok"; else
      printf '%s\n' "$out" | grep -E "FAIL|Error|fail" | head -n 20
      # the video requests and the server's side, when a check printed them
      printf '%s\n' "$out" | sed -En '/^--- (video requests|fleet-review demo output)/,$p'
      echo "review $t: FAILED"; failed=1; fi
  done
}

if [ "$mode" = review-js ]; then
  review_js strict
  exit $failed
fi

if [ "$mode" = all ]; then
  # --all-files means all TRACKED files: a new file nobody has `git add`ed yet would be
  # skipped and reported "ok". Mark untracked (non-ignored) files intent-to-add first, so
  # pre-commit sees them; this stages no content. NUL-separated (-z / -0) for any file name,
  # and portable (BSD xargs has no -d).
  # Afterwards, take those entries out again (even on Ctrl-C), so the files show as untracked
  # and a later `git commit -a` can't pick them up. Guarded: `git reset` with no paths would
  # unstage everything. --literal-pathspecs: git otherwise reads names as patterns, and an
  # untracked "f[a].py" would also unstage the user's "fa.py".
  ita=$(mktemp)
  undo_ita() {
    [ -s "$ita" ] && xargs -0 git --literal-pathspecs reset -q -- <"$ita"
    rm -f "$ita"
  }
  trap undo_ita EXIT
  git ls-files -z --others --exclude-standard >"$ita"
  [ -s "$ita" ] && xargs -0 git --literal-pathspecs add --intent-to-add -- <"$ita"
  # Hooks like ruff --fix and end-of-file-fixer change files and report "Failed" once.
  # Re-run: a second failure is a real problem.
  if pre-commit run --all-files >/dev/null 2>&1 || pre-commit run --all-files; then
    echo "pre-commit: ok"
  else
    echo "pre-commit: FAILED"
    failed=1
  fi
  undo_ita
  trap - EXIT
fi

pkgs=$(git ls-files '*pyproject.toml')
[ -n "$pkgs" ] || { echo "no pyproject.toml found: nothing tested" >&2; exit 1; }

# The broker's tests run against a real PostgreSQL (ADR 0020), each test in its own database, made
# through FLEET_TEST_DATABASE_URL (an admin URL). CI provides one as a service container. Without it,
# start a throwaway postgres:18 on a random loopback port and remove it afterwards, whatever happens.
# The image digest is the same as compose.yaml's (scripts/tests/test_postgres_pin.py checks).
PG_IMAGE=postgres:18@sha256:c699303802144847d238196173655dbbecf7a96aeca1565f2b02eb671a1f0b6b
pg_container=""
stop_pg() {
  if [ -n "$pg_container" ]; then
    docker rm -f -v "$pg_container" >/dev/null # stderr stays visible: a failed cleanup must show
    pg_container=""
  fi
}
if [ -z "${FLEET_TEST_DATABASE_URL:-}" ] && ! docker info >/dev/null 2>&1; then
  # No database to test against (no docker, or its daemon is down). The other packages still run and report;
  # the broker is marked NOT RUN below and the check fails, so this can never read as green.
  db_missing=1
  echo "broker tests: NOT RUN (no docker daemon and no FLEET_TEST_DATABASE_URL)" >&2
elif [ -z "${FLEET_TEST_DATABASE_URL:-}" ]; then
  # EXIT covers normal ends and failures; INT/TERM/HUP turn a Ctrl-C, kill or closed terminal into
  # an exit, so EXIT runs too.
  trap stop_pg EXIT
  trap 'exit 130' INT TERM HUP
  # A random password, in this process's environment only (docker reads POSTGRES_PASSWORD by name,
  # so it never appears in a command line); the container is reachable on loopback only, and lives
  # minutes.
  PGPW=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
  pg_container="fleet-check-pg-$$-$RANDOM"
  # fsync=off: a database that is thrown away needs no durability, and it makes the tests faster.
  if ! POSTGRES_PASSWORD="$PGPW" docker run -d --rm --name "$pg_container" -e POSTGRES_PASSWORD \
      -p 127.0.0.1::5432 "$PG_IMAGE" -c fsync=off -c synchronous_commit=off -c full_page_writes=off \
      >/dev/null; then
    echo "could not start the throwaway postgres" >&2
    exit 1
  fi
  hostport=""
  for _ in $(seq 1 60); do
    # -h 127.0.0.1: the image's init phase runs a temporary server on the socket only, so the
    # TCP check passes only once the real server is up.
    if docker exec "$pg_container" pg_isready -q -h 127.0.0.1 -U postgres >/dev/null 2>&1; then
      hostport=$(docker port "$pg_container" 5432/tcp | head -n 1)
      break
    fi
    sleep 1
  done
  [ -n "$hostport" ] || { echo "the throwaway postgres did not become ready" >&2; exit 1; }
  FLEET_TEST_DATABASE_URL="postgresql://postgres:${PGPW}@127.0.0.1:${hostport##*:}/postgres"
fi
export FLEET_TEST_DATABASE_URL
# Tests see no global git identity, as on CI (see scripts/test.gitconfig).
test_git=(env GIT_CONFIG_GLOBAL="$PWD/scripts/test.gitconfig" GIT_CONFIG_NOSYSTEM=1)

for p in $pkgs; do
  d=$(dirname "$p")
  if [ "$d" = broker ] && [ -n "${db_missing:-}" ]; then
    echo "$d: NOT RUN (needs docker or FLEET_TEST_DATABASE_URL)"
    failed=1
    continue
  fi
  out=$(cd "$d" && uv sync -q --locked --python "$PY" && "${test_git[@]}" uv run -q --locked --python "$PY" pytest -q -p no:cacheprovider 2>&1)
  status=$?
  summary=$(printf '%s\n' "$out" | tail -n 1)
  if [ $status -eq 0 ]; then
    echo "$d: $summary"
  else
    printf '%s\n' "$out" | grep -E "^(FAILED|ERROR)|^E  " | head -n 20
    echo "$d: FAILED ($summary)"
    failed=1
  fi
done

# Tests for the repo's own tooling (scripts/tests): stdlib + pytest, pinned to the packages' locked version.
if [ -d scripts/tests ]; then
  out=$("${test_git[@]}" uv run -q --no-project --python "$PY" --with pytest==9.2.0 pytest -q -p no:cacheprovider scripts/tests 2>&1)
  status=$?
  if [ $status -eq 0 ]; then echo "scripts: $(printf '%s\n' "$out" | tail -n 1)"; else
    printf '%s\n' "$out" | tail -n 20; echo "scripts: FAILED"; failed=1; fi
fi

if [ "${CI:-}" = true ] && [ "${FLEET_REVIEW_JS:-}" != 1 ]; then
  echo "review js: skipped in CI (the review-js job runs it; FLEET_REVIEW_JS=1 forces it)"
else
  review_js ""
fi

stop_pg
exit $failed
