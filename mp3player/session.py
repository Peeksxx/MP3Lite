from __future__ import annotations

import os
import struct
import time
import zlib
from dataclasses import dataclass

MAGIC = b"MP3H"
VERSION = 1
RECORD_SIZE = 64

_HEAD = struct.Struct("<4sHH16sdddQ")
_CRC = struct.Struct("<I")
assert _HEAD.size + _CRC.size <= RECORD_SIZE

FLAG_PLAYING = 1 << 0
FLAG_CLEAN = 1 << 1


@dataclass(frozen=True, slots=True)
class Snapshot:
    track_id: str
    position: float
    duration: float
    wall_clock: float
    playing: bool
    clean: bool
    sequence: int

    @property
    def age(self) -> float:
        return max(0.0, time.time() - self.wall_clock)


class Heartbeat:
    def __init__(self, path) -> None:
        self.path = os.fspath(path)
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
        self._fd = os.open(self.path, flags, 0o644)
        if os.fstat(self._fd).st_size != RECORD_SIZE:
            os.ftruncate(self._fd, RECORD_SIZE)
        self._seq = 0

    def write(
        self,
        track_id: str,
        position: float,
        duration: float,
        *,
        playing: bool,
        clean: bool = False,
    ) -> None:
        flags = (FLAG_PLAYING if playing else 0) | (FLAG_CLEAN if clean else 0)
        self._seq += 1
        head = _HEAD.pack(
            MAGIC,
            VERSION,
            flags,
            track_id.encode("ascii", "ignore")[:16].ljust(16, b"\0"),
            float(position),
            float(duration),
            time.time(),
            self._seq,
        )
        record = head + _CRC.pack(zlib.crc32(head) & 0xFFFFFFFF)
        record = record.ljust(RECORD_SIZE, b"\0")
        try:
            if hasattr(os, "pwrite"):
                os.pwrite(self._fd, record, 0)
            else:
                os.lseek(self._fd, 0, os.SEEK_SET)
                os.write(self._fd, record)
        except OSError:
            pass

    def read(self) -> Snapshot | None:
        try:
            if hasattr(os, "pread"):
                raw = os.pread(self._fd, RECORD_SIZE, 0)
            else:
                os.lseek(self._fd, 0, os.SEEK_SET)
                raw = os.read(self._fd, RECORD_SIZE)
        except OSError:
            return None
        if len(raw) < _HEAD.size + _CRC.size:
            return None
        head, crc = raw[: _HEAD.size], raw[_HEAD.size : _HEAD.size + _CRC.size]
        if (zlib.crc32(head) & 0xFFFFFFFF) != _CRC.unpack(crc)[0]:
            return None
        magic, version, flags, tid, pos, dur, wall, seq = _HEAD.unpack(head)
        if magic != MAGIC or version != VERSION:
            return None
        track_id = tid.rstrip(b"\0").decode("ascii", "ignore")
        if not track_id:
            return None
        self._seq = max(self._seq, seq)
        return Snapshot(
            track_id=track_id,
            position=pos,
            duration=dur,
            wall_clock=wall,
            playing=bool(flags & FLAG_PLAYING),
            clean=bool(flags & FLAG_CLEAN),
            sequence=seq,
        )

    def close(self) -> None:
        try:
            os.close(self._fd)
        except OSError:
            pass


def recover_position(
    snap: Snapshot,
    duration: float,
    *,
    max_drift: float,
    rewind: float,
) -> float:
    pos = snap.position
    if not snap.clean:
        if snap.playing:
            pos += min(snap.age, max_drift)
        pos = max(0.0, pos - rewind)
    limit = duration or snap.duration
    if limit > 0:
        pos = 0.0 if pos >= limit - 1.0 else min(pos, limit)
    return pos
