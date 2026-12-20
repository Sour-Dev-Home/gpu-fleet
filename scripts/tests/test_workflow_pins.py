"""The workflows: every action is pinned to a full commit SHA, and every checkout keeps the job token out of .git.

A tag can be moved, so only a 40-character SHA pins an action (CI runs PR code). Stdlib only: the workflows are
read line by line, since scripts/tests has no YAML parser.
"""

import re
from pathlib import Path

WORKFLOWS = sorted((Path(__file__).resolve().parents[2] / ".github" / "workflows").glob("*.yml"))
USES = re.compile(r"^(\s*)(?:-\s+)?uses:\s*(\S+)")


def test_there_are_workflows_to_check():
    assert {p.name for p in WORKFLOWS} >= {"ci.yml", "release-worker.yml"}


def test_every_action_is_pinned_to_a_full_commit_sha():
    bad = []
    for wf in WORKFLOWS:
        for n, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), 1):
            m = USES.match(line)
            if not m or m.group(2).startswith(("./", "docker://")):
                continue
            if not re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", m.group(2)):
                bad.append(f"{wf.name}:{n}: {m.group(2)}")
    assert not bad, bad


def test_every_checkout_sets_persist_credentials_false():
    bad = []
    for wf in WORKFLOWS:
        lines = wf.read_text(encoding="utf-8").splitlines()
        for n, line in enumerate(lines):
            m = USES.match(line)
            if not m or not m.group(2).startswith("actions/checkout@"):
                continue
            indent = len(line) - len(line.lstrip())  # the step's "- " column
            step = []
            for nxt in lines[n + 1 :]:
                if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= indent:
                    break
                step.append(nxt.strip())
            if "persist-credentials: false" not in " ".join(s.split(" #")[0] for s in step):
                bad.append(f"{wf.name}:{n + 1}")
    assert not bad, bad
