from __future__ import annotations

import hashlib
import os
import queue
import re
import stat
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from .config import AUDIO_EXTENSIONS
from .store import Lookup, Store

try:
    from tinytag import TinyTag as _TinyTag
except Exception:
    _TinyTag = None
try:
    from mutagen import File as _MutagenFile
except Exception:
    _MutagenFile = None


@dataclass(slots=True)
class Track:
    id: str
    path: str
    title: str
    artist: str
    album: str
    duration: float

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    @property
    def display(self) -> str:
        return self.title or os.path.splitext(self.name)[0]

    @property
    def subtitle(self) -> str:
        bits = [b for b in (self.artist, self.album) if b]
        return " · ".join(bits)


def track_id(path: str | Path, size: int) -> str:
    """Name and size, so that a file keeps its place when it is moved."""
    return _digest(f"{os.path.basename(os.fspath(path)).casefold()}|{size}")


def _digest(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:16]


def _probe(path: str | Path) -> tuple[str, str, str, float] | None:
    """Title, artist, album and length, or None if the file could not be read at all."""
    if _TinyTag is not None:
        try:
            tag = _TinyTag.get(os.fspath(path))
            return (
                str(tag.title or "").strip(),
                str(tag.artist or "").strip(),
                str(tag.album or "").strip(),
                float(tag.duration or 0.0),
            )
        except OSError:
            return None
        except Exception:
            pass
    if _MutagenFile is None:
        return "", "", "", 0.0
    try:
        meta = _MutagenFile(path, easy=True)
    except Exception:
        return "", "", "", 0.0
    if meta is None:
        return "", "", "", 0.0

    def first(field: str) -> str:
        try:
            value = (meta.tags or {}).get(field)
        except Exception:
            return ""
        if not value:
            return ""
        return str(value[0]).strip() if isinstance(value, list) else str(value).strip()

    duration = 0.0
    info = getattr(meta, "info", None)
    if info is not None:
        duration = float(getattr(info, "length", 0.0) or 0.0)
    return first("title"), first("artist"), first("album"), duration


_DIGITS = re.compile(r"\d+")


def _number(match: re.Match) -> str:
    digits = str(int(match[0]))
    return f"\x01{chr(len(digits))}{digits}"


def natural_key(path: str) -> str:
    """Sorts 2 before 10, and a folder before others that start with its name."""
    return _DIGITS.sub(_number, path.replace(os.sep, "\0").casefold())


def _link_target(entry: os.DirEntry) -> str | None:
    """Where a junction leads, or None for an ordinary folder. Cloud folders look like links too,
    but lead to themselves."""
    if sys.platform != "win32":
        return None
    if not entry.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return None
    real = os.path.normcase(os.path.realpath(entry.path))
    return None if real == os.path.normcase(entry.path) else real


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _walk(root: str, extensions: frozenset[str], cancelled: Callable[[], bool],
          problems: list[OSError]) -> Iterator[tuple[str, int]]:
    top = os.path.normcase(os.path.realpath(root))
    followed: set[str] = set()
    stack = [root]
    while stack and not cancelled():
        folder = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name.startswith("."):
                                continue
                            target = _link_target(entry)
                            if target is not None:
                                if target in followed or _inside(top, target) or _inside(target, top):
                                    continue
                                followed.add(target)
                            stack.append(entry.path)
                        elif (
                            os.path.splitext(entry.name)[1].lower() in extensions
                            and not entry.name.startswith("._")
                        ):
                            yield entry.path, entry.stat().st_size
                    except OSError as exc:
                        problems.append(exc)
        except OSError as exc:
            if folder == root:
                raise
            problems.append(exc)


def _wanted(extensions: frozenset[str] | None) -> frozenset[str]:
    return AUDIO_EXTENSIONS if extensions is None else AUDIO_EXTENSIONS & extensions


def _files(root: Path, extensions: frozenset[str] | None, cancelled: Callable[[], bool] = lambda: False,
           problems: list[OSError] | None = None) -> list[tuple[str, int]]:
    wanted = _wanted(extensions)
    if root.is_file():
        return [(str(root), root.stat().st_size)] if root.suffix.lower() in wanted else []
    found = _walk(str(root), wanted, cancelled, [] if problems is None else problems)
    return sorted(found, key=lambda item: natural_key(item[0]))


# More than this is not cover art.
_LARGEST_TAG = 16 << 20


# Identity, path, title, artist, album and length. Then, if they apply: the identity this file would
# have if no other had the same name and size, the identity it had before its tags were edited, and
# the one it is a copy of.
Row = tuple[str, str, str, str, str, float, "str | None", "str | None", "str | None"]


def same_length(a: float, b: float) -> bool:
    """Edited tags leave the length alone, or change an estimate of it a little."""
    return a <= 0 or b <= 0 or abs(a - b) <= 0.5


def _same_sound(a: str, b: str) -> bool:
    """Whether two files hold the same recording, whatever their tags say: a few pieces of the
    smaller one have to turn up in the other, no further away than the tags can have moved them."""
    try:
        with open(a, "rb") as one, open(b, "rb") as two:
            size, other = os.fstat(one.fileno()).st_size, os.fstat(two.fileno()).st_size
            if size > other:
                one, two, size, other = two, one, other, size
            moved, told = other - size, False
            if moved > _LARGEST_TAG:
                return False
            for tenths in (5, 6, 7, 8):
                one.seek(size * tenths // 10)
                piece = one.read(256)
                if len(set(piece)) < 16:
                    continue  # Silence sounds the same everywhere.
                told = True
                two.seek(size * tenths // 10)
                left, tail = moved + len(piece), b""
                while left > 0:
                    block = two.read(min(left, 1 << 20))
                    if not block:
                        break
                    if piece in tail + block:
                        return True
                    left, tail = left - len(block), block[-len(piece):]
            return not told
    except OSError:
        return True


def _likeness(old: str, new: str) -> tuple[int, bool, int]:
    """How well a new path fits an old one: names in common from the end, then the same numbers
    where they part, then names in common anywhere."""
    a, b = old.casefold().split(os.sep), new.casefold().split(os.sep)
    same = 0
    while same < min(len(a), len(b)) and a[-1 - same] == b[-1 - same]:
        same += 1
    numbers = [_DIGITS.findall(parts[-1 - same]) if same < len(parts) else [] for parts in (a, b)]
    return same, numbers[0] == numbers[1], len(set(a) & set(b))


class _Catalog:
    """Matches files on disk to what is already known, so that a place survives a file being
    moved, copied, renamed folders and edited tags. Files with the same name and size as another
    are twins: all of them are looked at to find the one that was moved or copied."""

    def __init__(self, lookup: Lookup, tracks: Iterable[Track] = (),
                 files: list[tuple[str, int]] | None = None) -> None:
        self.lookup = lookup
        self.tracks = {t.path: t for t in tracks}
        self.files = files or []
        self.by_name: dict[str, list[str]] | None = None
        self.seen: set[str] = set()
        self.words: dict[str, str] = {}
        self.drives: dict[str, bool] = {}
        self.read: dict[str, tuple] = {}
        # Edited files, by the identity they had before, under the one they have now.
        self.edited: dict[str, list[tuple]] = {}
        self.renamed: set[str] = set()
        self.matched: set[str] = set()
        # Before 3.3.0 twins shared one place. It belongs to all of them, whatever they hold.
        self.shared: set[str] = set()

    def match(self, path: str, size: int) -> tuple[Track, Row | None]:
        """The track for a file, and the row to save if anything about it is new."""
        plain = track_id(path, size)
        self.matched.add(path)
        track = self.tracks.get(path)
        if track is not None and track.id == plain and track.title and not self._moved_on(
            (track.title, track.artist, track.album), plain, path
        ):
            self.seen.add(plain)
            return track, None
        try:
            path.encode("utf-8")
        except UnicodeEncodeError:
            return self._new(self._free(plain, path, size), plain, path, _probe(path))[0], None

        here = [row for row in self.lookup.by_path(path) if row[0] not in self.seen]
        for row in sorted(here, key=lambda r: r[6] is None):
            if plain in (row[0], row[6]) and not (row[2] and self._moved_on(row[2:5], plain, path)):
                return self._known(row, plain, path, tidy=len(here) > 1)

        # The very same name and size as a file that has gone from where it was: it has moved here.
        twins = [row for row in self.lookup.twins(plain) if row[0] not in self.renamed]
        twins += self.edited.get(plain, [])
        rivals = self._newcomers(plain, path) if twins else []
        tags = _probe(path) if len(twins) > 1 or rivals else None
        best, moved, gone = None, None, 0
        states = [(row, self._gone(row, plain, path)) for row in twins]
        for row, left in states:
            if not row[2]:
                self.shared.add(plain)
            if left == 1:
                tags = tags or _probe(path)
            words = tags is not None and self._words(path, tags) == row[2:5]
            if row[2] and not words:
                claims = 0
                if tags is not None:
                    claims = sum(self._words(r) == row[2:5] for r in rivals if r not in self.matched)
                if claims and claims >= sum(t[2:5] == row[2:5] and away > 0 for t, away in states):
                    continue  # Another of the new files says that it is this one.
                if left == 1:
                    left = 0  # So it was edited where it is, and this only looks the same.
            fit = (words, left, *_likeness(row[1].lstrip("?"), path), row[7] or 0.0)
            if best is None or fit > best[0]:
                best = fit, row
            if left == 2 and (moved is None or fit > moved[0]):
                moved = fit, row
        if moved is not None and not best[0][1] and plain not in self.shared and not _same_sound(best[1][1], path):
            best = moved  # The other is still there with another recording, so this is no copy of it.
        if best is not None:
            gone, best = best[0][1], best[1]
        if gone:
            return self._known(best, plain, path)

        # Something else was here: the same file before its tags were edited, or another one.
        tags = tags or _probe(path)
        if here:
            if tags is None:
                return self._known(here[0], here[0][6] or here[0][0], path)
            if same_length(here[0][5], tags[3]) and not self._replaced(here[0], path):
                track, row = self._new(self._free(plain, path, size), plain, path, tags, was=here[0][0])
                self.renamed.add(here[0][0])
                before = self.edited.setdefault(here[0][6] or here[0][0], [])
                before.append((*row[:6], None, here[0][7]))
                return track, row

        copied = best is not None and (
            tags is None
            or same_length(best[5], tags[3]) and (plain in self.shared or _same_sound(best[1], path))
        )
        return self._new(
            self._free(plain, path, size), plain, path, tags, copy_of=best[0] if copied else None
        )

    def _free(self, plain: str, path: str, size: int) -> str:
        """An identity that no other file has."""
        tid, n = plain, 0
        while tid in self.seen or self.lookup.has(tid):
            tid, n = _digest(f"{path}|{size}|{n}"), n + 1
        return tid

    def _gone(self, row: tuple, plain: str, path: str) -> int:
        """0 if the file a row stands for is still where it was, 2 if it has left or has turned up
        at `path`, and 1 if it probably has: something else is there now."""
        old = row[1]
        if row[0] in self.seen:
            return 0
        if not old or old[0] == "?":
            return 2
        # Asking for files on a missing network drive takes seconds each time, so ask once.
        drive = os.path.splitdrive(old)[0]
        if drive not in self.drives:
            self.drives[drive] = os.path.exists(drive + os.sep)
        if not self.drives[drive]:
            return 2
        try:
            if os.path.samefile(old, path):
                return 2
            if track_id(old, os.path.getsize(old)) == plain:
                # Or that one only has the same name and size, and this one says that it is the old one.
                swapped = row[2] and self._words(path) == row[2:5] != self._words(old)
                return 2 if swapped else 0
        except OSError:
            return 2
        # There is a file, but not that one: either it was edited and this is a copy from before,
        # or it moved here and something else took its place.
        if _same_sound(old, path):
            return 0
        there = _probe(old)
        return 1 if there is None or same_length(row[5], there[3]) else 2

    def _newcomers(self, plain: str, path: str) -> list[str]:
        """Other files in this folder with this name and size that were not there before."""
        if self.by_name is None:
            self.by_name = {}
            for item in self.files:
                self.by_name.setdefault(track_id(*item), []).append(item[0])
        return [
            other for other in self.by_name.get(plain, ())
            if other != path
            and not any(plain in (known[0], known[6]) for known in self.lookup.by_path(other))
        ]

    def _moved_on(self, words: tuple, plain: str, path: str) -> bool:
        """True if another file with this name and size took this one's place, and it is elsewhere now."""
        others = self._newcomers(plain, path)
        return bool(others) and self._words(path) != words and any(self._words(o) == words for o in others)

    def _words(self, path: str, tags: tuple | None = None) -> tuple:
        """Title, artist and album as they are saved."""
        if path not in self.read:
            title, artist, album = (tags or _probe(path) or ("", "", ""))[:3]
            self.read[path] = title or os.path.splitext(os.path.basename(path))[0], artist, album
        return self.read[path]

    def _replaced(self, row: tuple, path: str) -> bool:
        """True if the file that was at `path` is now somewhere else in this folder."""
        plain = row[6] or row[0]
        moved = self._newcomers(plain, path)
        if not moved or any(_same_sound(other, path) for other in moved):
            return False
        if row[2] and row[2:5] not in [self._words(other) for other in moved]:
            return False  # That one only has the same name and size. This one was edited.
        # Or it is a twin of this file that has moved.
        twins = [t for t in self.lookup.twins(plain) if t[0] != row[0] and not os.path.exists(t[1])]
        return row[2:5] not in [t[2:5] for t in twins]

    def _known(self, row: tuple, plain: str, path: str, *, tidy: bool = False) -> tuple[Track, Row | None]:
        """`tidy`: save it again even if nothing changed, which clears others from its path."""
        tid, old, title, artist, album, duration = row[:6]
        if not title:
            self.shared.add(plain)
            return self._new(tid, plain, path, _probe(path))
        self.seen.add(tid)
        track = self.tracks.get(path)
        if track is None or track.id != tid or not track.title:
            track = self._track(tid, path, title, artist, album, duration)
        return track, None if old == path and not tidy else self._row(track, plain)

    def _new(self, tid: str, plain: str, path: str, tags: tuple | None, *, was: str | None = None,
             copy_of: str | None = None) -> tuple[Track, Row]:
        self.seen.add(tid)
        if tags is None:
            # Locked or unreadable for now. Without a title it is looked at again next time.
            title, artist, album, duration = "", "", "", 0.0
        else:
            title, artist, album, duration = tags
            title = title or os.path.splitext(os.path.basename(path))[0]
        track = self._track(tid, path, title, artist, album, duration)
        return track, self._row(track, plain, was, copy_of)

    def _track(self, tid: str, path: str, title: str, artist: str, album: str, duration: float) -> Track:
        share = self.words.setdefault
        return Track(tid, path, title, share(artist, artist), share(album, album), float(duration))

    @staticmethod
    def _row(t: Track, plain: str, was: str | None = None, copy_of: str | None = None) -> Row:
        twin_of = plain if t.id != plain else None
        return t.id, t.path, t.title, t.artist, t.album, t.duration, twin_of, was, copy_of


def scan(root: Path, store: Store, extensions: frozenset[str] | None = None) -> list[Track]:
    root = root.expanduser().resolve()
    tracks: list[Track] = []
    try:
        files = _files(root, extensions)
    except OSError:
        return []
    catalog = _Catalog(Lookup(store.db), files=files)
    with store.transaction():
        for path, size in files:
            track, row = catalog.match(path, size)
            if row is not None:
                store.save_track(*row)
            tracks.append(track)
    return tracks


def cached_tracks(root: Path, store: Store, extensions: frozenset[str] | None = None) -> list[Track]:
    root = root.expanduser().resolve()
    wanted = _wanted(extensions)
    top = str(root)
    prefix = top if top.endswith(os.sep) else top + os.sep
    share = {}.setdefault
    found = [
        Track(tid, path, title, share(artist, artist), share(album, album), float(duration))
        for tid, path, title, artist, album, duration in store.track_rows()
        if (path == top or path.startswith(prefix)) and os.path.splitext(path)[1].lower() in wanted
    ]
    found.sort(key=lambda t: natural_key(t.path))
    return found


class FolderScan(threading.Thread):
    def __init__(self, root: Path, database: Path, tracks: Iterable[Track] = (),
                 extensions: frozenset[str] | None = None, batch: int = 250) -> None:
        super().__init__(name="folder-scan", daemon=True)
        self.root = root.expanduser().resolve()
        self.database = database
        self.known = {t.id: t for t in tracks}
        self.extensions = extensions
        self.batch = batch
        self.queue: queue.SimpleQueue = queue.SimpleQueue()
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True

    def run(self) -> None:
        error, gone, lookup = None, [], None
        problems: list[OSError] = []
        try:
            files = _files(self.root, self.extensions, lambda: self.cancelled, problems)
            self.queue.put(("total", len(files)))
            lookup = Lookup.open(self.database)
            catalog = _Catalog(lookup, self.known.values(), files)
            tracks: list[Track] = []
            rows: list[Row] = []
            sent = time.monotonic()
            for path, size in files:
                if self.cancelled:
                    return
                track, row = catalog.match(path, size)
                tracks.append(track)
                if row is not None:
                    rows.append(row)
                if len(tracks) >= self.batch or time.monotonic() - sent > 0.25:
                    self.queue.put(("batch", tracks, rows))
                    tracks, rows = [], []
                    sent = time.monotonic()
            if tracks:
                self.queue.put(("batch", tracks, rows))
            if files and not problems:
                top = str(self.root)
                gone = [t.id for t in self.known.values()
                        if t.id not in catalog.seen and _inside(t.path, top)]
        except Exception as exc:
            error = exc
        finally:
            if lookup is not None:
                lookup.close()
            self.known = {}
            if not self.cancelled:
                self.queue.put(("done", error, gone))


def default_root() -> Path:
    for candidate in (Path.home() / "Music", Path.home() / "Musik", Path.home() / "Downloads"):
        if candidate.is_dir():
            return candidate
    return Path.cwd()
