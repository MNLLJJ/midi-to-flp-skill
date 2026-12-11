"""Build a structured FL Studio project (.flp) from a MIDI file.

The FLP container is written directly (FL 20.8 event layout); pyflp is used
afterwards to validate the result.  Every clip becomes its own pattern, every
CC/pitch-bend lane becomes its own automation clip placed on the row directly
below the clip it belongs to.
"""
from __future__ import annotations

import os
import re
import struct
import sys
from collections import defaultdict
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import template as tpl_mod
from gm import gm_name, palette
from midi_model import Note, MidiSong, load_midi
from rawflp import Ev, build_flp, parse_events


def u16(v: int) -> bytes:
    return struct.pack("<H", v)


def u32(v: int) -> bytes:
    return struct.pack("<I", v)

# --------------------------------------------------------------------------
# Song map (0-based bar indices, derived from the source's activity profile)
# --------------------------------------------------------------------------
RASPBERRY_SECTIONS = [
    ("Intro", 0, 13),
    ("A", 13, 21),
    ("B", 21, 30),
    ("C", 30, 40),
    ("D", 40, 48),
    ("E", 48, 56),
    ("F", 56, 64),
    ("Outro", 64, 73),
]

def _section_names(count: int) -> list[str]:
    from string import ascii_uppercase

    if count <= 0:
        return []
    if count == 1:
        return ["All"]
    middle = [ascii_uppercase[i] if i < 26 else f"S{i + 1}" for i in range(count - 2)]
    return ["Intro"] + middle + ["Outro"]


def auto_sections(song, count: int = 8, min_gap: int = 4) -> list[tuple[str, int, int]]:
    """Propose section cuts where the orchestration changes.

    A boundary is where the *set of sounding tracks* changes, so every bar is
    scored by the symmetric difference against the previous bar and the highest
    scores become cuts (``min_gap`` bars apart).  This is a proposal, not the
    truth: check the printed map against the song and pass an explicit
    ``sections=[(name, bar0, bar1), ...]`` when it disagrees.
    """
    bar = song.ppq * song.time_sig[0]
    total = max(1, int(-(-song.length_ticks // bar)))
    active: list[set[int]] = [set() for _ in range(total)]
    for i, tr in enumerate(song.tracks):
        for n in tr.notes:
            b0 = max(0, int(n.start // bar))
            b1 = min(total - 1, int(max(n.start, n.end - 1) // bar))
            for b in range(b0, b1 + 1):
                active[b].add(i)

    scored = [(len(active[b] ^ active[b - 1]), b) for b in range(1, total)]
    picked: list[int] = []
    for score, b in sorted(scored, key=lambda x: (-x[0], x[1])):
        if score == 0:
            break
        if all(abs(b - p) >= min_gap for p in picked):
            picked.append(b)
        if len(picked) >= count - 1:
            break

    cuts = [0] + sorted(picked) + [total]
    names = _section_names(len(cuts) - 1)
    return [(names[i], cuts[i], cuts[i + 1]) for i in range(len(cuts) - 1)]


SECTIONS = RASPBERRY_SECTIONS      # ラズベリー 的最终切点（显式传它 + shift_to_zero=True 可复现）

AUTOMATION_TAIL = bytes.fromhex(
    "01000000ffffffffffffffffffffffffffffffff80000000800000000000000080000000"
    "0500000003000000010000000000000000000000000000000000f03f0000000000000000"
    "0100000000000000fffffffffffffffffffffffffbb20000000000000000000000000000"
    "00000000"
)

AUTOMATION_COLOR = (0x6E, 0x7A, 0x8C, 0x00)


def utf16(text: str) -> bytes:
    return text.encode("utf-16-le") + b"\x00\x00"


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------
@dataclass
class Param:
    key: str
    label: str
    cc: int | None          # None -> pitch bend
    norm: callable          # raw midi value -> 0..1


PARAMS = [
    Param("vol", "Volume", 7, lambda v: v / 127),
    Param("pan", "Pan", 10, lambda v: v / 127),
    # CC11 (Expression) is deliberately NOT turned into automation: in this MIDI
    # every CC11 = 0 lands in a gap between notes (59/59, it never cuts a
    # sounding note), so it is neither a volume level nor audible.  FL has no
    # "expression" parameter either - mapping it to channel volume only made the
    # knob flicker 0/127 for nothing (see docs/PITFALLS.md §E7).
    Param("bend", "Pitch Bend", None, lambda v: (v + 8192) / 16383),
]


def _flex_preset(block: list) -> str:
    """Preset name carried *inside* the 213 state blob (2nd ASCII run).

    Event 203 is only the GM label that ``part_label()`` derived from the MIDI
    program, so a channel called "09 Acoustic Grand" can perfectly well hold a
    Drum Standard Kit.  When choosing FLEX blocks, this string is the truth.
    """
    for e in block:
        if e.id == 213 and len(e.data) > 1000:
            runs = [m.decode("ascii") for m in re.findall(rb"[ -~]{4,}", e.data)]
            return runs[1] if len(runs) > 1 else (runs[0] if runs else "")
    return ""


def _parse_flex_map(value) -> dict:
    """``flex_map`` accepts {track_index: "Preset"} or "0=Preset,3=Marimba"."""
    if not value:
        return {}
    if isinstance(value, dict):
        return {int(k): str(v).strip() for k, v in value.items()}
    out = {}
    for part in str(value).split(","):
        if "=" in part:
            key, val = part.split("=", 1)
            out[int(key.strip())] = val.strip()
    return out


@dataclass
class AutoClip:
    param: Param
    start: int
    end: int
    points: list[tuple[int, float]]
    channel_iid: int = -1
    iid: int = -1
    row: int = -1
    name: str = ""


@dataclass
class Clip:
    channel: "ChannelDef"
    section: str
    start: int
    end: int
    notes: list[Note]
    pattern_index: int = -1
    name: str = ""
    autos: list[AutoClip] = field(default_factory=list)


@dataclass
class ChannelDef:
    iid: int
    track_index: int
    name: str
    color: tuple[int, int, int, int]
    notes: list[Note]
    params: list[Param]
    track_pos: int = -1          # index into song.tracks
    program: int = 0             # GM program this channel covers
    midi_channel: int = 0
    row: int = -1
    clips: list[Clip] = field(default_factory=list)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def part_label(track, program: int, channel: int, letter: str = "") -> str:
    """``01 Harmonica`` / ``04A String Ensemble 1``.

    A MIDI track can hold more than one instrument: a program change splits it by
    program, and a format-0 file puts many MIDI channels in one track.  Letter
    suffixes keep the parts of one track adjacent and unambiguous.
    """
    if channel == 9:                            # GM percussion channel
        return f"{track.index:02d}{letter} Drum Kit"
    return f"{track.index:02d}{letter} {gm_name(program)}"


def split_track_parts(track) -> list[tuple[int, int, list[Note]]]:
    """Group a track's notes by (MIDI channel, GM program in force).

    Grouping by program alone merged a format-0 file's channel-9 drums into the
    channel-0 piano part; the channel is part of the identity.
    """
    groups: dict[tuple[int, int], list[Note]] = defaultdict(list)
    for n in track.notes:
        groups[(n.channel, track.program_at(n.start, n.channel))].append(n)
    order = sorted(groups, key=lambda k: (min(n.start for n in groups[k]), k))
    return [(ch, prog, groups[(ch, prog)]) for ch, prog in order]



BAR_TICKS = 384         # set from the song in build()
SLIDE_FLAG = 0x4000 | 0x0008
MIN_SLIDE = 6           # ticks, re-set from the project PPQ in build()
MAX_SLIDE = 48      # 0x4000 = in-pattern marker, 0x0008 = slide note


def bend_pitch_cents(value: int) -> float:
    """MIDI pitch bend (-8192..8191) -> cents (default +/-2 semitones)."""
    return value / 8192.0 * 200.0


def slide_notes_for(track, note) -> list[Note]:
    """Turn the pitch-bend movement inside a note into FL slide notes.

    A slide note is silent: it bends the note it overlaps toward its own pitch
    and arrives there when the slide ends.  The bend curve is therefore grouped
    into *semitone plateaus* - one slide per plateau, long enough to be heard
    and placed on the real target key so it is visible in the piano roll.
    """
    events = [(t, v) for t, v in track.bend if note.start < t < note.end]
    if not events:
        return []

    prev_val = 0
    for t, v in track.bend:
        if t <= note.start:
            prev_val = v
        else:
            break

    def semi(v):
        return int(round(bend_pitch_cents(v) / 100.0))

    segs = []                      # (start_tick, end_tick, semitone, cents)
    seg_start = note.start
    seg_semi = semi(prev_val)
    seg_cents = bend_pitch_cents(prev_val)

    for t, v in events:
        s_new = semi(v)
        if s_new == seg_semi:
            seg_cents = bend_pitch_cents(v)      # same plateau, refine the fine pitch
            continue
        if t - seg_start >= MIN_SLIDE:
            segs.append((seg_start, t, seg_semi, seg_cents))
            seg_start, seg_semi, seg_cents = t, s_new, bend_pitch_cents(v)
        else:                                     # too short: keep accumulating
            seg_semi, seg_cents = s_new, bend_pitch_cents(v)
    if note.end - seg_start >= MIN_SLIDE:
        segs.append((seg_start, note.end, seg_semi, seg_cents))

    out: list[Note] = []
    prev_semi = semi(prev_val)
    for a, b, s, cents in segs:
        if s == prev_semi and prev_semi == semi(prev_val) and not out and s == 0:
            continue                              # plateau at the home pitch
        b = min(b, a + MAX_SLIDE)
        if b - a < 1:
            continue
        key = max(0, min(127, note.key + s))
        fine = 120          # slide targets are semitone-exact (no micro-tuning)
        out.append(Note(start=a, end=b, key=key, velocity=note.velocity,
                        pan=note.pan, fine_pitch=fine, is_slide=True))
        prev_semi = s
    return out


def _bend_fine(value: int) -> int:
    return max(0, min(240, int(round(120 + bend_pitch_cents(value) / 10.0))))


def note_payload(note: Note, origin: int, rack: int, flags: int) -> bytes:
    if getattr(note, "is_slide", False):
        flags = flags | 0x0008
    return struct.pack(
        "<IHHIHHBBBBBBBB",
        note.start - origin,          # position (pattern relative)
        flags,
        rack,                         # rack channel
        max(1, note.end - note.start),
        note.key,
        0,                            # group
        note.fine_pitch,
        0,                            # _u1
        64,                           # release
        0,                            # midi channel
        max(0, min(128, note.pan)),
        max(1, min(127, note.velocity)),
        128,                          # mod_x
        128,                          # mod_y
    )


def automation_payload(points: list[tuple[int, float]]) -> bytes:
    # Byte 8: 0 = plain point list (what FL itself writes 11 times out of 12).
    # Writing 1 there makes FL ignore the points and draw one straight line.
    flag = int(os.environ.get("AUTO_FLAG", "0"))
    head = (
        b"\x01\x00\x00\x00" + struct.pack("<i", 64) + bytes([flag])
        + b"\x04\x00" + b"\x00\x00" + b"\x03\x00\x00\x00"
    )
    # Positions are stored in BEATS, not ticks: writing raw ticks turned a
    # 9-bar clip into a ~900-bar pattern (FL multiplied by the PPQ again).
    unit = float(BAR_TICKS // 4) or 96.0
    body = head + u32(len(points))
    prev = 0.0
    for pos, val in points:
        cur = pos / unit
        body += struct.pack("<dd", cur - prev, float(max(0.0, min(1.0, val))))
        body += struct.pack("<f", 0.0) + b"\x00\x00\x00\x00"
        prev = cur
    return body + AUTOMATION_TAIL



def sanitize_mixer(events):
    """Force every mixer insert to unity gain and clear stray param flags.

    The template mixer is copied verbatim; some of its inserts ship with
    volume = 0 (silent) or odd flag bits, which silently kills a channel.
    """
    out = []
    for e in events:
        if e.id == 236 and len(e.data) == 12:
            buf = bytearray(e.data)
            flags = struct.unpack_from("<I", buf, 4)[0]
            flags |= 0x0004 | 0x0008          # EnableEffects | Enabled
            flags &= ~0x1000                  # never leave an insert soloed
            flags &= ~0x0800                  # drop the template's insert locks
            struct.pack_into("<I", buf, 4, flags)
            out.append(Ev(236, bytes(buf)))
        elif e.id == 225 and len(e.data) >= 24 and len(e.data) % 12 == 0:
            buf = bytearray(e.data)
            for k in range(len(buf) // 12):
                pid = buf[k * 12 + 4]
                if pid == 192:                     # insert volume
                    struct.pack_into("<i", buf, k * 12 + 8, 12800)   # 100%
                elif pid == 190:                   # unknown flag-ish param
                    struct.pack_into("<i", buf, k * 12 + 8, 0)
            out.append(Ev(225, bytes(buf)))
        else:
            out.append(e)
    return out


def playlist_item(position, item_index, length, row, is_channel=False, ppq=96):
    """32-byte FL 20.8 playlist item.

    FL 2026 reads the clip length from +28 as an *integer* tick count (its own
    writer uses floats there, but the reader takes the raw dword); +8 carries
    the same value for older readers.
    """
    return (
        struct.pack("<IHHIHH", position, 20480, item_index, length, 499 - row, 0)
        + bytes([0x78, 0x00])
        + struct.pack("<H", 64)
        + bytes([0x40, 0x64, 0x80, 0x80])
        + (struct.pack("<ff", 0.0, length / ppq) if is_channel
           else struct.pack("<II", 0, length))
    )


def _rdp(points: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    """Ramer-Douglas-Peucker simplification in normalised (x, y) space."""
    if len(points) < 3:
        return points
    (x0, y0), (x1, y1) = points[0], points[-1]
    dx, dy = x1 - x0, y1 - y0
    norm = (dx * dx + dy * dy) ** 0.5
    worst, idx = 0.0, -1
    for i in range(1, len(points) - 1):
        x, y = points[i]
        if norm < 1e-12:
            d = ((x - x0) ** 2 + (y - y0) ** 2) ** 0.5
        else:
            d = abs(dy * (x - x0) - dx * (y - y0)) / norm
        if d > worst:
            worst, idx = d, i
    if worst > eps:
        left = _rdp(points[:idx + 1], eps)
        right = _rdp(points[idx:], eps)
        return left[:-1] + right
    return [points[0], points[-1]]


def param_points(track, param: Param, start: int, end: int) -> list[tuple[int, float]]:
    raw: list[tuple[int, int]]
    if param.cc is None:
        raw = track.bend
    else:
        raw = track.cc.get(param.cc, [])
    if not raw:
        return []

    before = [(t, v) for t, v in raw if t < start]
    window = [(t, v) for t, v in raw if start <= t <= end]
    if not window:
        return []

    # Value at the clip start.  A controller keeps its last value, but a value
    # written 30 bars ago is stale (the lane restarts here) - only trust it when
    # the event is close to the cut.
    bar = BAR_TICKS
    if before and start - before[-1][0] <= bar:
        base = param.norm(before[-1][1])
    else:
        base = param.norm(window[0][1])

    pts: list[tuple[int, float]] = [(0, base)]
    last_val = base
    for t, v in window:
        val = param.norm(v)
        if abs(val - last_val) < 1e-6:
            continue
        pos = min(max(1, t - start), max(1, end - start))
        pts.append((pos, val))
        last_val = val

    if len(pts) < 2 or len(window) < 2:
        return []

    # FL's own automation clips hold <20 points; a payload much over ~4 KB gets
    # truncated by the reader, which shows up as a curve that stops early (the
    # 213-point clip here rendered only its first bar).  Simplify the curve
    # instead of dumping every CC event.
    span = max(1, end - start)
    # Simplify but never so hard that steps turn into ramps: a generous epsilon
    # (0.35) collapsed the gate pattern into one long slope, which is what made
    # the curve "look wrong".  Keep the tolerance small; the payload stays well
    # under 4 KB either way.
    pts = _rdp([(p / span, v) for p, v in pts], 0.01)
    pts = [(int(round(x * span)), v) for x, v in pts]
    if len(pts) > 96:
        pts = _rdp([(p / span, v) for p, v in pts], 0.03)
        pts = [(int(round(x * span)), v) for x, v in pts]

    values = [v for _, v in pts]
    if max(values) - min(values) < 2 / 127:
        return []          # a flat lane is noise, not automation
    if pts[-1][0] < end - start:
        pts.append((end - start, pts[-1][1]))
    return pts


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------
def sections_from_markers(song) -> list[tuple[str, float, float]] | None:
    """Tick-based section map from MIDI markers (markers own the timeline)."""
    marks = sorted((t, n) for t, n in song.markers if 0 <= t < song.length_ticks)
    if not marks:
        return None
    total = song.length_ticks
    out: list[tuple[str, float, float]] = []
    if marks[0][0] > 0:
        out.append(("Intro", 0.0, float(marks[0][0])))
    used: dict[str, int] = defaultdict(int)
    for i, (t, name) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else total
        if end <= t:
            continue
        nm = (name or f"S{i + 1}").strip()
        used[nm] += 1
        if used[nm] > 1:
            nm = f"{nm} {used[nm]}"
        out.append((nm, float(t), float(end)))
    return out


def build(midi_path: str, out_path: str, ref: str | None = None,
          sections: list[tuple[str, float, float]] | None = None,
          title: str | None = None, artist: str | None = None,
          flex_ref: str | None = None, shift_to_zero: bool | None = None,
          genre: str = "MIDI Import", url: str = "",
          flex_map: dict | str | None = None,
          report_path: str | None = None) -> dict:
    """Compile a MIDI file into an FLP.

    ``sections``  explicit song map as ``(name, bar0, bar1)`` in *source* bars.
                  When omitted, MIDI markers are used as the song map; without
                  markers it falls back to ``auto_sections()``.  ``"auto"``
                  forces the activity-based proposal.
    ``title``     overrides the project title (falls back to the MIDI name).
    ``artist``    project author field (defaults to the title).
    ``flex_ref``  FLP whose channel blocks carry real FLEX states (see SKILL.md).
    ``report_path``  where to write the reconciliation JSON (default:
                  ``<out>.report.json``; set ``REPORT=0`` to skip).
    """
    import os as _os
    NO_AUTO = _os.environ.get("NO_AUTO") == "1"
    NO_MARK = _os.environ.get("NO_MARK") == "1"
    NO_COLOR = _os.environ.get("NO_COLOR") == "1"
    STRICT_NOTES = _os.environ.get("STRICT_NOTES", "1") == "1"

    song: MidiSong = load_midi(midi_path)
    if title:
        song.title = title
    variant = "21" if _os.environ.get("FL21") == "1" else "20"
    tpl = tpl_mod.load(ref or tpl_mod.DEFAULT_REF, variant=variant)

    marker_sections = (sections is None and bool(song.markers)
                       and _os.environ.get("USE_MARKERS", "1") == "1")

    # FL does *not* honour an arbitrary ticks-per-beat from the header: it only
    # knows its own project PPQ values (24/48/72/96/192/384).  A file declared
    # at 480 PPQ is read as 384, so every event lands 480/384 = 1.25x later -
    # the song plays at 4/5 speed with notes 5/4 long while the tempo field
    # still says the right BPM (measured on a 480 PPQ build, 2026-12-06).
    FL_PPQ_OK = (48, 72, 96)
    target_ppq = int(_os.environ.get("TARGET_PPQ", "0")) or song.ppq
    if target_ppq not in FL_PPQ_OK:
        if _os.environ.get("PPQ_FORCE") == "1":
            print("WARNING: PPQ %d is not one FL writes itself (%s); keeping it"
                  " because PPQ_FORCE=1 - expect a wrong playback speed if FL"
                  " does not support it" % (target_ppq, FL_PPQ_OK))
        else:
            print("WARNING: PPQ %d -> 96 (FL only supports its own PPQ values;"
                  " other values are re-read as 384 and stretch the song by"
                  " 480/384). Set PPQ_FORCE=1 to override." % target_ppq)
            target_ppq = 96
    if target_ppq != song.ppq:
        k = target_ppq / song.ppq
        for tr in song.tracks:
            for n in tr.notes:
                start = int(round(n.start * k))
                n.start = start
                n.end = max(start + 1, int(round(n.end * k)))   # never 0-length
            tr.bend = [(int(round(t * k)), v) for t, v in tr.bend]
            tr.cc = {cc: [(int(round(t * k)), v) for t, v in pts] for cc, pts in tr.cc.items()}
            tr.programs = [(int(round(t * k)), v) for t, v in tr.programs]
            tr.programs_by_channel = {ch: [(int(round(t * k)), v) for t, v in pts]
                                      for ch, pts in tr.programs_by_channel.items()}
        song.markers = [(int(round(t * k)), n) for t, n in song.markers]
        song.time_sigs = [(int(round(t * k)), s) for t, s in song.time_sigs]
        song.length_ticks = int(round(song.length_ticks * k))
        song.ppq = target_ppq
    ppq = song.ppq
    shift_bars = 0.0
    if shift_to_zero is None:
        # an explicit song map / marker map already owns the timeline
        do_shift = (sections is None and not marker_sections
                    and _os.environ.get("SHIFT_TO_ZERO", "1") == "1")
    else:
        do_shift = bool(shift_to_zero)
    if do_shift:
        first = min((n.start for tr in song.tracks for n in tr.notes), default=0)
        if first > 0:
            for tr in song.tracks:
                for n in tr.notes:
                    n.start -= first
                    n.end -= first
                tr.bend = [(t - first, v) for t, v in tr.bend if t - first >= 0]
                tr.cc = {cc: [(t - first, v) for t, v in pts if t - first >= 0]
                         for cc, pts in tr.cc.items()}
                # A program change before the first note is the *default* patch:
                # dropping it (t - first < 0) left every channel on program 0.
                tr.programs = [(max(0, t - first), v) for t, v in tr.programs]
                tr.programs_by_channel = {ch: [(max(0, t - first), v) for t, v in pts]
                                          for ch, pts in tr.programs_by_channel.items()}
            song.markers = [(t - first, n) for t, n in song.markers if t - first >= 0]
            song.time_sigs = [(t - first, s) for t, s in song.time_sigs if t - first >= 0]
            song.length_ticks = max(0, song.length_ticks - first)
            shift_bars = first / (ppq * song.time_sig[0])
    global MIN_SLIDE, MAX_SLIDE
    MIN_SLIDE = max(1, ppq // 16)          # 1/16 note
    MAX_SLIDE = max(MIN_SLIDE, ppq // 2)   # half a beat
    bar = ppq * song.time_sig[0]
    global BAR_TICKS
    BAR_TICKS = bar

    # ---- channels (one per track x program) ----------------------------
    channels: list[ChannelDef] = []
    for track_pos, track in enumerate(song.tracks):
        used = {p.cc for p in PARAMS if p.cc is not None and track.cc.get(p.cc)}
        params = [p for p in PARAMS if (p.cc is None and track.bend) or p.cc in used]
        parts = split_track_parts(track)
        for k, (midi_ch, program, notes) in enumerate(parts):
            letter = chr(ord("A") + k) if len(parts) > 1 else ""
            channels.append(ChannelDef(
                iid=len(channels),
                track_index=track.index,
                track_pos=track_pos,
                program=program,
                midi_channel=midi_ch,
                name=part_label(track, program, midi_ch, letter),
                color=palette(len(channels)),
                notes=notes,
                params=params,
            ))

    # ---- song map: explicit > markers > activity proposal ---------------
    if sections is not None and sections != "auto":
        resolved = [(nm, float(b0) * bar, float(b1) * bar) for nm, b0, b1 in sections]
        src = "explicit"
    elif marker_sections:
        resolved = sections_from_markers(song)
        src = "markers"
        print("sections (markers):", ", ".join(
            f"{n} @{a / bar:.0f}-{b / bar:.0f}" for n, a, b in resolved))
    else:
        proposal = auto_sections(song)
        print("sections (auto):", ", ".join(f"{n} {a}-{b}" for n, a, b in proposal))
        resolved = [(nm, float(b0) * bar, float(b1) * bar) for nm, b0, b1 in proposal]
        src = "auto"
    sections = resolved
    if _os.environ.get("DROP_LAST") == "1":
        sections = sections[:-1]

    # ---- clips (one per channel per section) ----------------------------
    patterns: list[Clip] = []
    for ch in channels:
        for sname, b0, b1 in sections:
            lo, hi = b0, b1
            notes = [n for n in ch.notes if lo <= n.start < hi]
            if not notes:
                continue
            start = min(n.start for n in notes)
            end = max(n.end for n in notes)
            clip = Clip(channel=ch, section=sname, start=start, end=end, notes=notes)
            clip.name = f"{ch.name} · {sname}"
            ch.clips.append(clip)
            patterns.append(clip)

    for ch in channels:
        if len(ch.clips) < 2:
            continue
        merged: list[Clip] = []
        for clip in ch.clips:
            if merged and (clip.end - clip.start) < 1.5 * bar and (clip.start - merged[-1].end) < 4 * bar:
                prev = merged[-1]
                prev.notes = sorted(prev.notes + clip.notes, key=lambda n: n.start)
                prev.end = max(prev.end, clip.end)
                prev.section = prev.section if prev.section == clip.section else f"{prev.section}+{clip.section}"
            else:
                merged.append(clip)
        ch.clips = merged
    patterns = [c for ch in channels for c in ch.clips]
    limit = int(_os.environ.get("LIMIT_CLIPS", "0"))
    if limit:
        patterns = patterns[:limit]
        for ch in channels:
            ch.clips = [c for c in ch.clips if c in patterns]
    patterns.sort(key=lambda c: (c.start, c.channel.iid))
    for idx, clip in enumerate(patterns, start=1):
        clip.pattern_index = idx

    # ---- automation (per clip, only where the lane actually moves) ------
    auto_iid = len(channels)
    autos: list[AutoClip] = []
    for clip in ([] if NO_AUTO else patterns):
        track = song.tracks[clip.channel.track_pos]
        for param in clip.channel.params:
            if param.key == "bend":
                continue        # replaced by slide notes
            pts = param_points(track, param, clip.start, clip.end)
            if not pts:
                continue
            ac = AutoClip(param=param, start=clip.start, end=clip.end, points=pts,
                          channel_iid=clip.channel.iid, iid=auto_iid, name=f"AUTO {clip.channel.name} · {param.label} · {clip.section}")
            auto_iid += 1
            clip.autos.append(ac)
            autos.append(ac)

    # ---- tempo automation (only when the MIDI really changes tempo) -----
    tempo_auto: AutoClip | None = None
    if len(song.tempos) > 1 and _os.environ.get("TEMPO_AUTO", "1") == "1":
        # FL maps an automation value to the parameter's own knob range, and the
        # tempo knob runs 10..522 BPM (verified: v=0.5 -> 266, v=1.0 -> 522).
        lo, hi = (float(x) for x in _os.environ.get("TEMPO_RANGE", "10,522").split(","))
        if hi - lo < 1e-6:
            hi = lo + 1.0
        bpm_vals = [b for _, b in song.tempos]
        if min(bpm_vals) < lo or max(bpm_vals) > hi:
            print(f"WARNING: tempo {min(bpm_vals)}..{max(bpm_vals)} BPM is outside the "
                  f"automation range [{lo:g},{hi:g}]; set TEMPO_RANGE to widen it")

        def to_v(bpm_value: float) -> float:
            return max(0.0, min(1.0, (bpm_value - lo) / (hi - lo)))

        # the clip must cover the last tempo change too, otherwise the final
        # step lands early when the MIDI's tempo track runs past the last note
        song_end = max([c.end for c in patterns] + [song.length_ticks] +
                       [t for t, _ in song.tempos] + [0])
        pts: list[tuple[int, float]] = []
        prev_v = to_v(song.tempos[0][1])
        pts.append((0, prev_v))
        for tick, bpm_value in song.tempos[1:]:
            tick = max(0, min(int(tick), song_end))
            v = to_v(bpm_value)
            if tick <= pts[-1][0]:
                pts[-1] = (tick, v)                     # same tick: overwrite
                prev_v = v
                continue
            pts.append((tick, prev_v))                  # vertical step
            pts.append((tick, v))
            prev_v = v
        if pts[-1][0] < song_end:
            pts.append((song_end, prev_v))
        tempo_auto = AutoClip(
            param=Param("tempo", "速度", None, lambda v: v),
            start=0, end=song_end, points=pts,
            channel_iid=0x4000, iid=auto_iid, name="AUTO 速度",
        )
        auto_iid += 1
        autos.append(tempo_auto)

    # ---- rows -----------------------------------------------------------
    row = 0
    for ch in channels:
        ch.row = row
        row += 1
        param_rows: dict[str, int] = {}
        for param in ch.params:
            if any(a.param.key == param.key for c in ch.clips for a in c.autos):
                param_rows[param.key] = row
                row += 1
        for clip in ch.clips:
            for ac in clip.autos:
                ac.row = param_rows[ac.param.key]
    if tempo_auto is not None:
        tempo_auto.row = row
        row += 1
    total_rows = row

    # ---- optional FLEX generator replacement ---------------------------
    flex_blocks: list = []
    flex_presets: list = []
    flex_ref = flex_ref or _os.environ.get("FLEX_REF")
    if flex_ref:
        finfo = parse_events(open(flex_ref, "rb").read())
        ref_chans: list = []
        cur = None
        for e in finfo["events"]:
            if e.id == 64 and len(e.data) == 2:
                if cur:
                    ref_chans.append(cur)
                cur = {"iid": struct.unpack("<H", e.data)[0], "block": [e], "name": "", "preset": ""}
            elif cur is not None:
                if e.id in (65, 99):
                    ref_chans.append(cur)
                    cur = None
                else:
                    cur["block"].append(e)
        if cur:
            ref_chans.append(cur)
        for r in ref_chans:
            for e in r["block"]:
                if e.id == 203:
                    try:
                        r["name"] = e.data.decode("utf-16-le").rstrip("\x00")
                    except UnicodeDecodeError:
                        pass
            r["preset"] = _flex_preset(r["block"])
        # automation channels are 64-blocks too; only generators carry a preset
        ref_chans = [r for r in ref_chans if r["preset"]]

        mapping = _parse_flex_map(flex_map if flex_map is not None
                                  else _os.environ.get("FLEX_MAP"))
        picked: list = []
        if mapping:
            # Explicit selection by preset name.  This is the safe route when the
            # reference project came from a different MIDI: its channel order and
            # its event-203 labels then say nothing about our tracks.
            by_preset: dict = {}
            for r in ref_chans:
                if r["preset"]:
                    by_preset.setdefault(r["preset"].lower(), []).append(r)
            for idx in range(len(channels)):
                ch = channels[idx]
                want = (mapping.get(idx) or mapping.get(ch.track_index)
                        or mapping.get(ch.track_index - 1) or "")
                hit = None
                if want:
                    hit = next((c for c in by_preset.get(want.lower(), []) if c not in picked), None)
                    if hit is None and by_preset.get(want.lower()):
                        # two channels can legitimately share one preset
                        # (e.g. a track that switches between two string patches
                        # mapped to the same FLEX preset); the block is copied.
                        hit = by_preset[want.lower()][0]
                if hit is None:
                    if idx < len(ref_chans):
                        hit = ref_chans[idx]
                        if want:
                            print("WARNING: preset %r (track %d) not found in %s, used channel #%d (%s)"
                                  % (want, idx, flex_ref, idx, ref_chans[idx]["preset"]))
                if hit is None:
                    raise AssertionError("no FLEX block for track %d" % idx)
                picked.append(hit)
        else:
            assert len(ref_chans) == len(channels), (
                "FLEX ref has %d channels but the song needs %d; pass flex_map={track: 'Preset'}"
                " (or FLEX_MAP) to select blocks by preset name"
                % (len(ref_chans), len(channels)))
            picked = ref_chans[:]
        flex_blocks = [p["block"] for p in picked]
        flex_presets = [p["preset"] for p in picked]

        # A drum kit on a melodic track (or the reverse) means the blocks are
        # mis-mapped; the channel name is only a GM label, never a guarantee.
        for ch, preset in zip(channels, flex_presets):
            if not preset:
                continue
            drum_label = "Drum Kit" in ch.name
            # "Synth Drum" is a pitched instrument, only a *kit* is a drum kit
            drum_preset = "kit" in preset.lower()
            if drum_label != drum_preset:
                print("WARNING: track %02d %r got FLEX preset %r (check flex_map)"
                      % (ch.iid, ch.name, preset))
        for ch, preset in zip(channels, flex_presets):
            print("  flex %02d %-22s -> %s" % (ch.iid, ch.name, preset))

    # ---- events ---------------------------------------------------------
    events: list[Ev] = []

    # prologue (patched)
    for e in tpl.prologue:
        if e.id == 156:                     # tempo (milli-BPM)
            events.append(Ev(156, u32(int(round(song.bpm * 1000)))))
        elif e.id == 194:
            events.append(Ev(194, utf16(song.title or "Untitled")))
        elif e.id == 206:
            events.append(Ev(206, utf16(genre)))
        elif e.id == 197:
            # Empty url must *drop* the event: falling through to the generic
            # branch copied the skeleton project's own link (a PyFLP GitHub URL)
            # into every delivery.
            if url:
                events.append(Ev(197, utf16(url)))
        elif e.id == 207:
            events.append(Ev(207, utf16(artist if artist is not None else (song.title or ""))))
        elif e.id == 195:
            events.append(Ev(195, b"\x00\x00"))
        elif e.id == 217:
            continue                        # playlist time selection / loop bracket
        elif e.id in (148, 205, 33, 34):
            # time markers / time signature shipped inside the skeleton project:
            # keep them and the song gets 16 phantom "3/2" markers before ours.
            continue
        else:
            events.append(Ev(e.id, e.data))

    # automation link records (RemoteController, event 227, 20 bytes)
    #
    # Layout as written by FL 2026 (verified against ~200 records in real
    # projects; see references/flp-pitfalls.md §E):
    #   0-1   u16  unused (0)
    #   2-3   u16  controller = iid of the automation clip channel
    #   4-5   u16  legacy parameter_data (0 in FL 2026 files)
    #   6-7   u16  legacy destination_data (0 in FL 2026 files)
    #   8-9   u16  parameter id   (0 = channel volume, 1 = channel panning,
    #                              4 = channel pitch, 5 = tempo,
    #                              0x8000|n = plugin param, 0x1F00+n = native)
    #   10-11 u16  module id      (channel iid, plugin module, 0x4000 = song)
    #   12-13 u16  8 (FL's own value; a link bookkeeping field)
    #   14-15 u16  0
    #   16-19 u32  469 (link record magic used by FL 20.8+)
    link_payloads: dict[int, list[bytes]] = {}
    if _os.environ.get("LINK_AUTO", "1") == "1":
        # bend lanes never reach here: they are rendered as slide notes
        # 5 = tempo, and its module id is the "song" pseudo-module 0x4000, so the
        # tempo AutoClip carries channel_iid = 0x4000 (see below).
        PARAM_ID = {"vol": 0, "pan": 1, "tempo": 5}
        for ac in sorted(autos, key=lambda a: a.iid):
            pid = PARAM_ID.get(ac.param.key, 0)
            # FL 2026 layout: param id at [8:10], module id at [10:12]
            pl = struct.pack("<HHHHHHHHI", 0, ac.iid, 0, 0, pid,
                             ac.channel_iid, 8, 0, 469)
            link_payloads.setdefault(ac.channel_iid, []).append(pl)
        if _os.environ.get("LINK_INBLOCK") != "1":
            for ch_iid in sorted(link_payloads):
                for pl in link_payloads[ch_iid]:
                    events.append(Ev(227, pl))
            link_payloads = {}

    # patterns
    note_flags = 0x4000   # FL writes this marker on every note
    total_slides = 0
    for clip in patterns:
        events.append(Ev(65, u16(clip.pattern_index)))
        events.append(Ev(193, utf16(clip.name)))
        events.append(Ev(150, bytes(clip.channel.color)))
        events.append(Ev(157, b"\xff\xff\xff\xff"))
        events.append(Ev(158, b"\xff\xff\xff\xff"))
        events.append(Ev(164, u32(0 if _os.environ.get("PATLEN_ZERO") == "1" else max(1, clip.end - clip.start))))
        track = song.tracks[clip.channel.track_pos]
        slides = []
        for n in clip.notes:
            slides.extend(slide_notes_for(track, n))
        total_slides += len(slides)
        payload_notes = sorted(clip.notes + slides, key=lambda n: (n.start, n.key))
        blob = b"".join(note_payload(n, clip.start, clip.channel.iid, note_flags) for n in payload_notes)
        if blob:
            events.append(Ev(224, blob))

    sentinel_pat = 0
    if _os.environ.get("SENTINEL") == "1":
        sentinel_pat = len(patterns) + 1
        end_pos = max(c.end for c in patterns) + bar
        events.append(Ev(65, u16(sentinel_pat)))
        events.append(Ev(193, utf16("· END")))
        events.append(Ev(150, bytes((90, 98, 110, 0))))
        events.append(Ev(157, bytes([0xff]*4)))
        events.append(Ev(158, bytes([0xff]*4)))
        events.append(Ev(164, u32(1)))

    # channels (instruments)
    for idx, ch in enumerate(channels):
        proto = flex_blocks[idx] if flex_blocks else tpl.sampler
        for pl in link_payloads.get(ch.iid, []):      # links belong to the channel that follows
            events.append(Ev(227, pl))
        for e in proto:
            if e.id == 64:
                events.append(Ev(64, u16(ch.iid)))
            elif e.id == 203:
                events.append(Ev(203, utf16(ch.name)))
            elif e.id == 128:
                events.append(Ev(128, bytes(ch.color)))
            else:
                events.append(Ev(e.id, e.data))

    # channels (automation)
    # FL 20.8 rejects these with "invalid data"; 2026 renders fine without them.
    _fields_on = os.environ.get("AUTO_FIELDS", "0") == "1"
    for ac in autos:
        for e in tpl.automation:
            if e.id == 64:
                events.append(Ev(64, u16(ac.iid)))
            elif e.id == 203:
                events.append(Ev(203, utf16(ac.name)))
            elif e.id == 128:
                events.append(Ev(128, bytes(AUTOMATION_COLOR)))
            elif e.id == 234:
                events.append(Ev(234, automation_payload(ac.points)))
            else:
                events.append(Ev(e.id, e.data))
            # Fields every real automation channel carries (checked against
            # 反乌托邦 / NewStuff): 41=1, 48=0, 104=0, 50=1 … 170=-1, 51=0.
            # Without them FL treats the channel as a sampler that happens to
            # hold 234 data, so the clip only shows its first and last point.
            if _fields_on:
                if e.id == 128:
                    events.append(Ev(41, b"\x01"))
                elif e.id == 97:
                    events.append(Ev(48, b"\x00"))
                elif e.id == 70:
                    events.append(Ev(104, b"\x00\x00"))
                    events.append(Ev(50, b"\x01"))
        if _fields_on:
            events.append(Ev(170, b"\xff\xff\xff\xff"))
            events.append(Ev(51, b"\x00"))

    # arrangement
    events.append(Ev(99, u16(0)))
    events.append(Ev(241, utf16("Playlist")))
    events.append(Ev(36, b"\x00"))

    raw_items: list[tuple[int, int, bytes]] = []
    for clip in patterns:
        length = clip.end - clip.start
        if variant == "21":
            blob = playlist_item60(clip.start, 20480 + clip.pattern_index, length,
                                   clip.channel.row, len(raw_items) + 1, 0.0, float(length))
        else:
            blob = playlist_item(clip.start, 20480 + clip.pattern_index, length,
                                 clip.channel.row, False, ppq)
        raw_items.append((clip.start, clip.channel.row, blob))
    for ac in autos:
        length = ac.end - ac.start
        if _os.environ.get("NO_AUTO_ITEMS") == "1":
            continue
        if variant == "21":
            blob = playlist_item60(ac.start, ac.iid, length, ac.row,
                                   len(raw_items) + 1, 0.0, float(length))
        else:
            blob = playlist_item(ac.start, ac.iid, length, ac.row, True, ppq)
        raw_items.append((ac.start, ac.row, blob))
    if _os.environ.get("SENTINEL") == "1":
        end_pos = max(c.end for c in patterns) + bar
        for r in sorted({c.channel.row for c in patterns}):
            raw_items.append((end_pos, r, playlist_item(end_pos, 20480 + sentinel_pat, 1, r, 0.0, 1.0)))
    raw_items.sort(key=lambda t: (t[0], t[1]))
    events.append(Ev(233, b"".join(t[2] for t in raw_items)))

    # tracks: 500 fixed records, coloured + named for the rows we use
    row_names: dict[int, str] = {}
    row_colors: dict[int, tuple[int, int, int, int]] = {}
    for ch in channels:
        row_names[ch.row] = ch.name
        row_colors[ch.row] = ch.color
        for param in ch.params:
            for clip in ch.clips:
                for ac in clip.autos:
                    if ac.param.key == param.key:
                        row_names[ac.row] = f"   ↳ {param.label}"
                        row_colors[ac.row] = AUTOMATION_COLOR
    for i in range(1, 501):
        rec = bytearray(tpl.track_record)
        rec[0:4] = u32(i)
        if i - 1 in row_colors and not NO_COLOR:
            r, g, b, a = row_colors[i - 1]
            rec[4:8] = bytes((r, g, b, a))
        events.append(Ev(238, bytes(rec)))
        if i - 1 in row_names:
            events.append(Ev(239, utf16(row_names[i - 1])))

    # section markers + time-signature markers (sorted by tick)
    meta_marks: list[tuple[int, list[Ev]]] = []
    section_ticks: set[int] = set()
    if not NO_MARK:
        for i, (sname, b0, _b1) in enumerate(sections, start=1):
            tick = max(0, int(round(b0)))
            n, d = song.sig_at(tick)
            section_ticks.add(tick)
            meta_marks.append((tick, [
                Ev(148, u32(tick)),
                Ev(33, bytes([n])), Ev(34, bytes([d])),
                Ev(205, utf16(f"{i:02d} {sname}")),
            ]))
        for tick, (n, d) in song.time_sigs:
            tick = int(round(tick))
            if tick in section_ticks:
                continue
            meta_marks.append((tick, [
                Ev(148, u32(tick)),
                Ev(33, bytes([n])), Ev(34, bytes([d])),
                Ev(205, utf16(f"{n}/{d}")),
            ]))
        meta_marks.sort(key=lambda x: x[0])
        for _tick, evs in meta_marks:
            events.extend(evs)

    # current arrangement pointer (closes the arrangement subtree)
    events.append(Ev(100, u16(0)))

    # mixer (copied verbatim from the reference project)
    events.extend(Ev(e.id, e.data) for e in sanitize_mixer(tpl.mixer) if e.id != 217)   # 217 = playlist time selection / loop

    data = build_flp(events, fmt=tpl.flhd_format, nchan=len(channels) + len(autos), ppq=ppq)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "wb") as fh:
        fh.write(data)

    # ---- reconciliation: source notes vs notes actually written ---------
    sec_ranges = [(b0, b1) for _n, b0, b1 in sections]

    def _inside(tick: int) -> bool:
        return any(lo <= tick < hi for lo, hi in sec_ranges)

    source_notes = sum(len(tr.notes) for tr in song.tracks)
    expected_notes = sum(1 for tr in song.tracks for n in tr.notes if _inside(n.start))
    written_notes = sum(len(c.notes) for c in patterns)
    dropped_notes = source_notes - expected_notes

    mapped_ids = {p.cc for p in PARAMS if p.cc is not None}
    cc_mapped: dict[int, int] = {}
    cc_unmapped: dict[int, int] = {}
    for tr in song.tracks:
        for cc, pts in tr.cc.items():
            bucket = cc_mapped if cc in mapped_ids else cc_unmapped
            bucket[cc] = bucket.get(cc, 0) + len(pts)

    channel_rows = []
    for ch in channels:
        channel_rows.append({
            "iid": ch.iid,
            "track": ch.track_index,
            "program": ch.program,
            "midi_channel": ch.midi_channel,
            "name": ch.name,
            "source_notes": len(ch.notes),
            "written_notes": sum(len(c.notes) for c in ch.clips),
        })

    ok = written_notes == expected_notes
    print("report: notes %d/%d (+%d slides), dropped %d, cc mapped %s / ignored %s, "
          "sections %s(%d), sigs %d"
          % (written_notes, expected_notes, total_slides, dropped_notes,
             cc_mapped, cc_unmapped, src, len(sections), len(song.time_sigs)))
    if not ok:
        msg = ("note reconciliation failed: written %d != expected %d "
               "(source %d, dropped %d)" % (written_notes, expected_notes,
                                            source_notes, dropped_notes))
        if STRICT_NOTES:
            raise RuntimeError(msg)
        print("WARNING: " + msg)

    result = {
        "path": out_path,
        "size": len(data),
        "channels": len(channels),
        "automation_channels": len(autos),
        "flex_presets": flex_presets,
        "patterns": len(patterns),
        "notes": written_notes,
        "slides": total_slides,
        "source_notes": source_notes,
        "expected_notes": expected_notes,
        "dropped_notes": dropped_notes,
        "reconciliation_ok": ok,
        "cc_mapped": cc_mapped,
        "cc_unmapped": cc_unmapped,
        "sections_source": src,
        "markers": len(sections),
        "time_sigs": len(song.time_sigs),
        "midi_markers": [n for _t, n in song.markers],
        "rows": total_rows,
        "ppq": ppq,
        "bpm": song.bpm,
        "channels_detail": channel_rows,
        "clips": [
            {
                "pattern": c.pattern_index,
                "name": c.name,
                "start_bar": round(c.start / bar, 3),
                "length_bars": round((c.end - c.start) / bar, 3),
                "notes": len(c.notes),
                "automation": [(a.param.label, len(a.points)) for a in c.autos],
            }
            for c in patterns
        ],
    }

    if report_path is None and _os.environ.get("REPORT", "1") != "0":
        report_path = out_path + ".report.json"
    if report_path:
        import json as _json
        os.makedirs(os.path.dirname(os.path.abspath(report_path)), exist_ok=True)
        with open(report_path, "w", encoding="utf-8") as fh:
            _json.dump(result, fh, ensure_ascii=False, indent=2)
        result["report_path"] = report_path

    return result


if __name__ == "__main__":
    import json

    midi = sys.argv[1] if len(sys.argv) > 1 else r"C:\Users\114514\Downloads\ラズベリー（覆盆子）.mid"
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "out", "raspberry.flp")
    report = build(midi, out)
    print(json.dumps({k: v for k, v in report.items() if k != "clips"}, ensure_ascii=False, indent=2))
    print("clips:", len(report["clips"]))
    for c in report["clips"][:6]:
        print("  ", c)
