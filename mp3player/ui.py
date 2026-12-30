from __future__ import annotations

import codecs
import curses
import locale
import time
from dataclasses import dataclass

from .config import Config
from .engine import PlaybackEngine, fmt_time

locale.setlocale(locale.LC_ALL, "")
_ENC = (locale.getpreferredencoding(False) or "").lower().replace("-", "")
_UTF = _ENC.startswith("utf")

GLYPH = (
    {
        "play": "\u25b8",
        "pause": "\u2016",
        "on": "\u2501",
        "off": "\u2500",
        "head": "\u25cf",
        "tick": "\u2502",
        "mark": "\u25c6",
        "sel": "\u2502",
        "done": "\u2713",
        "dot": "\u00b7",
    }
    if _UTF
    else {
        "play": ">",
        "pause": "=",
        "on": "=",
        "off": "-",
        "head": "O",
        "tick": "|",
        "mark": "*",
        "sel": "|",
        "done": "x",
        "dot": ".",
    }
)

ACCENTS = {
    "cyan": curses.COLOR_CYAN,
    "magenta": curses.COLOR_MAGENTA,
    "green": curses.COLOR_GREEN,
    "blue": curses.COLOR_BLUE,
    "yellow": curses.COLOR_YELLOW,
    "red": curses.COLOR_RED,
}

HINTS = "space play  \u2190\u2192 {small}s  ,. {large}s  [] speed  b mark  tab pane  n/p track  q quit"
HINTS_ASCII = "space play  <> {small}s  ,. {large}s  [] speed  b mark  tab pane  n/p track  q quit"


@dataclass(frozen=True, slots=True)
class Layout:
    tabs_y: int
    list_top: int
    list_h: int
    title_y: int
    sub_y: int
    bar_y: int
    hint_y: int


def compute_layout(height: int) -> Layout:
    if height >= 16:
        return Layout(1, 3, max(1, height - 9), height - 5, height - 4, height - 2, height - 1)
    if height >= 10:
        return Layout(0, 1, max(1, height - 5), height - 4, -1, height - 2, height - 1)
    return Layout(-1, 0, max(0, height - 3), height - 3, -1, height - 2, height - 1)


def progress_bar(width: int, position: float, duration: float, marks: list[float]) -> str:
    width = max(4, width)
    frac = 0.0 if duration <= 0 else min(1.0, max(0.0, position / duration))
    head = int(round(frac * (width - 1)))
    cells = [GLYPH["off"]] * width
    for i in range(head):
        cells[i] = GLYPH["on"]
    if duration > 0:
        for mark in marks:
            i = int(round(min(1.0, max(0.0, mark / duration)) * (width - 1)))
            if i != head:
                cells[i] = GLYPH["tick"]
    cells[head] = GLYPH["head"]
    return "".join(cells)


class Player:
    def __init__(self, stdscr, cfg: Config, engine: PlaybackEngine) -> None:
        self.scr = stdscr
        self.cfg = cfg
        self.eng = engine

        self.pane = "tracks"
        self.sel_track = 0
        self.sel_bookmark = 0
        self.scroll = 0
        self.quitting = False
        self._status = ""
        self._status_until = 0.0
        self._poll_due = 0.0

        engine.on_status = self.status
        engine.on_track_change = self._on_track_change

        self._init_curses()

    def _init_curses(self) -> None:
        self.attr_dim = curses.A_DIM
        self.attr_accent = curses.A_BOLD
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        self.scr.keypad(True)
        if self.cfg.color:
            try:
                curses.start_color()
                curses.use_default_colors()
                color = ACCENTS.get(self.cfg.accent)
                if color is not None:
                    curses.init_pair(1, color, -1)
                    self.attr_accent = curses.color_pair(1) | curses.A_BOLD
            except curses.error:
                pass

    def _put(self, y: int, x: int, text: str, attr: int = 0) -> None:
        height, width = self.scr.getmaxyx()
        if y < 0 or y >= height or x >= width or x < 0:
            return
        room = width - x - (1 if y == height - 1 else 0)
        if room <= 0:
            return
        try:
            self.scr.addnstr(y, x, text, room, attr)
        except curses.error:
            pass

    def status(self, message: str, seconds: float = 2.5) -> None:
        self._status = message
        self._status_until = time.monotonic() + seconds

    def _on_track_change(self) -> None:
        if self.eng.index >= 0:
            self.sel_track = self.eng.index
        self.sel_bookmark = 0
        self.draw()

    def toggle(self) -> None:
        self.eng.toggle()
        self.draw()

    def seek_by(self, delta: float) -> None:
        self.eng.seek_by(delta)

    def add_bookmark(self) -> None:
        track = self.eng.track
        if track is None:
            self.status("nothing loaded")
            return
        # Playback goes on while the label is typed, maybe into the next track.
        where = self.eng.live_position
        label = self.prompt(f"{GLYPH['mark']} {fmt_time(where)}  label: ")
        if label is not None:
            self.eng.add_bookmark(label, track_id=track.id, position=where)
        self.draw()

    def delete_bookmark(self) -> None:
        if self.pane != "bookmarks" or not self.eng.bookmarks:
            return
        self.eng.delete_bookmark(self.eng.bookmarks[self.sel_bookmark])
        self.sel_bookmark = min(self.sel_bookmark, max(0, len(self.eng.bookmarks) - 1))
        self.draw()

    def rename_bookmark(self) -> None:
        if self.pane != "bookmarks" or not self.eng.bookmarks:
            return
        mark = self.eng.bookmarks[self.sel_bookmark]
        label = self.prompt(f"{GLYPH['mark']} {fmt_time(mark.position)}  label: ", mark.label)
        if label is not None:
            self.eng.rename_bookmark(mark, label)
        self.draw()

    def draw(self) -> None:
        self.scr.erase()
        height, width = self.scr.getmaxyx()
        lay = compute_layout(height)

        if lay.tabs_y >= 0:
            tabs_x = 2
            for name in ("tracks", "bookmarks"):
                active = self.pane == name
                label = name.upper()
                self._put(
                    lay.tabs_y, tabs_x, label,
                    self.attr_accent if active else self.attr_dim,
                )
                tabs_x += len(label) + 3
            right = str(self.eng.root)
            if len(right) > max(0, width - tabs_x - 4):
                right = GLYPH["dot"] * 3 + right[-(max(4, width - tabs_x - 7)):]
            self._put(lay.tabs_y, max(tabs_x, width - len(right) - 2), right, self.attr_dim)

        if lay.list_h > 0:
            if self.pane == "tracks":
                self._draw_tracks(lay, width)
            else:
                self._draw_bookmarks(lay, width)

        self._draw_meta(lay, width)
        self.draw_footer(erase=False)
        self.scr.refresh()

    def _visible_window(self, count: int, selected: int, height: int) -> int:
        if count <= height:
            return 0
        top = self.scroll
        if selected < top:
            top = selected
        elif selected >= top + height:
            top = selected - height + 1
        return max(0, min(top, count - height))

    def _draw_tracks(self, lay: Layout, width: int) -> None:
        tracks = self.eng.tracks
        if not tracks:
            self._put(lay.list_top, 4, "no audio files here", self.attr_dim)
            return
        self.scroll = self._visible_window(len(tracks), self.sel_track, lay.list_h)
        for row in range(lay.list_h):
            i = self.scroll + row
            if i >= len(tracks):
                break
            track = tracks[i]
            selected = i == self.sel_track
            current = i == self.eng.index

            state = " "
            if current:
                state = GLYPH["play"] if self.eng.is_playing else GLYPH["pause"]

            position, duration, finished = self.eng.progress.get(
                track.id, (0.0, track.duration, 0)
            )
            duration = duration or track.duration
            marker = ""
            if finished:
                marker = GLYPH["done"]
            elif duration > 0 and position > 5.0:
                marker = f"{int(position / duration * 100):d}%"
            count = self.eng.bookmark_counts.get(track.id, 0)
            marks = f"{GLYPH['mark']}{count}" if count else ""

            right = f"{marks:>3}  {marker:>4}  {fmt_time(duration):>7}"
            name_width = max(4, width - len(right) - 8)
            name = track.display
            if len(name) > name_width:
                name = name[: name_width - 1] + GLYPH["dot"]

            attr = curses.A_BOLD if selected else 0
            if current:
                attr |= self.attr_accent
            self._put(lay.list_top + row, 1, GLYPH["sel"] if selected else " ", attr)
            self._put(lay.list_top + row, 3, state, self.attr_accent if current else 0)
            self._put(lay.list_top + row, 5, name, attr)
            self._put(lay.list_top + row, max(6, width - len(right) - 2), right, self.attr_dim)

    def _draw_bookmarks(self, lay: Layout, width: int) -> None:
        if self.eng.track is None:
            self._put(lay.list_top, 4, "load a track to see its marks", self.attr_dim)
            return
        if not self.eng.bookmarks:
            self._put(lay.list_top, 4, f"no marks yet {GLYPH['dot']} press b", self.attr_dim)
            return
        self.scroll = self._visible_window(len(self.eng.bookmarks), self.sel_bookmark, lay.list_h)
        for row in range(lay.list_h):
            i = self.scroll + row
            if i >= len(self.eng.bookmarks):
                break
            mark = self.eng.bookmarks[i]
            selected = i == self.sel_bookmark
            attr = curses.A_BOLD if selected else 0
            self._put(lay.list_top + row, 1, GLYPH["sel"] if selected else " ", attr)
            self._put(lay.list_top + row, 3, GLYPH["mark"], self.attr_accent)
            self._put(lay.list_top + row, 5, f"{fmt_time(mark.position):>7}", attr)
            label = mark.label or "-"
            self._put(lay.list_top + row, 14, label[: max(4, width - 16)], attr or self.attr_dim)

    def _draw_meta(self, lay: Layout, width: int) -> None:
        track = self.eng.track
        title = track.display if track else "nothing loaded"
        self._put(lay.title_y, 2, title[: max(4, width - 4)], curses.A_BOLD)
        if lay.sub_y >= 0:
            sub = track.subtitle if track else ""
            self._put(lay.sub_y, 2, sub[: max(4, width - 4)], self.attr_dim)

    def draw_footer(self, *, erase: bool = True) -> None:
        height, width = self.scr.getmaxyx()
        lay = compute_layout(height)
        if erase:
            for y in (lay.bar_y, lay.hint_y):
                if 0 <= y < height:
                    try:
                        self.scr.move(y, 0)
                        self.scr.clrtoeol()
                    except curses.error:
                        pass

        playing = self.eng.is_playing
        state = GLYPH["play"] if playing else GLYPH["pause"]
        left = f"{state}  {fmt_time(self.eng.position)}"
        if self.eng.speed != 1.0:
            left += f"  {self.eng.speed:g}x"
        right = fmt_time(self.eng.duration)
        bar_width = max(4, width - len(left) - len(right) - 8)
        bar = progress_bar(
            bar_width, self.eng.position, self.eng.duration,
            [b.position for b in self.eng.bookmarks],
        )
        self._put(lay.bar_y, 2, left, self.attr_accent if playing else self.attr_dim)
        self._put(lay.bar_y, 2 + len(left) + 2, bar, 0)
        self._put(lay.bar_y, 2 + len(left) + 2 + bar_width + 2, right, self.attr_dim)

        if self._status and time.monotonic() < self._status_until:
            self._put(lay.hint_y, 2, self._status[: max(4, width - 4)], curses.A_BOLD)
        else:
            template = HINTS if _UTF else HINTS_ASCII
            hint = template.format(
                small=int(self.cfg.seek_small), large=int(self.cfg.seek_large)
            )
            self._put(lay.hint_y, 2, hint[: max(4, width - 4)], self.attr_dim)
        self.scr.refresh()

    def _key(self, decoder) -> str | int | None:
        """A key as text, or as a number if it is a special one. None if none came in time."""
        if hasattr(self.scr, "get_wch"):
            try:
                return self.scr.get_wch()
            except curses.error:
                return None
        key = self.scr.getch()
        if key == -1:
            return None
        return key if key > 255 else decoder.decode(bytes([key]))

    def prompt(self, label: str, initial: str = "") -> str | None:
        height, width = self.scr.getmaxyx()
        y = compute_layout(height).hint_y
        buffer = list(initial)
        try:
            curses.curs_set(1)
        except curses.error:
            pass
        self.scr.timeout(1000)
        decoder = codecs.getincrementaldecoder("utf-8" if _UTF else "latin-1")("ignore")
        try:
            while not self.quitting:
                try:
                    self.scr.move(y, 0)
                    self.scr.clrtoeol()
                except curses.error:
                    pass
                text = label + "".join(buffer)
                self._put(y, 2, text[-(max(8, width - 6)):], curses.A_BOLD)
                self.scr.refresh()
                key = self._key(decoder)
                if key is None:
                    self.eng.poll()
                elif key == "\x1b":
                    return None
                elif key in ("\n", "\r", curses.KEY_ENTER):
                    return "".join(buffer)
                elif key in ("\x7f", "\b", curses.KEY_BACKSPACE):
                    if buffer:
                        buffer.pop()
                elif key == curses.KEY_RESIZE:
                    height, width = self.scr.getmaxyx()
                    y = compute_layout(height).hint_y
                elif isinstance(key, str) and key.isprintable():
                    buffer.append(key)
            return None
        finally:
            try:
                curses.curs_set(0)
            except curses.error:
                pass

    def _next_timeout(self) -> int:
        waits: list[float] = []
        if self.eng.needs_poll:
            tick = self.cfg.tick_seconds
            if abs(tick - 1.0) < 1e-6:
                position = self.eng.live_position
                ahead = (1.0 - (position - int(position))) / max(0.25, self.eng.speed)
                waits.append(max(0.05, ahead))
            else:
                waits.append(max(0.05, tick))
        if self._status and self._status_until:
            remaining = self._status_until - time.monotonic()
            if remaining > 0:
                waits.append(remaining)
            else:
                self._status = ""
                self._status_until = 0.0
        if not waits:
            return -1
        return max(50, int(min(waits) * 1000))

    def tick(self) -> None:
        self._poll_due = time.monotonic() + self.cfg.tick_seconds
        if self.eng.poll():
            self.draw()
        else:
            self.draw_footer()

    def run(self) -> None:
        self.draw()
        while not self.quitting:
            self.scr.timeout(self._next_timeout())
            key = self.scr.getch()
            if key != -1:
                self.handle(key)
            if key == -1 or (self.eng.needs_poll and time.monotonic() >= self._poll_due):
                self.tick()

    def handle(self, key: int) -> None:
        cfg = self.cfg
        if key == curses.KEY_RESIZE:
            self.draw()
        elif key in (ord("q"), ord("Q")):
            self.quitting = True
        elif key == ord(" "):
            self.toggle()
        elif key in (curses.KEY_RIGHT, ord("l")):
            self.seek_by(cfg.seek_small)
        elif key in (curses.KEY_LEFT, ord("h")):
            self.seek_by(-cfg.seek_small)
        elif key == ord("."):
            self.seek_by(cfg.seek_large)
        elif key == ord(","):
            self.seek_by(-cfg.seek_large)
        elif key in (ord("n"), curses.KEY_SRIGHT):
            self.eng.skip(1)
        elif key in (ord("p"), curses.KEY_SLEFT):
            self.eng.skip(-1)
        elif key in (ord("+"), ord("=")):
            self.eng.nudge_volume(0.05)
        elif key in (ord("-"), ord("_")):
            self.eng.nudge_volume(-0.05)
        elif key == ord("]"):
            self.eng.nudge_speed(0.1)
        elif key == ord("["):
            self.eng.nudge_speed(-0.1)
        elif key == ord("\\"):
            if self.eng.set_speed(1.0):
                self.status("speed 1x")
        elif key == ord("b"):
            self.add_bookmark()
        elif key in (ord("\t"), 9):
            self.pane = "bookmarks" if self.pane == "tracks" else "tracks"
            self.scroll = 0
            self.draw()
        elif key in (ord("d"), curses.KEY_DC):
            self.delete_bookmark()
        elif key == ord("r"):
            self.rename_bookmark()
        elif key in (curses.KEY_DOWN, ord("j")):
            self._move(1)
        elif key in (curses.KEY_UP, ord("k")):
            self._move(-1)
        elif key == curses.KEY_NPAGE:
            self._move(compute_layout(self.scr.getmaxyx()[0]).list_h)
        elif key == curses.KEY_PPAGE:
            self._move(-compute_layout(self.scr.getmaxyx()[0]).list_h)
        elif key in (curses.KEY_HOME, ord("g")):
            self._move(-10**6)
        elif key in (curses.KEY_END, ord("G")):
            self._move(10**6)
        elif key in (10, 13, curses.KEY_ENTER):
            self._activate()
        self.draw_footer()

    def _move(self, delta: int) -> None:
        if self.pane == "tracks":
            if not self.eng.tracks:
                return
            self.sel_track = max(0, min(self.sel_track + delta, len(self.eng.tracks) - 1))
        else:
            if not self.eng.bookmarks:
                return
            self.sel_bookmark = max(
                0, min(self.sel_bookmark + delta, len(self.eng.bookmarks) - 1)
            )
        self.draw()

    def _activate(self) -> None:
        if self.pane == "tracks":
            if self.eng.tracks:
                self.eng.load(self.sel_track, autostart=True)
        elif self.eng.bookmarks:
            mark = self.eng.bookmarks[self.sel_bookmark]
            self.eng.seek_to(mark.position)
            self.status(f"jumped to {fmt_time(mark.position)}")
            self.draw()
