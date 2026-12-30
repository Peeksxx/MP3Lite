from __future__ import annotations

import array
import importlib
import os
import queue
import re
import sys
import threading
import time
import types
import warnings
from collections import OrderedDict, deque
from dataclasses import dataclass

from .base import Backend, BackendError

EXTENSIONS = frozenset({".mp3", ".flac", ".wav", ".ogg", ".oga"})
BUFFER_MS = 160
READ_FRAMES = 16384
INDEX_EVERY = 64
INDEX_CHUNK = 1 << 20
FRAME_LOOK = 4096
QUICK_SEEK = 20.0
SETTLE_CALLS = 12
BLEND_STEPS = 32
METER_HZ = 100
METER_SPAN = 0.05
_GAINS = tuple((k + 0.5) / BLEND_STEPS for k in range(BLEND_STEPS))


def _load_audioop():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        return importlib.import_module("audioop")


def _load_miniaudio():
    # miniaudio imports numpy if it is installed, and Python's web and e-mail packages for an
    # internet radio client. The player uses neither, and together they cost megabytes.
    stand_ins = {"numpy": None}
    stand_ins.update((name, types.ModuleType(name)) for name in ("urllib.request", "html"))
    added = [name for name in stand_ins if name not in sys.modules]
    for name in added:
        sys.modules[name] = stand_ins[name]
    try:
        return importlib.import_module("miniaudio")
    except Exception:
        sys.modules.pop("miniaudio", None)
    finally:
        for name in added:
            sys.modules.pop(name, None)
    return importlib.import_module("miniaudio")


_KBPS_V1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0)
_KBPS_V2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0)
_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


@dataclass(slots=True)
class Mp3Part:
    """A stretch of frames of one kind. Nearly every file is a single one."""

    frame: int
    offset: int
    rate: int
    samples: int
    end: int = 0
    # Where it starts, in samples of the whole file's rate.
    start: int = 0


@dataclass(frozen=True, slots=True)
class Mp3Index:
    rate: int
    frames: int
    offsets: array.array
    parts: tuple[Mp3Part, ...]
    declared: int = 0

    @property
    def duration(self) -> float:
        last = self.parts[-1]
        return last.start / self.rate + (self.frames - last.frame) * last.samples / last.rate

    @property
    def joined(self) -> bool:
        """Several MP3s in one file: the header at the top only counts the first."""
        return len(self.parts) > 1 or 0 < self.declared < self.frames - 16

    def find(self, path: str, sample: int) -> tuple[int, int, int]:
        """Where to start decoding to get to a place: the part, the byte, and how many samples to
        leave out. Frames lean on the ones before them, so it starts at least two early."""
        n = len(self.parts) - 1
        while n and self.parts[n].start > sample:
            n -= 1
        part = self.parts[n]
        wanted = part.frame + (sample - part.start) * part.rate // self.rate // part.samples - 2
        i = min(wanted // INDEX_EVERY, len(self.offsets) - 1)
        if i * INDEX_EVERY > part.frame:
            with open(path, "rb") as fh:
                fh.seek(self.offsets[i])
                if _has_info(fh.read(52)):
                    # The header of a part in a joined file. Starting on it would play that only.
                    i -= 1
        if i * INDEX_EVERY <= part.frame:
            return n, part.offset, sample - part.start
        before = (i * INDEX_EVERY - part.frame) * part.samples * self.rate // part.rate
        return n, self.offsets[i], sample - part.start - before


def _has_info(frame: bytes) -> bool:
    return b"Xing" in frame or b"Info" in frame


# How a layer III frame starts, in MPEG 2.5, 2 and 1.
_SYNC = re.compile(rb"\xff[\xe2\xe3\xf2\xf3\xfa\xfb]")
_tables: dict[tuple[int, int], tuple[int, int, list[int]]] = {}


def _frame_table(b1: int, b2: int) -> tuple[int, int, list[int]] | None:
    """For a layer III header: its rate, samples per frame, and frame length by third byte."""
    version, rate = (b1 >> 3) & 3, (b2 >> 2) & 3
    if (b1 & 0xE0) != 0xE0 or version == 1 or (b1 >> 1) & 3 != 1 or rate == 3 or b2 >> 4 in (0, 15):
        return None
    table = _tables.get((version, rate))
    if table is None:
        hz = _RATES[version][rate]
        kbps, scale, samples = (_KBPS_V1, 144000, 1152) if version == 3 else (_KBPS_V2, 72000, 576)
        lengths = [0] * 256
        for bits in range(1, 15):
            for low in range(4):
                lengths[bits << 4 | rate << 2 | low] = scale * kbps[bits] // hz + (low >> 1)
        table = _tables[version, rate] = (hz, samples, lengths)
    return table


def _id3_length(head: bytes) -> int:
    if head[:3] != b"ID3" or len(head) < 10 or max(head[6:10]) > 0x7F:
        return 0
    size = head[6] << 21 | head[7] << 14 | head[8] << 7 | head[9]
    return 10 + size + (10 if head[5] & 0x10 else 0)


def _is_frame(buf: bytes, i: int, kind: int, lengths: list[int]) -> bool:
    """Cover art is full of bytes that look like a header, so another frame has to follow."""
    b1, b2 = buf[i + 1], buf[i + 2]
    table = _frame_table(b1, b2) if buf[i] == 0xFF else None
    if table is None or (kind and (b1 | 1 != kind or not lengths[b2])):
        return False
    end = i + table[2][b2]
    after = buf[end : end + 3]
    if len(after) < 3 or after in (b"ID3", b"TAG", b"APE"):
        return end <= len(buf)
    return after[0] == 0xFF and after[1] | 1 == b1 | 1 and table[2][after[2]] > 0


def _other_part(buf: bytes, i: int) -> tuple[int, list[int]] | None:
    """A part with another sample rate, in a joined file. Two frames in a row have to agree."""
    if not _is_frame(buf, i, 0, []):
        return None
    kind, table = buf[i + 1] | 1, _frame_table(buf[i + 1], buf[i + 2])
    after = i + table[2][buf[i + 2]]
    if after + 4 > len(buf) or not _is_frame(buf, after, kind, table[2]):
        return None
    return kind, table[2]


def index_mp3(path: str) -> Mp3Index | None:
    try:
        fh = open(path, "rb")
    except OSError:
        return None
    with fh:
        buf, base, pos = fh.read(INDEX_CHUNK), 0, 0
        last = len(buf) < INDEX_CHUNK
        offsets = array.array("Q")
        parts: list[Mp3Part] = []
        lengths: list[int] = []
        frames = declared = kind = 0
        mono = on_frame = False
        while True:
            i = pos - base
            if not last and i + FRAME_LOOK > len(buf):
                fh.seek(pos)
                buf, base, i = fh.read(INDEX_CHUNK), pos, 0
                last = len(buf) < INDEX_CHUNK
            stop = len(buf) - (4 if last else FRAME_LOOK)
            if i > stop:
                break
            if on_frame:
                while (
                    i <= stop and buf[i] == 0xFF and buf[i + 1] | 1 == kind
                    and (buf[i + 3] >= 0xC0) is mono
                ):
                    length = lengths[buf[i + 2]]
                    if not length:
                        break
                    if frames % INDEX_EVERY == 0:
                        offsets.append(base + i)
                    frames += 1
                    i += length
                pos = parts[-1].end = base + i
                if i > stop:
                    if last and i > len(buf):
                        frames -= 1
                    continue
                on_frame = False

            # Not on a frame of this part: step over tags, then look for the next real one.
            skip = _id3_length(buf[i : i + 10])
            if skip:
                pos += skip
                continue
            other = None
            if _is_frame(buf, i, kind, lengths):
                on_frame = True
                if not kind or (buf[i + 3] >= 0xC0) is not mono:
                    other = buf[i + 1] | 1, _frame_table(buf[i + 1], buf[i + 2])[2]
                    after = i + other[1][buf[i + 2]]
                    if kind and (buf[after + 3 : after + 4] >= b"\xc0") is mono:
                        # Only this one frame says so: its header is damaged.
                        if frames % INDEX_EVERY == 0:
                            offsets.append(pos)
                        frames += 1
                        pos = base + after
                        other = None
            elif kind:
                other = _other_part(buf, i)
            if other is not None:
                on_frame = True
                kind, lengths = other
                mono = buf[i + 3] >= 0xC0
                rate, samples, _ = _frame_table(buf[i + 1], buf[i + 2])
                info = buf[i + 4 : i + 52]
                if _has_info(info) or b"VBRI" in info:
                    at = max(info.find(b"Xing"), info.find(b"Info"))
                    if not parts and at >= 0 and info[at + 7] & 1:
                        declared = int.from_bytes(info[at + 8 : at + 12], "big")
                    pos += lengths[buf[i + 2]]
                parts.append(Mp3Part(frames, pos, rate, samples))
            if on_frame:
                continue
            sync = _SYNC.search(buf, i + 1)
            pos = base + (sync.start() if sync else max(i + 1, len(buf) - 1))
    if frames < 2:
        return None
    # The sound card runs at the best rate that a good share of the file has.
    ends = [part.frame for part in parts[1:]] + [frames]
    spans = [(end - part.frame) * part.samples / part.rate for part, end in zip(parts, ends)]
    rate = max(part.rate for part, span in zip(parts, spans) if span * 10 >= max(spans))
    for part, after in zip(parts, parts[1:]):
        after.start = part.start + (after.frame - part.frame) * part.samples * rate // part.rate
    parts[-1].end = 0
    return Mp3Index(rate, frames, offsets, tuple(parts), declared)


class _FileSource:
    ffi_handle = None
    error_in_readcallback = None

    def __init__(self, path: str, base: int = 0, end: int = 0) -> None:
        self.base = base
        self.end = end
        self.fh = open(path, "rb")
        if base:
            self.fh.seek(base)

    def read(self, num_bytes: int) -> bytes:
        if self.end:
            num_bytes = max(0, min(num_bytes, self.end - self.fh.tell()))
        return self.fh.read(num_bytes)

    def seek(self, offset: int, origin) -> bool:
        whence = int(getattr(origin, "value", origin))
        if whence == 0:
            self.fh.seek(self.base + offset)
        elif whence == 1:
            self.fh.seek(offset, 1)
        elif self.end:
            self.fh.seek(self.end + offset)
        else:
            self.fh.seek(offset, 2)
        return True

    def close(self) -> None:
        self.fh.close()


class _Mp3Stream:
    """An MP3 from a place in its index onwards. A decoder that runs into a part of another kind,
    in a joined file, turns it into noise, so each part gets a decoder of its own."""

    def __init__(self, ma, path: str, idx: Mp3Index, sample: int) -> None:
        self.ma, self.path, self.idx = ma, path, idx
        self.part, offset, skip = idx.find(path, sample)
        self._open(offset)
        try:
            while skip > 0:
                got = len(self.send(min(skip, READ_FRAMES))) // 2
                if got <= 0:
                    break  # Right at the end: nothing is left, and the track is over.
                skip -= got
        except Exception:
            self.close()
            raise

    def _open(self, offset: int) -> None:
        self.source = _FileSource(self.path, offset, self.idx.parts[self.part].end)
        try:
            self.gen = self.ma.stream_any(
                self.source, self.ma.FileFormat.MP3, self.ma.SampleFormat.SIGNED16, 2, self.idx.rate, 4096
            )
        except Exception:
            self.source.close()
            raise

    @property
    def error_in_readcallback(self):
        return self.source.error_in_readcallback

    def send(self, frames: int):
        while True:
            try:
                block = self.gen.send(frames)
            except StopIteration:
                block = b""
            if len(block) or self.error_in_readcallback or self.part + 1 >= len(self.idx.parts):
                return block
            self.close()
            self.part += 1
            self._open(self.idx.parts[self.part].offset)

    def close(self) -> None:
        self.gen.close()
        self.source.close()


def _uneven_ogg(path: str) -> bool:
    """True if the times on the pages cannot be used to find a place in the file. That is so for
    a piece cut from a running broadcast, which counts from the start of the broadcast, and for
    several recordings in one file, which each count from their own start."""
    with open(path, "rb") as fh:
        fh.seek(max(0, os.fstat(fh.fileno()).st_size - (1 << 16)))
        tail = fh.read()
        last = tail.rfind(b"OggS")
        fh.seek(0)
        longest = 0
        while True:
            head = fh.read(27)
            if len(head) < 27 or head[:4] != b"OggS" or last < 0 or tail[last + 14 : last + 18] != head[14:18]:
                return True
            lacing = fh.read(head[26])
            reached = int.from_bytes(head[6:14], "little", signed=True)
            if reached > 0:
                packets = sum(1 for n in lacing if n < 255)
                return reached > packets * longest // 2
            body = fh.read(sum(lacing))
            if body[:7] == b"\x01vorbis" and len(body) > 28:
                longest = 1 << (body[28] >> 4)


def _ascii_name(path: str) -> str:
    """This decoder opens files by their plain name only. Windows keeps a short one for most."""
    if path.isascii() or sys.platform != "win32":
        return path
    import ctypes

    short = ctypes.create_unicode_buffer(1024)
    if ctypes.windll.kernel32.GetShortPathNameW(path, short, len(short)) and short.value.isascii():
        return short.value
    raise ValueError("no plain name")


class _OggStream:
    """A Vorbis decoder that jumps straight to a page. The usual one has to decode everything
    before the target first, which takes seconds in a long file."""

    error_in_readcallback = None

    def __init__(self, ma, aop, path: str, frame: int, rate: int) -> None:
        path = _ascii_name(path)
        info = ma.vorbis_get_file_info(path)
        if info.nchannels not in (1, 2) or info.sample_rate != rate or _uneven_ogg(path):
            raise ValueError("not a plain mono or stereo stream")
        self.aop = aop
        self.mono = info.nchannels == 1
        self.rate = rate
        self.left = info.num_frames - frame
        self.gen = ma.vorbis_stream_file(path, frame)
        self.buf = bytearray(next(self.gen))

    def send(self, frames: int) -> bytes:
        want = frames * (2 if self.mono else 4)
        while len(self.buf) < want:
            block = next(self.gen, None)
            if block is None:
                break
            self.buf += block.tobytes()
        data = bytes(self.buf[:want])
        del self.buf[:want]
        if not data:
            # This decoder reports a read error as the end of the file.
            if self.left > self.rate:
                raise OSError("the file ended early")
            raise StopIteration
        self.left -= len(data) // (2 if self.mono else 4)
        return self.aop.tostereo(data, 2, 1, 1) if self.mono else data

    def close(self) -> None:
        self.gen.close()


class _Feed:
    def __init__(self, gen, source, start: int, rate: int, speed: float, aop) -> None:
        self.gen = gen
        self.source = source
        self.aop = aop
        self.rate = rate
        self.speed = speed
        self.start = start
        self.overlap = max(BLEND_STEPS, int(rate * 0.008) // BLEND_STEPS * BLEND_STEPS)
        self.buf = bytearray()
        self.buf_start = start
        self.pos = float(start)
        self.prev: int | None = None
        self.prev_len = 0
        self.out = bytearray()
        self.handed = float(start)
        self.eof = False
        self.done = False
        self.failed = False

    def _shape(self) -> tuple[int, int]:
        t = min(1.0, max(0.0, (self.speed - 0.5) / 1.5))
        return int(self.rate * (0.090 - 0.050 * t)), int(self.rate * (0.010 - 0.0025 * t))

    def close(self) -> None:
        try:
            self.gen.close()
        except Exception:
            pass
        try:
            self.source.close()
        except Exception:
            pass

    def _pull(self, frames: int) -> bytes:
        parts = []
        while frames > 0 and not self.eof:
            try:
                block = self.gen.send(min(frames, READ_FRAMES))
            except StopIteration:
                block = b""
            except Exception:
                self.failed = True
                block = b""
            if not block:
                # A drive that went away also looks like the end of the file from here.
                self.eof = True
                if self.source.error_in_readcallback is not None:
                    self.failed = True
                break
            data = bytes(block)
            parts.append(data)
            frames -= len(data) // 4
        return parts[0] if len(parts) == 1 else b"".join(parts)

    def read(self, frames: int) -> bytes:
        if self.speed == 1.0 and self.prev is None and not self.out:
            data = self._pull(frames)
            if not data:
                self.done = True
            self._passed(data)
            self.handed = self.pos
            return data
        want = frames * 4
        while len(self.out) < want and not self.done:
            if self.speed != 1.0:
                self._piece()
            elif self.prev is not None:
                self._rejoin()
            else:
                data = self._pull(frames - len(self.out) // 4)
                self.out += data
                self._passed(data)
                self.done = not data
        data = bytes(self.out[:want])
        del self.out[:want]
        self.handed += len(data) // 4 * self.speed
        if not data and self.eof:
            self.done = True
        return data

    def _passed(self, data: bytes) -> None:
        self.buf_start += len(data) // 4
        self.pos = float(self.buf_start)

    def _raw(self, frame: int, count: int) -> bytes:
        i = (frame - self.buf_start) * 4
        return bytes(self.buf[i : i + count * 4])

    def _end(self) -> int:
        return self.buf_start + len(self.buf) // 4

    def _ensure(self, frame: int) -> None:
        while self._end() < frame and not self.eof:
            self.buf += self._pull(max(frame - self._end(), 4096))

    def _rejoin(self) -> None:
        natural = self.prev + self.prev_len
        i = max(0, (natural - self.buf_start) * 4)
        self.out += self.buf[i:]
        self.buf_start = self._end()
        self.buf = bytearray()
        self.pos = float(self.buf_start)
        self.prev = None
        if self.eof:
            self.done = True

    def _piece(self) -> None:
        size, radius = self._shape()
        ov = self.overlap
        target = int(self.pos)
        if self.prev is None:
            self._ensure(target + size)
            piece = self._raw(target, size)
            self.out += piece
            if len(piece) < size * 4:
                self.done = True
                return
            self.prev = target
        else:
            natural = self.prev + self.prev_len
            self._ensure(max(natural + ov, target + radius + size))
            end = self._end()
            if end - target < size or end - natural < ov:
                self.out += self._raw(natural, max(0, end - natural))
                self.done = True
                return
            best = self._search(natural, target, radius, end - size)
            self.out += self._blend(self._raw(natural, ov), self._raw(best, ov))
            self.out += self._raw(best + ov, size - ov)
            self.prev = best
        self.prev_len = size
        self.pos += self.speed * size
        keep = min(self.prev + size, int(self.pos) - radius)
        if keep - self.buf_start > 16384:
            del self.buf[: (keep - self.buf_start) * 4]
            self.buf_start = keep

    def _search(self, natural: int, target: int, radius: int, last: int) -> int:
        ov, aop = self.overlap, self.aop
        lo = max(target - radius, self.buf_start)
        hi = min(target + radius, last)
        if hi <= lo:
            return max(self.buf_start, min(target, last))
        try:
            want = aop.tomono(self._raw(natural, ov), 2, 0.5, 0.5)
            if aop.rms(want, 2) == 0:
                return max(lo, min(target, hi))
            area = aop.tomono(self._raw(lo, hi - lo + ov), 2, 0.5, 0.5)
            a, b = array.array("h"), array.array("h")
            a.frombytes(area)
            b.frombytes(want)
            coarse = _best_match(aop, a[::8].tobytes(), b[::8].tobytes(), 1) * 8
            f_lo = max(0, coarse - 8)
            f_hi = min(hi - lo, coarse + 8)
            fine = _best_match(aop, area[f_lo * 2 : (f_hi + ov) * 2], want, 1)
            return lo + f_lo + fine
        except Exception:
            return max(lo, min(target, hi))

    def _blend(self, fading: bytes, rising: bytes) -> bytes:
        mul, add = self.aop.mul, self.aop.add
        step = len(fading) // BLEND_STEPS
        return b"".join(
            add(mul(fading[i : i + step], 2, 1.0 - g), mul(rising[i : i + step], 2, g), 2)
            for i, g in zip(range(0, step * BLEND_STEPS, step), _GAINS)
        )


def _best_match(aop, area: bytes, want: bytes, step: int) -> int:
    size = len(want)
    factor, rms = aop.findfactor, aop.rms
    best, best_score = 0, float("-inf")
    for i in range(0, len(area) - size + 1, 2 * step):
        piece = area[i : i + size]
        energy = rms(piece, 2)
        if energy:
            score = factor(piece, want) / energy
            if score > best_score:
                best, best_score = i // 2, score
    return best


class _Control:
    def __init__(self) -> None:
        self._jobs: queue.SimpleQueue = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._run, name="audio-control", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            fn, box, done = job
            try:
                box.append((True, fn()))
            except BaseException as exc:
                box.append((False, exc))
            done.set()

    def call(self, fn):
        box: list = []
        done = threading.Event()
        self._jobs.put((fn, box, done))
        done.wait()
        ok, value = box[0]
        if ok:
            return value
        raise value

    def close(self) -> None:
        self._jobs.put(None)


class _Pump:
    __slots__ = ("send",)

    def __init__(self, fill) -> None:
        self.send = fill


def _probe(path: str) -> tuple[int, float]:
    try:
        from tinytag import TinyTag

        tag = TinyTag.get(path)
        return int(tag.samplerate or 0), float(tag.duration or 0.0)
    except Exception:
        return 0, 0.0


@dataclass(frozen=True, slots=True)
class _Media:
    path: str
    format: object
    rate: int
    duration: float
    index: Mp3Index | None


class NativeBackend(Backend):
    name = "builtin"
    supports_speed = True
    exact = True
    extensions = EXTENSIONS

    def __init__(self, *, null_output: bool = False) -> None:
        try:
            self._ma = _load_miniaudio()
            self._aop = _load_audioop()
        except Exception as exc:
            raise BackendError(f"built-in engine unavailable ({exc})") from exc
        ma = self._ma
        self._formats = {
            ".mp3": ma.FileFormat.MP3,
            ".flac": ma.FileFormat.FLAC,
            ".wav": ma.FileFormat.WAV,
            ".ogg": ma.FileFormat.VORBIS,
            ".oga": ma.FileFormat.VORBIS,
        }
        self._outputs = [ma.Backend.NULL] if null_output else None
        self._control = _Control()
        self._lock = threading.Lock()
        self._pump = _Pump(self._fill)
        self._device = None
        self._device_rate = 0
        self._media: _Media | None = None
        self._rate = 44100
        self._indexes: OrderedDict[tuple, Mp3Index | None] = OrderedDict()
        self._feed: _Feed | None = None
        self._feed_stamp: tuple | None = None
        self._held = 0
        self._playing = False
        self._gain = 1.0
        self._speed = 1.0
        self._t0 = 0.0
        self._out = 0
        self._calls = 0
        self._depth = 0.0
        self._audio_end: int | None = None
        self._marks: deque[tuple[int, float, float, int, tuple[int, ...]]] = deque(maxlen=32)
        try:
            self._open_device(44100)
        except BackendError:
            self._control.close()
            raise

    def _open_device(self, rate: int) -> None:
        if self._device is not None and self._device_rate == rate:
            return
        self._close_device()
        ma = self._ma
        try:
            self._device = self._control.call(
                lambda: ma.PlaybackDevice(
                    output_format=ma.SampleFormat.SIGNED16,
                    nchannels=2,
                    sample_rate=rate,
                    buffersize_msec=BUFFER_MS,
                    backends=self._outputs,
                    app_name="MP3Lite",
                )
            )
        except Exception as exc:
            self._device = None
            raise BackendError(f"no audio output device ({exc})") from exc
        self._device_rate = rate

    def _close_device(self) -> None:
        if self._device is not None:
            try:
                self._control.call(self._device.close)
            except Exception:
                pass
            self._device = None
            self._device_rate = 0

    def _stop_device(self) -> None:
        if self._device is not None and self._device.running:
            try:
                self._control.call(self._device.stop)
            except Exception:
                pass

    def _halt(self) -> None:
        # The device plays out what it already has before it stops, so the place is read after.
        self._stop_device()
        if self._playing:
            self._held = int(self._audible())
            if self._media.duration > 0:
                self._held = min(self._held, self._last_frame(self._media))
            self._playing = False

    @staticmethod
    def _last_frame(media: _Media) -> int:
        return max(0, int(media.duration * media.rate) - 1)

    def _drop_feed(self) -> None:
        with self._lock:
            feed, self._feed = self._feed, None
        if feed is not None:
            feed.close()

    def _fill(self, frames: int) -> bytes:
        with self._lock:
            feed = self._feed
            if feed is None or not self._playing:
                return b""
            self._follow_card(frames)
            before = feed.handed
            try:
                data = feed.read(frames)
            except Exception:
                feed.done = feed.failed = True
                data = b""
            got = len(data) // 4
            if got < frames and feed.done and self._audio_end is None:
                self._audio_end = self._out + got
            if got:
                self._marks.append((self._out, before, feed.handed, got, self._peaks(data)))
            self._out += frames
            if not data:
                return b""
            if self._gain != 1.0:
                data = self._aop.mul(data, 2, self._gain)
            return data

    def _follow_card(self, frames: int) -> None:
        """Keep our clock on the sound card's. The card always asks with about the same amount
        still queued, so a change in that is the two clocks drifting apart."""
        now = time.monotonic()
        queued = self._out - (now - self._t0) * self._rate
        if queued < -frames:
            # It ran dry, after sleep or a long stall: start the clock again from here.
            self._t0, self._calls, self._depth = now - self._out / self._rate, 0, 0.0
            return
        self._calls += 1
        if self._calls > SETTLE_CALLS:
            self._t0 += (self._depth - queued) * 0.05 / self._rate
        elif self._calls > 4:
            self._depth = max(self._depth, queued)

    def _peaks(self, data: bytes) -> tuple[int, ...]:
        step = max(1, self._rate // METER_HZ) * 4
        peak, view = self._aop.max, memoryview(data)
        return tuple(peak(view[i : i + step], 2) for i in range(0, len(data), step))

    def _played(self) -> float:
        return (time.monotonic() - self._t0) * self._rate

    def _audible(self) -> float:
        played = self._played()
        oldest = float(self._held)
        for start, media0, media1, got, _peaks in reversed(tuple(self._marks)):
            if start <= played:
                return media0 + (media1 - media0) * min(1.0, (played - start) / got)
            oldest = media0
        return oldest

    @staticmethod
    def _stamp(path: str) -> tuple | None:
        try:
            st = os.stat(path)
        except OSError:
            return None
        return path, st.st_size, st.st_mtime_ns

    def _mp3_index(self, path: str) -> Mp3Index | None:
        key = self._stamp(path)
        if key is None:
            return None
        if key in self._indexes:
            self._indexes.move_to_end(key)
            return self._indexes[key]
        idx = index_mp3(path)
        self._indexes[key] = idx
        while len(self._indexes) > 4:
            self._indexes.popitem(last=False)
        return idx

    def _open_feed(self, media: _Media, frame: int) -> _Feed:
        ma, idx, rate = self._ma, media.index, media.rate
        far = frame > QUICK_SEEK * rate
        self._feed_stamp = self._stamp(media.path)
        if idx is not None:
            # New cover art moves every frame. Unless the file was changed, this only looks it up.
            fresh = self._mp3_index(media.path)
            if fresh is not None and abs(fresh.duration - media.duration) > 0.5:
                raise BackendError("there is another file in its place now, press F5")
            if fresh is not None and fresh.rate == rate:
                idx = fresh
        if far and media.format is ma.FileFormat.VORBIS:
            try:
                ogg = _OggStream(ma, self._aop, media.path, frame, rate)
                return _Feed(ogg, ogg, frame, rate, self._speed, self._aop)
            except Exception:
                pass
        if idx is not None and (far or idx.joined or frame > (idx.duration - 0.25) * rate):
            mp3 = _Mp3Stream(ma, media.path, idx, frame)
            return _Feed(mp3, mp3, frame, rate, self._speed, self._aop)
        source = _FileSource(media.path)
        try:
            gen = ma.stream_any(
                source, media.format, ma.SampleFormat.SIGNED16, 2, rate, 4096, seek_frame=frame
            )
        except Exception:
            source.close()
            raise
        return _Feed(gen, source, frame, rate, self._speed, self._aop)

    def load(self, path: str) -> None:
        self._halt()
        self._drop_feed()
        ext = os.path.splitext(path)[1].lower()
        if ext not in self._formats:
            raise BackendError(f"the built-in engine cannot play {ext or 'this'} files")
        rate, duration, idx = 0, 0.0, None
        if ext == ".mp3":
            idx = self._mp3_index(path)
            if idx is not None:
                rate, duration = idx.rate, idx.duration
        if not rate:
            rate, duration = _probe(path)
        media = _Media(path, self._formats[ext], rate or 44100, duration, idx)
        feed = self._open_feed(media, 0)
        try:
            self._open_device(media.rate)
        except Exception:
            feed.close()
            raise
        with self._lock:
            self._media, self._rate, self._feed = media, media.rate, feed
            self._held = 0
            self._marks.clear()

    def play(self) -> None:
        if self._media is None or (self._playing and not self.ended):
            return
        if self._playing:
            self._halt()
            self._held = 0
            self._drop_feed()
        if self._feed is not None and self._stamp(self._media.path) not in (None, self._feed_stamp):
            self._drop_feed()  # The file was edited since it was opened.
        if self._feed is None:
            self._feed = self._open_feed(self._media, self._held)
        self._open_device(self._rate)
        with self._lock:
            self._out = self._calls = 0
            self._depth = 0.0
            self._audio_end = None
            self._marks.clear()
            self._t0 = time.monotonic()
            self._playing = True
        try:
            try:
                self._start_device()
            except Exception:
                self._device_rate = 0
                self._open_device(self._rate)
                self._t0 = time.monotonic()
                self._start_device()
        except Exception:
            self._playing = False
            raise

    def _start_device(self) -> None:
        device, pump = self._device, self._pump
        self._control.call(lambda: device.start(pump))

    def pause(self) -> None:
        # The file is opened again on the next play(), so pausing cannot fail and lose the place.
        if self._playing:
            self._halt()
            self._drop_feed()

    def stop(self) -> None:
        self.pause()

    def seek(self, seconds: float) -> None:
        media = self._media
        if media is None:
            return
        frame = max(0, int(seconds * media.rate))
        if media.duration > 0:
            frame = min(frame, self._last_frame(media))
        # Opened now, even while paused: a file that was cut off may not have this place.
        feed = self._open_feed(media, frame)
        if not self._playing:
            self._drop_feed()
            self._held, self._feed = frame, feed
            return
        with self._lock:
            old, self._feed = self._feed, feed
            self._held = frame
            self._audio_end = None
            # About half a second of the old audio is still queued. It keeps the meter moving,
            # and the clock waits on the new place until that is heard.
            for i, (start, _media0, _media1, got, peaks) in enumerate(self._marks):
                self._marks[i] = (start, frame, frame, got, peaks)
        if old is not None:
            old.close()

    def set_volume(self, level: float) -> None:
        self._gain = max(0.0, min(1.0, float(level)))

    def set_speed(self, rate: float) -> bool:
        rate = float(rate)
        with self._lock:
            self._speed = rate
            if self._feed is not None:
                self._feed.speed = rate
        return True

    def close(self) -> None:
        self._halt()
        self._drop_feed()
        self._close_device()
        self._control.close()

    @property
    def position(self) -> float:
        return (self._audible() if self._playing else self._held) / self._rate

    @property
    def duration(self) -> float:
        return self._media.duration if self._media is not None else 0.0

    @property
    def playing(self) -> bool:
        return self._playing and not self.ended

    @property
    def ended(self) -> bool:
        end = self._audio_end
        return self._playing and end is not None and self._played() >= end

    @property
    def failed(self) -> bool:
        feed = self._feed
        return feed is not None and feed.failed

    @property
    def level(self) -> float | None:
        if not self.playing:
            return 0.0
        step = max(1, self._rate // METER_HZ)
        played = self._played()
        since = played - METER_SPAN * self._rate
        loudest = 0
        for start, _media0, _media1, got, peaks in reversed(tuple(self._marks)):
            if start + got <= since:
                break
            if start > played:
                continue
            first = max(0, int((since - start) // step))
            last = min(len(peaks), int((played - start) // step) + 1)
            if first < last:
                loudest = max(loudest, max(peaks[first:last]))
        return loudest / 32768.0
