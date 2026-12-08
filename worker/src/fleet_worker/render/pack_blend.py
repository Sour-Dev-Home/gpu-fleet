"""Runs inside Blender for `fleet-render submit` (ADR 0094); never imported by the worker.

    blender -b -noaudio --factory-startup -Y SCENE.blend --python pack_blend.py -- COPY.blend REPORT.json

-Y keeps the file's own scripts off; this script is the maintainer's own code, passed with --python. It packs
everything Blender can pack, then lists each file still outside the .blend: `external` (it exists: sent beside the
.blend), `missing` (not found), `unsupported` (image, clip, volume or cache sequences), and saves a packed copy.
COPY must be in SCENE's folder, so the copy's relative paths mean what the original's do. The report also holds the
file's scene names and the active scene's frame rate (fleet-render fetch --mp4 uses it)."""

import json
import os
import sys

import bpy


def survey() -> dict:
    missing, external, unsupported = set(), set(), set()

    def note(path, owner=None, packed=False, sequence=False):
        if packed or not path or path.startswith("<"):  # "<builtin>" fonts
            return
        full = os.path.normpath(bpy.path.abspath(path, library=getattr(owner, "library", None)))
        if sequence:
            unsupported.add(full)
        elif os.path.isfile(full):
            external.add(full)
        else:
            missing.add(full)

    for img in bpy.data.images:
        if img.source in {"GENERATED", "VIEWER"}:
            continue
        note(img.filepath, img, img.packed_file is not None, img.source in {"SEQUENCE", "TILED"})
    for lib in bpy.data.libraries:
        note(lib.filepath, None, lib.packed_file is not None)
    for snd in bpy.data.sounds:
        note(snd.filepath, snd, snd.packed_file is not None)
    for font in bpy.data.fonts:
        note(font.filepath, font, font.packed_file is not None)
    for clip in bpy.data.movieclips:
        note(clip.filepath, clip, False, clip.source == "SEQUENCE")
    for vol in bpy.data.volumes:
        note(
            vol.filepath,
            vol,
            getattr(vol, "packed_file", None) is not None,
            getattr(vol, "is_sequence", False),
        )
    for cache in bpy.data.cache_files:
        note(cache.filepath, cache, False, getattr(cache, "is_sequence", False))
    return {
        "missing": sorted(missing),
        "external": sorted(external),
        "unsupported": sorted(unsupported),
    }


def main() -> None:
    copy, report = sys.argv[sys.argv.index("--") + 1 :][:2]
    for op in (bpy.ops.file.pack_all, bpy.ops.file.pack_libraries):
        try:
            op()
        except RuntimeError as e:  # nothing to pack, or a file it could not read: survey() lists it
            print(f"fleet-render pack: {e}")
    doc = survey()
    scene = bpy.context.scene
    doc["fps"] = scene.render.fps / scene.render.fps_base
    doc["scenes"] = sorted(s.name for s in bpy.data.scenes)
    bpy.ops.wm.save_as_mainfile(filepath=copy, copy=True, relative_remap=False)
    with open(report, "w", encoding="utf-8") as f:
        json.dump(doc, f)


main()
