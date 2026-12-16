"""One line per finished item, for a program that draws this command's progress (ADR 0110). Printed only when the
parent sets FLEET_PROGRESS=1, so a person's terminal and the JSON reports on stdout stay as they were. Ids and counts
only, never game text. The segmenter and the worker each have this file: neither package can import the other."""

import json
import os

PREFIX = "::progress "


def progress(step: str, done: int, total: int, item: str = "") -> None:
    if os.environ.get("FLEET_PROGRESS") == "1":
        doc = {"step": step, "done": done, "total": total, "item": item}
        print(PREFIX + json.dumps(doc), flush=True)
