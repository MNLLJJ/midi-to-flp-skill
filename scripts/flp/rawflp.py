"""Minimal raw FLP event reader/writer helpers (no pyflp dependency)."""
from __future__ import annotations
import struct
from dataclasses import dataclass

def read_varint(buf, pos):
    val = 0
    shift = 0
    while True:
        b = buf[pos]; pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7

def write_varint(val):
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)

@dataclass
class Ev:
    id: int
    data: bytes
    def __bytes__(self):
        if self.id < 192:
            return bytes([self.id]) + self.data
        return bytes([self.id]) + write_varint(len(self.data)) + self.data
    def __len__(self):
        return len(bytes(self))

def parse_events(buf: bytes, expand: bool = True):
    assert buf[:4] == b'FLhd', buf[:4]
    hlen = struct.unpack('<I', buf[4:8])[0]
    fmt, nchan, ppq = struct.unpack('<HHH', buf[8:14])
    pos = 8 + hlen
    assert buf[pos:pos+4] == b'FLdt', buf[pos:pos+4]
    dlen = struct.unpack('<I', buf[pos+4:pos+8])[0]
    body = buf[pos+8:pos+8+dlen]
    evs = []
    i = 0
    while i < len(body):
        eid = body[i]; i += 1
        if eid < 64:
            data = body[i:i+1]; i += 1
        elif eid < 128:
            data = body[i:i+2]; i += 2
        elif eid < 192:
            data = body[i:i+4]; i += 4
        else:
            ln, i = read_varint(body, i)
            data = body[i:i+ln]; i += ln
        if expand and eid == 255:
            # FL 21+ container: [255][varint event id][varint length][data]
            rid, j = read_varint(data, 0)
            rln, j = read_varint(data, j)
            evs.append(Ev(rid, data[j:j+rln]))
        else:
            evs.append(Ev(eid, data))
    return dict(format=fmt, nchan=nchan, ppq=ppq, events=evs, header_len=hlen, data_len=dlen)

def build_flp(events, fmt=0, nchan=1, ppq=96):
    body = b''.join(bytes(e) for e in events)
    hdr = b'FLhd' + struct.pack('<IHHH', 6, fmt, nchan, ppq)
    return hdr + b'FLdt' + struct.pack('<I', len(body)) + body
