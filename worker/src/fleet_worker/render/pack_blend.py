"""Runs inside Blender for `fleet-render submit` (ADR 0094); never imported by the worker.

    blender -b -noaudio --factory-startup -Y SCENE.blend --python pack_blend.py -- COPY.blend REPORT.json

-Y keeps the file's own scripts off; this script is the maintainer's own code, passed with --python. It packs
everything Blender can pack, then lists each file still outside the .blend: `external` (it exists: sent beside the
.blend), `missing` (not found), `unsupported` (image, clip, volume or cache sequences), `caches` (simulation caches kept in
folders on disk: fluid, geometry-nodes bakes, disk point caches), and saves a packed copy.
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
        "caches": _guarded("the file", disk_caches),
    }


# Simulation caches kept in folders outside the .blend (fluid domains, geometry-nodes bakes, point caches saved to
# disk): not sent, so Blender would render the frames without the simulation and no error. Submit refuses them. Every
# bpy access is guarded: an API difference in another Blender version skips that one item, never the packing.


def _items(collection) -> list:
    try:
        return list(collection) if collection is not None else []
    except Exception:  # noqa: BLE001  not iterable in this Blender
        return []


def _abspath(path: str) -> str:
    return os.path.normpath(bpy.path.abspath(path))


def _point_cache(owner: str, cache) -> list[str]:
    if cache is None or not getattr(cache, "use_disk_cache", False):
        return []
    path = getattr(cache, "filepath", "") if getattr(cache, "use_external", False) else ""
    where = _abspath(path) if path else "(the blendcache folder beside the .blend)"
    return [f"{owner}: point cache on disk {where}"]


def _modifier(owner: str, mod) -> list[str]:
    kind = getattr(mod, "type", None)
    if kind == "FLUID" and getattr(mod, "fluid_type", None) == "DOMAIN":
        path = getattr(getattr(mod, "domain_settings", None), "cache_directory", "")
        return [f"{owner}: fluid cache {_abspath(path) if path else '(default folder)'}"]
    if kind == "NODES":
        found = []
        for bake in _items(getattr(mod, "bakes", None)):
            target = getattr(bake, "bake_target", "INHERIT")
            if target == "INHERIT":
                target = getattr(mod, "bake_target", "DISK")
            if target != "DISK":
                continue
            custom = getattr(bake, "use_custom_path", False)
            path = getattr(bake, "directory", "") if custom else getattr(mod, "bake_directory", "")
            found.append(
                f"{owner}: geometry-nodes bake {_abspath(path) if path else '(default folder)'}"
            )
        return found
    return _point_cache(owner, getattr(mod, "point_cache", None))  # cloth, soft body


def _guarded(what: str, check) -> list[str]:
    try:
        return check()
    except Exception as e:  # noqa: BLE001  an API difference: skip this item, keep packing
        print(f"fleet-render pack: could not check {what} for simulation caches ({e})")
        return []


def disk_caches() -> list[str]:
    found: set[str] = set()
    for obj in _items(getattr(bpy.data, "objects", None)):
        name = _guarded("an object", lambda o=obj: [getattr(o, "name", "?")])
        if not name:
            continue
        owner = name[0]
        for mod in _items(_guarded(owner, lambda o=obj: _items(getattr(o, "modifiers", None)))):
            found.update(_guarded(owner, lambda m=mod, w=owner: _modifier(w, m)))
        for ps in _items(
            _guarded(owner, lambda o=obj: _items(getattr(o, "particle_systems", None)))
        ):
            found.update(
                _guarded(
                    owner,
                    lambda p=ps, w=owner: _point_cache(w, getattr(p, "point_cache", None)),
                )
            )
    for scene in _items(getattr(bpy.data, "scenes", None)):
        found.update(
            _guarded(
                "a scene",
                lambda s=scene: _point_cache(
                    s.name, getattr(getattr(s, "rigidbody_world", None), "point_cache", None)
                ),
            )
        )
    return sorted(found)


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
