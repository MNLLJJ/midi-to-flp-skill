"""MIDI -> intermediate model (notes, controllers, song sections)."""
from __future__ import annotations

from dataclasses import dataclass, field
from collections import defaultdict
import mido

NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def note_name(key: int) -> str:
    return f"{NAMES[key % 12]}{key // 12 - 1}"


@dataclass
class Note:
    start: int
    end: int
    key: int
    velocity: int
    pan: int = 64
    mod_x: int = 128
    mod_y: int = 128
    fine_pitch: int = 120
    is_slide: bool = False


@dataclass
class MidiTrack:
    index: int              # 1-based, as in the source file
    channel: int            # MIDI channel
    name: str
    programs: list[tuple[int, int]] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    cc: dict[int, list[tuple[int, int]]] = field(default_factory=lambda: defaultdict(list))
    bend: list[tuple[int, int]] = field(default_factory=list)

    @property
    def first_tick(self) -> int:
        return min(n.start for n in self.notes)

    @property
    def last_tick(self) -> int:
        return max(n.end for n in self.notes)

    def program_at(self, tick: int) -> int:
        prog = self.programs[0][1] if self.programs else 0
        for t, p in self.programs:
            if t <= tick:
                prog = p
        return prog


@dataclass
class MidiSong:
    path: str
    ppq: int
    bpm: float
    time_sig: tuple[int, int]
    title: str
    tracks: list[MidiTrack]
    length_ticks: int
    tempos: list[tuple[int, float]] = field(default_factory=list)   # (tick, bpm)


def _nice_title(track_title: str, marker: str, path: str) -> str:
    import os
    stem = os.path.splitext(os.path.basename(path))[0]
    for candidate in (marker, stem, track_title):
        if candidate and candidate.strip() and candidate.strip().lower() not in ("untitled", "title"):
            return candidate.strip()
    return track_title or "Untitled"


def _decode_text(raw: bytes) -> str:
    """Track names in this file are GBK bytes mojibake'd through latin-1."""
    for enc in ("utf-8", "gbk"):
        try:
            out = raw.decode(enc)
            if out:
                return out
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", "replace")


def load_midi(path: str) -> MidiSong:
    mf = mido.MidiFile(path)
    ppq = mf.ticks_per_beat
    bpm = 120.0
    time_sig = (4, 4)
    title = ""
    marker = ""

    # Tempo / time signature may live on any track: many DAW exports put them on
    # a conductor track or on the first instrument track, and reading only
    # track 0 then silently falls back to 120 BPM (whole song at wrong speed).
    tempos: list[tuple[int, float]] = []
    sigs: list[tuple[int, tuple[int, int]]] = []
    for mtr in mf.tracks:
        t = 0
        for msg in mtr:
            t += msg.time
            if msg.type == "set_tempo":
                tempos.append((t, round(60_000_000 / msg.tempo, 3)))
            elif msg.type == "time_signature":
                sigs.append((t, (msg.numerator, msg.denominator)))
    # Normalise the tempo map: sorted, one value per tick, always anchored at 0.
    tempos.sort(key=lambda x: x[0])
    tmap: list[tuple[int, float]] = []
    for tick, val in tempos:
        if tmap and tmap[-1][0] == tick:
            tmap[-1] = (tick, val)          # later message on the same tick wins
        else:
            tmap.append((tick, val))
    if tmap and tmap[0][0] != 0:
        tmap.insert(0, (0, tmap[0][1]))
    if tempos:
        bpm = tempos[0][1]
    if sigs:
        time_sig = min(sigs, key=lambda x: x[0])[1]

    for msg in mf.tracks[0]:
        if msg.type == "track_name" and not title:
            title = _decode_text(msg.name.encode("latin-1", "ignore"))
        elif msg.type == "marker" and not marker:
            marker = _decode_text(msg.text.encode("latin-1", "ignore"))

    title = _nice_title(title, marker, path)

    tracks: list[MidiTrack] = []
    for idx, mtr in enumerate(mf.tracks[1:], start=1):
        tr = MidiTrack(index=idx, channel=0, name=f"音轨 {idx}")
        tracks.append(tr)

        stack: dict[int, list[list[int]]] = defaultdict(list)
        cc_state: dict[int, int] = defaultdict(lambda: 64)
        bend_state = 0
        t = 0

        for msg in mtr:
            t += msg.time
            if msg.type == "track_name":
                tr.name = _decode_text(msg.name.encode("latin-1", "ignore"))
            elif msg.type == "program_change":
                tr.programs.append((t, msg.program))
                tr.channel = msg.channel
            elif msg.type == "note_on" and msg.velocity > 0:
                stack[msg.note].append([t, msg.note, msg.velocity, None, cc_state[10], bend_state])
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                q = stack.get(msg.note)
                if q:
                    n = q.pop(0)
                    n[3] = max(t, n[0] + 1)
                    tr.notes.append(Note(
                        start=n[0], end=n[3], key=n[1], velocity=n[2], pan=n[4],
                        fine_pitch=_bend_to_fine_pitch(n[5]),
                    ))
            elif msg.type == "control_change":
                tr.cc[msg.control].append((t, msg.value))
                cc_state[msg.control] = msg.value
            elif msg.type == "pitchwheel":
                tr.bend.append((t, msg.pitch))
                bend_state = msg.pitch

        for key, q in stack.items():
            for n in q:
                tr.notes.append(Note(
                    start=n[0], end=n[0] + ppq // 4, key=n[1], velocity=n[2],
                    pan=n[4], fine_pitch=_bend_to_fine_pitch(n[5]),
                ))

        tr.notes.sort(key=lambda n: (n.start, n.key))
        tr.programs.sort()

    # Meta-only helper tracks (conductor track, copyright track...) would become
    # empty channels and shift every iid by one - drop them.
    tracks = [t for t in tracks if t.notes]
    length = max((tr.last_tick for tr in tracks), default=0)
    return MidiSong(path=path, ppq=ppq, bpm=bpm, time_sig=time_sig,
                    title=title, tracks=tracks, length_ticks=length, tempos=tmap)


def _bend_to_fine_pitch(bend: int) -> int:
    """Keep every note at its written pitch.

    The pitch bend is expressed with slide notes only; baking cents into
    ``fine_pitch`` made the tuning sound off, so base notes stay at 120.
    """
    return 120


def _unused_bend_to_fine_pitch(bend: int) -> int:
    """-8192..8191 -> FL fine pitch (120 = centre).

    A full-scale MIDI bend is +/-2 semitones = +/-200 cents, and FL's fine
    pitch is 10 cents per unit, so the whole range is only +/-20 units.
    (Scaling it to +/-240 turned extreme bends into a full octave.)
    """
    return max(0, min(240, round(120 + bend / 8192 * 20)))
