"""The brief file (ADR 0117), written by `fleet-agent submit` (fleet_broker.agent) as <sha256>.json in the
submitter's outbox. Its text is `derived`: a BadBrief names the field that is wrong, never its value."""

import json
import re
from dataclasses import dataclass

BRIEF_SCHEMA = "agent-brief-v1"
_COMMIT = re.compile(r"[0-9a-f]{40}")
_PROFILE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
_JOB = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,199}")


class BadBrief(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Brief:
    profile: str
    requires: tuple[str, ...] = ()
    base_commit: str | None = None
    text: str | None = None
    follow_up_of: str | None = None
    message: str | None = None


def parse_brief(raw: bytes) -> Brief:
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise BadBrief("not_json") from None
    if not isinstance(doc, dict) or doc.get("schema") != BRIEF_SCHEMA:
        raise BadBrief("schema")
    profile = doc.get("profile")
    if not (isinstance(profile, str) and _PROFILE.fullmatch(profile)):
        raise BadBrief("profile")
    if "follow_up_of" in doc:
        # a follow-up (`fleet-agent follow-up`): a note for the same session, in the first job's kept worktree
        fu, msg = doc.get("follow_up_of"), doc.get("message")
        if not (isinstance(fu, str) and _JOB.fullmatch(fu)):
            raise BadBrief("follow_up_of")
        if not (isinstance(msg, str) and msg.strip()):
            raise BadBrief("message")
        return Brief(profile, follow_up_of=fu, message=msg)
    base, text, req = doc.get("base_commit"), doc.get("text"), doc.get("requires", [])
    if not (isinstance(base, str) and _COMMIT.fullmatch(base)):
        raise BadBrief("base_commit")
    if not (isinstance(text, str) and text.strip()):
        raise BadBrief("text")
    if not (isinstance(req, list) and all(isinstance(r, str) for r in req)):
        raise BadBrief("requires")
    return Brief(profile, tuple(req), base, text)
