#!/usr/bin/env python3
"""Decode the 227 (RemoteController) records of an .flp into readable links.

Usage:  python inspect_links.py <file.flp>

Prints one line per link: automation clip name -> target channel + parameter.
This is the offline half of link verification: it proves *what we wrote*.
FL itself does not validate 227 on load (it copies them back verbatim), so the
final proof is the "target link" list in FL's automation editor - see SKILL.md.
"""
from __future__ import annotations

import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "flp"))
from rawflp import parse_events

PARAM_NAMES = {
    0: "channel volume",
    1: "channel panning",
    2: "channel pitch (coarse)",
    4: "channel pitch",
    5: "tempo",
}


def u16(b: bytes, o: int) -> int:
    return struct.unpack_from("<H", b, o)[0]


def u32(b: bytes, o: int) -> int:
    return struct.unpack_from("<I", b, o)[0]


def describe(param: int) -> str:
    if param & 0x8000:
        return f"plugin param {param & 0x7FFF}"
    if param >= 0x1F00:
        return f"native plugin param {param - 0x1F00}"
    return PARAM_NAMES.get(param, f"param {param}")


def main(path: str) -> int:
    events = parse_events(open(path, "rb").read())["events"]
    starts = [i for i, e in enumerate(events) if e.id == 64 and len(e.data) == 2]
    names: dict[int, str] = {}
    for s, e in zip(starts, starts[1:] + [len(events)]):
        iid = u16(events[s].data, 0)
        for j in range(s + 1, e):
            if events[j].id == 203:
                try:
                    names[iid] = events[j].data.decode("utf-16-le").rstrip("\x00")
                except Exception:
                    pass

    links = [e.data for e in events if e.id == 227 and len(e.data) == 20]
    print(f"{path}\n{len(links)} link record(s)")
    for d in sorted(links, key=lambda d: u16(d, 2)):
        contr, param, mod = u16(d, 2), u16(d, 8), u16(d, 10)
        flags, magic = u16(d, 12), u32(d, 16)
        src = names.get(contr, f"<channel {contr}>")
        if mod == 0x4000:
            tgt = "song (tempo)"
        else:
            tgt = names.get(mod, f"<channel {mod}>")
        warn = "" if (flags == 8 and magic == 469) else f"  !! flags={flags} magic={magic}"
        print(f"  [{contr:3d}] {src!r:<46} -> {tgt} :: {describe(param)}{warn}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(main(sys.argv[1]))
