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
    channel: int = 0


@dataclass
class MidiTrack:
    index: int              # 1-based, as in the source file
    channel: int            # MIDI channel (first channel message seen)
    name: str
    programs: list[tuple[int, int]] = field(default_factory=list)
    programs_by_channel: dict[int, list[tuple[int, int]]] = field(
        default_factory=lambda: defaultdict(list))
    notes: list[Note] = field(default_factory=list)
    cc: dict[int, list[tuple[int, int]]] = field(default_factory=lambda: defaultdict(list))
    bend: list[tuple[int, int]] = field(default_factory=list)

    @property
    def first_tick(self) -> int:
        return min(n.start for n in self.notes)

    @property
    def last_tick(self) -> int:
        return max(n.end for n in self.notes)

    def program_at(self, tick: int, channel: int | None = None) -> int:
        """GM program in force at ``tick`` (optionally on one MIDI channel).

        Before the first program change the MIDI default is program 0, *not* the
        first program found later in the track (using the latter shifts every
        note before the first change into the wrong instrument).  A format-0
        track carries every channel's program changes, so looking them up per
        channel is the only way to name the parts correctly.
        """
        seq = self.programs if channel is None else self.programs_by_channel.get(channel, [])
        prog = 0
        for t, p in seq:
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
    markers: list[tuple[int, str]] = field(default_factory=list)    # (tick, text)
    time_sigs: list[tuple[int, tuple[int, int]]] = field(default_factory=list)

    def sig_at(self, tick: int) -> tuple[int, int]:
        sig = self.time_sig
        for t, s in self.time_sigs:
            if t <= tick:
                sig = s
        return sig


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
    markers: list[tuple[int, str]] = []
    for mtr in mf.tracks:
        t = 0
        for msg in mtr:
            t += msg.time
            if msg.type == "set_tempo":
                tempos.append((t, round(60_000_000 / msg.tempo, 3)))
            elif msg.type == "time_signature":
                sigs.append((t, (msg.numerator, msg.denominator)))
            elif msg.type == "marker":
                txt = _decode_text(msg.text.encode("latin-1", "ignore")).strip()
                if txt:
                    markers.append((t, txt))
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
        sigs.sort(key=lambda x: x[0])
        uniq: list[tuple[int, tuple[int, int]]] = []
        for tick, val in sigs:
            if uniq and uniq[-1][0] == tick:
                uniq[-1] = (tick, val)
            else:
                uniq.append((tick, val))
        sigs = uniq
        time_sig = sigs[0][1]

    markers.sort(key=lambda x: x[0])
    uniq_markers: list[tuple[int, str]] = []
    for tick, text in markers:
        if uniq_markers and uniq_markers[-1] == (tick, text):
            continue
        uniq_markers.append((tick, text))
    markers = uniq_markers

    for msg in mf.tracks[0]:
        if msg.type == "track_name" and not title:
            title = _decode_text(msg.name.encode("latin-1", "ignore"))
        elif msg.type == "marker" and not marker:
            marker = _decode_text(msg.text.encode("latin-1", "ignore"))

    title = _nice_title(title, marker, path)

    tracks: list[MidiTrack] = []
    kept = 0
    for idx, mtr in enumerate(mf.tracks, start=1):
        # Track 0 is usually a meta-only conductor track, but a format-0 MIDI
        # has *all* events in it - skipping it unconditionally turned a perfectly
        # normal single-track file into a project with zero channels.
        if idx == 1 and not any(getattr(m, "channel", None) is not None for m in mtr):
            continue
        kept += 1
        tr = MidiTrack(index=kept, channel=0, name=f"音轨 {kept}")
        tracks.append(tr)

        stack: dict[int, list[list[int]]] = defaultdict(list)
        cc_state: dict[int, int] = defaultdict(lambda: 64)
        bend_state = 0
        seen_channel = False
        t = 0
        # Notation exports routinely append a "reset" burst at tick 0 on a
        # *second* channel (program change + CC121/CC7/CC10/CC91/CC93) with no
        # notes at all.  Keeping those made the track adopt the reset channel's
        # program - three trumpet parts turned into "Muted Trumpet"/Tuba - and
        # spawned automation from CC values that never touch a sounding note.
        note_chan: dict[int, int] = defaultdict(int)
        raw_progs: list[tuple[int, int, int]] = []      # (tick, channel, program)
        raw_cc: list[tuple[int, int, int, int]] = []    # (tick, channel, control, value)
        raw_bend: list[tuple[int, int, int]] = []       # (tick, channel, value)

        for msg in mtr:
            t += msg.time
            ch_num = getattr(msg, "channel", None)
            if ch_num is not None and not seen_channel:
                # Channel 9 (drums) has no program_change, so deriving the
                # channel only from program_change left every drum track at 0.
                tr.channel = ch_num
                seen_channel = True
            if msg.type == "track_name":
                tr.name = _decode_text(msg.name.encode("latin-1", "ignore"))
            elif msg.type == "program_change":
                raw_progs.append((t, msg.channel, msg.program))
            elif msg.type == "note_on" and msg.velocity > 0:
                note_chan[msg.channel] += 1
                stack[msg.note].append([t, msg.note, msg.velocity, None, cc_state[10], bend_state, msg.channel])
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                q = stack.get(msg.note)
                if q:
                    n = q.pop(0)
                    n[3] = max(t, n[0] + 1)
                    tr.notes.append(Note(
                        start=n[0], end=n[3], key=n[1], velocity=n[2], pan=n[4],
                        fine_pitch=_bend_to_fine_pitch(n[5]), channel=n[6],
                    ))
            elif msg.type == "control_change":
                raw_cc.append((t, msg.channel, msg.control, msg.value))
                cc_state[msg.control] = msg.value
            elif msg.type == "pitchwheel":
                raw_bend.append((t, msg.channel, msg.pitch))
                bend_state = msg.pitch

        # The track belongs to the channel that actually carries its notes.
        if note_chan:
            tr.channel = max(note_chan, key=lambda c: (note_chan[c], -c))
        tr.programs = [(tk, p) for tk, ch, p in raw_progs if ch == tr.channel]
        for tk, ch, p in raw_progs:
            # Every channel's program map is kept so a format-0 track can still
            # be split into its channels with the right instrument names.
            tr.programs_by_channel[ch].append((tk, p))
        for tk, ch, cc, val in raw_cc:
            if ch == tr.channel:
                tr.cc[cc].append((tk, val))
        tr.bend = [(tk, val) for tk, ch, val in raw_bend if ch == tr.channel]

        for key, q in stack.items():
            for n in q:
                tr.notes.append(Note(
                    start=n[0], end=n[0] + ppq // 4, key=n[1], velocity=n[2],
                    pan=n[4], fine_pitch=_bend_to_fine_pitch(n[5]), channel=n[6],
                ))

        tr.notes.sort(key=lambda n: (n.start, n.key))
        tr.programs.sort()

    # Meta-only helper tracks (conductor track, copyright track...) would become
    # empty channels and shift every iid by one - drop them.
    tracks = [t for t in tracks if t.notes]
    length = max((tr.last_tick for tr in tracks), default=0)
    return MidiSong(path=path, ppq=ppq, bpm=bpm, time_sig=time_sig,
                    title=title, tracks=tracks, length_ticks=length, tempos=tmap,
                    markers=markers, time_sigs=sigs)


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
