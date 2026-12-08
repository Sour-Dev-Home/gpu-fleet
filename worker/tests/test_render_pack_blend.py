"""pack_blend.py runs inside Blender; here it runs against a fake `bpy` built from plain objects, so the survey's
logic is tested without Blender. The real API is exercised only by the opt-in smoke test (ADR 0094)."""

import json
import runpy
import sys
import types
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

SCRIPT = Path(__file__).parents[1] / "src" / "fleet_worker" / "render" / "pack_blend.py"


class Broken:
    """An object whose every attribute raises: a Blender API that differs from the one the script expects."""

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)  # Python's own lookups (pytest asks for __name__)
        raise RuntimeError(f"no {name} in this Blender")


def fluid(cache_dir="//cache_fluid", fluid_type="DOMAIN"):
    return NS(type="FLUID", fluid_type=fluid_type, domain_settings=NS(cache_directory=cache_dir))


def nodes(target="DISK", directory="//shot_bakes", bakes=None):
    if bakes is None:
        bakes = [NS(bake_target="INHERIT", use_custom_path=False, directory="")]
    return NS(type="NODES", bake_target=target, bake_directory=directory, bakes=bakes)


def point_cache(disk=True, external=False, filepath=""):
    return NS(use_disk_cache=disk, use_external=external, filepath=filepath)


def run_pack(tmp_path, monkeypatch, objects=(), rigidbody=None) -> dict:
    base = tmp_path / "proj"
    base.mkdir(exist_ok=True)

    def abspath(path, library=None):
        return str(base / path[2:]) if path.startswith("//") else path

    def save_as_mainfile(filepath, copy, relative_remap):
        Path(filepath).write_bytes(b"copy")

    scene = NS(name="Scene", render=NS(fps=24, fps_base=1.0), rigidbody_world=rigidbody)
    bpy = types.ModuleType("bpy")
    bpy.data = NS(
        filepath=str(base / "shot.blend"),
        images=[], libraries=[], sounds=[], fonts=[], movieclips=[], volumes=[], cache_files=[],
        objects=list(objects), scenes=[scene],
    )  # fmt: skip
    bpy.path = NS(abspath=abspath)
    bpy.context = NS(scene=scene)
    bpy.ops = NS(
        file=NS(pack_all=lambda: None, pack_libraries=lambda: None),
        wm=NS(save_as_mainfile=save_as_mainfile),
    )
    monkeypatch.setitem(sys.modules, "bpy", bpy)
    report = tmp_path / "report.json"
    monkeypatch.setattr(sys, "argv", ["blender", "--", str(tmp_path / "copy.blend"), str(report)])
    runpy.run_path(str(SCRIPT), run_name="__main__")
    return json.loads(report.read_text(encoding="utf-8"))


def obj(name, modifiers=(), particle_systems=()):
    return NS(name=name, modifiers=list(modifiers), particle_systems=list(particle_systems))


def test_a_scene_without_simulations_reports_no_caches(tmp_path, monkeypatch):
    doc = run_pack(tmp_path, monkeypatch, [obj("Cube", [NS(type="SUBSURF")])])
    assert doc["caches"] == []


def test_a_fluid_domain_reports_its_cache_folder(tmp_path, monkeypatch):
    doc = run_pack(
        tmp_path, monkeypatch, [obj("Domain", [fluid()]), obj("Flow", [fluid(fluid_type="FLOW")])]
    )
    assert len(doc["caches"]) == 1
    assert doc["caches"][0].startswith("Domain: fluid cache ") and doc["caches"][0].endswith(
        "cache_fluid"
    )


def test_a_geometry_nodes_bake_on_disk_is_reported_and_a_packed_one_is_not(tmp_path, monkeypatch):
    custom = NS(bake_target="DISK", use_custom_path=True, directory="//my_bake")
    packed = NS(bake_target="PACKED", use_custom_path=False, directory="")
    doc = run_pack(
        tmp_path,
        monkeypatch,
        [
            obj("Sim", [nodes()]),
            obj("Custom", [nodes(target="PACKED", bakes=[custom, packed])]),
            obj("Packed", [nodes(target="PACKED")]),
        ],
    )
    joined = "\n".join(doc["caches"])
    assert "Sim: geometry-nodes bake" in joined and "shot_bakes" in joined
    assert "Custom: geometry-nodes bake" in joined and "my_bake" in joined
    assert "Packed" not in joined


def test_disk_point_caches_are_reported(tmp_path, monkeypatch):
    cloth = NS(type="CLOTH", point_cache=point_cache())
    soft = NS(type="SOFT_BODY", point_cache=point_cache(disk=False))  # in the .blend: fine
    particles = NS(point_cache=point_cache(external=True, filepath="//ext_cache"))
    world = NS(point_cache=point_cache())
    doc = run_pack(
        tmp_path,
        monkeypatch,
        [obj("Cloth", [cloth]), obj("Soft", [soft]), obj("Emitter", particle_systems=[particles])],
        rigidbody=world,
    )
    joined = "\n".join(doc["caches"])
    assert "Cloth: point cache on disk" in joined
    assert "Emitter: point cache on disk" in joined and "ext_cache" in joined
    assert "Scene: point cache on disk" in joined  # the rigid body world
    assert "Soft" not in joined


def test_an_api_difference_skips_that_item_and_never_breaks_packing(tmp_path, monkeypatch, capsys):
    doc = run_pack(
        tmp_path, monkeypatch, [obj("Odd", [Broken(), fluid()]), Broken(), obj("Domain", [fluid()])]
    )
    assert (tmp_path / "copy.blend").read_bytes() == b"copy"
    assert [c.split(":")[0] for c in doc["caches"]] == ["Domain", "Odd"]
    assert "could not check" in capsys.readouterr().out


@pytest.mark.parametrize("bad", [None, 5, Broken()])
def test_a_missing_or_odd_collection_is_skipped(tmp_path, monkeypatch, bad):
    doc = run_pack(tmp_path, monkeypatch, [NS(name="X", modifiers=bad, particle_systems=bad)])
    assert doc["caches"] == []
