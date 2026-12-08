"""The real Blender, opt-in (FLEET_BLENDER_SMOKE=1; never in CI): the pinned 5.2.3 build renders 3 frames of a
generated cube scene on the CPU through the render runner, and the pack script lists a missing texture. The first
run downloads about 400 MB into FLEET_CACHE (or the platform cache folder)."""

import hashlib
import io
import json
import os
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest
from fleet_worker.protocol import Job
from fleet_worker.render import blender
from fleet_worker.render import chunk as chunk_module
from fleet_worker.render.chunk import Chunk, encode_chunk
from fleet_worker.render.input_cache import InputCache
from fleet_worker.render.runner import make_render

pytestmark = pytest.mark.skipif(
    os.environ.get("FLEET_BLENDER_SMOKE") != "1",
    reason="opt-in: FLEET_BLENDER_SMOKE=1 runs the real Blender",
)

MAKE_SCENE = """
import sys
import bpy
out, missing = sys.argv[sys.argv.index("--") + 1 :][:2]
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 4
scene.render.resolution_x = scene.render.resolution_y = 64
scene.render.resolution_percentage = 100
scene.frame_start, scene.frame_end = 1, 3
scene.render.image_settings.file_format = "PNG"
cube = bpy.data.objects["Cube"]
cube.rotation_euler = (0, 0, 0)
cube.keyframe_insert("rotation_euler", frame=1)
cube.rotation_euler = (0, 0, 1.5)
cube.keyframe_insert("rotation_euler", frame=3)
if missing == "1":
    img = bpy.data.images.new("missing", 4, 4)
    img.source = "FILE"
    img.filepath = "//textures/not-here.png"
    img.use_fake_user = True
bpy.ops.wm.save_as_mainfile(filepath=out)
"""


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture(scope="module")
def version() -> str:
    return blender.DEFAULT_VERSION


@pytest.fixture(scope="module")
def exe(version) -> Path:
    return blender.ensure_blender(version=version)


def clean_env() -> dict[str, str]:
    """Blender never sees a FLEET_* variable (the tokens live there), in the tests too."""
    return {k: v for k, v in os.environ.items() if not k.startswith("FLEET_")}


def make_scene(exe: Path, path: Path, missing: bool) -> None:
    subprocess.run(
        [str(exe), "-b", "-noaudio", "--factory-startup", "--python-expr", MAKE_SCENE, "--", str(path),
         "1" if missing else "0"],
        check=True, stdin=subprocess.DEVNULL, capture_output=True, env=clean_env(),
    )  # fmt: skip


def test_the_real_blender_renders_three_frames_on_the_cpu(exe, version, tmp_path):
    blend = tmp_path / "cube.blend"
    make_scene(exe, blend, missing=False)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        tf.add(blend, arcname="cube.blend")
    archive, ctx = buf.getvalue(), encode_chunk(Chunk(1, 3, "cube.blend"))
    job = Job("smoke", sha(archive), blender.model_name(version), "blender-v1", sha(ctx))
    runner = make_render(
        lambda v: [str(exe)], [version], InputCache(tmp_path / "cache"), force_cpu=True
    )
    raw = runner(
        job,
        lambda: None,
        fetch_input=lambda dest: dest.write_bytes(archive),
        fetch_context=lambda: ctx,
    )
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = sorted(n for n in z.namelist() if n.startswith("frames/"))
        assert names == [f"frames/frame_0000{n}.png" for n in (1, 2, 3)]
        assert all(z.read(n).startswith(b"\x89PNG") for n in names)
        manifest = json.loads(z.read("manifest.json"))
    assert manifest["device"] == "CPU" and manifest["blender"] == version
    assert [f["frame"] for f in manifest["frames"]] == [1, 2, 3]
    assert manifest["seconds_per_frame"] > 0
    print(f"seconds_per_frame={manifest['seconds_per_frame']}")


def test_the_pack_script_lists_a_missing_texture_and_saves_a_copy(exe, tmp_path):
    blend = tmp_path / "cube.blend"
    make_scene(exe, blend, missing=True)
    copy, report = tmp_path / ".copy.blend", tmp_path / "report.json"
    script = Path(chunk_module.__file__).with_name("pack_blend.py")
    original = sha(blend.read_bytes())
    subprocess.run(
        [str(exe), "-b", "-noaudio", "--factory-startup", "-Y", str(blend), "--python", str(script),
         "--", str(copy), str(report)],
        check=True, stdin=subprocess.DEVNULL, capture_output=True, env=clean_env(),
    )  # fmt: skip
    doc = json.loads(report.read_text(encoding="utf-8"))
    assert [Path(p).name for p in doc["missing"]] == ["not-here.png"]
    assert doc["fps"] == 24 and doc["scenes"] == ["Scene"] and doc["caches"] == []
    assert copy.is_file() and copy.stat().st_size > 0
    assert sha(blend.read_bytes()) == original  # packing writes a copy, never the maintainer's file
