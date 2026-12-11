"""Extract reusable event blocks from a reference FL Studio project.

The reference only supplies *structure* (prologue, channel prototypes, track
records, mixer).  Point ``FLP_REF`` (or ``build(ref=...)``) at any FLP you can
open in FL; a project saved by FL 20.8 keeps the event stream in the plain
(non-container) layout, which is the easiest to inspect.
"""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass

from rawflp import Ev, parse_events

REF_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUNDLED_REF = os.path.join(REF_DIR, "ref", "FL 20.8.4.flp")


def _fl_roots() -> list[str]:
    roots = []
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(var)
        if base:
            roots.append(os.path.join(base, "Image-Line"))
    return roots


def _profile(path: str) -> tuple[bool, bool, int]:
    """(has FLEX channel, has automation channel) for a candidate project.

    Both prototypes matter: instruments are cloned from a channel block,
    automation clips from the first channel that owns a 234 payload.  Preferring
    a project whose channels are already FLEX avoids inheriting a demo sampler
    that points at an audio file we do not ship.
    """
    try:
        events = parse_events(open(path, "rb").read())["events"]
    except Exception:
        return False, False, 0
    starts = [i for i, e in enumerate(events) if e.id == 64 and len(e.data) == 2]
    flex = auto = False
    for a, b in zip(starts, starts[1:] + [len(events)]):
        block = events[a:b]
        if any(e.id == 234 for e in block):
            auto = True
        if any(e.id == 213 and len(e.data) > 1000 for e in block):
            flex = True          # a big plugin state blob = generator channel
    return flex, auto, len(starts)


def find_skeleton() -> str | None:
    """Locate a project to clone structure from, preferring what ships with FL.

    Order: ``FLP_REF`` env → the bundled reference → any template installed with
    FL that has both a channel and an automation channel (smallest wins, so we
    clone a light template instead of a full demo song).
    """
    import glob

    force_auto = os.environ.get("SKELETON", "").lower() == "auto"
    env = os.environ.get("FLP_REF")
    if env and os.path.exists(env):
        return env
    if not force_auto and os.path.exists(BUNDLED_REF):
        return BUNDLED_REF

    cands: list[str] = []
    for root in _fl_roots():
        cands += glob.glob(os.path.join(root, "FL Studio*", "Data", "Templates", "**", "*.flp"),
                           recursive=True)
    sized = [(os.path.getsize(p), p) for p in cands if os.path.getsize(p) < 8 << 20]
    best: tuple | None = None
    relaxed: tuple | None = None
    for size, path in sized:
        flex, auto, nchan = _profile(path)
        if not nchan:
            continue
        # Fewest channels first: a 26-channel performance template carries a lot
        # of setup we do not want to inherit into the finished song.
        key = (nchan, size)
        if flex and auto and (best is None or key < best[0]):
            best = (key, path)
        elif auto and (relaxed is None or key < relaxed[0]):
            relaxed = (key, path)
    if best:
        return best[1]
    if relaxed:
        return relaxed[1]
    return BUNDLED_REF if os.path.exists(BUNDLED_REF) else None


DEFAULT_REF = find_skeleton()


def _find_empty_project() -> str | None:
    """Locate a factory 'Empty' template (the only trustworthy mixer source).

    A working project carries its own insert states (mute/solo/pan/sends);
    copying those verbatim leaves inserts that are silent or hard-panned, so the
    mixer always comes from an empty project when one can be found.
    """
    import glob

    cands = [os.environ.get("MIXER_REF", "")]
    for root in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        cands += sorted(glob.glob(os.path.join(
            root, "Image-Line", "FL Studio*", "Data", "Templates", "Empty", "Empty.flp")))
    # Prefer the oldest install: its mixer events are the most conservative
    # format, and it keeps builds byte-reproducible across machines.
    # NOTE: plain sort() puts "FL Studio 2026" before "FL Studio 20" because of
    # the path separator, so key on the version number instead.
    def version(path: str) -> float:
        import re
        m = re.search(r"FL Studio (\d+(?:\.\d+)?)", path)
        return float(m.group(1)) if m else 1e9

    found = [c for c in cands if c and os.path.exists(c)]
    return sorted(found, key=version)[0] if found else None


MIXER_REF = _find_empty_project()
MIXER_KEEP = {236, 98, 235, 154, 147, 225, 133}


def mixer_from(path: str) -> list[Ev]:
    """Mixer section (inserts + master) of a pristine project."""
    events = parse_events(open(path, "rb").read())["events"]
    start = next(i for i, e in enumerate(events) if e.id == 236)
    return [e for e in events[start:] if e.id in MIXER_KEEP]


def u16(v: int) -> bytes:
    return struct.pack("<H", v)


def u32(v: int) -> bytes:
    return struct.pack("<I", v)


def i32(v: int) -> bytes:
    return struct.pack("<i", v)


def utf16(text: str) -> bytes:
    return text.encode("utf-16-le") + b"\x00\x00"


@dataclass
class Template:
    prologue: list[Ev]
    pattern_header: list[Ev]
    sampler: list[Ev]
    automation: list[Ev]
    arrangement_head: list[Ev]
    track_record: bytes
    marker_proto: list[Ev]
    mixer: list[Ev]
    flhd_format: int
    flhd_nchan: int
    ppq: int


def _block(events: list[Ev], start: int) -> list[Ev]:
    """Channel block: from its ChannelID.New up to (excluding) the next one.

    The *last* channel block otherwise runs to the end of the channel section
    and swallows the project's patterns and time markers; copying that as a
    prototype gave every generated project the skeleton's own "Default /
    Colored / MIDI / Timemarkers" patterns and 16 phantom 3/2 markers.
    Pattern (143/65), arrangement (99), mixer (236) and marker (148) starts are
    hard boundaries too.
    """
    end = start + 1
    while end < len(events):
        e = events[end]
        if e.id == 64 and len(e.data) == 2:
            break
        if e.id in (143, 65, 99, 236, 148):
            break
        end += 1
    return events[start:end]


FL21_REF = None


def _find_fl21() -> str:
    import glob
    hits = [p for p in glob.glob(r"C:\Program Files\Image-Line\FL Studio 2026\**\*.flp", recursive=True)
            if "I'm Awake" in p]
    if not hits:
        raise FileNotFoundError("FL 21 reference project not found")
    return hits[0]


def load(path: str = DEFAULT_REF, variant: str = "20") -> Template:
    info = parse_events(open(path, "rb").read())
    events: list[Ev] = info["events"]

    channel_starts = [i for i, e in enumerate(events) if e.id == 64 and len(e.data) == 2]
    pattern_starts = [i for i, e in enumerate(events) if e.id == 65 and len(e.data) == 2]
    arr_starts = [i for i, e in enumerate(events) if e.id == 99 and len(e.data) == 2]

    prologue_end = min(channel_starts[0], pattern_starts[0]) if pattern_starts else channel_starts[0]
    # pattern header of the first pattern block, when the skeleton has one
    # (some factory templates ship without any pattern at all)
    pat = pat_end = None
    if pattern_starts:
        pat = next((i for i in pattern_starts if i >= prologue_end), pattern_starts[0])
        pat_end = pat + 1
        while pat_end < len(events) and events[pat_end].id not in (65, 64, 99):
            pat_end += 1

    # Channel prototypes picked by *structure*, not by iid: the bundled
    # reference happens to use iid 3/5, but any project may number them
    # differently.  Automation = first channel owning a 234 payload.
    sampler = auto = None
    for s in channel_starts:
        block = _block(events, s)
        if any(e.id == 234 for e in block):
            auto = auto or block
        elif sampler is None and any(e.id == 213 for e in block):
            sampler = block
    if sampler is None and channel_starts:
        sampler = _block(events, channel_starts[0])
    assert sampler and auto, "skeleton needs at least one generator channel and one automation channel"

    last_arr = arr_starts[-1]
    mixer_start = next(i for i in range(last_arr, len(events)) if events[i].id == 236)

    # Marker prototype (148/33/34/205).  Optional: the builder emits its own
    # marker events, so a skeleton without timemarkers is perfectly usable.
    marker = []
    for i, e in enumerate(events):
        if e.id == 148 and i + 3 < len(events) and events[i + 1].id == 33:
            marker = events[i:i + 4]
            break

    track = next(e for e in events[last_arr:mixer_start] if e.id == 238)

    # Prefer a factory-empty mixer; fall back to the reference project's one.
    keep = MIXER_KEEP
    if os.path.exists(MIXER_REF):
        mixer = mixer_from(MIXER_REF)
    else:
        mixer = [e for e in events[mixer_start:] if e.id in keep]

    # The skeleton may carry its own automation links / loop selection; we write
    # our own 227 records, so anything pre-existing would show up as bogus links
    # pointing at channels that no longer exist.
    prologue = [e for e in events[:prologue_end] if e.id not in (227, 217)]
    marker_proto = marker
    if variant == "21":
        ref21 = _find_fl21()
        info21 = parse_events(open(ref21, "rb").read())
        ev21 = info21["events"]
        first_pat = next(i for i, e in enumerate(ev21) if e.id == 65 and len(e.data) == 2)
        prologue = ev21[:first_pat]
        mix21 = next(i for i in range(len(ev21)) if ev21[i].id == 236)
        mixer = [e for e in ev21[mix21:] if e.id in keep]
        marker = next(e for e in ev21 if e.id == 148)
        marker_proto = [marker] + [ev21[ev21.index(marker) + k] for k in (1, 2, 3)]
        track = next(e for e in ev21 if e.id == 238)
        marker_proto = [e for e in ev21 if e.id in (148, 33, 34, 205)][:4]

    return Template(
        prologue=prologue,
        pattern_header=events[pat:pat_end] if pat is not None else [],
        sampler=sampler,
        automation=auto,
        arrangement_head=events[last_arr:last_arr + 3],   # 99 New, 241 Name, 36
        track_record=track.data,
        marker_proto=marker_proto,
        mixer=mixer,
        flhd_format=info["format"],
        flhd_nchan=info["nchan"],
        ppq=info["ppq"],
    )
