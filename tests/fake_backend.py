from __future__ import annotations

import os
import time

from mp3player.audio import Backend
from mp3player.base import BackendError


class FakeBackend(Backend):
    """Plays silence against a clock. Like the real ones, it stops playing at the end of a track."""

    name = "fake"
    supports_speed = True

    def __init__(self, duration: float = 180.0, *, supports_speed: bool = True, exact: bool = False,
                 clock=time.monotonic) -> None:
        self._dur = duration
        self._clock = clock
        self._base = 0.0
        self._t0: float | None = None
        self._loaded = False
        self._vol = 1.0
        self._rate = 1.0
        self.supports_speed = supports_speed
        self.exact = exact
        self.broken: set[str] = set()
        self.dies_at: float | None = None

    def load(self, path: str) -> None:
        self._t0 = None
        self._base = 0.0
        self._loaded = False
        if os.path.basename(path) in self.broken:
            self._base = 11.0
            raise BackendError("this file is broken")
        self._loaded = True
        self.path = path

    def play(self) -> None:
        if self._t0 is None:
            self._t0 = self._clock()

    def pause(self) -> None:
        if self._t0 is not None:
            self._base = self.position
            self._t0 = None

    def seek(self, seconds: float) -> None:
        self._base = max(0.0, seconds)
        if self._t0 is not None:
            self._t0 = self._clock()

    def stop(self) -> None:
        self.pause()
        self._loaded = False

    def set_volume(self, level: float) -> None:
        self._vol = level

    def set_speed(self, rate: float) -> bool:
        if not self.supports_speed:
            return False
        self._base = self.position
        if self._t0 is not None:
            self._t0 = self._clock()
        self._rate = rate
        return True

    def close(self) -> None:
        self.stop()

    @property
    def _limit(self) -> float:
        return self._dur if self.dies_at is None else self.dies_at

    @property
    def position(self) -> float:
        if self._t0 is None:
            return self._base
        return min(self._limit, self._base + (self._clock() - self._t0) * self._rate)

    @property
    def duration(self) -> float:
        return self._dur

    @property
    def playing(self) -> bool:
        return self._loaded and self._t0 is not None and not self.ended

    @property
    def ended(self) -> bool:
        return self._loaded and self.position >= self._limit - 1e-9

    @property
    def failed(self) -> bool:
        return self.dies_at is not None and self.ended
