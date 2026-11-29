#!/usr/bin/env python3
"""Structural checks for a generated FL Studio .flp.

Usage:  python validate_flp.py <file.flp>

Prints a report and exits non-zero when a hard check fails.
Pure stdlib, no third-party dependencies.

Handles both event layouts:
  * flat events (FL 20.x, and FL 2026 when it re-saves an old project)
  * the 255 container format FL 21+ writes for projects it saved itself
"""
from __future__ import annotations

import struct
import sys

PARAM_NAMES = {
    0: "channel volume",
    1: "channel panning",
    4: "channel pitch",
    5: "tempo",
}


def read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7


def parse(path: str):
    data = open(path, "rb").read()
    assert data[:4] == b"FLhd", "not an FLP (missing FLhd)"
    hsize = struct.unpack("<I", data[4:8])[0]
    fmt, nchan, ppq = struct.unpack("<HHH", data[8:14])
    assert data[8 + hsize: 12 + hsize] == b"FLdt", "missing FLdt chunk"
    dlen = struct.unpack("<I", data[12 + hsize: 16 + hsize])[0]
    body = data[16 + hsize: 16 + hsize + dlen]
    events: list[tuple[int, bytes]] = []
    pos = 0
    while pos < len(body):
        eid = body[pos]
        pos += 1
        if eid < 64:
            events.append((eid, body[pos:pos + 1])); pos += 1
        elif eid < 128:
            events.append((eid, body[pos:pos + 2])); pos += 2
        elif eid < 192:
            events.append((eid, body[pos:pos + 4])); pos += 4
        else:
            if body[pos] & 0x80:
                n, pos = read_varint(body, pos)
            else:
                n = body[pos]; pos += 1
            payload = body[pos:pos + n]; pos += n
            if eid == 255:                       # FL 21+ container: id + len + data
                rid, j = read_varint(payload, 0)
                rlen, j = read_varint(payload, j)
                events.append((rid, payload[j:j + rlen]))
            else:
                events.append((eid, payload))
    return fmt, nchan, ppq, events


def u16(b: bytes, o: int) -> int:
    return struct.unpack_from("<H", b, o)[0]


def u32(b: bytes, o: int) -> int:
    return struct.unpack_from("<I", b, o)[0]


def main(path: str) -> int:
    fmt, nchan, ppq, events = parse(path)
    fails = []
    print(f"file      : {path}")
    print(f"format    : {fmt}   channels: {nchan}   ppq: {ppq}   events: {len(events)}")

    # ---- channels / names / automation ---------------------------------
    starts = [i for i, (eid, d) in enumerate(events) if eid == 64 and len(d) == 2]
    bounds = starts + [len(events)]
    names: dict[int, str] = {}
    autos: list[int] = []
    for s, e in zip(bounds, bounds[1:]):
        iid = u16(events[s][1], 0)
        for j in range(s + 1, e):
            eid, d = events[j]
            if eid == 203:
                try:
                    names[iid] = d.decode("utf-16-le").rstrip("\x00")
                except Exception:
                    pass
            elif eid == 234:
                autos.append(iid)
    print(f"channels  : {len(starts)} blocks ({len(autos)} carrying 234 = automation clips)")

    # ---- playlist items ------------------------------------------------
    pl = [d for eid, d in events if eid == 233]
    if pl:
        blob = pl[0]
        n = len(blob) // 32
        bad_len = 0
        max_len = 0
        for k in range(n):
            base = k * 32
            length = u32(blob, base + 8)
            off28 = u32(blob, base + 28)
            is_float = struct.unpack_from("<f", blob, base + 28)[0]
            max_len = max(max_len, length)
            if abs(is_float - length / ppq) < 0.01:
                continue                      # automation clip: +28 = float(beats)
            if off28 != length:
                bad_len += 1
        print(f"playlist  : {n} items, max length {max_len} ticks, +28 mismatch {bad_len}")
        if bad_len:
            fails.append(f"{bad_len} playlist items have +28 != +8 (FL 2026 will stretch them)")
        # A full-song clip in a one-clip-per-track build is legitimate:
        # 104 bars at PPQ 96 = 39936 ticks.  Only reject lengths beyond
        # 128 4/4 bars at this PPQ; the +28 check above still catches the
        # original "millions of bars" corruption.
        if max_len > max(20000, ppq * 4 * 128):
            fails.append(f"clip length suspicious ({max_len} ticks)")

    # ---- notes / slides / fine pitch -----------------------------------
    base_fine, slide_fine = [], []
    slides = notes = orphans = 0
    for eid, d in events:
        if eid != 224:
            continue
        rows = [struct.unpack_from("<IHHIHHB", d, k * 24) for k in range(len(d) // 24)]
        base = [r for r in rows if not r[1] & 0x8]
        sl = [r for r in rows if r[1] & 0x8]
        notes += len(rows)
        slides += len(sl)
        base_fine += [r[6] for r in base]
        slide_fine += [r[6] for r in sl]
        for s in sl:
            if not any(b[0] < s[0] + s[3] and b[0] + b[3] > s[0] for b in base):
                orphans += 1
    print(f"notes     : {notes} total, {slides} slide, orphan slides {orphans}")
    if base_fine:
        print(f"fine pitch: base {min(base_fine)}..{max(base_fine)}"
              f"  slide {min(slide_fine) if slide_fine else '-'}..{max(slide_fine) if slide_fine else '-'}")
        if min(base_fine) < 100 or max(base_fine) > 140:
            fails.append("base note fine pitch outside 100..140 (+/-200 cents) - octave bug?")
    if orphans:
        fails.append(f"{orphans} slide notes overlap no base note")

    # ---- FLEX ----------------------------------------------------------
    flex = sum(1 for eid, d in events
               if eid == 201 and d.decode("utf-16-le", "ignore").startswith("FLEX"))
    blobs = [len(d) for eid, d in events if eid == 213]
    print(f"FLEX      : {flex} names, {len(blobs)} state blobs"
          f"{' (' + ','.join(str(x) for x in sorted(set(blobs))) + ' B)' if blobs else ''}")

    # ---- markers -------------------------------------------------------
    markers = sum(1 for eid, _ in events if eid == 205)
    print(f"markers   : {markers}")

    # ---- remote controllers (227) --------------------------------------
    links = [(u16(d, 2), u16(d, 8), u16(d, 10), u16(d, 12), u32(d, 16))
             for eid, d in events if eid == 227 and len(d) == 20]
    if links:
        bad_tail = [l for l in links if l[4] != 469 or l[3] != 8]
        dist: dict[tuple[int, int], int] = {}
        for _contr, param, mod, _flags, _magic in links:
            dist[(param, mod)] = dist.get((param, mod), 0) + 1
        print("links     : " + ", ".join(
            f"{PARAM_NAMES.get(p, 'param' + str(p))} -> ch{m} x{c}"
            for (p, m), c in sorted(dist.items())))
        auto_set = set(autos)
        stray = [l for l in links if l[0] not in auto_set]
        if len(links) != len(autos):
            fails.append(f"{len(links)} link records vs {len(autos)} automation clips")
        if bad_tail:
            fails.append(f"unexpected link tail (want flags=8, magic=469): {bad_tail[:3]}")
        if stray:
            fails.append(f"link controller ids not automation clips: {stray[:3]}")
        known = {i for i in names if i not in auto_set}
        outside = [l for l in links if l[2] not in known and l[2] != 0x4000]
        if outside:
            fails.append(f"link modules point at no known channel: {outside[:3]}")
        print("           (FL does NOT validate 227 on load - confirm targets in the UI,")
        print("            double-click the automation clip -> bottom 'target link' list)")
    else:
        print("links     : none")

    print("-" * 46)
    if fails:
        for f in fails:
            print("FAIL:", f)
        return 1
    print("OK: structure looks sane")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(main(sys.argv[1]))
