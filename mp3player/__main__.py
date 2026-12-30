from __future__ import annotations

import argparse
import errno
import os
import signal
import sys
import time
import traceback
from dataclasses import replace
from pathlib import Path

from . import __version__
from .audio import BACKENDS, BackendError, describe_backends, open_backend
from .config import APP_NAME, DATA_DIR, DB_PATH, FROZEN, HEARTBEAT_PATH, LOG_PATH, load_config, log
from .engine import PlaybackEngine
from .library import cached_tracks, default_root, scan
from .session import Heartbeat, Snapshot, recover_position
from .store import Store


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="mp3lite",
        description="A small retro car-stereo audio player with live resume and bookmarks.",
    )
    parser.add_argument(
        "path",
        nargs="?",
        help="folder to scan, or a single audio file "
        "(default: the last folder you opened, else ~/Music, else cwd)",
    )
    parser.add_argument(
        "--tui",
        action="store_true",
        help="run in the terminal instead of opening a window (uses far less power)",
    )
    parser.add_argument(
        "--backend",
        choices=sorted(BACKENDS),
        help="force an audio backend instead of auto-detecting",
    )
    parser.add_argument(
        "--tick",
        type=float,
        metavar="SECONDS",
        dest="tick_seconds",
        help="seconds between engine ticks while playing (window 0.5, terminal 1.0)",
    )
    parser.add_argument("--volume", type=float, help="0.0 to 1.0")
    parser.add_argument(
        "--no-color", action="store_const", const=False, dest="color", help="terminal mode only"
    )
    parser.add_argument(
        "--no-resume",
        action="store_true",
        help="start at the beginning instead of restoring the last position",
    )
    parser.add_argument("--play", action="store_true", help="start playing on launch")
    parser.add_argument(
        "--backends",
        action="store_true",
        help="report which audio backends load and which support speed, then exit",
    )
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    parser.add_argument("--self-test", metavar="FILE", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def report(message: str, *, error: bool = True) -> None:
    stream = sys.stderr if error else sys.stdout
    if stream is not None:
        try:
            print(message, file=stream)
        except (OSError, ValueError):
            pass
    if FROZEN and (stream is None or not getattr(stream, "isatty", lambda: False)()):
        try:
            import tkinter as tk
            from tkinter import messagebox

            root = tk.Tk()
            root.withdraw()
            show = messagebox.showerror if error else messagebox.showinfo
            show(APP_NAME, message, parent=root)
            root.destroy()
        except Exception:
            pass


def log_crash(exc_type, exc, tb) -> None:
    log(f"--- {APP_NAME} {__version__}\n" + "".join(traceback.format_exception(exc_type, exc, tb)))


def self_test(path: str) -> int:
    from .library import _probe
    from .native import NativeBackend

    steps: list[str] = []

    def check(ok: bool, what: str) -> None:
        steps.append(f"{'ok  ' if ok else 'FAIL'} {what}")
        if not ok:
            raise AssertionError(what)

    backend = None
    try:
        import tkinter

        check(bool(tkinter.Tcl().eval("info patchlevel")), "Tcl starts")
        title, _artist, _album, length = _probe(Path(path)) or ("", "", "", 0.0)
        check(length > 1.0, f"tags read ({title or 'untitled'}, {length:.1f} s)")
        backend = NativeBackend(null_output=True)
        backend.load(path)
        check(abs(backend.duration - length) < 1.0, f"decoder opens it ({backend.duration:.1f} s)")
        start = min(backend.duration / 2, 25.0)
        backend.seek(start)
        backend.play()
        time.sleep(0.6)
        check(start + 0.3 < backend.position < start + 0.9, f"plays from a seek ({backend.position:.2f} s)")
        backend.set_speed(1.5)
        before = backend.position
        time.sleep(0.6)
        moved = backend.position - before
        check(0.6 < moved < 1.2, f"speed control ({moved:.2f} s in 0.6 s at 1.5x)")
        backend.pause()
        held = backend.position
        time.sleep(0.2)
        check(backend.position == held, "pause holds")
        backend.close()
        backend = None
        _self_test_window(path, check, steps)
        if sys.stdout is not None:
            print("\n".join(steps))
        return 0
    except Exception as exc:
        log_crash(type(exc), exc, exc.__traceback__)
        if sys.stderr is not None:
            print("\n".join(steps), f"\n{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        if backend is not None:
            backend.close()


def _self_test_window(path: str, check, steps: list[str]) -> None:
    import tempfile
    import tkinter

    from .config import Config
    from .native import NativeBackend

    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "library.db")
        heartbeat = Heartbeat(Path(tmp) / "session.hb")
        backend = NativeBackend(null_output=True)
        engine = PlaybackEngine(
            Config(), store, backend, heartbeat, scan(Path(path), store, backend.extensions), Path(path)
        )
        try:
            from .gui import PlayerWindow

            window = PlayerWindow(engine, animations=True)
        except tkinter.TclError as exc:
            engine.shutdown()
            heartbeat.close()
            store.close()
            if "display" in str(exc).lower():
                steps.append("skip window (no display)")
                return
            raise
        try:
            engine.load(0, autostart=True)
            window.root.update()
            window.schedule()
            end = time.monotonic() + 0.5
            while time.monotonic() < end:
                window.root.update()
                time.sleep(0.01)
            check(engine.is_playing and engine.live_position > 0.2, "window builds and plays")
            if sys.platform == "win32":
                window._frame_window()
                _pump(window, 0.3)
                window.minimize()
                if _pump(window, 3.0, lambda: not window._visible):
                    window.root.deiconify()
                    check(_pump(window, 3.0, lambda: window._visible), "minimise and restore")
                    check(engine.is_playing, "still playing after that")
                else:
                    steps.append("skip minimise (the desktop did not do it)")
        finally:
            window.close()
            heartbeat.close()
            store.close()


def _pump(window, seconds: float, until=lambda: False) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        window.root.update()
        time.sleep(0.01)
    return until()


def resolve_root(arg: str | None, store: Store) -> Path:
    if arg:
        return Path(os.path.abspath(Path(arg).expanduser()))
    remembered = store.get_meta("last_root")
    if remembered and Path(remembered).exists():
        return Path(remembered)
    return default_root()


def open_preferred(forced: str | None, saved: str | None):
    if forced:
        return open_backend(forced)
    if saved in BACKENDS:
        try:
            return open_backend(saved)
        except BackendError:
            pass
    return open_backend(None)


def claim(path: Path):
    """Hold a lock for as long as we run, or return None if another copy has it. Two copies
    would keep overwriting each other's place."""
    handle = open(path, "a+b")
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        # Anything else means that this disk has no locks, which is no reason not to start.
        if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            handle.close()
            return None
    return handle


def take_over(heartbeat: Heartbeat, store: Store, cfg) -> Snapshot | None:
    """After a crash the heartbeat is newer than the database. Save its place before anything
    is loaded, because the next thing to be opened may be something else."""
    snap = heartbeat.read()
    if snap is None or snap.clean:
        return None
    row = store.get_track(snap.track_id)
    if row is not None:
        place = recover_position(
            snap,
            snap.duration or row["duration"],
            max_drift=cfg.max_recovery_drift,
            rewind=cfg.resume_rewind,
        )
        if place > 0:
            store.save_position(snap.track_id, place)
        store.set_last_track(snap.track_id)
    heartbeat.write(snap.track_id, snap.position, snap.duration, playing=False, clean=True)
    return snap


def pick_first(store: Store, tracks, root: Path, crashed: Snapshot | None) -> str | None:
    """The track to open at the start: what was playing in a crash, else the last one here."""
    choices = [crashed.track_id if crashed else None, store.last_track(root), store.last_track()]
    here = {track.id for track in tracks}
    for wanted in choices:
        if wanted in here:
            return wanted
    if not tracks:
        # A folder that was never opened. If the last file has gone from where it was, the whole
        # library may have moved here, so let the scan look for it.
        for wanted in filter(None, choices):
            row = store.get_track(wanted)
            if row is not None and not os.path.exists(row["path"]):
                return wanted
    return None


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.self_test:
        return self_test(args.self_test)
    if args.backends:
        report(describe_backends(), error=False)
        return 0
    if args.tui:
        try:
            import curses  # noqa: F401
        except ImportError:
            report(
                "Terminal mode is only available when running from source."
                if FROZEN
                else "Terminal mode needs curses. On Windows: pip install windows-curses"
            )
            return 1
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lock = claim(DATA_DIR / "mp3lite.lock")
    if lock is None:
        report(f"{APP_NAME} is already running.")
        return 4
    try:
        return run(args)
    finally:
        lock.close()


def run(args: argparse.Namespace) -> int:
    cfg = load_config(tick_seconds=args.tick_seconds, gui_tick_seconds=args.tick_seconds, color=args.color)
    store = Store(DB_PATH)
    root = resolve_root(args.path, store)
    if not root.exists():
        store.close()
        report(f"no such path: {root}")
        return 2

    try:
        backend = open_preferred(args.backend, store.get_meta("backend"))
    except BackendError as exc:
        store.close()
        report(str(exc))
        return 3

    last_root = store.get_meta("last_root")
    if last_root and store.last_track() and not store.last_track(last_root):
        store.set_last_track(store.last_track(), last_root)
    heartbeat = Heartbeat(HEARTBEAT_PATH)
    crashed = take_over(heartbeat, store, cfg)

    if args.tui:
        known = crashed is not None and crashed.track_id == store.last_track()
        tracks = scan(root, store, backend.extensions)
        if known:
            # The scan may have found the file under a new identity.
            crashed = replace(crashed, track_id=store.last_track())
    else:
        tracks = cached_tracks(root, store, backend.extensions)
    if not tracks and args.tui:
        backend.close()
        heartbeat.close()
        store.close()
        report(f"no playable audio files under {root}")
        return 1
    if args.path and root.is_dir():
        store.set_meta("last_root", str(root))

    resume = not args.no_resume
    engine = PlaybackEngine(
        cfg, store, backend, heartbeat, tracks, root, recovery=crashed if resume else None
    )
    if args.volume is not None:
        engine.set_volume(args.volume)

    wanted = pick_first(store, tracks, root, crashed) if resume else None
    # Carry on by itself after a crash, but only with what was playing then.
    carry_on = crashed is not None and crashed.playing and wanted == crashed.track_id

    try:
        if args.tui:
            run_tui(cfg, engine, wanted, args.play or carry_on, resume)
        else:
            run_gui(cfg, engine, wanted, args.play, carry_on, resume)
    finally:
        heartbeat.close()
        store.close()
    return 0


def run_gui(cfg, engine, wanted, play, carry_on, resume) -> None:
    try:
        from .gui import PlayerWindow
    except ImportError as exc:
        report(
            f"cannot start the window ({exc}).\n"
            "Install Tk support -- Debian/Ubuntu: sudo apt install python3-tk, "
            "Fedora: sudo dnf install python3-tkinter, macOS/Windows: bundled with python.org builds.\n"
            "Or run in the terminal instead:  python run.py --tui"
        )
        engine.shutdown()
        return
    tick = max(0.1, min(cfg.gui_tick_seconds, 2.0))
    try:
        window = PlayerWindow(engine, tick_ms=int(tick * 1000))
    except Exception as exc:
        log_crash(type(exc), exc, exc.__traceback__)
        report(
            f"Tk could not open a window ({type(exc).__name__}: {exc}).\n"
            "Try running in the terminal instead:  python run.py --tui"
        )
        engine.shutdown()
        return
    try:
        window.load_first(wanted, play_wanted=carry_on, play_any=play, resume=resume)
        window.start_scan(engine.root)
        window.run()
    except KeyboardInterrupt:
        window.close()


def run_tui(cfg, engine, wanted, autostart, resume) -> None:
    import curses

    from .ui import Player

    def bootstrap(stdscr) -> None:
        player = Player(stdscr, cfg, engine)
        for name in ("SIGTERM", "SIGHUP", "SIGINT"):
            sig = getattr(signal, name, None)
            if sig is not None:
                try:
                    signal.signal(sig, lambda *_: setattr(player, "quitting", True))
                except (ValueError, OSError):
                    pass
        try:
            index = next((i for i, t in enumerate(engine.tracks) if t.id == wanted), 0)
            engine.load(index, autostart=autostart, resume=resume)
            player.run()
        finally:
            engine.shutdown()

    try:
        curses.wrapper(bootstrap)
    except KeyboardInterrupt:
        engine.shutdown()


def entry() -> int:
    try:
        return main()
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        log_crash(type(exc), exc, exc.__traceback__)
        report(f"{APP_NAME} stopped unexpectedly:\n{type(exc).__name__}: {exc}\n\nDetails: {LOG_PATH}")
        return 1


if __name__ == "__main__":
    raise SystemExit(entry())
