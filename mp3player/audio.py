from __future__ import annotations

import importlib
import importlib.util
import os
import sys
import time

from .base import Backend, BackendError
from .config import APP_DIR
from .native import NativeBackend


def _expose_app_dir_to_loader() -> None:
    if sys.platform != "win32":
        return
    dirs = [str(APP_DIR), os.getcwd()]
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        dirs.insert(0, bundle)
    path = os.environ.get("PATH", "")
    parts = path.split(os.pathsep)
    extra = [d for d in dirs if d and d not in parts]
    if extra:
        os.environ["PATH"] = os.pathsep.join(extra + [path])
    for d in dirs:
        try:
            os.add_dll_directory(d)
        except (AttributeError, OSError):
            pass


class MpvBackend(Backend):
    name = "mpv"
    supports_speed = True

    def __init__(self) -> None:
        _expose_app_dir_to_loader()
        mpv = importlib.import_module("mpv")
        try:
            self._m = mpv.MPV(
                vid="no",
                audio_display="no",
                ytdl=False,
                terminal=False,
                idle=True,
                input_default_bindings=False,
                input_vo_keyboard=False,
                osc=False,
                keep_open=True,
            )
        except Exception as exc:
            raise BackendError(str(exc)) from exc
        for option, value in (
            ("cache", "no"),
            ("demuxer-max-bytes", "4MiB"),
            ("demuxer-max-back-bytes", "1MiB"),
        ):
            try:
                self._m[option] = value
            except Exception:
                pass
        self._duration = 0.0
        self._pos = 0.0
        self._loaded = False
        self._rate = 1.0

    def load(self, path: str) -> None:
        self._m.pause = True
        self._m.play(path)
        self.set_speed(self._rate)
        self._duration = 0.0
        self._pos = 0.0
        self._loaded = False
        begun = False
        started = time.monotonic()
        while time.monotonic() - started < 3.0:
            value = self._m.duration
            if value:
                self._duration = float(value)
                break
            # mpv goes idle again when it gives up on a file. It is also idle for a moment first.
            idle = self._idle()
            if idle and (begun or time.monotonic() - started > 0.5):
                raise BackendError("mpv cannot play this file")
            begun = begun or not idle
            time.sleep(0.01)
        self._loaded = True

    def _idle(self) -> bool:
        try:
            return bool(self._m.idle_active)
        except Exception:
            return False

    def play(self) -> None:
        self._m.pause = False

    def pause(self) -> None:
        self._m.pause = True

    def seek(self, seconds: float) -> None:
        target = max(0.0, seconds)
        try:
            self._m.seek(target, reference="absolute", precision="exact")
        except Exception:
            try:
                self._m.command("seek", target, "absolute", "exact")
            except Exception:
                return
        self._pos = target

    def stop(self) -> None:
        self._m.pause = True
        self._loaded = False

    def set_volume(self, level: float) -> None:
        try:
            self._m.volume = max(0.0, min(1.0, level)) * 100.0
        except Exception:
            pass

    def set_speed(self, rate: float) -> bool:
        self._rate = rate
        try:
            self._m.speed = rate
            return True
        except Exception:
            return False

    @property
    def position(self) -> float:
        try:
            value = self._m.time_pos
        except Exception:
            value = None
        if value is not None:
            self._pos = float(value)
        return self._pos

    @property
    def duration(self) -> float:
        if not self._duration:
            value = self._m.duration
            if value:
                self._duration = float(value)
        return self._duration

    @property
    def playing(self) -> bool:
        return self._loaded and not bool(self._m.pause) and not self.ended

    @property
    def ended(self) -> bool:
        try:
            if self._m.eof_reached:
                return True
        except Exception:
            pass
        return self._idle()

    @property
    def failed(self) -> bool:
        # keep_open holds a file that played to its end, so an idle mpv has dropped this one.
        return self._loaded and self._idle()

    def close(self) -> None:
        try:
            self._m.terminate()
        except Exception:
            pass


class VlcBackend(Backend):
    name = "vlc"
    supports_speed = True

    def __init__(self) -> None:
        vlc = importlib.import_module("vlc")
        self._vlc = vlc
        self._instance = vlc.Instance("--no-video", "--quiet", "--intf", "dummy")
        if self._instance is None:
            raise BackendError("libVLC not available")
        self._p = self._instance.media_player_new()
        self._media = None
        self._duration = 0.0
        self._pos = 0.0
        self._rate = 1.0
        self._volume = 100
        self._pending: float | None = None

    def _state(self):
        try:
            return self._p.get_state()
        except Exception:
            return None

    def _running(self) -> bool:
        State = self._vlc.State
        return self._state() in (State.Playing, State.Paused)

    def load(self, path: str) -> None:
        media = self._instance.media_new_path(path)
        self._p.set_media(media)
        if self._media is not None:
            try:
                self._media.release()
            except Exception:
                pass
        self._media = media
        try:
            media.parse_with_options(1, 0)
        except Exception:
            pass
        self._duration = 0.0
        self._pos = 0.0
        self._pending = None
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            length = media.get_duration()
            if length and length > 0:
                self._duration = length / 1000.0
                break
            if self._parse_failed(media):
                raise BackendError("VLC cannot play this file")
            time.sleep(0.01)
        self.set_speed(self._rate)

    def _parse_failed(self, media) -> bool:
        try:
            return media.get_parsed_status() == self._vlc.MediaParsedStatus.failed
        except Exception:
            return False

    def play(self) -> None:
        State = self._vlc.State
        if self._state() in (State.Ended, State.Stopped, State.Error):
            self._p.stop()
        self._p.play()
        self.set_speed(self._rate)
        self._p.audio_set_volume(self._volume)
        if self._pending is not None:
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and not self._running():
                time.sleep(0.01)
            self._apply_pending(force=True)

    def _apply_pending(self, *, force: bool = False) -> None:
        if self._pending is None or not (force or self._running()):
            return
        target, self._pending = self._pending, None
        self._p.set_time(int(target * 1000))
        self._pos = target

    def pause(self) -> None:
        self._p.set_pause(1)

    def seek(self, seconds: float) -> None:
        target = max(0.0, seconds)
        self._pos = target
        if self._running():
            self._p.set_time(int(target * 1000))
            self._pending = None
        else:
            self._pending = target

    def stop(self) -> None:
        self._p.stop()
        self._pending = None

    def set_volume(self, level: float) -> None:
        self._volume = int(max(0.0, min(1.0, level)) * 100)
        self._p.audio_set_volume(self._volume)

    def set_speed(self, rate: float) -> bool:
        self._rate = rate
        try:
            return self._p.set_rate(rate) == 0
        except Exception:
            return False

    @property
    def position(self) -> float:
        if self._pending is not None:
            self._apply_pending()
            if self._pending is not None:
                return self._pending
        ms = self._p.get_time()
        if ms is not None and ms >= 0:
            self._pos = ms / 1000.0
        return self._pos

    @property
    def duration(self) -> float:
        if not self._duration:
            ms = self._p.get_length()
            if ms and ms > 0:
                self._duration = ms / 1000.0
        return self._duration

    @property
    def playing(self) -> bool:
        State = self._vlc.State
        starting = (State.Opening, getattr(State, "Buffering", State.Opening))
        return bool(self._p.is_playing()) or self._state() in starting

    @property
    def ended(self) -> bool:
        return self._state() in (self._vlc.State.Ended, self._vlc.State.Error)

    @property
    def failed(self) -> bool:
        return self._state() == self._vlc.State.Error

    def close(self) -> None:
        try:
            self._p.stop()
            if self._media is not None:
                self._media.release()
            self._p.release()
            self._instance.release()
        except Exception:
            pass


BACKENDS: dict[str, type[Backend]] = {
    "builtin": NativeBackend,
    "mpv": MpvBackend,
    "vlc": VlcBackend,
}
_MODULES = {"builtin": "miniaudio", "mpv": "mpv", "vlc": "vlc"}

INSTALL_HINT = (
    "No audio output could be opened. Check that a sound device is connected\n"
    "and enabled. Running from source also needs: pip install -r requirements.txt"
)


def installed_backends() -> list[str]:
    return [name for name, module in _MODULES.items() if importlib.util.find_spec(module)]


def describe_backends() -> str:
    lines = ["Audio backends, in the order they are tried:", ""]
    for name, cls in BACKENDS.items():
        try:
            backend = cls()
        except Exception as exc:
            reason = f"{type(exc).__name__}: {exc}".replace("\n", " ")
            lines.append(f"  {name:<8} not available  {reason[:110]}")
            continue
        speed = "yes" if cls.supports_speed else "no"
        kinds = ", ".join(sorted(cls.extensions)) if cls.extensions else "anything it can decode"
        lines.append(f"  {name:<8} ready          speed control: {speed}; plays {kinds}")
        try:
            backend.close()
        except Exception:
            pass
    lines += [
        "",
        "The first one marked ready is used unless another is chosen under",
        "Menu > Audio Engine. mpv and VLC are optional; they add M4A/AAC, Opus",
        "and WMA when running from source with python-mpv or python-vlc and",
        "the matching library installed.",
    ]
    return "\n".join(lines)


def open_backend(prefer: str | None = None) -> Backend:
    order = list(BACKENDS)
    if prefer:
        if prefer not in BACKENDS:
            raise BackendError(f"unknown backend {prefer!r}; pick one of {', '.join(BACKENDS)}")
        order = [prefer]
    errors: list[str] = []
    for name in order:
        try:
            return BACKENDS[name]()
        except Exception as exc:
            errors.append(f"  {name}: {exc}")
    detail = "\n".join(errors)
    raise BackendError(f"{INSTALL_HINT}\n\nTried:\n{detail}")
