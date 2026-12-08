"""Stands in for the blender executable in the render runner's tests: reads the arguments the runner passes and
acts out FAKE_BLENDER_MODE (ok, fail, gpu-fails, gpu-silent, hang, movie, no-camera:RC, skip:N, empty:N). With FAKE_BLENDER_RECORD set, each
call appends {"args", "env"} (env: variable names only) to that file."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

args = sys.argv[1:]
mode = os.environ.get("FAKE_BLENDER_MODE", "ok")
record = os.environ.get("FAKE_BLENDER_RECORD")
if record:
    with open(record, "a", encoding="utf-8") as f:
        f.write(json.dumps({"args": args, "env": sorted(os.environ)}) + "\n")

device = (
    "CPU"
    if os.environ.get("FLEET_RENDER_FORCE_CPU") == "1"
    else os.environ.get("FAKE_BLENDER_DEVICE", "CPU")
)
print("Blender (fake)")
print(f"FLEET_DEVICE={device}", flush=True)
if mode == "fail" or (mode == "gpu-fails" and device != "CPU"):
    print("Error: fake failure", flush=True)
    sys.exit(1)
if mode.startswith("no-camera:"):
    # Blender 5.2.3's real line from a scene without a camera (Colab run, 2026-12-08), then the given exit code
    print("00:02.510  reports          | ERROR Cannot render, no camera", flush=True)
    sys.exit(int(mode.split(":")[1]))
if mode == "gpu-silent" and device != "CPU":
    print("Error: out of GPU memory (fake), exit 0 without frames", flush=True)
    sys.exit(0)
if mode == "hang":
    time.sleep(60)
if mode == "grandchild":
    # a helper that inherits stdout and outlives the timeout's kill of this process: its PID goes to a file
    helper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    Path(os.environ["FAKE_BLENDER_GRANDCHILD_PIDFILE"]).write_text(str(helper.pid))
    time.sleep(60)

pattern = Path(args[args.index("-o") + 1])
start, end = int(args[args.index("-s") + 1]), int(args[args.index("-e") + 1])
pattern.parent.mkdir(parents=True, exist_ok=True)
prefix = pattern.name.replace("#####", "")
if mode == "movie":
    (pattern.parent / f"{prefix}{start:05d}-{end:05d}.mp4").write_bytes(b"movie")
    sys.exit(0)
for n in range(start, end + 1):
    if mode == f"skip:{n}":
        continue
    body = b"" if mode == f"empty:{n}" else f"frame {n}".encode()
    (pattern.parent / f"{prefix}{n:05d}.png").write_bytes(body)
sys.exit(0)
