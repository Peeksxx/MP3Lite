#!/usr/bin/env python3

from __future__ import annotations

import contextlib
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

# Nothing here may write to the log or library of a player that is run from this folder.
os.environ["MP3LITE_DATA"] = str(Path(tempfile.gettempdir()) / "mp3lite-tests")

ANSI = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b[()][B0]|\x1b[=>]")


def redirect_data_dir(tmp: Path):
    import mp3player.__main__ as entry
    import mp3player.config as cfg

    cfg.DATA_DIR = tmp / "data"
    cfg.DB_PATH = cfg.DATA_DIR / "library.db"
    cfg.HEARTBEAT_PATH = cfg.DATA_DIR / "session.hb"
    cfg.CONFIG_PATH = cfg.DATA_DIR / "config.json"
    entry.DATA_DIR, entry.DB_PATH = cfg.DATA_DIR, cfg.DB_PATH
    entry.HEARTBEAT_PATH = cfg.HEARTBEAT_PATH
    return cfg, entry


def spawn(entry, args, duration=180.0):
    import pty

    from fake_backend import FakeBackend

    entry.open_backend = lambda prefer=None: FakeBackend(duration)
    args = list(args) + ["--tui"]
    master, slave = pty.openpty()
    os.environ["TERM"] = "xterm"
    pid = os.fork()
    if pid == 0:
        os.close(master)
        os.dup2(slave, 0)
        os.dup2(slave, 1)
        os.dup2(slave, 2)
        os.setsid()
        try:
            import fcntl
            import struct
            import termios

            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 90, 0, 0))
        except Exception:
            pass
        os._exit(entry.main(args) or 0)
    os.close(slave)
    return pid, master


def drain(fd, seconds: float) -> str:
    chunks = []
    end = time.time() + seconds
    while time.time() < end:
        ready, _, _ = select.select([fd], [], [], 0.05)
        if ready:
            try:
                chunks.append(os.read(fd, 65536))
            except OSError:
                break
    return ANSI.sub("", b"".join(chunks).decode("utf-8", "replace"))


def make_library(tmp: Path, names) -> Path:
    music = tmp / "music"
    music.mkdir()
    for i, name in enumerate(names):
        (music / name).write_bytes(b"\0" * (1024 + i))
    return music


def test_heartbeat_and_recovery(tmp: Path) -> None:
    from mp3player.session import Heartbeat, recover_position

    hb = Heartbeat(tmp / "hb")
    assert hb.read() is None, "an empty record must not parse"
    hb.write("abc123def4567890", 123.5, 400.0, playing=True)
    snap = hb.read()
    assert snap and snap.position == 123.5 and snap.playing and not snap.clean
    assert (tmp / "hb").stat().st_size == 64, "record stays fixed size"

    with open(tmp / "hb", "r+b") as fh:
        fh.seek(20)
        fh.write(b"\xff\xff")
    assert Heartbeat(tmp / "hb").read() is None, "CRC must reject a torn write"

    hb2 = Heartbeat(tmp / "hb2")
    hb2.write("t0000000000000001", 100.0, 300.0, playing=True)
    snap = hb2.read()

    object.__setattr__(snap, "wall_clock", snap.wall_clock - 1.2)
    pos = recover_position(snap, 300.0, max_drift=2.5, rewind=3.0)
    assert 98.0 < pos < 98.4, pos

    object.__setattr__(snap, "wall_clock", snap.wall_clock - 3 * 86400)
    pos = recover_position(snap, 300.0, max_drift=2.5, rewind=3.0)
    assert 99.4 < pos < 99.6, f"stale file drift must be capped, got {pos}"

    object.__setattr__(snap, "position", 299.9)
    assert recover_position(snap, 300.0, max_drift=2.5, rewind=0.0) == 0.0
    print("  heartbeat round trip, CRC, drift cap and end-of-track reset")


def test_store(tmp: Path) -> None:
    from mp3player.store import Store

    st = Store(tmp / "db.sqlite")
    st.upsert_track("t1", "/music/a.mp3", "A", "Artist", "Album", 200.0)
    st.save_position("t1", 42.0)
    assert st.get_position("t1") == 42.0

    bid = st.add_bookmark("t1", 30.0, "intro")
    st.add_bookmark("t1", 30.4, "intro again")
    assert len(st.bookmarks("t1")) == 1, "near duplicates collapse"
    st.add_bookmark("t1", 90.0, "chorus")
    assert [round(b.position, 1) for b in st.bookmarks("t1")] == [30.4, 90.0]
    assert st.bookmark_counts() == {"t1": 2}
    st.delete_bookmark(bid)
    assert len(st.bookmarks("t1")) == 1

    st.upsert_track("t1", "/moved/a.mp3", "", "", "", 0.0)
    row = st.get_track("t1")
    assert row["title"] == "A" and row["duration"] == 200.0
    assert row["path"] == "/moved/a.mp3", "a moved file keeps its history"
    st.close()
    print("  store positions, bookmark dedupe, move-safe identity")


def test_formatting(_tmp: Path) -> None:
    with curses_stub():
        from mp3player.ui import compute_layout, fmt_time, progress_bar

    assert fmt_time(0) == "00:00"
    assert fmt_time(61) == "01:01"
    assert fmt_time(3661) == "1:01:01"
    assert fmt_time(float("nan")) == "00:00" and fmt_time(-5) == "00:00"
    assert len(progress_bar(20, 50, 100, [10, 75])) == 20
    assert len(progress_bar(1, 50, 100, [])) == 4, "bar has a floor width"
    for height in range(6, 60):
        lay = compute_layout(height)
        assert lay.hint_y == height - 1 and lay.bar_y == height - 2
        assert lay.list_top >= 0 and lay.list_h >= 0
    print("  time formatting, bar geometry, layout for 6..59 rows")


def test_ui_session(tmp: Path) -> None:
    cfg, entry = redirect_data_dir(tmp)
    music = make_library(tmp, ["01 opening.mp3", "02 middle.mp3", "03 finale.mp3"])
    pid, fd = spawn(entry, [str(music), "--play"])

    def key(data, wait=0.4):
        os.write(fd, data)
        return drain(fd, wait)

    drain(fd, 1.2)
    key(b"b", 0.3)
    key(b"intro\r")
    key(b".", 0.3)
    key(b"b", 0.3)
    key(b"chorus\r")
    key(b"\t")
    key(b"\r")
    key(b"\t", 0.3)
    key(b"j", 0.2)
    key(b"\r", 0.7)
    key(b" ", 0.5)
    key(b"q", 0.8)
    os.waitpid(pid, 0)
    os.close(fd)

    from mp3player.session import Heartbeat
    from mp3player.store import Store

    st = Store(cfg.DB_PATH)
    rows = list(st.db.execute("SELECT title, position FROM tracks ORDER BY path"))
    bookmarks = list(st.db.execute("SELECT label FROM bookmarks"))
    st.close()
    assert {b["label"] for b in bookmarks} == {"intro", "chorus"}, bookmarks
    assert any(r["position"] > 0 for r in rows), "resume positions were written"
    snap = Heartbeat(cfg.HEARTBEAT_PATH).read()
    assert snap and snap.clean, "a clean quit flags the heartbeat"
    print("  bookmarks created and labelled, positions saved, clean quit flagged")


def test_crash_recovery(tmp: Path) -> None:
    cfg, entry = redirect_data_dir(tmp)
    music = make_library(tmp, ["long lecture.mp3"])

    pid, fd = spawn(entry, [str(music), "--play"], duration=600.0)
    drain(fd, 7.0)
    os.kill(pid, signal.SIGKILL)
    os.waitpid(pid, 0)
    os.close(fd)

    from mp3player.session import Heartbeat
    from mp3player.store import Store

    snap = Heartbeat(cfg.HEARTBEAT_PATH).read()
    assert snap, "the heartbeat must survive SIGKILL"
    assert snap.playing and not snap.clean
    assert 5.0 < snap.position < 8.5, snap.position
    st = Store(cfg.DB_PATH)
    durable = st.get_position(snap.track_id)
    st.close()
    print(f"  killed at {snap.position:.2f}s; SQLite only had {durable:.2f}s")

    time.sleep(0.5)
    pid2, fd2 = spawn(entry, [str(music)], duration=600.0)
    screen = drain(fd2, 1.2)
    os.write(fd2, b"q")
    drain(fd2, 1.0)
    os.waitpid(pid2, 0)
    os.close(fd2)

    found = re.search(r"recovered at (\d+):(\d\d)", screen)
    assert found, "the restart should announce a recovered position"
    resumed = int(found.group(1)) * 60 + int(found.group(2))
    expected = snap.position - 3.0
    assert abs(resumed - expected) <= 1.0, (resumed, expected)
    print(f"  resumed at {resumed}s, the intended {expected:.1f}s after rewind")


def test_auto_advance(tmp: Path) -> None:
    cfg, entry = redirect_data_dir(tmp)
    music = make_library(tmp, ["a short.mp3", "b next.mp3"])
    pid, fd = spawn(entry, [str(music), "--play"], duration=4.0)
    drain(fd, 5.5)
    os.write(fd, b" ")
    drain(fd, 0.4)
    os.write(fd, b"q")
    drain(fd, 0.8)
    os.waitpid(pid, 0)
    os.close(fd)

    from mp3player.store import Store

    st = Store(cfg.DB_PATH)
    rows = {
        r["title"]: (r["position"], r["finished"])
        for r in st.db.execute("SELECT title, position, finished FROM tracks")
    }
    st.close()
    assert rows["a short"] == (0.0, 1), f"finished track resets and is flagged: {rows}"
    assert rows["b next"][1] == 0 and rows["b next"][0] > 0.5
    print("  track ended, was flagged finished, and the next one took over")


def test_power(tmp: Path) -> None:
    cfg, entry = redirect_data_dir(tmp)
    music = make_library(tmp, ["track.mp3"])
    pid, fd = spawn(entry, [str(music), "--play"], duration=3600.0)

    def cpu_seconds() -> float:
        try:
            return int(open(f"/proc/{pid}/schedstat").read().split()[0]) / 1e9
        except Exception:
            tick = os.sysconf("SC_CLK_TCK")
            parts = open(f"/proc/{pid}/stat").read().rsplit(") ", 1)[1].split()
            return (int(parts[11]) + int(parts[12])) / tick

    drain(fd, 1.0)
    before = cpu_seconds()
    drain(fd, 10.0)
    playing = cpu_seconds() - before

    os.write(fd, b" ")
    drain(fd, 1.0)
    before = cpu_seconds()
    drain(fd, 10.0)
    paused = cpu_seconds() - before

    os.write(fd, b"q")
    drain(fd, 0.8)
    try:
        os.waitpid(pid, 0)
    except ChildProcessError:
        pass
    os.close(fd)

    print(f"  playing: {playing * 1000:6.1f} ms CPU / 10 s  ({playing / 10 * 100:.3f}% of a core)")
    print(f"  paused : {paused * 1000:6.1f} ms CPU / 10 s  ({paused / 10 * 100:.3f}% of a core)")
    assert playing < 0.5, "the UI loop should be nearly free"
    assert paused <= playing


def test_engine(tmp: Path) -> None:
    from fake_backend import FakeBackend

    from mp3player.config import Config
    from mp3player.engine import PlaybackEngine
    from mp3player.library import scan
    from mp3player.session import Heartbeat
    from mp3player.store import Store

    music = make_library(tmp, ["one.mp3", "two.mp3"])
    store = Store(tmp / "db.sqlite")
    hb = Heartbeat(tmp / "hb")
    cfg = Config()
    eng = PlaybackEngine(cfg, store, FakeBackend(120.0), hb, scan(music, store), music)

    messages = []
    eng.on_status = messages.append

    assert eng.load(0, autostart=True)
    assert eng.is_playing and eng.duration == 120.0

    eng.seek_to(45.0)
    assert abs(eng.position - 45.0) < 0.1
    assert abs(store.get_position(eng.track.id) - 45.0) < 0.1, "a seek flushes immediately"

    eng.seek_by(10.0)
    assert 54.0 < eng.position < 56.0

    eng.seek_to(500.0)
    assert eng.position <= 120.0, "seeking past the end clamps"

    eng.seek_to(20.0)
    mark = eng.add_bookmark("here")
    assert mark and abs(mark.position - 20.0) < 0.5
    assert eng.bookmark_counts[eng.track.id] == 1

    eng.pause()
    assert not eng.is_playing
    paused_at = eng.position
    time.sleep(0.3)
    eng.poll()
    assert abs(eng.position - paused_at) < 0.05, "a paused engine does not advance"

    eng.skip(1)
    assert eng.index == 1 and eng.bookmarks == [], "bookmarks follow the track"

    eng.toggle_mute()
    assert eng.muted and eng.backend._vol == 0.0
    eng.set_volume(0.5)
    assert not eng.muted and eng.backend._vol == 0.5, "turning the volume unmutes"

    eng.set_repeat(True)
    eng.load(0, autostart=True)
    eng.seek_to(120.0)
    time.sleep(0.25)
    eng.poll()
    assert eng.index == 0 and eng.position < 1.0, "repeat reloads the same track"
    eng.set_repeat(False)

    (tmp / "more").mkdir()
    more = make_library(tmp / "more", [f"{n:02d}.mp3" for n in range(8)])
    eng.replace_tracks(scan(more, store), more)
    assert eng.track is None and not eng.backend.playing, "a folder without the track stops it"
    eng.load(3, autostart=True)
    eng.set_shuffle(True)
    eng.skip(1)
    jumped = eng.index
    assert jumped != 3
    eng.skip(-1)
    assert eng.index == 3, "previous in random mode retraces the path"
    eng.set_shuffle(False)

    keep = eng.track.id
    eng.replace_tracks(scan(more, store), more)
    assert eng.track.id == keep and eng.backend.playing, "a rescan keeps the playing track"

    eng.shutdown()
    snap = hb.read()
    assert snap and snap.clean
    store.close()
    print("  load, seek, clamp, bookmark, pause, skip, mute, repeat, random, folder swap")


def test_speed(tmp: Path) -> None:
    from fake_backend import FakeBackend

    from mp3player.config import Config
    from mp3player.engine import PlaybackEngine
    from mp3player.library import scan
    from mp3player.session import Heartbeat
    from mp3player.store import Store

    music = make_library(tmp, ["talk.mp3"])
    store = Store(tmp / "db.sqlite")
    hb = Heartbeat(tmp / "hb")
    eng = PlaybackEngine(Config(), store, FakeBackend(600.0), hb, scan(music, store), music)
    messages: list[str] = []
    eng.on_status = messages.append
    eng.load(0, autostart=True)

    assert eng.set_speed(2.0) and eng.speed == 2.0
    eng.seek_to(100.0)
    start = time.monotonic()
    time.sleep(1.0)
    eng.poll()
    moved = eng.position - 100.0
    elapsed = time.monotonic() - start
    assert 1.7 * elapsed < moved < 2.3 * elapsed, f"2x moved {moved:.2f}s in {elapsed:.2f}s"

    assert eng.duration == 600.0, "duration stays in media time"
    mark = eng.add_bookmark("at 2x")
    assert 100.0 < mark.position < 110.0, "bookmarks are media time, not wall time"

    eng.set_speed(9.0)
    assert eng.speed == 4.0, "clamped to 4x"
    eng.set_speed(0.01)
    assert eng.speed == 0.25, "clamped to 0.25x"

    eng.set_speed(1.5)
    eng.shutdown()
    store.close()
    store = Store(tmp / "db.sqlite")
    eng2 = PlaybackEngine(
        Config(), store, FakeBackend(600.0), hb, scan(music, store), music
    )
    assert eng2.speed == 1.5, "speed survives a restart"
    store.close()

    store = Store(tmp / "db2.sqlite")
    dumb = PlaybackEngine(
        Config(), store, FakeBackend(60.0, supports_speed=False), hb,
        scan(music, store), music,
    )
    notes: list[str] = []
    dumb.on_status = notes.append
    assert dumb.set_speed(2.0) is False and dumb.speed == 1.0
    assert "cannot change speed" in notes[-1]
    store.close()
    print("  2x really is 2x, media time preserved, clamped, persisted, degrades honestly")


def test_gui(tmp: Path) -> None:
    import fake_tk

    tk, dialogs = fake_tk.install()

    from fake_backend import FakeBackend

    from mp3player import gui as g
    from mp3player.config import Config
    from mp3player.engine import PlaybackEngine
    from mp3player.gui import PlayerWindow
    from mp3player.library import scan
    from mp3player.session import Heartbeat
    from mp3player.store import Store

    music = make_library(tmp, ["01 alpha.mp3", "02 beta.mp3"])
    store = Store(tmp / "db.sqlite")
    hb = Heartbeat(tmp / "hb")
    eng = PlaybackEngine(Config(), store, FakeBackend(30.0), hb, scan(music, store), music)
    win = PlayerWindow(eng, animations=False)
    eng.load(0, autostart=True)
    win.run()
    c = win.c

    def fill(item):
        return c.items[item]["kw"].get("fill")

    def text(item):
        return c.items[item]["kw"].get("text")

    labels = win.menu.labels()
    for wanted in ("Open Folder…", "Speed", "Bookmarks", "Display Colour", "Animations", "Exit"):
        assert wanted in labels, (wanted, labels)
    assert win.pl.items[0].startswith(" ►"), "the playing track is marked in the playlist"
    assert win.root.title_text.startswith("01 alpha")
    assert text(win.ann["state"]) == "PLAY" and text(win.ann["trk"]) == "TRK 01/02"
    assert "01 alpha" in text(win.marquee), "the title is on the display"

    assert win._job is not None and len(win.root.pending()) == 1, "playing keeps exactly one timer"
    win.invoke("play")
    assert win._job is None and not win.root.pending(), "pausing leaves no timer pending"
    assert text(win.ann["state"]) == "PAUSE"
    win.invoke("play")
    assert win._job is not None and eng.is_playing

    mid = fake_tk.Event(x=(g.DIAL_X0 + g.DIAL_X1) / 2, y=160)
    c.fire("<ButtonPress-1>", mid)
    c.fire("<ButtonRelease-1>", mid)
    assert 14.5 < eng.position < 15.5, f"clicking mid dial seeks to half: {eng.position}"
    win.refresh_transport()
    last = win.segs[4]
    assert fill(last["a"]) == win.t["lit"] and fill(last["b"]) == win.t["ghost"]
    needle_x = c.coords(win.needle)[0]
    assert abs(needle_x - (g.DIAL_X0 + g.DIAL_X1) / 2) < 3, "the needle follows"

    dialogs.string_answer = "chorus"
    win.invoke("mark")
    assert win.bm.items and "chorus" in win.bm.items[0] and win.bm.items[0].startswith("  1")
    assert len(win.dial_marks) == 1, "the dial shows the mark"
    assert fill(win.buttons["p1"]["ink"][0]) == win.t["lit"], "bookmark button 1 is lit"
    assert fill(win.buttons["p2"]["ink"][0]) == win.t["unlit"], "bookmark button 2 is dark"
    assert "BOOKMARKS" in c.texts() and "PRESETS" not in c.texts()
    eng.seek_to(22.0)
    win.invoke("p2")
    win.preset(1)
    assert len(eng.bookmarks) == 1 and abs(eng.position - 22.0) < 0.3, "a dark button does nothing"
    b2 = fake_tk.Event(x=454 + 33 + 10, y=210)
    c.fire("<ButtonPress-1>", b2)
    assert win._grab is None and not win.buttons["p2"]["down"], "and does not even press in"
    c.fire("<ButtonRelease-1>", b2)
    win.invoke("p1")
    assert abs(eng.position - 15.0) < 0.6, "a lit one jumps to its bookmark"
    assert text(win.marquee).startswith("BOOKMARK 1"), text(win.marquee)

    win.pl.selection_clear(0, tk.END)
    win.pl.selection_set(1)
    win.pl.fire("<Double-Button-1>")
    assert eng.index == 1 and win.root.title_text.startswith("02 beta")
    assert win.pl.items[1].startswith(" ►") and not win.pl.items[0].startswith(" ►")
    assert "♦" in win.pl.items[0], "the list counts a track's bookmarks"

    win.set_volume(0.4)
    assert eng.volume == 0.4
    lit = [i for i in win.ring if fill(i) == win.t["lit"]]
    assert len(lit) == round(0.4 * (g.RING_DOTS - 1)) + 1
    c.fire("<MouseWheel>", fake_tk.Event(x=g.KNOB_X, y=g.KNOB_Y, delta=120))
    assert eng.volume == 0.42
    knob = fake_tk.Event(x=g.KNOB_X, y=g.KNOB_Y)
    c.fire("<ButtonPress-1>", knob)
    c.fire("<ButtonRelease-1>", knob)
    assert eng.muted and fill(win.ann["mute"]) == win.t["lit"], "pushing the knob mutes"
    c.fire("<ButtonPress-1>", knob)
    c.fire("<B1-Motion>", fake_tk.Event(x=g.KNOB_X, y=g.KNOB_Y - 30))
    c.fire("<ButtonRelease-1>", knob)
    assert not eng.muted and eng.volume == 0.62, f"dragging up turns it up and unmutes: {eng.volume}"

    win.set_speed(1.5)
    assert eng.speed == 1.5 and text(win.ann["spd"]) == "1.50x" and fill(win.ann["spd"]) == win.t["lit"]
    win.nudge_speed(0.05)
    assert eng.speed == 1.55
    win.nudge_speed(0.25)
    assert eng.speed == 1.8, f"1.55 + 0.25 should land on 1.8, got {eng.speed}"
    win.invoke("spd")
    assert eng.speed == 1.0, "SPD cycles back to 1x from an off-cycle rate"
    win.invoke("spd")
    assert eng.speed == 1.25
    win.reset_speed()
    assert eng.speed == 1.0 and fill(win.ann["spd"]) != win.t["lit"]
    assert [e.get("label") for e in win.speed_menu.entries][:3] == ["0.5x", "0.75x", "1x"]

    win.invoke("rpt")
    win.invoke("rdm")
    assert eng.repeat_one and eng.shuffle
    assert fill(win.buttons["rpt"]["led"]) == win.t["lit"] and fill(win.ann["rdm"]) == win.t["lit"]
    win.invoke("rpt")
    win.invoke("rdm")
    assert not eng.repeat_one and not eng.shuffle
    win.invoke("disp")
    assert win.remaining and fill(win.ann["rem"]) == win.t["lit"]
    win.invoke("disp")

    import mp3player.audio as audio

    real_open = audio.open_backend
    audio.open_backend = lambda prefer=None: FakeBackend(30.0, supports_speed=False)
    eng.set_speed(1.5)
    where = eng.backend.position
    old_backend = eng.backend
    win.set_engine("vlc")
    audio.open_backend = real_open
    assert eng.backend is not old_backend and eng.is_playing
    assert abs(eng.backend.position - where) < 0.5, "the new engine picks up at the same spot"
    assert eng.speed == 1.0 and text(win.ann["spd"]) == "SPD N/A", "no speed on this engine"
    assert store.get_meta("backend") == "vlc"
    assert not any("ENGINE ·" in str(x) for x in c.texts()), "no engine read-out on the faceplate"

    assert "min" in win.buttons and "close" in win.buttons
    win.invoke("min")
    assert getattr(win.root, "iconified", False), "minimise"
    grab = fake_tk.Event(x=30, y=40)
    c.fire("<ButtonPress-1>", grab)
    assert win._grab == "window"
    move = fake_tk.Event(x=30, y=40)
    move.x_root, move.y_root = 330, 240
    c.fire("<B1-Motion>", move)
    c.fire("<ButtonRelease-1>", move)
    assert win.root.geometry_calls[-1] == "+420+280", win.root.geometry_calls[-1]

    win.invoke("list")
    assert not win.drawer.packed and not win.var_list.get()
    win.invoke("list")
    assert win.drawer.packed and win.drawer.kw["height"] == g.DRAWER_H

    win.apply_theme("green")
    assert fill(win.ann["state"]) == g.THEMES["green"]["lit"]
    assert win.pl.kw["fg"] == g.THEMES["green"]["mid"]

    win.var_anim.set(True)
    win.apply_animations()
    assert win.root.pending(), "animating"
    for _ in range(6):
        time.sleep(g.FRAME_MS / 1000)
        win.root.run_timers()
    assert any(level > 0 for level in win._levels), "the bars dance while playing"
    win.toggle()
    deadline = time.time() + 5
    while win.root.pending() and time.time() < deadline:
        time.sleep(0.05)
        win.root.run_timers()
    assert not win.root.pending(), "once paused and settled, no timers are left"
    assert all(level == 0 for level in win._levels)

    eng.load(0, autostart=True)
    win.schedule()
    eng.seek_to(29.0)
    deadline = time.time() + 6
    while time.time() < deadline and eng.index == 0:
        time.sleep(0.05)
        win.root.run_timers()
    assert eng.index == 1, "the window rolls into the next track"
    rows = {
        r["title"]: (r["position"], r["finished"])
        for r in store.db.execute("SELECT title, position, finished FROM tracks")
    }
    assert rows["01 alpha"] == (0.0, 1)

    other = tmp / "more"
    other.mkdir()
    (other / "03 gamma.mp3").write_bytes(b"\0" * 999)
    def finish_scan():
        deadline = time.time() + 10
        while win._scan is not None and time.time() < deadline:
            time.sleep(0.02)
            win.root.run_timers()
        assert win._scan is None, "the background scan finishes"

    playing_id = eng.track.id
    dialogs.directory_answer = str(music)
    win.open_folder()
    finish_scan()
    assert eng.track is not None and eng.track.id == playing_id and eng.is_playing
    win._load_folder(other)
    assert eng.track is not None, "an unknown folder is only switched to once something turns up"
    finish_scan()
    assert eng.track is None and not eng.backend.playing, "a folder without it stops cleanly"
    assert store.get_meta("last_root") == str(other)
    assert len(win.pl.items) == 1 and "gamma" in win.pl.items[0]
    empty = tmp / "empty"
    empty.mkdir()
    win._load_folder(empty)
    finish_scan()
    assert len(win.pl.items) == 1, "a folder with nothing playable changes nothing"

    win.close()
    assert win.root.destroyed
    snap = Heartbeat(tmp / "hb").read()
    assert snap and snap.clean, "closing the window flags a clean exit"
    assert store.get_meta("window_pos"), "window position is remembered"
    assert store.get_meta("ui_theme") == "green" and store.get_meta("ui_anim") == "1"
    store.close()
    print("  faceplate built, transport, dial seek, presets, knob, speed, modes, drawer,")
    print("  colours, animation settles to zero timers, handover, folder swap, clean close")


def write_tone(path: Path, seconds: float, hz: float = 440.0, rate: int = 44100) -> None:
    import array
    import math
    import wave

    frames = int(seconds * rate)
    samples = array.array("h", bytes(4 * frames))
    for i in range(frames):
        v = int(9000 * math.sin(2 * math.pi * hz * i / rate))
        samples[2 * i] = samples[2 * i + 1] = v
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())


def pitch(pcm: bytes, rate: int) -> float:
    import array

    x = array.array("h")
    x.frombytes(pcm)
    left = x[0::2]
    crossings = sum(1 for i in range(1, len(left)) if (left[i - 1] < 0) != (left[i] < 0))
    return crossings / 2 / (len(left) / rate)


def test_native(tmp: Path) -> None:
    if not has_audio():
        return
    from mp3player.base import BackendError
    from mp3player.native import NativeBackend, _Feed, _FileSource, index_mp3

    engine = NativeBackend(null_output=True)

    wav = tmp / "tone.wav"
    write_tone(wav, 12.0)
    engine.load(str(wav))
    assert abs(engine.duration - 12.0) < 0.05
    engine.seek(5.0)
    assert engine.position == 5.0, "a seek before play is kept"
    engine.play()
    time.sleep(0.6)
    assert 5.35 < engine.position < 5.85, engine.position
    engine.pause()
    held = engine.position
    time.sleep(0.3)
    assert engine.position == held, "paused means paused"
    engine.play()
    time.sleep(0.3)
    assert held + 0.15 < engine.position < held + 0.5, "resumes where it was heard"
    engine.set_speed(2.0)
    before = engine.position
    time.sleep(0.6)
    moved = engine.position - before
    assert 0.8 < moved < 1.4, f"2x covers about twice the ground: {moved:.2f}"
    engine.set_speed(1.0)
    engine.seek(11.2)
    deadline = time.time() + 3
    while not engine.ended and time.time() < deadline:
        time.sleep(0.02)
    assert engine.ended and not engine.playing, "the end is noticed"

    (tmp / "song.m4a").write_bytes(b"\0" * 64)
    try:
        engine.load(str(tmp / "song.m4a"))
        raise AssertionError("an unsupported format must be refused")
    except BackendError:
        pass
    engine.close()

    import miniaudio
    from mp3player.native import _load_audioop

    assert "urllib.request" not in sys.modules or "email" in sys.modules, "no stand-in left behind"
    aop = _load_audioop()
    for speed in (0.25, 0.5, 0.75, 1.5, 2.0, 3.0, 4.0):
        src = _FileSource(str(wav))
        gen = miniaudio.stream_any(src, miniaudio.FileFormat.WAV, miniaudio.SampleFormat.SIGNED16, 2, 44100, 4096)
        feed = _Feed(gen, src, 0, 44100, speed, aop)
        out = bytearray()
        while len(out) < 44100 * 4 * 3:
            out += feed.read(2048)
        feed.close()
        heard = pitch(bytes(out), 44100)
        assert abs(heard - 440) < 3, f"{speed}x changed the pitch to {heard:.1f} Hz"
        assert abs(feed.handed / 44100 - 3 * speed) < 0.1, "media time runs at the chosen speed"

    mp3 = ROOT / "tests" / "data" / "tone.mp3"
    index = index_mp3(str(mp3))
    assert index and index.rate == 22050 and index.parts[0].samples == 576
    assert abs(index.duration - 40.0) < 0.2
    engine = NativeBackend(null_output=True)
    engine.load(str(mp3))
    started = time.perf_counter()
    engine.seek(35.0)
    assert time.perf_counter() - started < 0.1, "indexed seek"
    engine.play()
    time.sleep(0.4)
    assert 35.2 < engine.position < 35.6, engine.position
    engine.close()

    import importlib.util
    import subprocess

    if importlib.util.find_spec("tkinter") is None:
        print("  (release self-test skipped: this Python has no tkinter)")
    else:
        env = dict(os.environ, MP3LITE_DATA=str(tmp / "selftest"))
        result = subprocess.run(
            [sys.executable, str(ROOT / "run.py"), "--self-test", str(mp3)],
            capture_output=True, text=True, timeout=60, env=env,
        )
        assert result.returncode == 0, f"release self-test failed:\n{result.stdout}{result.stderr}"
    print("  plays, seeks, pauses and resumes on the spot, 2x speed at the same pitch,")
    print("  notices the end, refuses what it can't decode, instant MP3 seeks")


def test_vlc_seek(tmp: Path) -> None:
    import types

    class State:
        NothingSpecial, Opening, Playing, Paused, Stopped, Ended, Error = range(7)

    class Media:
        def parse_with_options(self, *a):
            pass

        def get_duration(self):
            return 100_000

        def release(self):
            pass

    class Player:
        def __init__(self):
            self.state, self.ms = State.NothingSpecial, 0

        def set_media(self, m):
            self.state, self.ms = State.NothingSpecial, 0

        def play(self):
            self.state = State.Playing

        def set_pause(self, flag):
            self.state = State.Paused

        def set_time(self, ms):
            if self.state in (State.Playing, State.Paused):
                self.ms = ms

        def get_time(self):
            return self.ms if self.state in (State.Playing, State.Paused) else -1

        def get_state(self):
            return self.state

        def get_length(self):
            return 100_000

        def is_playing(self):
            return self.state == State.Playing

        def set_rate(self, r):
            return 0

        def audio_set_volume(self, v):
            pass

        def stop(self):
            self.state = State.Stopped

        def release(self):
            pass

    class Instance:
        def __init__(self, *a):
            pass

        def media_player_new(self):
            return Player()

        def media_new_path(self, p):
            return Media()

        def release(self):
            pass

    sys.modules["vlc"] = types.SimpleNamespace(Instance=Instance, State=State)
    try:
        from mp3player.audio import VlcBackend

        v = VlcBackend()
        v.load("x.mp3")
        v.seek(30.0)
        assert v.position == 30.0
        v.play()
        assert v._p.ms == 30_000, "the resume point survives play()"
        v.seek(10.0)
        assert v._p.ms == 10_000
    finally:
        del sys.modules["vlc"]
    print("  a seek made before play survives on VLC")


def test_library(tmp: Path) -> None:
    from mp3player.__main__ import open_preferred, resolve_root
    from mp3player.library import scan
    from mp3player.store import Store

    music = make_library(tmp, ["10 ten.mp3", "2 two.mp3", "1 one.mp3", "notes.txt"])
    (music / "sub").mkdir()
    (music / "sub" / "3 three.MP3").write_bytes(b"\0" * 777)
    store = Store(tmp / "db.sqlite")
    names = [t.name for t in scan(music, store)]
    assert names == ["1 one.mp3", "2 two.mp3", "10 ten.mp3", "3 three.MP3"], names
    again = [t.id for t in scan(music, store)]
    assert len(again) == 4, "a rescan reads the cache"

    assert resolve_root(str(music), store) == music
    store.set_meta("last_root", str(music / "sub"))
    assert resolve_root(None, store) == music / "sub", "the last folder is remembered"
    store.set_meta("last_root", str(tmp / "gone"))
    assert resolve_root(None, store) != tmp / "gone", "a vanished folder falls back"
    store.close()

    import mp3player.__main__ as entry
    from mp3player.audio import BackendError

    tried = []

    def fake_open(prefer=None):
        tried.append(prefer)
        if prefer == "vlc":
            raise BackendError("no VLC here")
        return prefer or "auto-pick"

    real = entry.open_backend
    entry.open_backend = fake_open
    try:
        assert open_preferred(None, "mpv") == "mpv", "the engine chosen in the window is used"
        assert open_preferred(None, "vlc") == "auto-pick", "a missing favourite falls back to auto"
        try:
            open_preferred("vlc", "mpv")
            raise AssertionError("--backend must fail loudly, not fall back")
        except BackendError:
            pass
    finally:
        entry.open_backend = real
    assert tried == ["mpv", "vlc", None, "vlc"], tried
    from mp3player.library import FolderScan, cached_tracks

    store = Store(tmp / "db.sqlite")
    known = [t.path for t in cached_tracks(music, store)]
    assert [os.path.basename(p) for p in known] == ["1 one.mp3", "2 two.mp3", "10 ten.mp3", "3 three.MP3"]
    (music / "11 eleven.mp3").write_bytes(b"\0" * 555)
    scanner = FolderScan(music, store.path, batch=2)
    scanner.start()
    scanner.join(10)
    messages = []
    while not scanner.queue.empty():
        messages.append(scanner.queue.get())
    assert messages[0] == ("total", 5) and messages[-1] == ("done", None, [])
    batches = [m for m in messages if m[0] == "batch"]
    assert len(batches) >= 3, "tracks arrive in batches"
    found = [t.name for m in batches for t in m[1]]
    assert found == ["1 one.mp3", "2 two.mp3", "10 ten.mp3", "11 eleven.mp3", "3 three.MP3"], found
    new_rows = [row for m in batches for row in m[2]]
    assert [os.path.basename(r[1]) for r in new_rows] == ["11 eleven.mp3"], "only the new file is written"
    store.close()
    print("  natural sort, recursive scan, cached rescan, last folder and engine remembered,")
    print("  instant listing from the database, background scan in batches")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def player(tmp: Path, names=("one.mp3", "two.mp3", "three.mp3"), *, music: Path | None = None, **fake):
    """An engine on a clock that only moves when a test moves it."""
    from fake_backend import FakeBackend

    from mp3player.config import Config
    from mp3player.engine import PlaybackEngine
    from mp3player.library import scan
    from mp3player.session import Heartbeat
    from mp3player.store import Store

    clock = Clock()
    music = music or make_library(tmp, names)
    store = Store(tmp / "db.sqlite")
    engine = PlaybackEngine(
        Config(), store, FakeBackend(100.0, clock=clock, **fake), Heartbeat(tmp / "hb"),
        scan(music, store), music,
    )
    messages: list[str] = []
    engine.on_status = messages.append
    return engine, clock, messages


def by_name(engine, name: str) -> int:
    return next(i for i, t in enumerate(engine.tracks) if t.name == name)


def test_place(tmp: Path) -> None:
    eng, clock, messages = player(tmp, ("a.mp3", "b.mp3", "c.mp3", "d.mp3"))
    store = eng.store
    a, b, _c, d = (t.id for t in eng.tracks)

    eng.load(0, autostart=True)
    eng.seek_to(45.0)
    eng.load(1)
    eng.load(0)
    assert eng.position == 45.0, "a track opens where it was left"

    eng.backend.broken = {"b.mp3", "c.mp3"}
    eng.play()
    clock.now += 10
    assert not eng.load(1, autostart=True)
    assert eng.index == 0 and not eng.is_playing and "b.mp3" in messages[-1]
    assert store.get_position(a) == 55.0, "a file that will not open costs the current one nothing"
    eng.beat()
    assert eng.hb.read().position == 55.0
    eng.toggle()
    assert eng.is_playing and eng.live_position == 55.0, "play picks up again"

    assert eng.skip(1) and eng.index == 3 and eng.is_playing, "next steps over broken files"
    assert "skipped 2 files" in messages[-1]
    assert not eng.skip(1) and eng.index == 3
    eng.backend.broken = {"a.mp3", "b.mp3", "c.mp3"}
    eng.seek_to(30.0)
    assert not eng.skip(-1) and eng.index == 3, "all of them broken: stay"
    eng.shutdown()
    assert store.get_position(d) == 30.0 and store.get_position(a) == 55.0
    store.close()
    print("  resume, broken files keep the place and are stepped over")


def test_track_end(tmp: Path) -> None:
    import sqlite3

    for exact in (False, True):
        folder = tmp / str(exact)
        folder.mkdir()
        eng, clock, messages = player(folder, exact=exact)
        store = eng.store
        first = eng.tracks[0].id
        eng.load(0, autostart=True)
        clock.now += 99.7
        moved = eng.poll()
        assert moved is not exact, "only a backend without an exact end needs a margin"
        if exact:
            assert eng.index == 0
            clock.now += 5
            assert not eng.is_playing and eng.needs_poll, "the end still has to be dealt with"
            assert eng.poll()
        assert eng.index == 1 and eng.is_playing
        assert tuple(store.get_track(first))[6:8] == (0.0, 1), "finished, and back at the start"

        clock.now += 200
        eng.toggle()
        assert eng.index == 2 and eng.is_playing, "a key pressed right at the end does not lose it"
        clock.now += 200
        assert not eng.poll() and "end of list" in messages[-1]
        assert not eng.needs_poll and eng.position == 0.0
        assert not eng.hb.read().playing, "nothing to carry on with after a crash"
        eng.play()
        clock.now += 3
        assert eng.live_position == 3.0, "play starts the last track over"

        eng.backend.dies_at = 60.0
        clock.now += 200
        assert not eng.poll() and "cannot read" in messages[-1]
        last = eng.track.id
        assert eng.index == 2 and not eng.needs_poll
        assert tuple(store.get_track(last))[6:8] == (60.0, 0), "a drive that went away is not the end"
        eng.backend.dies_at = None
        eng.play()
        clock.now += 1
        assert eng.is_playing and eng.live_position == 61.0

        eng.load(1, autostart=False)
        store.save_position(last, 5000.0)
        eng.load(2, autostart=False)
        eng.flush(force=True)
        assert eng.position == 0.0 and store.get_position(last) == 5000.0, "a shorter file is there now"
        eng.seek_to(61.0)
        eng.flush(force=True)

        def gone(_seconds):
            raise FileNotFoundError("the drive is not there")

        eng.pause()
        eng.backend.seek = gone
        eng.stop()
        assert "cannot read" in messages[-1] and tuple(store.get_track(last))[6:8] == (61.0, 0)
        del eng.backend.seek
        eng.play()
        clock.now += 1
        assert eng.live_position == 62.0, "and Play works once it is back"
        eng.backend.seek = gone
        clock.now += 200
        assert not eng.poll() and "end of list" in messages[-1], "gone in the last moment"
        del eng.backend.seek
        eng.play()
        clock.now += 5

        def full(*_args, **_kwargs):
            raise sqlite3.OperationalError("database or disk is full")

        store.save_position = full
        eng.shutdown()
        left = eng.hb.read()
        assert not left.clean and left.position == 5.0, "a place that was not saved is recovered next time"
        del store.save_position
        store.close()
    print("  every end is noticed, late or not; a read error, a missing file and a full disk keep the place")


def test_restart(tmp: Path) -> None:
    from mp3player.__main__ import claim, take_over
    from mp3player.config import Config

    eng, clock, _ = player(tmp)
    book, other = eng.tracks[0].id, eng.tracks[1].id
    eng.load(0, autostart=True)
    eng.seek_to(80.0)
    eng.shutdown()
    eng.store.close()
    for _ in range(4):
        eng, clock, _ = player(tmp, music=tmp / "music")
        assert take_over(eng.hb, eng.store, Config()) is None, "a clean quit leaves nothing to recover"
        eng.load(0)
        assert eng.position == 80.0, "opening and closing does not creep backwards"
        eng.shutdown()
        eng.store.close()

    eng, clock, _ = player(tmp, music=tmp / "music")
    eng.load(0, autostart=True)
    clock.now += 12
    eng.poll()
    eng.store.save_position(book, 81.0)
    eng.store.close()

    eng, clock, messages = player(tmp, music=tmp / "music")
    crashed = take_over(eng.hb, eng.store, Config())
    assert crashed and crashed.playing and crashed.track_id == book and crashed.position == 92.0
    assert 88.9 < eng.store.get_position(book) < 89.6, "saved before anything else is opened"
    assert take_over(eng.hb, eng.store, Config()) is None, "and only once"
    eng.load(1)
    assert eng.track.id == other
    eng.load(0)
    assert 88.9 < eng.position < 89.6
    eng.store.save_position(other, 33.0)
    eng.load(1, resume=False)
    assert eng.position == 0.0
    eng.shutdown()
    assert eng.store.get_position(other) == 33.0, "--no-resume alone does not wipe a saved place"
    eng.store.close()

    first = claim(tmp / "lock")
    assert first is not None and claim(tmp / "lock") is None, "one copy at a time"
    first.close()
    again = claim(tmp / "lock")
    assert again is not None
    again.close()
    print("  no creep, crash place saved first, --no-resume is harmless, single copy")


def test_killed(tmp: Path) -> None:
    """The real thing: a process that is killed in the middle of a track, on any system."""
    from mp3player.__main__ import take_over
    from mp3player.config import Config

    make_library(tmp, ["one.mp3", "two.mp3"])
    child = (
        "import sys, time; from pathlib import Path\n"
        f"sys.path[:0] = [{str(ROOT)!r}, {str(ROOT / 'tests')!r}]\n"
        "import test_player as t\n"
        f"tmp = Path({str(tmp)!r})\n"
        "eng, clock, _ = t.player(tmp, music=tmp / 'music')\n"
        "eng.backend._clock = time.monotonic\n"
        "eng.load(1, autostart=True); eng.seek_to(50.0); print('playing', flush=True)\n"
        "while True: time.sleep(0.1); eng.poll()\n"
    )
    # In a virtual environment on Windows, sys.executable only starts the real one.
    python = getattr(sys, "_base_executable", None) or sys.executable
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    process = subprocess.Popen([python, "-c", child], stdout=subprocess.PIPE, env=env)
    try:
        assert process.stdout.readline().strip() == b"playing"
        time.sleep(2.0)
    finally:
        process.kill()
        process.wait()
        process.stdout.close()

    eng, _clock, _ = player(tmp, music=tmp / "music")
    saved = eng.store.get_position(eng.tracks[1].id)
    snap = take_over(eng.hb, eng.store, Config())
    assert snap and snap.playing and 51.5 < snap.position < 53.0, snap
    assert saved == 50.0, "the database alone is behind"
    eng.load(1)
    assert abs(eng.position - (snap.position + 0.5 - 3.0)) < 0.6, eng.position
    print(f"  killed at {snap.position:.2f}s, database at {saved:.2f}s, back at {eng.position:.2f}s")
    eng.shutdown()
    eng.store.close()


def test_marks(tmp: Path) -> None:
    eng, clock, _ = player(tmp)
    eng.load(0, autostart=True)
    clock.now += 41
    first, where = eng.track.id, eng.live_position
    clock.now += 100
    eng.poll()
    assert eng.index == 1
    mark = eng.add_bookmark("chorus", track_id=first, position=where)
    assert mark.position == 41.0 and mark.track_id == first, "the place shown is the place saved"
    assert eng.bookmarks == [] and eng.bookmark_counts[first] == 1
    eng.rename_bookmark(mark, "verse")
    assert eng.bookmarks == [], "the list keeps to the track that is loaded"
    eng.load(0)
    assert [m.label for m in eng.bookmarks] == ["verse"]
    eng.add_bookmark("", position=41.4)
    assert [m.label for m in eng.bookmarks] == ["verse"], "marking twice keeps the name"
    eng.rename_bookmark(eng.bookmarks[0], "")
    assert [m.label for m in eng.bookmarks] == [""], "but it can be cleared"
    eng.load(1)
    eng.delete_bookmark(mark)
    assert eng.bookmark_counts[first] == 0
    eng.set_volume(0.3)
    eng.shutdown()
    assert eng.store.get_meta("volume") == "0.3"
    eng.store.close()
    print("  bookmarks stay with their own time and track")


def test_config(tmp: Path) -> None:
    import mp3player.config as cfg

    saved = cfg.DATA_DIR, cfg.CONFIG_PATH, cfg.LOG_PATH
    cfg.DATA_DIR, cfg.CONFIG_PATH, cfg.LOG_PATH = tmp, tmp / "config.json", tmp / "log"
    try:
        assert cfg.load_config() == cfg.Config()
        cfg.CONFIG_PATH.write_text(
            '{"volume": "loud", "seek_small": 7, "autoplay_next": 1, "tick_seconds": NaN, "x": 1}',
            encoding="utf-8-sig",
        )
        got = cfg.load_config()
        assert (got.volume, got.seek_small, got.autoplay_next, got.tick_seconds) == (0.8, 7, True, 1.0)
        note = cfg.LOG_PATH.read_text(encoding="utf-8")
        assert "volume" in note and "autoplay_next" in note and "seek_small" not in note
        cfg.CONFIG_PATH.write_text('{"volume": 1' + "0" * 400 + "}", encoding="utf-8")
        assert cfg.load_config().volume == 0.8
        cfg.CONFIG_PATH.write_text('{"volume": 0.5,}', encoding="utf-8")
        assert cfg.load_config(volume=0.2).volume == 0.2
        assert "was not used" in cfg.LOG_PATH.read_text(encoding="utf-8")
    finally:
        cfg.DATA_DIR, cfg.CONFIG_PATH, cfg.LOG_PATH = saved
    print("  a bad setting is noted and skipped, the rest still count")


def test_identity(tmp: Path) -> None:
    from mp3player import library as lib
    from mp3player.library import FolderScan, cached_tracks, scan
    from mp3player.store import Store

    music = tmp / "music"
    for name in ("Dune", "Dune 2"):
        (music / name).mkdir(parents=True)
        (music / name / "01.mp3").write_bytes(b"\0" * 1000)
    (music / "2²3 ten.mp3").write_bytes(b"\0" * 1001)
    (music / "._ghost.mp3").write_bytes(b"\0" * 1002)
    store = Store(tmp / "db.sqlite")
    where = lambda tracks: [Path(t.path).relative_to(music.resolve()).as_posix() for t in tracks]

    tracks = scan(music, store)
    assert where(tracks) == ["2²3 ten.mp3", "Dune/01.mp3", "Dune 2/01.mp3"], where(tracks)
    _, dune, dune2 = tracks
    assert dune.id != dune2.id, "same name and size in two folders are two files"
    store.save_position(dune.id, 10.0)
    store.save_position(dune2.id, 20.0)
    assert [t.id for t in scan(music, store)] == [t.id for t in tracks], "and stay the same two"
    assert store.progress_map().keys() == {dune.id, dune2.id}, "only files with progress are held"

    (music / "Dune").rename(music / "Arrakis")
    moved = scan(music, store)
    assert where(moved)[1] == "Arrakis/01.mp3" and moved[1].id == dune.id, "a renamed folder keeps it"

    book = moved[1]
    store.add_bookmark(book.id, 5.0, "here")
    store.set_meta("last_track", book.id)
    Path(book.path).write_bytes(b"\0" * 1500)
    edited = scan(music, store)[1]
    assert edited.path == book.path and edited.id != book.id
    assert store.get_position(edited.id) == 10.0, "edited tags do not cost the place"
    assert [m.label for m in store.bookmarks(edited.id)] == ["here"]
    assert store.get_meta("last_track") == edited.id

    def rescan(known):
        scanner = FolderScan(music, store.path, known)
        scanner.run()
        found = []
        while True:
            message = scanner.queue.get()
            if message[0] == "batch":
                store.save_scan(message[2])
                found += message[1]
            elif message[0] == "done":
                return found, message[1], message[2]

    known = cached_tracks(music, store)
    found, error, gone = rescan(known)
    assert error is None and gone == []
    assert all(a is b for a, b in zip(found, known)), "a rescan reuses the list it was given"

    (music / "2²3 ten.mp3").unlink()
    Path(edited.path).unlink()
    found, error, gone = rescan(known)
    store.forget(gone)
    assert len(gone) == 2 and len(found) == 1
    assert store.get_position(edited.id) == 10.0, "a missing file with a place is remembered"
    assert "2²3 ten.mp3" not in where(cached_tracks(music, store)), "one without is dropped"

    real = lib._probe
    (music / "locked.mp3").write_bytes(b"\0" * 1700)
    lib._probe = lambda path: None
    try:
        assert next(t for t in scan(music, store) if t.name == "locked.mp3").display == "locked"
    finally:
        lib._probe = real
    lib._probe = lambda path: ("A Title", "", "", 5.0)
    try:
        assert "A Title" in [t.title for t in scan(music, store)], "read again once it can be"
    finally:
        lib._probe = real

    gone_root = FolderScan(tmp / "unplugged", store.path, known)
    gone_root.run()
    assert isinstance(gone_root.queue.get()[1], OSError), "a missing drive is an error, not empty"

    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(music), str(music / "Dune 2" / "loop"))
        away = tmp / "away"
        away.mkdir()
        (away / "far.mp3").write_bytes(b"\0" * 1800)
        _winapi.CreateJunction(str(away), str(music / "link"))
        names = [t.name for t in scan(music, store)]
        assert sorted(names) == ["01.mp3", "far.mp3", "locked.mp3"], names
        os.rmdir(music / "Dune 2" / "loop")
        os.rmdir(music / "link")
    store.close()
    print("  twins, moves, edited tags, removals, retries, odd names and looping folders")


def test_twins(tmp: Path) -> None:
    """Files with the same name and size, which used to share one place."""
    import sqlite3

    from mp3player import library as lib
    from mp3player.library import scan
    from mp3player.store import Store

    # A database from before 3.3.0 does not know about twins.
    old = sqlite3.connect(tmp / "db.sqlite")
    old.execute(
        "CREATE TABLE tracks (id TEXT PRIMARY KEY, path TEXT NOT NULL, title TEXT NOT NULL DEFAULT '',"
        " artist TEXT NOT NULL DEFAULT '', album TEXT NOT NULL DEFAULT '', duration REAL NOT NULL DEFAULT 0,"
        " position REAL NOT NULL DEFAULT 0, finished INTEGER NOT NULL DEFAULT 0, played_at REAL)"
    )
    book = tmp / "Book"
    for disc in ("Disc 1", "Disc 2", "Disc 3"):
        (book / disc).mkdir(parents=True)
        (book / disc / "01.mp3").write_bytes(b"\0" * 1000)
    plain = lib.track_id("01.mp3", 1000)
    old.execute("INSERT INTO tracks (id, path, title, position) VALUES (?, ?, 'x', 77)",
                (plain, str(book / "Disc 2" / "01.mp3")))
    old.commit()
    old.close()
    store = Store(tmp / "db.sqlite")

    def places(root: Path) -> list[tuple[float, list[str]]]:
        return [(store.get_position(t.id), [m.label for m in store.bookmarks(t.id)]) for t in scan(root, store)]

    assert store.get_track(plain)["title"] == "", "the title may be another one's, so it is read again"
    assert places(book) == [(77.0, [])] * 3, "the shared place goes to all of them"
    tracks = scan(book, store)
    assert len({t.id for t in tracks}) == 3
    for n, track in enumerate(tracks, 1):
        store.save_position(track.id, n * 100.0)
        store.add_bookmark(track.id, 5.0, f"disc {n}")
    apart = [(100.0, ["disc 1"]), (200.0, ["disc 2"]), (300.0, ["disc 3"])]
    assert places(book) == apart

    book.rename(tmp / "Moved")
    assert places(tmp / "Moved") == apart, "the whole book moved"
    for n in (1, 2, 3):
        (tmp / "Moved" / f"Disc {n}").rename(tmp / "Moved" / f"CD {n}")
    assert places(tmp / "Moved") == apart, "its folders were renamed"
    for n in (1, 2, 3):
        (tmp / "Moved" / f"CD {n}" / "01.mp3").write_bytes(b"\0" * 1200)
    assert places(tmp / "Moved") == apart, "all of them were tagged alike"

    shutil.copytree(tmp / "Moved", tmp / "Copy")
    assert places(tmp / "Copy") == apart, "a copy starts where the original is"
    store.save_position(scan(tmp / "Copy", store)[0].id, 150.0)
    assert places(tmp / "Moved") == apart, "and goes its own way from there"
    shutil.rmtree(tmp / "Moved")
    (tmp / "Copy").rename(tmp / "Last")
    assert places(tmp / "Last")[0] == (150.0, ["disc 1"])
    assert places(tmp / "Last")[1:] == apart[1:]

    real = lib._probe
    (tmp / "Last" / "CD 1" / "01.mp3").write_bytes(b"\0" * 1300)
    lib._probe = lambda path: None
    try:
        assert places(tmp / "Last")[0] == (150.0, ["disc 1"]), "edited, and locked while we look"
    finally:
        lib._probe = real
    assert places(tmp / "Last")[0] == (150.0, ["disc 1"]), "and once it can be read"
    store.close()
    print("  moved, renamed, edited, copied, locked: each keeps its own place and bookmarks")


@contextlib.contextmanager
def readable_tags():
    """Files that say what they are at the start, so that a test can choose title and length."""
    from mp3player import library as lib

    real = lib._probe

    def probe(path):
        try:
            with open(path, "rb") as fh:
                title, seconds = fh.read(64).rstrip(b"\0").decode().split("|")
        except OSError:
            return None
        return title, "", "", float(seconds)

    lib._probe = probe
    try:
        yield
    finally:
        lib._probe = real


def recording(path: Path, title: str, seconds: float, sound: int, tags: int = 64) -> None:
    import random

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(f"{title}|{seconds}".encode().ljust(tags, b"\0") + random.Random(sound).randbytes(40000))


def test_replaced(tmp: Path) -> None:
    """Another file where one used to be, and files that only look the same."""
    with readable_tags():
        for terminal in (True, False):
            look_alikes(tmp / str(terminal), terminal)
    print("  the next book in the same folder, swapped folders, look-alikes, copies, deleted files")


def look_alikes(base: Path, terminal: bool) -> None:
    from mp3player.library import FolderScan, cached_tracks, scan
    from mp3player.store import Store

    base.mkdir()
    store = Store(base / "db.sqlite")

    def look(root: Path) -> dict[str, tuple]:
        if terminal:
            tracks = scan(root, store)
        else:
            scanner = FolderScan(root, store.path, cached_tracks(root, store))
            scanner.run()
            tracks = []
            while (message := scanner.queue.get())[0] != "done":
                if message[0] == "batch":
                    assert store.save_scan(message[2])
                    tracks += message[1]
            assert message[1] is None, message[1]
            store.forget(message[2])
        return {
            Path(t.path).relative_to(root.resolve()).as_posix(): (
                t.title, store.get_position(t.id), [m.label for m in store.bookmarks(t.id)])
            for t in tracks
        }

    def leave(root: Path, place: float) -> None:
        track = next(t for t in cached_tracks(root.parent, store) if Path(t.path) == root.resolve())
        store.save_position(track.id, place)
        store.add_bookmark(track.id, 1.0, track.title)

    # The next book goes where the last one was, with parts of nearly the same length.
    shelf = base / "shelf"
    recording(shelf / "Current/01.mp3", "Old", 300.0, 1)
    look(shelf)
    leave(shelf / "Current/01.mp3", 120.0)
    (shelf / "Current").rename(shelf / "Done")
    recording(shelf / "Current/01.mp3", "New", 300.2, 2, tags=70)
    after = {"Current/01.mp3": ("New", 0.0, []), "Done/01.mp3": ("Old", 120.0, ["Old"])}
    assert look(shelf) == after == look(shelf), "the old book keeps its place, the new one has none"
    leave(shelf / "Current/01.mp3", 50.0)
    (shelf / "Current").rename(shelf / "x")
    (shelf / "Done").rename(shelf / "Current")
    (shelf / "x").rename(shelf / "Done")
    after = {"Current/01.mp3": ("Old", 120.0, ["Old"]), "Done/01.mp3": ("New", 50.0, ["New"])}
    assert look(shelf) == after == look(shelf), "two folders swapped names"

    # Same name, same size, same length, but another chapter.
    discs = base / "discs"
    recording(discs / "Disc 1/01.mp3", "Chapter 1", 900.0, 3)
    look(discs)
    leave(discs / "Disc 1/01.mp3", 400.0)
    recording(discs / "Disc 2/01.mp3", "Chapter 9", 900.0, 4)
    assert look(discs)["Disc 2/01.mp3"] == ("Chapter 9", 0.0, []), "a new file starts at the start"
    shutil.copytree(discs / "Disc 1", discs / "Copy")
    assert look(discs)["Copy/01.mp3"] == ("Chapter 1", 400.0, ["Chapter 1"]), "a copy does not"

    # The original gets new tags before the copy is seen for the first time.
    for copy, tags in (("Backup", 65), ("Old", 66)):
        recording(base / copy / "Main/01.mp3", "Chapter 2", 900.0, 5, tags=tags)
        look(base / copy)
        leave(base / copy / "Main/01.mp3", 70.0)
        shutil.copytree(base / copy / "Main", base / copy / copy)
        recording(base / copy / "Main/01.mp3", "Edited", 900.0, 5, tags=500)
        found = look(base / copy)
        assert found["Main/01.mp3"] == ("Edited", 70.0, ["Chapter 2"])
        assert found[f"{copy}/01.mp3"] == ("Chapter 2", 70.0, ["Chapter 2"]), "both have the place"

    # Two books of equal parts, and all folders renamed at once.
    books = base / "books"
    for n, (book, disc) in enumerate((b, d) for b in "AB" for d in (1, 2)):
        recording(books / f"Book {book}" / f"Disc {disc}" / "01.mp3", f"{book}{disc}", 900.0, 10 + n)
    look(books)
    for book, disc in ("A1", "A2", "B1", "B2"):
        leave(books / f"Book {book}" / f"Disc {disc}" / "01.mp3", ord(book) + int(disc))
    for book, disc in ("A1", "A2", "B1", "B2"):
        (books / f"Book {book}" / f"Disc {disc}").rename(books / f"Book {book}" / f"CD {disc}")
    for name, (title, place, marks) in look(books).items():
        assert name == f"Book {title[0]}/CD {title[1]}/01.mp3"
        assert (place, marks) == (ord(title[0]) + int(title[1]), [title]), name
    for book in "AB":
        (books / f"Book {book}").rename(books / f"Book {book} (unabridged)")
    for name, (title, place, marks) in look(books).items():
        assert (place, marks) == (ord(title[0]) + int(title[1]), [title]), name

    # Twins: one is edited where it is while the other one moves, or a new one turns up.
    pair = base / "pair"
    recording(pair / "A/01.mp3", "One", 900.0, 20)
    recording(pair / "B/01.mp3", "Two", 900.0, 21)
    look(pair)
    leave(pair / "A/01.mp3", 31.0)
    leave(pair / "B/01.mp3", 32.0)
    recording(pair / "B/01.mp3", "Two!", 900.0, 21, tags=90)
    (pair / "A").rename(pair / "C")
    assert look(pair) == {"B/01.mp3": ("Two!", 32.0, ["Two"]), "C/01.mp3": ("One", 31.0, ["One"])}
    recording(pair / "C/01.mp3", "One!", 900.0, 20, tags=95)
    recording(pair / "A/01.mp3", "Three", 900.0, 22)
    after = look(pair)
    assert after["C/01.mp3"] == ("One!", 31.0, ["One"]), after
    (pair / "C").rename(pair / "D")
    recording(pair / "A/01.mp3", "Four", 900.0, 23, tags=95)
    after = look(pair)
    assert after["D/01.mp3"] == ("One!", 31.0, ["One"]) and after["A/01.mp3"] == ("Four", 0.0, [])

    same = base / "same titles"
    for folder, sound, place in (("A", 30, 41.0), ("B", 31, 42.0)):
        recording(same / folder / "01.mp3", "Track", 900.0, sound)
        look(same)
        leave(same / folder / "01.mp3", place)
    recording(same / "B/01.mp3", "Track", 900.0, 31, tags=90)
    (same / "A").rename(same / "C")
    assert look(same) == {"B/01.mp3": ("Track", 42.0, ["Track"]), "C/01.mp3": ("Track", 41.0, ["Track"])}

    # Parts of exactly the same size: only the tags tell the next book from the last one.
    exact = base / "exact"
    recording(exact / "Current/01.mp3", "Old", 300.0, 40)
    look(exact)
    leave(exact / "Current/01.mp3", 200.0)
    (exact / "Current").rename(exact / "Done")
    recording(exact / "Current/01.mp3", "New", 300.0, 41)
    after = {"Current/01.mp3": ("New", 0.0, []), "Done/01.mp3": ("Old", 200.0, ["Old"])}
    for _ in range(2):
        found = look(exact)
        assert found == after, found

    # A title corrected without a change in size, then the book is moved and the next one put there.
    fixed = base / "fixed"
    recording(fixed / "Current/01.mp3", "Odl", 300.0, 42)
    look(fixed)
    leave(fixed / "Current/01.mp3", 210.0)
    recording(fixed / "Current/01.mp3", "Old", 300.0, 42)
    look(fixed)
    (fixed / "Current").rename(fixed / "Done")
    recording(fixed / "Current/01.mp3", "New", 500.0, 43, tags=77)
    assert look(fixed)["Done/01.mp3"][1:] == (210.0, ["Odl"])

    many = base / "many"
    for n in range(300):
        recording(many / "x" / str(n) / "01.mp3", f"Book {n}", 300.0, 100 + n, tags=64 + n)
    look(many)
    (many / "x").rename(many / "y")
    started = time.monotonic()
    look(many)
    assert time.monotonic() - started < 3.0, "the same file name in every folder is not slow"

    if not terminal:
        shutil.rmtree(shelf / "Current")
        look(shelf)
        assert [t.title for t in cached_tracks(shelf, store)] == ["New"], "deleted files are not listed"
        recording(shelf / "Current/01.mp3", "Old", 300.0, 1)
        assert look(shelf)["Current/01.mp3"] == ("Old", 120.0, ["Old"]), "but not forgotten"
    store.close()


def test_rescan(tmp: Path) -> None:
    """A scan finds edited files while one of them is playing."""
    import fake_tk

    fake_tk.install()

    from fake_backend import FakeBackend

    from mp3player import library as lib
    from mp3player.__main__ import pick_first, take_over
    from mp3player.config import Config
    from mp3player.engine import PlaybackEngine
    from mp3player.gui import PlayerWindow
    from mp3player.library import cached_tracks, scan
    from mp3player.session import Heartbeat
    from mp3player.store import Store

    music = make_library(tmp, ["1.mp3", "2.mp3", "3.mp3"])
    store = Store(tmp / "db.sqlite")
    scan(music, store)

    def window():
        eng = PlaybackEngine(Config(), store, FakeBackend(5000.0), Heartbeat(tmp / "hb"),
                             cached_tracks(music, store), music)
        return eng, PlayerWindow(eng, animations=False)

    def drain_until(win, done) -> None:
        deadline = time.time() + 10
        while not done() and time.time() < deadline:
            time.sleep(0.01)
            for key, (delay, _fn) in list(win.root.timers.items()):
                if delay < 500:
                    win.root.run_timer(key)
        assert done()

    def edit(size: int) -> None:
        for n in (1, 2, 3):
            (music / f"{n}.mp3").write_bytes(b"\0" * (size + n))

    real, held = lib._probe, [True]

    def slow(path):
        while held[0] and os.path.basename(path) == "3.mp3":
            time.sleep(0.01)
        time.sleep(0.15)
        return real(path)

    edit(3000)
    eng, win = window()
    eng.load(1, autostart=True)
    eng.seek_to(100.0)
    before = eng.track.id
    lib._probe = slow
    try:
        win.start_scan(music)
        drain_until(win, lambda: eng.track.id != before)
        assert win._scan is not None, "the scan is still running"
        assert eng.hb.read().track_id == eng.track.id, "a crash now would find the right track"
        eng.seek_to(2500.0)
        eng.add_bookmark("important")
        win.close()
    finally:
        held[0] = False
        lib._probe = real
    playing = eng.track.id
    assert store.get_position(playing) >= 2500.0
    assert [m.label for m in store.bookmarks(playing)] == ["important"], "closed before the scan was done"
    assert pick_first(store, scan(music, store), music, None) == playing

    # Something else holds the database while the scan wants to save.
    (music / "4.mp3").write_bytes(b"\0" * 4004)
    eng, win = window()
    save, busy = store.save_scan, [True]
    store.save_scan = lambda rows: False if busy[0] else save(rows)
    win.start_scan(music)
    drain_until(win, lambda: win._unsaved)
    drain_until(win, lambda: win._scan is None)
    assert store.get_track(eng.tracks[3].id) is None
    busy[0] = False
    win.root.run_timer(next(k for k, (_, fn) in win.root.timers.items() if fn == win._save_again))
    assert not win._unsaved
    assert store.get_track(eng.tracks[3].id) is not None, "saved with the next try"
    win.close()

    # Everything was sorted into a folder since the last time.
    (music / "sorted").mkdir()
    for n in (1, 2, 3, 4):
        (music / f"{n}.mp3").rename(music / "sorted" / f"{n}.mp3")
    eng, win = window()
    fake_load, FakeBackend.load = FakeBackend.load, lambda self, path: (
        fake_load(self, path) if os.path.exists(path) else (_ for _ in ()).throw(OSError("no such file")))
    try:
        win.load_first(pick_first(store, eng.tracks, music, None), play_wanted=False, play_any=False, resume=True)
        win.start_scan(music)
        drain_until(win, lambda: win._scan is None and win._first is None)
        assert eng.track.id == playing and eng.position >= 2500.0, "found where it went"
        win.close()
    finally:
        FakeBackend.load = fake_load

    # Playing something elsewhere does not lose the chapter.
    other = tmp / "other"
    other.mkdir()
    (other / "z.mp3").write_bytes(b"\0" * 9000)
    alone = PlaybackEngine(Config(), store, FakeBackend(60.0), Heartbeat(tmp / "hb"), scan(other, store), other)
    alone.load(0)
    alone.shutdown()
    assert store.last_track() == alone.track.id == store.last_track(other)
    assert pick_first(store, cached_tracks(music, store), music, None) == playing
    assert pick_first(store, [], tmp / "new", None) is None, "nothing to wait for"
    music.rename(tmp / "library")
    store.set_last_track(playing)
    assert pick_first(store, [], tmp / "library", None) == playing, "the library moved here"

    # Tags can be wrong about the length. What was playing knows better.
    store.db.execute("UPDATE tracks SET duration = 300 WHERE id = ?", (playing,))
    beat = Heartbeat(tmp / "hb")
    beat.write(playing, 3000.0, 5000.0, playing=True)
    take_over(beat, store, Config())
    assert 2996.9 < store.get_position(playing) < 2997.6
    store.close()
    print("  edited while playing, busy database, sorted into folders, last track per folder")


def test_first_track(tmp: Path) -> None:
    import fake_tk

    fake_tk.install()

    from fake_backend import FakeBackend

    from mp3player.config import Config
    from mp3player.engine import PlaybackEngine
    from mp3player.gui import PlayerWindow
    from mp3player.library import cached_tracks
    from mp3player.session import Heartbeat
    from mp3player.store import Store

    music = make_library(tmp, ["1.mp3", "2.mp3", "3.mp3"])
    store = Store(tmp / "db.sqlite")

    def window(root: Path):
        eng = PlaybackEngine(Config(), store, FakeBackend(60.0), Heartbeat(tmp / "hb"),
                             cached_tracks(root, store), root)
        return eng, PlayerWindow(eng, animations=False)

    def settle(win) -> None:
        deadline = time.time() + 10
        while (win._scan is not None or win._first is not None) and time.time() < deadline:
            time.sleep(0.02)
            for key, (delay, _fn) in list(win.root.timers.items()):
                if delay < 500:
                    win.root.run_timer(key)
        assert win._scan is None and win._first is None

    eng, win = window(music)
    win.load_first(None, play_wanted=False, play_any=True, resume=True)
    win.start_scan(eng.root)
    assert eng.track is None and not eng.tracks
    settle(win)
    assert eng.index == 0 and eng.is_playing, "--play works in a folder that was never opened"
    third = eng.tracks[2].id
    win.close()

    eng, win = window(music)
    win.load_first(third, play_wanted=True, play_any=False, resume=True)
    assert eng.track is None, "the window comes up before the file is opened"
    win.start_scan(eng.root)
    settle(win)
    assert eng.track.id == third and eng.is_playing
    listed = list(win.pl.items)
    assert listed[2].endswith(" ") and not listed[1].endswith(" "), "the last row is the widest"

    eng.pause()
    music.rename(tmp / "gone")
    win.rescan()
    settle(win)
    assert win.pl.items == listed and eng.track.id == third, "an unplugged drive empties nothing"
    assert "could not read" in win.status_text
    (tmp / "gone").rename(music)

    win.rescan()
    scanner = win._scan
    win.rescan()
    assert win._scan is scanner, "pressing F5 again does not start another scan"
    settle(win)
    win.root.fire("<B>")
    assert len(eng.bookmarks) == 1, "shortcuts work with Caps Lock on"

    other = tmp / "other"
    other.mkdir()
    (other / "x.mp3").write_bytes(b"\0" * 5000)
    eng.seek_to(33.0)
    win._load_folder(other)
    settle(win)
    assert eng.track is None and len(eng.tracks) == 1
    win._load_folder(music)
    settle(win)
    assert eng.track.id == third and not eng.is_playing, "back in a folder, at the track last played"
    assert eng.position > 25.0
    win.var_autoplay.set(False)
    win.apply_autoplay()
    win.close()

    discs = tmp / "discs"
    with readable_tags():
        recording(discs / "Disc 1/01.mp3", "A", 300.0, 1)
        recording(discs / "Disc 2/01.mp3", "B", 420.0, 2, tags=80)
        eng, win = window(discs)
        win.start_scan(eng.root)
        settle(win)
        for index, place in ((0, 11.0), (1, 22.0)):
            eng.load(index, autostart=False)
            eng.seek_to(place)
            eng.flush(force=True)
        (discs / "Disc 1").rename(discs / "x")
        (discs / "Disc 2").rename(discs / "Disc 1")
        (discs / "x").rename(discs / "Disc 2")
        win.rescan()
        settle(win)
        if eng.track is not None:
            assert eng.track.title == "B" and eng.backend.path == eng.track.path, "it plays what it shows"
        win.close()
        assert {t.title: store.get_position(t.id) for t in cached_tracks(discs, store)} == {"A": 11.0, "B": 22.0}
        eng, win = window(discs)
        win.load_first(store.last_track(eng.root), play_wanted=False, play_any=False, resume=True)
        win.start_scan(eng.root)
        settle(win)
        assert eng.track is None or eng.track.title == "B"
        recording(discs / "Disc 1/01.mp3", "C", 700.0, 3)
        win.rescan()
        settle(win)
        win.close()
        places = {t.title: store.get_position(t.id) for t in cached_tracks(discs, store)}
        assert places == {"A": 11.0, "C": 0.0}, "a new episode under the old name starts at the start"

    eng, win = window(music)
    assert not eng.cfg.autoplay_next, "the autoplay setting is remembered"
    win.close()
    store.close()
    print("  first start, restart, unplugged folder, repeated F5, Caps Lock, autoplay setting,")
    print("  back to a folder with OPEN, folders swapped under an open window")


@contextlib.contextmanager
def curses_stub():
    """Terminal mode on a stand-in for curses, which Windows does not have."""
    import fake_curses

    names = ("curses", "mp3player.ui")
    real = [sys.modules.pop(name, None) for name in names]
    try:
        yield fake_curses.install()
    finally:
        for name, module in zip(names, real):
            sys.modules.pop(name, None)
            if module is not None:
                sys.modules[name] = module


def test_terminal(tmp: Path) -> None:
    import fake_curses

    with curses_stub() as curses:
        from mp3player.config import Config
        from mp3player.ui import Player

        eng, clock, _ = player(tmp, ("a.mp3", "b.mp3"))
        screen = fake_curses.Screen()
        ui = Player(screen, Config(), eng)
        eng.load(0, autostart=True)
        clock.now += 20

        def later():
            clock.now += 85

        screen.idle = later
        screen.keys = ["b", None, "é", curses.KEY_LEFT, "x", "y", "\x7f", "\n", "q"]
        ui.run()
        first = eng.tracks[0].id
        marks = eng.store.bookmarks(first)
        assert [(m.position, m.label) for m in marks] == [(20.0, "éx")], marks
        assert eng.index == 1 and eng.is_playing, "the next track starts while a label is typed"

        ui.quitting = False
        eng.pause()
        screen.keys = ["+", "q"]
        ui.run()
        assert "volume 85%" in screen.text(), "messages show while paused"

        ui.quitting = True
        assert ui.prompt("label: ") is None, "a closed terminal ends the prompt"
        eng.shutdown()
        eng.store.close()
    print("  labels, special keys, handover during a prompt, messages while paused")


def test_decoding(tmp: Path) -> None:
    if not has_audio():
        return
    import wave

    from mp3player import native
    from mp3player.native import NativeBackend, _Feed, _FileSource, _load_audioop, index_mp3

    data = ROOT / "tests" / "data"
    aop = _load_audioop()
    engine = NativeBackend(null_output=True)
    ma = engine._ma

    def feed_of(path: Path, kind, rate: int, speed: float = 1.0):
        source = _FileSource(str(path))
        gen = ma.stream_any(source, kind, ma.SampleFormat.SIGNED16, 2, rate, 4096)
        return _Feed(gen, source, 0, rate, speed, aop)

    tone = (data / "tone.mp3").read_bytes()
    plain = index_mp3(str(data / "tone.mp3"))
    art = (b"\xff\xfb\x90\x00" + b"\x55" * 60) * 3000
    size = len(art)
    tag = b"ID3\x04\x00\x00" + bytes((size >> s) & 0x7F for s in (21, 14, 7, 0)) + art
    odd = tmp / "odd.mp3"
    odd.write_bytes(tag + tag[:10] + art + art[:640] + tone)
    index = index_mp3(str(odd))
    assert (index.rate, index.frames) == (plain.rate, plain.frames), "cover art is not audio"

    # The header frame counts the frames of the file it was made for, here only the first half.
    first = plain.offsets[0]
    length = native._frame_table(tone[first + 1], tone[first + 2])[2][tone[first + 2]]
    header = tone[first:first + 4] + bytes(length - 4)
    info = b"Info" + (1).to_bytes(4, "big") + plain.frames.to_bytes(4, "big")
    at = 4 + (9 if tone[first + 3] >> 6 == 3 else 17)
    header = header[:at] + info + header[at + len(info):]
    part = header + tone[first:]
    joined = tmp / "joined.mp3"
    joined.write_bytes(part)
    assert index_mp3(str(joined)).declared == plain.frames and not index_mp3(str(joined)).joined
    joined.write_bytes(part + part)
    index = index_mp3(str(joined))
    assert index.frames >= 2 * plain.frames and index.joined and not plain.joined
    engine.load(str(joined))
    total = 0
    while data_read := engine._feed.read(16384):
        total += len(data_read) // 4
    assert abs(total / index.rate - 80.0) < 0.5, "both halves of a joined file play"

    def frames(count: int, *header: int) -> bytes:
        size = native._frame_table(header[1], header[2])[2][header[2]]
        return (bytes(header) + b"\x00" * (size - len(header))) * count

    mixed = tmp / "mixed.mp3"
    mixed.write_bytes(frames(300, 0xFF, 0xFB, 0x94, 0x00) + frames(200, 0xFF, 0xFB, 0x90, 0x00))
    index = index_mp3(str(mixed))
    assert (index.rate, index.frames) == (48000, 500), "parts with another sample rate count too"
    seconds = 300 * 1152 / 48000 + 200 * 1152 / 44100
    assert abs(index.duration - seconds) < 0.001 and [part.frame for part in index.parts] == [0, 300]

    # A silent stereo jingle in front of a mono recording, at another rate or the same one.
    engine.load(str(data / "tone.mp3"))
    alone = engine._feed.read(5 * plain.rate)
    want = pitch(alone[plain.rate * 8 : plain.rate * 12], plain.rate)
    for jingle, lasts in (
        (frames(400, 0xFF, 0xFB, 0x90, 0x00), 400 * 1152 / 44100),
        (frames(400, 0xFF, 0xF3, 0x80, 0x00), 400 * 576 / 22050),
    ):
        mixed.write_bytes(jingle + tone)
        index = index_mp3(str(mixed))
        rate = index.rate
        assert len(index.parts) == 2 and abs(index.duration - lasts - plain.duration) < 0.01
        engine.load(str(mixed))
        heard = b""
        while block := engine._feed.read(16384):
            heard += block
        assert abs(len(heard) / 4 / rate - index.duration) < 0.1, "played to the real end"
        assert aop.rms(heard[: rate * 4], 2) == 0
        for place in (lasts + 2.0, lasts + 25.0):
            byte = int(place * rate) * 4
            assert abs(pitch(heard[byte : byte + rate * 4], rate) - want) < want * 0.02, "not noise"
            engine.seek(place)
            assert abs(pitch(engine._feed.read(rate), rate) - want) < want * 0.02, "nor after a seek"

    spoilt = bytearray(tone)
    spoilt[plain.offsets[2] + 3] ^= 0xC0
    odd.write_bytes(spoilt)
    index = index_mp3(str(odd))
    assert (index.frames, len(index.parts)) == (plain.frames, 1), "one damaged header is not a new part"
    padded = tmp / "padded.mp3"
    padded.write_bytes(tone + b"\xff" * 4_000_000 + tone)
    started = time.monotonic()
    index = index_mp3(str(padded))
    assert index.frames >= 2 * plain.frames - 1 and time.monotonic() - started < 1.0, "padding is quick"

    engine.load(str(data / "tone.mp3"))
    for place in (engine.duration, engine.duration - 0.05):
        engine.seek(place)
        engine._held = int(place * engine._rate)
        engine._drop_feed()
        engine.play()
        deadline = time.monotonic() + 3
        while not engine.ended and time.monotonic() < deadline:
            time.sleep(0.01)
        assert engine.ended and not engine.failed, "paused in the last moment: play ends the track"
        engine.pause()
        assert engine.position <= engine.duration

    # The header says how much silence the encoder added at the end, which is not played.
    short = tmp / "short.mp3"
    delays = b"LAME3.100".ljust(21, b"\0") + ((576 << 12) | 2500).to_bytes(3, "big")
    at += len(info)
    ending = tone[first : plain.offsets[3]]
    info = b"Info" + (1).to_bytes(4, "big") + (3 * native.INDEX_EVERY).to_bytes(4, "big")
    short.write_bytes(header[: at - len(info)] + info + delays + header[at + len(delays):] + ending)
    engine.load(str(short))
    assert index_mp3(str(short)).declared and engine.duration < native.QUICK_SEEK
    engine._held = engine._last_frame(engine._media)
    engine._drop_feed()
    engine.play()
    engine.pause()

    edited = tmp / "edited.mp3"
    edited.write_bytes(tone)
    engine.load(str(edited))
    engine.seek(30.0)
    engine._drop_feed()
    before = engine._open_feed(engine._media, engine._held).read(4096)
    edited.write_bytes(tag + tone)
    assert engine._open_feed(engine._media, engine._held).read(4096) == before, "new cover art while paused"
    engine._drop_feed()
    edited.write_bytes(tone[: plain.offsets[8]])
    try:
        engine.play()
        raise AssertionError("another file in its place is not played as this one")
    except native.BackendError:
        assert abs(engine.position - 30.0) < 0.01

    fast = tmp / "fast.wav"
    with wave.open(str(fast), "wb") as w:
        w.setparams((2, 2, 192000, 0, "NONE", ""))
        w.writeframes(b"\1\0" * 2 * 192000)
    feed = feed_of(fast, ma.FileFormat.WAV, 192000)
    assert len(feed.read(30720)) == 30720 * 4 and not feed.done, "192 kHz fills a whole block"
    feed.close()

    wav = tmp / "tone.wav"
    write_tone(wav, 6.0)
    feed = feed_of(wav, ma.FileFormat.WAV, 44100, 2.0)
    feed.read(7056)
    feed.speed = 1.0
    for _ in range(3):
        assert len(feed.read(7056)) == 7056 * 4, "no gap on the way back to 1x"
    assert feed.handed == feed.buf_start
    feed.close()

    feed = feed_of(wav, ma.FileFormat.WAV, 44100)
    feed.read(4410)
    feed.source.fh.close()
    while feed.read(16384):
        pass
    assert feed.done and feed.failed, "a file that vanished is not a file that ended"
    feed.close()
    feed = feed_of(wav, ma.FileFormat.WAV, 44100)
    while feed.read(16384):
        pass
    assert feed.done and not feed.failed
    feed.close()

    ogg = data / "tone.ogg"
    chained = tmp / "chained.ogg"
    second = bytearray(ogg.read_bytes())
    at = 0
    while (at := second.find(b"OggS", at)) >= 0:
        second[at + 14 : at + 18] = b"next"
        at += 4
    chained.write_bytes(ogg.read_bytes() + second)
    assert native._uneven_ogg(str(chained)), "two recordings in one file each have their own times"
    engine.load(str(ogg))
    assert abs(engine.duration - 40.0) < 0.1
    feed = engine._open_feed(engine._media, 30 * 22050)
    assert isinstance(feed.gen, native._OggStream), "far into an OGG without decoding it all"
    assert abs(pitch(feed.read(22050), 22050) - 440) < 3
    feed.close()
    left = native._OggStream(ma, aop, str(ogg), 30 * 22050, 22050)
    heard = 0
    try:
        while True:
            heard += len(left.send(4096)) // 4
    except StopIteration:
        pass
    assert abs(heard / 22050 - 10.0) < 0.2
    left.close()

    late = tmp / "aufnahme é 音.ogg"
    late.write_bytes(shift_ogg(ogg.read_bytes(), 40 * 22050))
    assert native._uneven_ogg(str(late)) and not native._uneven_ogg(str(ogg))
    engine.load(str(late))
    feed = engine._open_feed(engine._media, 30 * 22050)
    assert not isinstance(feed.gen, native._OggStream), "a recorded broadcast has its own page times"
    feed.close()

    engine.load(str(ogg))
    engine.seek(10.0)
    real = engine._open_feed

    def cut_off(media, frame):
        if frame > 20 * 22050:
            raise ma.DecodeError("could not seek", -1)
        return real(media, frame)

    engine._open_feed = cut_off
    try:
        engine.seek(30.0)
        raise AssertionError("a place that is not there must be refused, paused or not")
    except ma.DecodeError:
        assert engine.position == 10.0
    engine.close()
    print("  cover art, joined files, 192 kHz, back to 1x, vanished files, OGG seeks")


def shift_ogg(data: bytes, samples: int) -> bytes:
    """The same audio, with pages that count on from an earlier part of a broadcast."""
    table = []
    for n in range(256):
        r = n << 24
        for _ in range(8):
            r = (r << 1 ^ 0x04C11DB7 if r & 0x80000000 else r << 1) & 0xFFFFFFFF
        table.append(r)
    out, at = bytearray(data), 0
    while at < len(out):
        end = at + 27 + out[at + 26] + sum(out[at + 27 : at + 27 + out[at + 26]])
        reached = int.from_bytes(out[at + 6 : at + 14], "little", signed=True)
        if reached > 0:
            out[at + 6 : at + 14] = (reached + samples).to_bytes(8, "little")
        out[at + 22 : at + 26] = bytes(4)
        crc = 0
        for byte in out[at:end]:
            crc = (crc << 8 & 0xFFFFFFFF) ^ table[crc >> 24 ^ byte]
        out[at + 22 : at + 26] = crc.to_bytes(4, "little")
        at = end
    return bytes(out)


def test_audio_clock(tmp: Path) -> None:
    """A sound card on a clock of its own, holding three blocks like the Windows one."""
    if not has_audio():
        return
    from mp3player import native

    wav = tmp / "tone.wav"
    write_tone(wav, 40.0, rate=8000)
    clock = Clock()
    real, native.time = native.time, type("T", (), {"monotonic": staticmethod(clock)})
    engine = native.NativeBackend(null_output=True)
    engine._start_device = engine._stop_device = lambda: None
    block = 1280
    heard = lambda: max(0, engine._out - 3 * block) / 8000

    def card(blocks: int, drift: float = 0.0) -> None:
        for _ in range(blocks):
            clock.now += block / 8000 * (1 + drift)
            engine._fill(block)

    def begin() -> None:
        engine.play()
        for _ in range(3):
            engine._fill(block)

    try:
        engine.load(str(wav))
        begin()
        card(20)
        assert abs(engine.position - heard()) < 0.02, (engine.position, heard())
        for drift in (0.002, -0.002):
            card(40, drift)
            assert abs(engine.position - heard()) < 0.05, "the clock follows the card"

        engine.seek(5.0)
        assert engine.position == 5.0
        assert engine.level > 0.2, "the meter still shows what is heard"
        card(2)
        assert engine.position == 5.0, "the clock waits until the new place is heard"
        card(10)
        assert abs(engine.position - (5.0 + 9 * 0.16)) < 0.05, engine.position

        clock.now += 3600.0
        for _ in range(3):
            engine._fill(block)
        card(20)
        assert abs(engine.position - (5.0 + 32 * 0.16)) < 0.02, "right again after sleep"
        assert engine.level > 0.2

        clock.now += 0.3
        place = engine.position
        engine.pause()
        assert engine.position == int(place * 8000) / 8000
        engine._open_feed = lambda *a: (_ for _ in ()).throw(OSError("unplugged"))
        for _ in range(2):
            try:
                engine.play()
                raise AssertionError("play must report a file it cannot open")
            except OSError:
                assert not engine.playing and abs(engine.position - place) < 0.001
        del engine._open_feed

        engine.seek(39.5)
        begin()
        card(20)
        assert engine.ended and not engine.playing and not engine.failed
        assert abs(engine.position - 40.0) < 0.01, "plays to the very end"
        try:
            engine.load(str(tmp / "missing.wav"))
            raise AssertionError("a missing file must be refused")
        except OSError:
            pass
        assert abs(engine.position - 40.0) < 0.01 and engine.duration == 40.0, "and costs nothing"
    finally:
        native.time = real
        del engine._stop_device
        engine.close()
    print("  follows the sound card, seeks, sleep, pause, failed reopen, the very end")


def has_audio() -> bool:
    import importlib.util

    if importlib.util.find_spec("miniaudio") is None:
        print("  skipped: miniaudio is not installed")
        return False
    return True


def test_players(tmp: Path) -> None:
    """mpv and VLC refusing a file, on stand-ins: neither library is needed for the tests."""
    import types

    from mp3player.base import BackendError

    class Mpv:
        def __init__(self, **options):
            self.options = options
            self.pause, self.idle_active, self.eof_reached = True, True, False
            self.duration = self.time_pos = None
            self.polls = 0

        def play(self, path):
            self.idle_active = False
            if "good" in path:
                self.duration, self.time_pos = 90.0, 0.0
            else:
                self.duration, self.eof_reached, self.idle_active = None, False, True

        def __setitem__(self, key, value):
            pass

    class State:
        NothingSpecial, Opening, Buffering, Playing, Paused, Stopped, Ended, Error = range(8)

    media = types.SimpleNamespace(
        parse_with_options=lambda *a: None, get_duration=lambda: -1, release=lambda: None,
        get_parsed_status=lambda: 2,
    )
    box = types.SimpleNamespace(state=State.NothingSpecial)
    vlc_player = types.SimpleNamespace(
        set_media=lambda m: None, get_state=lambda: box.state, set_rate=lambda r: 0,
        is_playing=lambda: box.state == State.Playing, stop=lambda: None, release=lambda: None,
    )
    instance = types.SimpleNamespace(
        media_player_new=lambda: vlc_player, media_new_path=lambda p: media, release=lambda: None,
    )
    sys.modules["mpv"] = types.SimpleNamespace(MPV=Mpv)
    sys.modules["vlc"] = types.SimpleNamespace(
        Instance=lambda *a: instance, State=State, MediaParsedStatus=types.SimpleNamespace(failed=2),
    )
    try:
        from mp3player.audio import MpvBackend, VlcBackend

        mpv = MpvBackend()
        assert mpv._m.options["keep_open"] is True, "the last track can be played again"
        mpv.load("good.mp3")
        mpv.play()
        assert mpv.playing and mpv.duration == 90.0 and not mpv.failed
        mpv._m.eof_reached = True
        assert mpv.ended and not mpv.failed
        started = time.monotonic()
        try:
            mpv.load("bad.mp3")
            raise AssertionError("mpv giving up must be an error")
        except BackendError:
            assert time.monotonic() - started < 1.5

        vlc = VlcBackend()
        started = time.monotonic()
        try:
            vlc.load("bad.mp3")
            raise AssertionError("VLC giving up must be an error")
        except BackendError:
            assert time.monotonic() - started < 0.5
        box.state = State.Opening
        assert vlc.playing and not vlc.ended, "starting up counts as playing"
        box.state = State.Error
        assert vlc.ended and vlc.failed and not vlc.playing
    finally:
        del sys.modules["mpv"], sys.modules["vlc"]
    print("  mpv and VLC say so when they cannot play a file")


def main() -> int:
    sections = [
        ("heartbeat + recovery", test_heartbeat_and_recovery, ""),
        ("store", test_store, ""),
        ("config", test_config, ""),
        ("formatting", test_formatting, ""),
        ("ui session", test_ui_session, "fork"),
        ("crash recovery", test_crash_recovery, "fork"),
        ("auto advance", test_auto_advance, "fork"),
        ("power", test_power, "fork"),
        ("engine", test_engine, ""),
        ("speed", test_speed, ""),
        ("keeping the place", test_place, ""),
        ("track ends", test_track_end, ""),
        ("restarts", test_restart, ""),
        ("killed process", test_killed, ""),
        ("bookmarks", test_marks, ""),
        ("built-in audio engine", test_native, ""),
        ("decoding", test_decoding, ""),
        ("audio clock", test_audio_clock, ""),
        ("vlc backend", test_vlc_seek, ""),
        ("mpv and vlc errors", test_players, ""),
        ("library", test_library, ""),
        ("file identity", test_identity, ""),
        ("twin files", test_twins, ""),
        ("replaced files", test_replaced, ""),
        ("terminal (curses stub)", test_terminal, ""),
        ("gui (tkinter stub)", test_gui, ""),
        ("first track (tkinter stub)", test_first_track, ""),
        ("rescan while playing (tkinter stub)", test_rescan, ""),
    ]
    wanted = [arg.lower() for arg in sys.argv[1:]]
    if wanted:
        sections = [s for s in sections if any(w in s[0] for w in wanted)]
        if not sections:
            print("no such section")
            return 2
    have = {"": True, "fork": hasattr(os, "fork")}
    skipped = []
    for name, fn, needs in sections:
        print(f"\n{name}", flush=True)
        if not have[needs]:
            print(f"  skipped: needs {needs}, which this system does not have")
            skipped.append(name)
            continue
        tmp = Path(tempfile.mkdtemp())
        try:
            fn(tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{len(sections) - len(skipped)} sections passed" + (f", {len(skipped)} skipped" if skipped else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
