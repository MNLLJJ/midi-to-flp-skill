#!/usr/bin/env python3
"""Check everything this skill needs before the first build.

    python scripts/check_env.py          # human readable
    python scripts/check_env.py --json   # machine readable

Exit codes: 0 ready, 2 missing Python/mido, 3 FL or build problem.

Only mido is required. PyFLP is NOT needed (and is broken on Python 3.13+).
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.metadata as md
import io
import json
import os
import platform
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "flp"))
sys.path.insert(0, HERE)

MIN_PY = (3, 10)
REF = os.path.join(ROOT, "scripts", "ref", "FL 20.8.4.flp")


def find_fl() -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for root in (r"C:\Program Files\Image-Line", r"C:\Program Files (x86)\Image-Line"):
        if not os.path.isdir(root):
            continue
        for name in sorted(os.listdir(root)):
            exe = os.path.join(root, name, "FL64.exe")
            if os.path.isfile(exe):
                found.append((name, exe))
    return found


def make_smoke_midi(path: str) -> int:
    import mido

    mid = mido.MidiFile(ticks_per_beat=480)
    track = mido.MidiTrack()
    mid.tracks.append(track)
    track.append(mido.MetaMessage("set_tempo", tempo=500000, time=0))
    track.append(mido.Message("program_change", program=0, channel=0, time=0))
    for i, key in enumerate((60, 62, 64, 65, 67, 69, 71, 72)):
        track.append(mido.Message("note_on", note=key, velocity=80, channel=0, time=0 if i == 0 else 240))
        track.append(mido.Message("note_off", note=key, velocity=0, channel=0, time=240))
    mid.save(path)
    return 8


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    info: dict = {
        "python": sys.version.split()[0],
        "python_ok": sys.version_info[:2] >= MIN_PY,
        "platform": platform.platform(),
        "mido": None,
        "fl": [],
        "skeleton": None,
        "smoke": None,
        "errors": [],
        "warnings": [],
    }
    logs: list[str] = []

    try:
        import mido  # noqa: F401

        info["mido"] = md.version("mido")
    except Exception as exc:  # noqa: BLE001
        info["errors"].append("mido is not installed: %s (run: pip install mido)" % exc)

    info["fl"] = [name for name, _ in find_fl()]
    if not info["fl"]:
        info["warnings"].append("FL Studio not found under Program Files/Image-Line; "
                                "builds still work with the bundled skeleton, but you need FL to open them")

    if os.path.isfile(REF):
        info["skeleton"] = REF
    else:
        try:
            import template as tpl_mod

            tpl = tpl_mod.load()
            info["skeleton"] = "FL install (%d events)" % len(tpl.prologue)
        except Exception as exc:  # noqa: BLE001
            info["errors"].append("no skeleton: bundled ref missing and FL templates unreadable (%s)" % exc)

    if info["python_ok"] and info["mido"] and not info["errors"]:
        try:
            import build_flp
            import validate_flp

            tmp = tempfile.mkdtemp(prefix="flp_check_")
            midi = os.path.join(tmp, "smoke.mid")
            out = os.path.join(tmp, "smoke.flp")
            expected = make_smoke_midi(midi)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                report = build_flp.build(midi, out, ref=REF if os.path.isfile(REF) else None,
                                         title="Env Check")
            fmt, nchan, ppq, events = validate_flp.parse(out)
            ok = report["notes"] == expected and report["reconciliation_ok"]
            info["smoke"] = {
                "ok": ok,
                "notes": report["notes"],
                "expected": expected,
                "channels": report["channels"],
                "patterns": report["patterns"],
                "ppq": ppq,
                "size": report["size"],
            }
            if not ok:
                info["errors"].append("smoke build wrote %d of %d notes\n%s"
                                      % (report["notes"], expected, buf.getvalue()))
        except Exception as exc:  # noqa: BLE001
            info["errors"].append("smoke build failed: %s: %s" % (type(exc).__name__, exc))
            logs.append(buf.getvalue() if "buf" in locals() else "")

    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print("Python : %s (%s)" % (info["python"], "ok" if info["python_ok"] else "need >= 3.10"))
        print("mido   : %s" % (info["mido"] or "MISSING -> pip install mido"))
        print("FL     : %s" % (", ".join(info["fl"]) or "not found (warning only)"))
        print("skeleton: %s" % (info["skeleton"] or "MISSING"))
        if info["smoke"]:
            s = info["smoke"]
            print("smoke  : %s (%d/%d notes, %d channels, PPQ %d)"
                  % ("ok" if s["ok"] else "FAILED", s["notes"], s["expected"], s["channels"], s["ppq"]))
        for w in info["warnings"]:
            print("warn   : " + w)
        for e in info["errors"]:
            print("error  : " + e)
        print("READY" if not info["errors"] else "NOT READY")
        if logs:
            print(logs[0], file=sys.stderr)

    if not info["python_ok"] or not info["mido"]:
        return 2
    return 0 if not info["errors"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
