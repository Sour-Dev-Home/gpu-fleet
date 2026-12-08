"""Stands in for Blender running fleet-render's pack script: copies the .blend to the copy path and writes the
report in FAKE_PACK_REPORT (JSON); exits 1 with FAKE_PACK_FAIL=1. With FAKE_PACK_SEEN set to a path, writes the
environment it was started with (NAME=value lines) there, so a test can prove no FLEET_ variable reached it."""

import os
import shutil
import sys

args = sys.argv[1:]
seen = os.environ.get("FAKE_PACK_SEEN")
if seen:
    with open(seen, "w", encoding="utf-8") as f:
        f.write("\n".join(f"{k}={v}" for k, v in os.environ.items()))
if os.environ.get("FAKE_PACK_FAIL") == "1":
    print("Error: fake pack failure")
    sys.exit(1)
blend = args[args.index("-Y") + 1]
assert args[args.index("--python") + 1].endswith("pack_blend.py")
copy, report = args[args.index("--") + 1 :][:2]
shutil.copyfile(blend, copy)
default = '{"missing": [], "external": [], "unsupported": [], "caches": [], "fps": 24, "scenes": ["Scene"]}'
with open(report, "w", encoding="utf-8") as f:
    f.write(os.environ.get("FAKE_PACK_REPORT", default))
