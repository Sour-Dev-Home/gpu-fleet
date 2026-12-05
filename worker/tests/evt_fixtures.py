"""Synthetic Metaphor event (.EVT) bytes for tests: only the fields fleet_worker.pass2.evt reads, laid out as the
game's file does (ADR 0076). Invented ids and numbers; no game data."""

import struct

OBJ_SIZE, CMD_SIZE = 0x510, 0x70
PERSON, EXTRA = 0x01000101, 0x00040101


def camera(pos, yaw=0.0, pitch=0.0, fov=40.0, flags=17) -> bytes:
    return struct.pack("<I8f", flags, *pos, yaw, pitch, 0.0, fov, 30.0)


def place(x, y, z) -> bytes:
    return struct.pack("<3f3f", x, y, z, 0.0, 0.0, 0.0)


def shown(state: int) -> bytes:
    return struct.pack("<4i", 0, state, 0, 0)


def cmd(code, frame, obj=0, data=b"", dur=1, enabled=True):
    return {"code": code, "frame": frame, "obj": obj, "data": data, "dur": dur, "enabled": enabled}


def build_evt(objects: list[tuple[int, int, int]], commands: list[dict]) -> bytes:
    """objects: (object id, type, resource id)."""
    head, obj_at = 0x50, 0x100
    cmd_at = obj_at + OBJ_SIZE * len(objects)
    data_at = cmd_at + CMD_SIZE * len(commands)
    out = bytearray(data_at)
    out[0:4] = b"EVT\x00"
    struct.pack_into("<3I", out, 0x30, len(objects), obj_at, OBJ_SIZE)
    struct.pack_into("<3I", out, 0x40, len(commands), cmd_at, CMD_SIZE)
    assert head <= 0x50
    for i, (oid, kind, res) in enumerate(objects):
        o = obj_at + i * OBJ_SIZE
        struct.pack_into("<II", out, o, oid, kind)
        struct.pack_into("<H", out, o + 0x10, res)
    for i, c in enumerate(commands):
        at = cmd_at + i * CMD_SIZE
        out[at : at + 4] = c["code"].encode("latin1")
        struct.pack_into("<I", out, at + 8, c["obj"])
        struct.pack_into("<I", out, at + 0x0C, 0 if c["enabled"] else 1)
        struct.pack_into("<II", out, at + 0x10, c["frame"], c["dur"])
        struct.pack_into("<II", out, at + 0x18, len(out), len(c["data"]))
        out += c["data"]
    return bytes(out)
