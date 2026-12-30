"""Just enough curses to drive the terminal interface from a script."""

from __future__ import annotations

import sys
import types


class Screen:
    def __init__(self, height: int = 24, width: int = 90) -> None:
        self.size = (height, width)
        self.keys: list = []
        self.rows: dict[int, str] = {}
        self.at = 0
        self.idle = lambda: None

    def getmaxyx(self):
        return self.size

    def addnstr(self, y, x, text, n, attr=0):
        row = self.rows.get(y, "").ljust(x)
        text = text[:n]
        self.rows[y] = row[:x] + text + row[x + len(text):]

    def move(self, y, x):
        self.at = y

    def clrtoeol(self):
        self.rows.pop(self.at, None)

    def erase(self):
        self.rows.clear()

    def refresh(self):
        pass

    def keypad(self, flag):
        pass

    def timeout(self, ms):
        self.wait = ms

    def getch(self):
        """A key, or None in the list for a wait that ran out."""
        key = self.keys.pop(0) if self.keys else "q"
        if key is None:
            self.idle()
            return -1
        return ord(key) if isinstance(key, str) else key

    def get_wch(self):
        key = self.keys.pop(0) if self.keys else "\x1b"
        if key is None:
            self.idle()
            raise error("no input")
        return key

    def text(self) -> str:
        return "\n".join(self.rows[y] for y in sorted(self.rows))


class error(Exception):
    pass


def install() -> types.ModuleType:
    curses = types.ModuleType("curses")
    curses.error = error
    curses.A_DIM, curses.A_BOLD = 1, 2
    names = ("RESIZE", "RIGHT", "LEFT", "SRIGHT", "SLEFT", "DC", "DOWN", "UP", "NPAGE", "PPAGE",
             "HOME", "END", "ENTER", "BACKSPACE")
    for i, name in enumerate(names):
        setattr(curses, f"KEY_{name}", 300 + i)
    for i, name in enumerate(("CYAN", "MAGENTA", "GREEN", "BLUE", "YELLOW", "RED")):
        setattr(curses, f"COLOR_{name}", i)
    for name in ("curs_set", "start_color", "use_default_colors", "init_pair"):
        setattr(curses, name, lambda *a: None)
    curses.color_pair = lambda n: 0
    sys.modules["curses"] = curses
    return curses
