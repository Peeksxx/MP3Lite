from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from .audio import Backend
from .config import Config, log
from .library import Track, same_length
from .session import Heartbeat, Snapshot, recover_position
from .store import Bookmark, Store

SKIP_SECONDS = 2.0


def fmt_time(seconds: float) -> str:
    if seconds is None or seconds != seconds or seconds < 0:
        seconds = 0.0
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


class PlaybackEngine:
    def __init__(
        self,
        cfg: Config,
        store: Store,
        backend: Backend,
        heartbeat: Heartbeat,
        tracks: list[Track],
        root: Path,
        recovery: Snapshot | None = None,
    ) -> None:
        self.cfg = cfg
        self.store = store
        self.backend = backend
        self.hb = heartbeat
        self.tracks = tracks
        self.root = root
        self.recovery = recovery

        self.index = -1
        self.position = 0.0
        self.duration = 0.0
        self.bookmarks: list[Bookmark] = []
        self.volume = _meta_float(store, "volume", cfg.volume, 0.0, 1.0)
        self.speed = _meta_float(store, "speed", 1.0, 0.25, 4.0)
        self.muted = False
        self.repeat_one = store.get_meta("repeat_one", "0") == "1"
        self.shuffle = store.get_meta("shuffle", "0") == "1"
        autoplay = store.get_meta("autoplay_next")
        if autoplay is not None:
            self.cfg = replace(cfg, autoplay_next=autoplay == "1")
        self.progress = store.progress_map()
        self.bookmark_counts = store.bookmark_counts()

        self._history: list[int] = []
        self._finished = False
        # The backend holds the current track. Its position means nothing after a failed load.
        self._loaded = False
        # Playback was asked for and has not been paused, stopped or run out since.
        self._started = False
        # Opened at the start on request, not played yet: the saved place stays as it is.
        self._untouched = False
        self._volume_unsaved = False
        self._last_durable = 0.0
        self._last_saved_pos = -1.0

        self.on_status: Callable[[str], None] = lambda message: None
        self.on_track_change: Callable[[], None] = lambda: None
        self.on_bookmarks_change: Callable[[], None] = lambda: None

        self.backend.set_volume(self.volume)
        if self.supports_speed and self.speed != 1.0:
            self.backend.set_speed(self.speed)

    @property
    def track(self) -> Track | None:
        if 0 <= self.index < len(self.tracks):
            return self.tracks[self.index]
        return None

    @property
    def supports_speed(self) -> bool:
        return bool(getattr(self.backend, "supports_speed", False))

    @property
    def is_playing(self) -> bool:
        return self.track is not None and self._started and self.backend.playing

    @property
    def needs_poll(self) -> bool:
        """True until poll() has dealt with the end of the track, not just while there is sound."""
        return self.track is not None and self._started

    @property
    def live_position(self) -> float:
        if self._loaded:
            try:
                return self.backend.position
            except Exception:
                pass
        return self.position

    def status(self, message: str) -> None:
        self.on_status(message)

    def _open(self, track: Track) -> str | None:
        """Hand a track to the backend. Returns what went wrong, or None."""
        self._loaded = self._started = False
        try:
            self.backend.load(track.path)
        except Exception as exc:
            return f"cannot open {track.name}: {exc}"
        self._loaded = True
        if self.supports_speed and self.speed != 1.0:
            self.backend.set_speed(self.speed)
        return None

    def _reopen(self) -> bool:
        """Open the current track again, at the last place we know of."""
        problem = self._open(self.track)
        if problem is None and self.position > 0.25:
            try:
                self.backend.seek(self.position)
            except Exception as exc:
                problem, self._loaded = f"cannot open {self.track.name}: {exc}", False
        if problem is not None:
            self.status(problem)
        return problem is None

    def _start(self) -> None:
        try:
            self.backend.play()
        except Exception as exc:
            self._halt()
            self.status(f"cannot play {self.track.name}: {exc}")
            return
        self._started = True
        self._untouched = False

    def _halt(self) -> None:
        self._started = False
        if self._loaded:
            try:
                self.backend.pause()
            except Exception:
                pass

    def load(self, index: int, *, autostart: bool = False, resume: bool = True, quiet: bool = False) -> bool:
        if not self.tracks:
            return False
        index = max(0, min(index, len(self.tracks) - 1))
        if self._loaded:
            if not self._finished:
                self.position = self.live_position
            self.flush(force=True)
        track = self.tracks[index]
        problem = self._open(track)
        if problem is not None:
            if not quiet:
                self.status(problem)
            self.beat()
            return False

        if 0 <= self.index != index:
            self._history = (self._history + [self.index])[-50:]
        self.index = index
        self._finished = False
        self.duration = self.backend.duration or track.duration
        if self.duration and not track.duration:
            track.duration = self.duration
            self.store.set_duration(track.id, self.duration)

        start, lost = 0.0, False
        if resume:
            if self.recovery and self.recovery.track_id == track.id:
                start = recover_position(
                    self.recovery,
                    self.duration,
                    max_drift=self.cfg.max_recovery_drift,
                    rewind=self.cfg.resume_rewind,
                )
                self.status(f"recovered at {fmt_time(start)}")
            else:
                start = self.store.get_position(track.id)
                if self.duration and start >= self.duration - 1.0:
                    start, lost = 0.0, True
        self.recovery = None

        if start > 0.25:
            try:
                self.backend.seek(start)
            except Exception:
                start = 0.0
        self.position = start
        self._last_saved_pos = start
        # Also if the place is past the end: this may be another file by now, so nothing is saved yet.
        self._untouched = not resume or lost

        self.bookmarks = self.store.bookmarks(track.id)
        self._remember_track()

        if autostart:
            self._start()
        self.beat()
        self.on_track_change()
        return True

    def _remember_track(self) -> None:
        # Per folder, so that playing something elsewhere does not lose the chapter you were in.
        self.store.set_last_track(self.track.id, None if self.root.is_file() else self.root)

    def rename_tracks(self, new: dict[str, str]) -> None:
        """A scan found files whose tags were edited, and so go by another identity from now on."""
        for track in self.tracks:
            track.id = new.get(track.id, track.id)
        self.reload_progress()
        if self.recovery is not None and self.recovery.track_id in new:
            self.recovery = replace(self.recovery, track_id=new[self.recovery.track_id])
        if self.track is not None and self.track.id in new.values():
            self.bookmarks = self.store.bookmarks(self.track.id)
            self.beat()

    def reload_progress(self) -> None:
        self.progress = self.store.progress_map()
        self.bookmark_counts = self.store.bookmark_counts()

    def play(self) -> None:
        if self.track is None:
            if self.tracks:
                self.load(0, autostart=True)
            return
        if not self._loaded and not self._reopen():
            return
        self._finished = False
        self._start()
        self.beat()

    def pause(self) -> None:
        if self.track is None:
            return
        self._halt()
        self.position = self.live_position
        self.flush(force=True)
        self.beat()

    def toggle(self) -> None:
        if not self.needs_poll:
            self.play()
        elif self.backend.ended:
            self.poll()
        else:
            self.pause()

    def stop(self) -> None:
        if self.track is None:
            return
        self._halt()
        self.position = self.live_position
        if not self._to_start():
            self.beat()
            self.status(f"cannot read {self.track.name}")
            return
        self.position = 0.0
        self._untouched = False
        self.flush(force=True)
        self.beat()

    def _to_start(self) -> bool:
        if self._loaded:
            try:
                self.backend.seek(0.0)
            except Exception:
                self._loaded = False
                return False
        return True

    def seek_to(self, seconds: float) -> None:
        if self.track is None:
            return
        limit = self.duration or seconds
        target = max(0.0, min(seconds, max(0.0, limit - 0.5)))
        if self._loaded:
            try:
                self.backend.seek(target)
            except Exception as exc:
                self.status(f"cannot read {self.track.name}: {exc}")
                return
        self.position = target
        self._finished = self._untouched = False
        self.flush(force=True)
        self.beat()

    def seek_by(self, delta: float) -> None:
        if self.track is None:
            return
        self.seek_to(self.live_position + delta)

    def seek_fraction(self, fraction: float) -> None:
        if self.duration > 0:
            self.seek_to(max(0.0, min(1.0, fraction)) * self.duration)

    def _next_index(self, step: int, after: int, failed: set[int]) -> int | None:
        if self.shuffle and len(self.tracks) > 1:
            if step < 0:
                while self._history:
                    back = self._history.pop()
                    if 0 <= back < len(self.tracks) and back != self.index:
                        return back
                return None
            choices = [i for i in range(len(self.tracks)) if i != self.index and i not in failed]
            return random.choice(choices) if choices else None
        nxt = after + step
        return nxt if 0 <= nxt < len(self.tracks) else None

    def _advance(self, step: int, *, autostart: bool) -> bool:
        """Load the next track in that direction, stepping over files that will not open."""
        failed: set[int] = set()
        after = self.index
        give_up = time.monotonic() + SKIP_SECONDS
        while time.monotonic() < give_up:
            nxt = self._next_index(step, after, failed)
            if nxt is None:
                break
            history = list(self._history)
            if self.load(nxt, autostart=autostart, quiet=True):
                if step < 0 and self.shuffle:
                    self._history = history
                if failed:
                    count = len(failed)
                    self.status(f"skipped {count} file{'s' if count != 1 else ''} that would not open")
                return True
            failed.add(nxt)
            after = nxt
        if failed:
            self.status(f"cannot open {self.tracks[after].name}")
        else:
            self.status("end of list" if step > 0 else "start of list")
        return False

    def skip(self, step: int) -> bool:
        if not self.tracks:
            return False
        if self.index < 0:
            return self.load(0, autostart=True)
        return self._advance(step, autostart=self.needs_poll)

    def set_repeat(self, on: bool) -> None:
        self.repeat_one = bool(on)
        self.store.set_meta("repeat_one", int(self.repeat_one))
        self.status("repeat track on" if on else "repeat off")

    def set_shuffle(self, on: bool) -> None:
        self.shuffle = bool(on)
        self._history = []
        self.store.set_meta("shuffle", int(self.shuffle))
        self.status("random on" if on else "random off")

    def set_volume(self, level: float) -> None:
        self.volume = round(max(0.0, min(1.0, level)), 2)
        self.muted = False
        self.backend.set_volume(self.volume)
        self._volume_unsaved = True

    def toggle_mute(self) -> None:
        self.muted = not self.muted
        self.backend.set_volume(0.0 if self.muted else self.volume)
        self.status("mute" if self.muted else f"volume {int(self.volume * 100)}%")

    def nudge_volume(self, delta: float) -> None:
        self.set_volume(self.volume + delta)
        self.status(f"volume {int(self.volume * 100)}%")

    def set_speed(self, rate: float) -> bool:
        rate = round(max(0.25, min(4.0, rate)), 2)
        if not self.supports_speed:
            self.status(f"{self.backend.name} cannot change speed - use the built-in audio engine")
            return False
        if not self.backend.set_speed(rate):
            self.status("the backend refused that speed")
            return False
        self.speed = rate
        self.store.set_meta("speed", rate)
        return True

    def nudge_speed(self, delta: float) -> None:
        if self.set_speed(self.speed + delta):
            self.status(f"speed {self.speed:.2f}x")

    def _on_end(self) -> None:
        track = self.track
        self._finished = True
        self.position = 0.0
        self.store.save_position(track.id, 0.0, finished=True)
        self.progress[track.id] = (0.0, self.duration, 1)
        self._last_saved_pos = 0.0
        if self.repeat_one:
            moved = self.load(self.index, autostart=True, resume=False)
        elif self.cfg.autoplay_next:
            moved = self._advance(1, autostart=True)
        else:
            self.status("end of list")
            moved = False
        if not moved:
            self._halt()
            self._to_start()
            self.beat()
            self.on_track_change()

    def _on_read_error(self) -> None:
        """The drive went away or the file is damaged: keep the place, this is not the end."""
        self.position = self.live_position
        self._halt()
        self.flush(force=True)
        self.beat()
        self.status(f"cannot read {self.track.name}")

    def add_bookmark(
        self, label: str = "", *, track_id: str | None = None, position: float | None = None
    ) -> Bookmark | None:
        """Mark a place: this one, or one noted earlier while the label was being typed."""
        track = self.track
        if track_id is None:
            if track is None:
                self.status("nothing loaded")
                return None
            track_id = track.id
        if position is None:
            position = self.live_position
        self.store.add_bookmark(track_id, position, label.strip())
        marks = self._bookmarks_changed(track_id)
        self.status(f"marked {fmt_time(position)}")
        self.on_bookmarks_change()
        return next((b for b in marks if abs(b.position - position) < 1.0), None)

    def _bookmarks_changed(self, track_id: str) -> list[Bookmark]:
        marks = self.store.bookmarks(track_id)
        self.bookmark_counts[track_id] = len(marks)
        if self.track is not None and self.track.id == track_id:
            self.bookmarks = marks
        return marks

    def _owner(self, mark: Bookmark) -> str:
        # The track may have been renamed by a scan while a dialog about this bookmark was open.
        return self.track.id if any(b.id == mark.id for b in self.bookmarks) else mark.track_id

    def delete_bookmark(self, mark: Bookmark) -> None:
        owner = self._owner(mark)
        self.store.delete_bookmark(mark.id)
        self._bookmarks_changed(owner)
        self.status("bookmark removed")
        self.on_bookmarks_change()

    def rename_bookmark(self, mark: Bookmark, label: str) -> None:
        self.store.rename_bookmark(mark.id, label.strip())
        self._bookmarks_changed(self._owner(mark))
        self.on_bookmarks_change()

    def swap_backend(self, backend: Backend) -> None:
        playing = self.needs_poll
        self._halt()
        if not self._finished:
            self.position = self.live_position
        self.flush(force=True)
        try:
            self.backend.close()
        except Exception:
            pass
        self.backend = backend
        self._loaded = self._started = False
        backend.set_volume(0.0 if self.muted else self.volume)
        if not self.supports_speed:
            self.speed = 1.0
        elif self.speed != 1.0:
            backend.set_speed(self.speed)
        opened = self.track is None or self._reopen()
        if opened and playing:
            self._start()
        self.beat()
        if opened:
            self.status(f"audio engine: {backend.name}")

    def replace_tracks(self, tracks: list[Track], root: Path) -> None:
        current = self.track
        keep = -1
        if current is not None:
            keep = next((i for i, t in enumerate(tracks) if t.id == current.id), -1)
            if keep < 0:
                # Edited tags change a file's identity, but it is still the file being played.
                keep = next((i for i, t in enumerate(tracks) if t.path == current.path), -1)
                if keep >= 0 and not same_length(tracks[keep].duration, current.duration):
                    keep = -1
            if keep < 0:
                self._halt()
                if not self._finished:
                    self.position = self.live_position
                self.flush(force=True)
                self.beat(clean=True)
        self.tracks = tracks
        self._history = []
        # Only a folder that was picked counts, not one we fell back to while a drive is missing.
        if root != self.root and root.is_dir():
            self.store.set_meta("last_root", str(root))
        self.root = root
        self.reload_progress()
        if keep >= 0:
            self.index = keep
            self.bookmarks = self.store.bookmarks(self.track.id)
            self._remember_track()
            if self.track.path != current.path:
                # It has moved, and another file may be in its old place by now.
                playing = self.needs_poll
                self._halt()
                if self._untouched:
                    self.position = self.store.get_position(self.track.id)
                elif not self._finished:
                    self.position = self.live_position
                opened = self._reopen()
                self.duration = (self.backend.duration if opened else 0.0) or self.track.duration
                if opened and playing:
                    self._start()
        else:
            self.index = -1
            self.position = 0.0
            self.duration = 0.0
            self.bookmarks = []
            self._finished = self._loaded = self._untouched = False

    def beat(self, *, clean: bool = False) -> None:
        track = self.track
        if track is None or self._untouched:
            return
        self.hb.write(
            track.id,
            self.position,
            self.duration,
            playing=self._started,
            clean=clean,
        )

    def flush(self, *, force: bool = False) -> None:
        if self._volume_unsaved:
            self._volume_unsaved = False
            self.store.set_meta("volume", self.volume)
        track = self.track
        if track is None or self._untouched:
            return
        now = time.monotonic()
        if not force:
            if now - self._last_durable < self.cfg.durable_seconds:
                return
            if abs(self.position - self._last_saved_pos) < self.cfg.durable_min_delta:
                return
        self.store.save_position(track.id, self.position, finished=self._finished)
        self.progress[track.id] = (self.position, self.duration, int(self._finished))
        self._last_durable = now
        self._last_saved_pos = self.position

    def _at_end(self) -> bool:
        if self.backend.ended:
            return True
        if self.backend.exact:
            return False
        margin = 0.4 * max(1.0, self.speed)
        return self.duration > 0 and self.position >= self.duration - margin

    def poll(self) -> bool:
        """Regular upkeep while playing. Returns True when it moved to another track."""
        if self.track is None:
            return False
        if not self._finished:
            self.position = self.live_position
        if self.needs_poll and self._at_end():
            if self.backend.failed:
                self._on_read_error()
                return False
            before = self.index
            self._on_end()
            return self.index != before
        self.beat()
        self.flush()
        return False

    def shutdown(self) -> None:
        self._halt()
        if not self._finished:
            self.position = self.live_position
        try:
            self.flush(force=True)
            saved = True
        except Exception as exc:
            # A full disk, or another program holding the library. The heartbeat has the place, and
            # not calling it clean makes the next start use it.
            log(f"could not save the place at the end: {exc}")
            saved = False
        self.beat(clean=saved)
        try:
            self.backend.close()
        except Exception:
            pass


def _meta_float(store: Store, key: str, default: float, lo: float, hi: float) -> float:
    try:
        value = float(store.get_meta(key, default))
    except (TypeError, ValueError):
        return default
    if value != value:
        return default
    return max(lo, min(hi, value))
