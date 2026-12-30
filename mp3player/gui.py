from __future__ import annotations

import math
import queue
import random
import sys
from bisect import bisect_right
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog

from . import __version__
from .audio import installed_backends
from .config import APP_NAME, ASSET_DIR, DATA_DIR
from .engine import PlaybackEngine, fmt_time
from .library import FolderScan, cached_tracks
from .store import Bookmark


THEMES: dict[str, dict[str, str]] = {
    "amber": {"lit": "#ffb43c", "mid": "#c98a2c", "dim": "#6e4b17", "ghost": "#130e05", "needle": "#ff4a2e"},
    "green": {"lit": "#4dffc9", "mid": "#33c49a", "dim": "#1a6852", "ghost": "#071410", "needle": "#ff5a3c"},
    "ice": {"lit": "#86d8ff", "mid": "#58a7d2", "dim": "#285670", "ghost": "#071117", "needle": "#ff5470"},
    "red": {"lit": "#ff5e4a", "mid": "#cc4333", "dim": "#6e241a", "ghost": "#150706", "needle": "#ffd23f"},
}
THEME_LABELS = {"amber": "Amber", "green": "VFD Green", "ice": "Ice Blue", "red": "Night Red"}

BODY_TOP = "#2c2e34"
BODY_BOTTOM = "#101114"
BODY_EDGE = "#41444c"
CHROME = "#dfe3ea"
ENGRAVE = "#7b808a"
ENGRAVE_DIM = "#50545c"
GLASS = "#050707"
GLASS_SHEEN = "#0a0e0d"
GLASS_EDGE = "#1b1d22"
BTN_FACE = "#26282d"
BTN_PRESSED = "#1b1c20"
BTN_EDGE = "#0a0a0c"
BTN_SHINE = "#40434b"
LED_OFF = "#1b1c20"
PANEL = "#131417"
LIST_BG = "#0c0d0f"
LIST_EDGE = "#1f2126"

if sys.platform == "win32":
    SANS, MONO = "Segoe UI", "Consolas"
elif sys.platform == "darwin":
    SANS, MONO = "Helvetica Neue", "Menlo"
else:
    SANS, MONO = "DejaVu Sans", "DejaVu Sans Mono"


W, H = 800, 246
DRAWER_H = 214
FRAME_MS = 50
MARQUEE_STEP = 0.28
MARQUEE_HOLD = 1.6
OVERLAY_SECONDS = 2.2
SAVE_AGAIN_MS = 5000
BOOT_SECONDS = 0.65

GLASS_BOX = (148, 34, 644, 184)
ANN_Y = 46
CLOCK_Y, DIGIT_W, DIGIT_H, SEG_T, SLANT = 60, 24, 42, 5.0, 0.1
CLOCK_SLOTS = (164, 206, 236, 278, 308)
COLON_X = (200, 272)
SPEC_X, SPEC_BOTTOM, SPEC_BARS, SPEC_ROWS = 434, 102, 16, 8
MARQUEE_X, MARQUEE_Y = 162, 124
DIAL_X0, DIAL_X1, DIAL_BASE = 176, 616, 166
KNOB_X, KNOB_Y, KNOB_R, RING_R, RING_DOTS = 80, 110, 38, 50, 25

DIGITS = {
    "0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc",
    "5": "afgcd", "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcdfg",
    " ": "", "-": "g",
}
SPEEDS = (0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0)
SPD_CYCLE = (1.0, 1.25, 1.5, 1.75, 2.0, 0.75)
ENGINE_NAMES = {"builtin": "Built-in", "mpv": "mpv", "vlc": "VLC"}


def _mix(a: str, b: str, t: float) -> str:
    ra, ga, ba = int(a[1:3], 16), int(a[3:5], 16), int(a[5:7], 16)
    rb, gb, bb = int(b[1:3], 16), int(b[3:5], 16), int(b[5:7], 16)
    return "#%02x%02x%02x" % (
        round(ra + (rb - ra) * t), round(ga + (gb - ga) * t), round(ba + (bb - ba) * t)
    )


def _derive(theme: dict[str, str]) -> dict[str, str]:
    return {
        **theme,
        "hot": _mix(theme["lit"], "#ffffff", 0.35),
        "glow": _mix(theme["lit"], "#ffffff", 0.3),
        "needle_glow": _mix(theme["needle"], GLASS, 0.62),
        "off": _mix(theme["ghost"], theme["dim"], 0.3),
        "thumb": _mix(theme["dim"], LIST_BG, 0.35),
        "unlit": _mix(theme["dim"], BTN_FACE, 0.55),
    }


def _segments(x: float, y: float) -> dict[str, list[float]]:
    t, g = SEG_T, 1.2
    left, right = x + t / 2, x + DIGIT_W - t / 2
    top, mid, bottom = y + t / 2, y + DIGIT_H / 2, y + DIGIT_H - t / 2

    def hseg(x1, x2, yc):
        return [(x1, yc), (x1 + t / 2, yc - t / 2), (x2 - t / 2, yc - t / 2),
                (x2, yc), (x2 - t / 2, yc + t / 2), (x1 + t / 2, yc + t / 2)]

    def vseg(xc, y1, y2):
        return [(xc, y1), (xc + t / 2, y1 + t / 2), (xc + t / 2, y2 - t / 2),
                (xc, y2), (xc - t / 2, y2 - t / 2), (xc - t / 2, y1 + t / 2)]

    shapes = {
        "a": hseg(left + g, right - g, top),
        "g": hseg(left + g, right - g, mid),
        "d": hseg(left + g, right - g, bottom),
        "f": vseg(left, top + g, mid - g),
        "b": vseg(right, top + g, mid - g),
        "e": vseg(left, mid + g, bottom - g),
        "c": vseg(right, mid + g, bottom - g),
    }
    base = y + DIGIT_H
    return {
        k: [c for px, py in pts for c in (px + (base - py) * SLANT, py)]
        for k, pts in shapes.items()
    }


def _clock_digits(seconds: float, *, negative: bool = False) -> tuple[str, bool]:
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours > 9:
        hours, minutes, secs = 9, 59, 59
    if hours:
        return f"{hours}{minutes:02d}{secs:02d}", True
    return f"{'-' if negative else ' '}{minutes:02d}{secs:02d}", False


def _dial_scale(duration: float) -> tuple[float, float]:
    for major in (5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200):
        if duration / major <= 9:
            return float(major), major / 5.0
    return 14400.0, 3600.0


def _dial_label(seconds: float, long: bool) -> str:
    seconds = int(seconds)
    if long:
        return f"{seconds // 3600}:{seconds % 3600 // 60:02d}"
    return f"{seconds // 60}:{seconds % 60:02d}"


class SlimScroll:
    def __init__(self, parent, target, window: "PlayerWindow") -> None:
        self.win = window
        self.target = target
        self.c = tk.Canvas(parent, width=window.px(7), bg=LIST_BG, bd=0, highlightthickness=0)
        self.thumb = self.c.create_rectangle(0, 0, 0, 0, fill=LIST_EDGE, outline="")
        self.first, self.last = 0.0, 1.0
        self._grab = 0.0
        self.c.bind("<Configure>", lambda _e: self._draw())
        self.c.bind("<Button-1>", self._press)
        self.c.bind("<B1-Motion>", self._drag)
        target.config(yscrollcommand=self.set)

    def set(self, first, last) -> None:
        self.first, self.last = float(first), float(last)
        self._draw()

    def _draw(self) -> None:
        if self.first <= 0.0 and self.last >= 1.0:
            self.c.coords(self.thumb, 0, 0, 0, 0)
            return
        h = max(1, self.c.winfo_height())
        pad = self.win.px(1)
        self.c.coords(self.thumb, pad, self.first * h, self.win.px(6), max(self.first * h + 12, self.last * h))

    def _press(self, event) -> None:
        h = max(1, self.c.winfo_height())
        frac = event.y / h
        if self.first <= frac <= self.last:
            self._grab = frac - self.first
        else:
            self._grab = (self.last - self.first) / 2
            self.target.yview_moveto(max(0.0, frac - self._grab))

    def _drag(self, event) -> None:
        h = max(1, self.c.winfo_height())
        self.target.yview_moveto(max(0.0, event.y / h - self._grab))

    def recolor(self, color: str) -> None:
        self.c.itemconfig(self.thumb, fill=color)


class PlayerWindow:
    def __init__(self, engine: PlaybackEngine, tick_ms: int = 500, animations: bool | None = None) -> None:
        self.eng = engine
        self.tick_ms = max(100, tick_ms)
        self._job = None
        self._next_poll: float | None = None
        self._closed = False
        _prepare_windows_process()

        self.root = tk.Tk()
        self._frameless = sys.platform == "win32"
        self._hwnd = None
        self._region_size = (0, 0)
        if self._frameless:
            self.root.overrideredirect(True)
        self.root.title(APP_NAME)
        self.root.configure(bg=PANEL)
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self._set_icon()

        try:
            dpi = float(self.root.winfo_fpixels("1i"))
        except Exception:
            dpi = 96.0
        self.s = max(1.0, min(3.0, dpi / 96.0))

        meta = engine.store.get_meta
        theme = meta("ui_theme", "amber")
        self.theme_name = theme if theme in THEMES else "amber"
        self.t = _derive(THEMES[self.theme_name])
        if animations is None:
            animations = meta("ui_anim", "1") == "1"
        self.animations = bool(animations)
        self.remaining = meta("ui_remaining", "0") == "1"

        self.var_top = tk.BooleanVar(value=meta("ui_topmost", "0") == "1")
        self.var_list = tk.BooleanVar(value=meta("ui_drawer", "1") == "1")
        self.var_autoplay = tk.BooleanVar(value=engine.cfg.autoplay_next)
        self.var_anim = tk.BooleanVar(value=self.animations)
        self.var_repeat = tk.BooleanVar(value=engine.repeat_one)
        self.var_shuffle = tk.BooleanVar(value=engine.shuffle)
        self.var_theme = tk.StringVar(value=self.theme_name)
        self.var_engine = tk.StringVar(value=engine.store.get_meta("backend", "auto") or "auto")

        self._fills: dict[int, str] = {}
        self._texts: dict[int, str] = {}
        self.status_text = ""
        self._overlay = ""
        self._overlay_until = 0.0
        self._boot_until = 0.0
        self._pos_base = 0.0
        self._pos_time = time.monotonic()
        self._dragging = False
        self._preview = 0.0
        self._hover: str | None = None
        self._drag_from = (0, 0)
        self._cursor = ""
        self._grab: str | None = None
        self._pressed: str | None = None
        self._knob_drag: tuple[float, float] | None = None
        self._knob_moved = False
        self._knob_shown = engine.volume
        self._needle_x = -1.0
        self._marquee_src = ""
        self._marquee_off = 0
        self._marquee_next = 0.0
        self._levels = [0.0] * SPEC_BARS
        self._peaks = [0.0] * SPEC_BARS
        self._holds = [0] * SPEC_BARS
        self._beat = 0.0
        self._rng = random.Random(7)
        self._pl_index = -2
        self._drawer_h = 0.0
        self._drawer_target = 0.0
        self._drawer_packed = False
        self._visible = True
        self._loud = 0.0
        self._scan: FolderScan | None = None
        self._scan_job = None
        self._scan_mode = ""
        self._scan_found: list = []
        self._scan_total: int | None = None
        self._clock_key: tuple | None = None
        self._tick_xs: list[float] = []
        self._ticks_lit: int | None = None
        self._bar_keys: list[tuple[int, int] | None] = [None] * SPEC_BARS
        self._ring_lit: int | None = None

        self._build_faceplate()
        self._build_drawer()
        self._build_menus()
        self._bind_keys()
        self.apply_topmost()

        self.eng.on_status = self.status
        self.eng.on_track_change = self.refresh_all
        self.eng.on_bookmarks_change = self.refresh_bookmarks
        # What to load once the window is up, or once the scan has found it.
        self._first: tuple[str | None, bool, bool, bool] | None = None
        self._unsaved: list = []

        self.root.report_callback_exception = self._report_error
        self.root.bind("<Unmap>", self._on_unmap, add="+")
        self.root.bind("<Map>", self._on_map, add="+")
        self._restore_geometry()
        if self.animations:
            self._boot_until = time.monotonic() + BOOT_SECONDS
            self._levels = [1.0] * SPEC_BARS
            self._peaks = [1.0] * SPEC_BARS
            self._knob_shown = 1.0
        self.set_drawer(self.var_list.get(), animate=False)
        self._color_lists()
        self.refresh_playlist(full=True)
        self.refresh_all()

    def px(self, value: float) -> int:
        return max(1, int(round(value * self.s)))

    def font(self, family: str, size: float, *style: str):
        return (family, -self.px(size), *style) if style else (family, -self.px(size))

    def _fill(self, item: int, color: str) -> None:
        if self._fills.get(item) != color:
            self._fills[item] = color
            self.c.itemconfig(item, fill=color)

    def _text(self, item: int, text: str) -> None:
        if self._texts.get(item) != text:
            self._texts[item] = text
            self.c.itemconfig(item, text=text)

    def _round_rect(self, x1, y1, x2, y2, r, **kw) -> int:
        pts = [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
               x2, y1 + r, x2, y2 - r, x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2,
               x1 + r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y2 - r, x1, y1 + r,
               x1, y1 + r, x1, y1]
        return self.c.create_polygon(pts, smooth=True, **kw)

    def _set_icon(self) -> None:
        try:
            self._icon_image = tk.PhotoImage(file=str(ASSET_DIR / "icon.png"))
            self.root.iconphoto(True, self._icon_image)
        except Exception:
            self._icon_image = None

    def _build_faceplate(self) -> None:
        s = self.s
        self.c = tk.Canvas(
            self.root, width=self.px(W), height=self.px(H), bg=PANEL,
            bd=0, highlightthickness=0,
        )
        self.c.pack(side=tk.TOP)
        c = self.c

        steps = H // 2
        for i in range(steps):
            color = _mix(BODY_TOP, BODY_BOTTOM, i / max(1, steps - 1))
            c.create_line(0, i * 2 + 1, W, i * 2 + 1, fill=color, width=2)
        c.create_line(12, 1, W - 12, 1, fill="#5b5f68")
        c.create_line(0, H - 1, W, H - 1, fill="#08090a")

        c.create_text(24, 21, text="MP3LITE", anchor="w", fill=CHROME,
                      font=self.font(SANS, 17, "bold", "italic"))
        c.create_text(120, 22, text="DIGITAL  MEDIA  RECEIVER", anchor="w",
                      fill=ENGRAVE, font=self.font(SANS, 8))

        self._build_glass()
        self._build_knob()
        self._build_buttons()

        c.create_text(KNOB_X, 172, text="VOLUME", fill=ENGRAVE, font=self.font(SANS, 8, "bold"))
        c.create_text(KNOB_X, 184, text="PUSH · MUTE", fill=ENGRAVE_DIM, font=self.font(SANS, 7))
        c.create_rectangle(62, 208, 98, 220, fill="#050506", outline="#3a3d44")
        c.create_rectangle(67, 211, 93, 215, fill="#24262b", outline="")
        c.create_text(KNOB_X, 230, text="USB · AUX", fill=ENGRAVE_DIM, font=self.font(SANS, 7))
        c.create_text(550, 191, text="BOOKMARKS", fill=ENGRAVE_DIM, font=self.font(SANS, 7, "bold"))

        c.bind("<Motion>", self._on_motion)
        c.bind("<Leave>", lambda _e: self._set_hover(None))
        c.bind("<ButtonPress-1>", self._on_press)
        c.bind("<B1-Motion>", self._on_drag)
        c.bind("<ButtonRelease-1>", self._on_release)
        c.bind("<Button-3>", self._on_context)
        c.bind("<Button-2>", self._on_context)
        c.bind("<MouseWheel>", self._on_wheel)
        c.bind("<Button-4>", lambda e: self._on_wheel(e, 1))
        c.bind("<Button-5>", lambda e: self._on_wheel(e, -1))

        if s != 1.0:
            c.scale("all", 0, 0, s, s)

    def _build_glass(self) -> None:
        c = self.c
        gx1, gy1, gx2, gy2 = GLASS_BOX
        self._round_rect(gx1 - 3, gy1 - 3, gx2 + 3, gy2 + 3, 9, fill="#0b0c0e", outline="#34373e")
        self._round_rect(gx1, gy1, gx2, gy2, 7, fill=GLASS, outline=GLASS_EDGE)
        c.create_polygon(gx1 + 4, gy1 + 3, gx1 + 230, gy1 + 3, gx1 + 150, gy2 - 3, gx1 + 4, gy2 - 3,
                         fill=GLASS_SHEEN, outline="")

        small = self.font(SANS, 8, "bold")
        self.ann: dict[str, int] = {}
        self.state_icon = c.create_polygon(162, 41, 162, 51, 170, 46, fill=self.t["lit"], outline="")
        self.ann["state"] = c.create_text(175, ANN_Y, text="STOP", anchor="w", font=small)
        for key, x, text in (
            ("trk", 232, "TRK --/--"), ("rpt", 318, "RPT"), ("rdm", 350, "RDM"),
            ("auto", 384, "AUTO"), ("mute", 424, "MUTE"), ("rem", 464, "REM"),
            ("spd", 500, "1.00x"), ("marks", 552, "♦ 0"),
        ):
            self.ann[key] = c.create_text(x, ANN_Y, text=text, anchor="w", font=small)

        self.segs: list[dict[str, int]] = []
        for x in CLOCK_SLOTS:
            self.segs.append({k: c.create_polygon(pts, outline="") for k, pts in _segments(x, CLOCK_Y).items()})
        self.colons: list[list[int]] = []
        for cx in COLON_X:
            dots = []
            for fy in (0.3, 0.72):
                y = CLOCK_Y + DIGIT_H * fy
                sx = cx + (DIGIT_H - DIGIT_H * fy) * SLANT
                dots.append(c.create_rectangle(sx - 2.5, y - 2.5, sx + 2.5, y + 2.5, outline=""))
            self.colons.append(dots)

        self.lbl_total_caption = c.create_text(352, 68, text="TOTAL", anchor="w", font=self.font(SANS, 7, "bold"))
        self.lbl_total = c.create_text(352, 86, text="--:--", anchor="w", font=self.font(MONO, 15, "bold"))

        height = (SPEC_ROWS - 1) * 5.4 + 4.2
        self.spec = tk.Canvas(c, width=self.px(SPEC_BARS * 12 - 3), height=self.px(height),
                              bg=GLASS, bd=0, highlightthickness=0)
        c.create_window(SPEC_X, SPEC_BOTTOM - height, window=self.spec, anchor="nw")
        self.blocks: list[list[int]] = []
        for b in range(SPEC_BARS):
            x = b * 12
            column = []
            for row in range(SPEC_ROWS):
                yb = height - row * 5.4
                column.append(self.spec.create_rectangle(x, yb - 4.2, x + 9, yb, outline=""))
            self.blocks.append(column)
        if self.s != 1.0:
            self.spec.scale("all", 0, 0, self.s, self.s)
        self._spec_fills: dict[int, str] = {}
        for sequence in ("<Button-3>", "<Button-2>"):
            self.spec.bind(sequence, self._on_context)
        self.spec.bind("<MouseWheel>", lambda e: self.set_volume(self.eng.volume + (0.02 if e.delta > 0 else -0.02)))

        self.marquee = c.create_text(MARQUEE_X, MARQUEE_Y, text="", anchor="w",
                                     font=self.font(MONO, 16, "bold"))
        self._marquee_chars = self._fit_chars(self.font(MONO, 16, "bold"), 472)

        self.dial_ticks: list[tuple[float, int]] = []
        self.dial_marks: list[int] = []
        self._dial_duration = -1.0
        c.create_line(DIAL_X0 - 8, DIAL_BASE, DIAL_X1 + 8, DIAL_BASE, fill="#26211a")
        self.needle_glow = c.create_line(DIAL_X0, 139, DIAL_X0, 180, width=self.px(6), capstyle="round")
        self.needle = c.create_line(DIAL_X0, 139, DIAL_X0, 180, width=self.px(2), capstyle="round")

    def _fit_chars(self, font, width: float) -> int:
        try:
            from tkinter import font as tkfont

            char = tkfont.Font(root=self.root, font=font).measure("M")
            return max(12, int(self.px(width) / max(1, char)))
        except Exception:
            return int(width / (16 * 0.62))

    def _build_knob(self) -> None:
        c = self.c
        cx, cy = KNOB_X, KNOB_Y
        self.ring: list[int] = []
        for i in range(RING_DOTS):
            angle = math.radians(225 - 270 * i / (RING_DOTS - 1))
            x, y = cx + RING_R * math.cos(angle), cy - RING_R * math.sin(angle)
            self.ring.append(c.create_oval(x - 2.2, y - 2.2, x + 2.2, y + 2.2, outline="", fill=LED_OFF))
        c.create_oval(cx - KNOB_R - 3, cy - KNOB_R - 1, cx + KNOB_R + 3, cy + KNOB_R + 5, fill="#060607", outline="")
        c.create_oval(cx - KNOB_R, cy - KNOB_R, cx + KNOB_R, cy + KNOB_R, fill="#25272c", outline="#44474f")
        for i in range(36):
            a = math.radians(i * 10)
            c.create_line(cx + 32 * math.cos(a), cy - 32 * math.sin(a),
                          cx + 37 * math.cos(a), cy - 37 * math.sin(a), fill="#17181b")
        c.create_oval(cx - 26, cy - 26, cx + 26, cy + 26, fill="#2f3238", outline="#1a1b1f")
        c.create_arc(cx - 24, cy - 24, cx + 24, cy + 24, start=60, extent=100, style="arc",
                     outline="#5a5e67", width=self.px(2))
        self.knob_mark = c.create_line(cx, cy, cx, cy, width=self.px(3), capstyle="round")

    def _build_buttons(self) -> None:
        self.buttons: dict[str, dict] = {}
        y, h = 198, 36
        transport = (
            ("prev", lambda: self.skip(-1)),
            ("rew", lambda: self.seek_by(-self.eng.cfg.seek_large)),
            ("play", self.toggle),
            ("stop", self.stop),
            ("ff", lambda: self.seek_by(self.eng.cfg.seek_large)),
            ("next", lambda: self.skip(1)),
        )
        for i, (name, command) in enumerate(transport):
            self._button(name, 148 + i * 50, y, 44, h, command, icon=name)
        for i in range(6):
            self._button(f"p{i + 1}", 454 + i * 33, y, 28, h, lambda n=i: self.preset(n),
                         label=str(i + 1), size=12)
        self._button("min", 738, 9, 24, 18, self.minimize, icon="min")
        self._button("close", 766, 9, 24, 18, self.close, icon="close")
        self._button("disp", 656, y, 58, h, self.toggle_remaining, label="DISP")
        self._button("mark", 722, y, 58, h, self.add_bookmark, label="MARK")

        column = (
            ("open", self.open_folder, "OPEN", False),
            ("list", self.toggle_drawer, "LIST", True),
            ("rpt", self.toggle_repeat, "RPT", True),
            ("rdm", self.toggle_shuffle, "RDM", True),
            ("spd", self.cycle_speed, "SPD", True),
            ("menu", self.show_menu, "MENU", False),
        )
        for i, (name, command, label, led) in enumerate(column):
            x = 656 + (i % 2) * 66
            yy = 34 + (i // 2) * 54
            self._button(name, x, yy, 58, 42, command, label=label, led=led,
                         icon="eject" if name == "open" else None)

    def _button(self, name, x, y, w, h, command, *, label=None, icon=None, led=False, size=9) -> None:
        c = self.c
        items = [self._round_rect(x, y + 2, x + w, y + h + 2, 6, fill="#060607", outline="")]
        face = self._round_rect(x, y, x + w, y + h, 6, fill=BTN_FACE, outline=BTN_EDGE)
        shine = c.create_line(x + 5, y + 1.5, x + w - 5, y + 1.5, fill=BTN_SHINE)
        ink: list[int] = []
        cx, cy = x + w / 2, y + h / 2
        if icon:
            iy = cy - 5 if label else cy
            ink += self._icon(icon, cx, iy if icon == "eject" else cy)
        if label:
            ly = cy + 9 if icon else cy + (2 if led else 0)
            ink.append(c.create_text(cx, ly, text=label,
                                     font=self.font(SANS, 7 if icon else size, "bold")))
        led_item = c.create_oval(x + w - 11, y + 5, x + w - 6, y + 10, fill=LED_OFF, outline="") if led else None
        moving = [face, shine] + ink + ([led_item] if led_item else [])
        items += moving
        self.buttons[name] = {
            "items": items, "moving": moving, "face": face, "ink": ink, "led": led_item,
            "box": (x, y, x + w, y + h), "command": command, "down": False,
        }

    def _icon(self, kind: str, cx: float, cy: float) -> list[int]:
        c = self.c
        poly = lambda *pts: c.create_polygon(*pts, outline="")
        rect = lambda *pts: c.create_rectangle(*pts, outline="")
        if kind == "prev":
            return [rect(cx - 9, cy - 6, cx - 7, cy + 6), poly(cx - 6, cy, cx + 1, cy - 6, cx + 1, cy + 6),
                    poly(cx + 1, cy, cx + 8, cy - 6, cx + 8, cy + 6)]
        if kind == "next":
            return [rect(cx + 7, cy - 6, cx + 9, cy + 6), poly(cx + 6, cy, cx - 1, cy - 6, cx - 1, cy + 6),
                    poly(cx - 1, cy, cx - 8, cy - 6, cx - 8, cy + 6)]
        if kind == "rew":
            return [poly(cx - 8, cy, cx, cy - 6, cx, cy + 6), poly(cx, cy, cx + 8, cy - 6, cx + 8, cy + 6)]
        if kind == "ff":
            return [poly(cx + 8, cy, cx, cy - 6, cx, cy + 6), poly(cx, cy, cx - 8, cy - 6, cx - 8, cy + 6)]
        if kind == "stop":
            return [rect(cx - 6, cy - 6, cx + 6, cy + 6)]
        if kind == "min":
            return [rect(cx - 5, cy + 1, cx + 5, cy + 3)]
        if kind == "close":
            w = self.px(2)
            return [c.create_line(cx - 4, cy - 4, cx + 4, cy + 4, width=w),
                    c.create_line(cx - 4, cy + 4, cx + 4, cy - 4, width=w)]
        if kind == "eject":
            return [poly(cx - 8, cy + 1, cx + 8, cy + 1, cx, cy - 7), rect(cx - 8, cy + 3, cx + 8, cy + 6)]
        if kind == "play":
            self.icon_play = poly(cx - 5, cy - 7, cx - 5, cy + 7, cx + 7, cy)
            self.icon_pause = [rect(cx - 6, cy - 7, cx - 2, cy + 7), rect(cx + 2, cy - 7, cx + 6, cy + 7)]
            return [self.icon_play] + self.icon_pause
        return []

    def _build_drawer(self) -> None:
        self.drawer = tk.Frame(self.root, bg=PANEL, height=1, bd=0, highlightthickness=0)
        self.drawer.pack_propagate(False)
        inner = tk.Frame(self.drawer, bg=PANEL)
        inner.pack(fill=tk.BOTH, expand=True, padx=self.px(12), pady=(self.px(4), self.px(12)))
        inner.grid_columnconfigure(0, weight=3)
        inner.grid_columnconfigure(1, weight=2)
        inner.grid_rowconfigure(1, weight=1)

        head = self.font(SANS, 8, "bold")
        self.lbl_pl = tk.Label(inner, text="PLAYLIST", font=head, bg=PANEL, anchor="w")
        self.lbl_pl.grid(row=0, column=0, sticky="we", pady=(0, self.px(4)))
        self.lbl_bm = tk.Label(inner, text="BOOKMARKS", font=head, bg=PANEL, anchor="w")
        self.lbl_bm.grid(row=0, column=1, sticky="we", padx=(self.px(10), 0), pady=(0, self.px(4)))

        self.pl, self.pl_scroll = self._list(inner, 0, 0)
        self.bm, self.bm_scroll = self._list(inner, 1, self.px(10))
        self.pl.bind("<Double-Button-1>", self._on_playlist_activate)
        self.pl.bind("<Return>", self._on_playlist_activate)
        self.bm.bind("<Double-Button-1>", lambda _e: self.jump_to_bookmark())
        self.bm.bind("<Return>", lambda _e: self.jump_to_bookmark())
        self.bm.bind("<Button-3>", self._on_bookmark_menu)
        self.bm.bind("<Delete>", lambda _e: self.delete_bookmark())
        self._pl_chars = max(16, self._fit_chars(self.font(MONO, 12), 440) - 25)

    def _list(self, parent, column: int, padx: int):
        frame = tk.Frame(parent, bg=LIST_BG, highlightthickness=1, highlightbackground=LIST_EDGE)
        frame.grid(row=1, column=column, sticky="nsew", padx=(padx, 0))
        box = tk.Listbox(
            frame, font=self.font(MONO, 12), bg=LIST_BG, bd=0, highlightthickness=0,
            relief=tk.FLAT, activestyle="none", exportselection=False, width=1, height=1,
        )
        scroll = SlimScroll(frame, box, self)
        scroll.c.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, self.px(2)), pady=self.px(2))
        box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(self.px(6), 0), pady=self.px(4))
        return box, scroll

    def _menu(self, parent=None) -> tk.Menu:
        return tk.Menu(parent or self.root, tearoff=0, bg="#1b1c20", fg="#d4d7de",
                       activebackground=self.t["lit"], activeforeground="#000000",
                       selectcolor=self.t["lit"], bd=0)

    def _build_menus(self) -> None:
        m = self.menu = self._menu()
        m.add_command(label="Open Folder…", accelerator="Ctrl+O", command=self.open_folder)
        m.add_command(label="Rescan Folder", accelerator="F5", command=self.rescan)
        m.add_separator()
        m.add_command(label="Play / Pause", accelerator="Space", command=self.toggle)
        m.add_command(label="Stop", command=self.stop)
        m.add_command(label="Previous Track", accelerator="P", command=lambda: self.skip(-1))
        m.add_command(label="Next Track", accelerator="N", command=lambda: self.skip(1))

        self.speed_menu = self._menu(m)
        for rate in SPEEDS:
            self.speed_menu.add_command(label=f"{rate:g}x", command=lambda r=rate: self.set_speed(r))
        m.add_cascade(label="Speed", menu=self.speed_menu)

        marks = self._menu(m)
        marks.add_command(label="Add Bookmark Here…", accelerator="B", command=self.add_bookmark)
        marks.add_command(label="Jump to Selected", command=self.jump_to_bookmark)
        marks.add_command(label="Rename…", command=self.rename_bookmark)
        marks.add_command(label="Delete", command=self.delete_bookmark)
        m.add_cascade(label="Bookmarks", menu=marks)
        m.add_separator()

        themes = self._menu(m)
        for key, label in THEME_LABELS.items():
            themes.add_radiobutton(label=label, value=key, variable=self.var_theme,
                                   command=lambda k=key: self.apply_theme(k))
        m.add_cascade(label="Display Colour", menu=themes)

        engines = self._menu(m)
        available = installed_backends()
        if len(available) > 1:
            engines.add_radiobutton(label="Automatic", value="auto", variable=self.var_engine,
                                    command=lambda: self.set_engine("auto"))
            for key in available:
                engines.add_radiobutton(label=ENGINE_NAMES.get(key, key), value=key,
                                        variable=self.var_engine,
                                        command=lambda k=key: self.set_engine(k))
            m.add_cascade(label="Audio Engine", menu=engines)
        m.add_checkbutton(label="Animations", variable=self.var_anim, command=self.apply_animations)
        m.add_checkbutton(label="Show Playlist", accelerator="L", variable=self.var_list,
                          command=lambda: self.set_drawer(bool(self.var_list.get())))
        m.add_checkbutton(label="Always on Top", variable=self.var_top, command=self.apply_topmost)
        m.add_checkbutton(label="Autoplay Next Track", variable=self.var_autoplay, command=self.apply_autoplay)
        m.add_checkbutton(label="Repeat Track", accelerator="R", variable=self.var_repeat,
                          command=lambda: self.set_repeat(bool(self.var_repeat.get())))
        m.add_checkbutton(label="Random Order", accelerator="S", variable=self.var_shuffle,
                          command=lambda: self.set_shuffle(bool(self.var_shuffle.get())))
        m.add_separator()
        m.add_command(label=f"About {APP_NAME}", command=self.about)
        m.add_command(label="Exit", accelerator="Esc", command=self.close)
        self._menus = [m, self.speed_menu, marks, themes, engines]

        self.bm_popup = self._menu()
        self.bm_popup.add_command(label="Jump Here", command=self.jump_to_bookmark)
        self.bm_popup.add_command(label="Rename…", command=self.rename_bookmark)
        self.bm_popup.add_separator()
        self.bm_popup.add_command(label="Delete", command=self.delete_bookmark)
        self._menus.append(self.bm_popup)

    def _bind_keys(self) -> None:
        r = self.root
        cfg = self.eng.cfg
        keys = {
            "<space>": self.toggle,
            "<Left>": lambda: self.seek_by(-cfg.seek_small),
            "<Right>": lambda: self.seek_by(cfg.seek_small),
            "<comma>": lambda: self.seek_by(-cfg.seek_large),
            "<period>": lambda: self.seek_by(cfg.seek_large),
            "<b>": self.add_bookmark,
            "<n>": lambda: self.skip(1),
            "<p>": lambda: self.skip(-1),
            "<plus>": lambda: self.nudge_volume(5),
            "<equal>": lambda: self.nudge_volume(5),
            "<KP_Add>": lambda: self.nudge_volume(5),
            "<minus>": lambda: self.nudge_volume(-5),
            "<KP_Subtract>": lambda: self.nudge_volume(-5),
            "<m>": self.toggle_mute,
            "<bracketleft>": lambda: self.nudge_speed(-0.1),
            "<bracketright>": lambda: self.nudge_speed(0.1),
            "<backslash>": self.reset_speed,
            "<l>": self.toggle_drawer,
            "<r>": self.toggle_repeat,
            "<s>": self.toggle_shuffle,
            "<d>": self.toggle_remaining,
            "<t>": self.cycle_theme,
            "<Control-o>": self.open_folder,
            "<F5>": self.rescan,
            "<Escape>": self.close,
        }
        for i in range(6):
            keys[f"<Key-{i + 1}>"] = lambda n=i: self.preset(n)
        for sequence, action in list(keys.items()):
            if sequence[-2].isalpha() and sequence[-3] in "<-":
                keys[f"{sequence[:-2]}{sequence[-2].upper()}>"] = action  # Caps Lock
        for sequence, action in keys.items():
            r.bind(sequence, lambda _e, a=action: (a(), "break")[1])

    def _cancel(self) -> None:
        if self._job is not None:
            try:
                self.root.after_cancel(self._job)
            except Exception:
                pass
            self._job = None

    def _on_unmap(self, event) -> None:
        if event.widget is self.root and self._visible:
            self._visible = False
            self._levels = [0.0] * SPEC_BARS
            self._peaks = [0.0] * SPEC_BARS
            self._drawer_h = self._drawer_target
            self._apply_drawer()
            self.schedule()

    def _on_map(self, event) -> None:
        if event.widget is self.root and not self._visible:
            self._visible = True
            self.refresh_transport()
            self.schedule()

    def _animating(self) -> bool:
        return self.animations and self._visible

    def _busy_until(self, now: float) -> float | None:
        if not self._animating():
            return self._overlay_until if self._overlay_until > now and self._visible else None
        moving = (
            now < self._boot_until
            or abs(self._drawer_h - self._drawer_target) > 0.5
            or any(v > 0.01 for v in self._levels)
            or any(p > 0.01 for p in self._peaks)
            or abs(self._knob_shown - self._shown_volume()) > 0.004
        )
        if moving:
            return now + FRAME_MS / 1000.0
        return self._overlay_until if self._overlay_until > now else None

    def schedule(self) -> None:
        if self._closed:
            return
        self._cancel()
        now = time.monotonic()
        wake: float | None
        if self.eng.needs_poll:
            if self._next_poll is None:
                self._next_poll = now + self.tick_ms / 1000.0
            wake = now + FRAME_MS / 1000.0 if self._animating() else self._next_poll
            busy = self._busy_until(now)
            if busy is not None:
                wake = min(wake, busy)
        else:
            self._next_poll = None
            wake = self._busy_until(now)
        if wake is not None:
            delay = max(10, int((wake - now) * 1000))
            self._job = self.root.after(delay, self._frame)

    def _frame(self) -> None:
        self._job = None
        now = time.monotonic()
        if self._next_poll is not None and now >= self._next_poll - 0.005:
            self._next_poll = None
            self.eng.poll()
            self.refresh_transport()
        if self._visible:
            self._render_frame(now)
        self.schedule()

    def toggle(self) -> None:
        self.eng.toggle()
        self.refresh_transport()
        self.schedule()

    def stop(self) -> None:
        self.eng.stop()
        self.refresh_transport()
        self.schedule()

    def skip(self, step: int) -> None:
        self.eng.skip(step)
        self.refresh_transport()
        self.schedule()

    def seek_by(self, delta: float) -> None:
        self.eng.seek_by(delta)
        self.refresh_transport()
        self.schedule()

    def preset(self, n: int) -> None:
        if self.eng.track is None or n >= len(self.eng.bookmarks):
            return
        mark = self.eng.bookmarks[n]
        self.eng.seek_to(mark.position)
        label = f"  {mark.label}" if mark.label else ""
        self.status(f"BOOKMARK {n + 1}  {fmt_time(mark.position)}{label}")
        self.refresh_transport()
        self.schedule()

    def _live(self, name: str | None) -> bool:
        if name and name[0] == "p" and name[1:].isdigit():
            return int(name[1:]) <= len(self.eng.bookmarks) and self.eng.track is not None
        return name is not None

    def nudge_volume(self, delta: int) -> None:
        self.set_volume(self.eng.volume + delta / 100.0)

    def set_volume(self, level: float) -> None:
        self.eng.set_volume(level)
        self.status(f"VOL {int(round(self.eng.volume * 100))}")
        self.refresh_transport()
        self.schedule()

    def toggle_mute(self) -> None:
        self.eng.toggle_mute()
        self.refresh_transport()
        self.schedule()

    def set_speed(self, rate: float) -> None:
        if self.eng.set_speed(rate):
            self.status(f"SPEED {self.eng.speed:.2f}x")
        self.refresh_transport()

    def nudge_speed(self, delta: float) -> None:
        self.set_speed(round(self.eng.speed + delta, 2))

    def reset_speed(self) -> None:
        self.set_speed(1.0)

    def cycle_speed(self) -> None:
        current = self.eng.speed
        later = [r for r in SPD_CYCLE if SPD_CYCLE.index(r) > self._speed_slot(current)]
        self.set_speed(later[0] if later else SPD_CYCLE[0])

    @staticmethod
    def _speed_slot(rate: float) -> int:
        for i, r in enumerate(SPD_CYCLE):
            if abs(r - rate) < 0.01:
                return i
        return -1

    def toggle_repeat(self) -> None:
        self.set_repeat(not self.eng.repeat_one)

    def set_repeat(self, on: bool) -> None:
        self.eng.set_repeat(on)
        self.var_repeat.set(self.eng.repeat_one)
        self.refresh_transport()

    def toggle_shuffle(self) -> None:
        self.set_shuffle(not self.eng.shuffle)

    def set_shuffle(self, on: bool) -> None:
        self.eng.set_shuffle(on)
        self.var_shuffle.set(self.eng.shuffle)
        self.refresh_transport()

    def toggle_remaining(self) -> None:
        self.remaining = not self.remaining
        self.status("remaining time" if self.remaining else "elapsed time")
        self.refresh_transport()

    def add_bookmark(self) -> None:
        track = self.eng.track
        if track is None:
            self.status("nothing loaded")
            return
        # Playback goes on while the label is typed, maybe into the next track.
        where = self.eng.live_position
        label = simpledialog.askstring("Add Bookmark", f"Label for {fmt_time(where)}:", parent=self.root)
        if label is not None:
            self.eng.add_bookmark(label, track_id=track.id, position=where)
            self._refresh_row(track.id)

    def _selected_bookmark(self) -> Bookmark | None:
        picks = self.bm.curselection()
        if not picks:
            return None
        i = int(picks[0])
        if 0 <= i < len(self.eng.bookmarks):
            return self.eng.bookmarks[i]
        return None

    def jump_to_bookmark(self) -> None:
        mark = self._selected_bookmark()
        if mark is None:
            self.status("select a bookmark first")
            return
        self.eng.seek_to(mark.position)
        self.status(f"jumped to {fmt_time(mark.position)}")
        self.refresh_transport()
        self.schedule()

    def rename_bookmark(self) -> None:
        mark = self._selected_bookmark()
        if mark is None:
            return
        label = simpledialog.askstring("Rename Bookmark", "Label:", initialvalue=mark.label, parent=self.root)
        if label is not None:
            self.eng.rename_bookmark(mark, label)

    def delete_bookmark(self) -> None:
        mark = self._selected_bookmark()
        if mark is not None:
            self.eng.delete_bookmark(mark)
            self._refresh_row(mark.track_id)

    def _on_preset_menu(self, event, n: int) -> str:
        if n < len(self.eng.bookmarks):
            self.bm.selection_clear(0, tk.END)
            self.bm.selection_set(n)
            self._popup(self.bm_popup, event)
        return "break"

    def _on_bookmark_menu(self, event) -> None:
        index = self.bm.nearest(event.y)
        if 0 <= index < self.bm.size():
            self.bm.selection_clear(0, tk.END)
            self.bm.selection_set(index)
        self._popup(self.bm_popup, event)

    def _popup(self, menu, event) -> None:
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _on_context(self, event) -> None:
        target = self._hit(event)
        if target and target[0] == "p" and target[1:].isdigit():
            n = int(target[1:]) - 1
            if n < len(self.eng.bookmarks):
                self._on_preset_menu(event, n)
                return
        self._popup(self.menu, event)

    def show_menu(self) -> None:
        box = self.buttons["menu"]["box"]
        try:
            x = self.c.winfo_rootx() + self.px(box[0])
            y = self.c.winfo_rooty() + self.px(box[3] + 4)
        except Exception:
            x = y = 0
        try:
            self.menu.tk_popup(x, y)
        finally:
            self.menu.grab_release()

    def _on_playlist_activate(self, _event=None) -> None:
        picks = self.pl.curselection()
        if not picks:
            return
        self.eng.load(int(picks[0]), autostart=True)
        self.refresh_transport()
        self.schedule()

    def open_folder(self) -> None:
        start = self.eng.root if self.eng.root.is_dir() else self.eng.root.parent
        folder = filedialog.askdirectory(title="Open Folder", parent=self.root, initialdir=str(start))
        if folder:
            self._load_folder(folder)

    def rescan(self) -> None:
        if self._scan is None or self._scan_root != self.eng.root:
            self.start_scan(self.eng.root)

    def _load_folder(self, folder) -> None:
        from pathlib import Path

        path = Path(folder)
        last = self.eng.store.last_track(path)
        self._first = (last, False, False, True) if last else None
        known = cached_tracks(path, self.eng.store, self.eng.backend.extensions)
        if known:
            self.eng.replace_tracks(known, path)
            self.refresh_playlist(full=True)
            self.refresh_all()
            self.schedule()
            self.start_scan(path)
            self._load_first(last_call=True)
        else:
            self.start_scan(path, switching=True)

    def start_scan(self, root, *, switching: bool = False) -> None:
        self._cancel_scan()
        if switching:
            self._scan_mode = "switch"
        else:
            self._scan_mode = "replace" if self.eng.tracks else "append"
        self._scan_root = root
        self._scan_found = []
        self._scan_total = None
        self._scan = FolderScan(root, self.eng.store.path, self.eng.tracks, self.eng.backend.extensions)
        self._scan.start()
        self._render_scan()
        self._scan_job = self.root.after(100, self._drain_scan)

    def _cancel_scan(self) -> None:
        if self._scan is not None:
            self._scan.cancel()
            self._scan = None
            self._save_rows([])
        if self._scan_job is not None:
            try:
                self.root.after_cancel(self._scan_job)
            except Exception:
                pass
            self._scan_job = None
        self._scan_found = []

    def _drain_scan(self) -> None:
        self._scan_job = None
        scan = self._scan
        if scan is None:
            return
        try:
            for _ in range(3):
                try:
                    message = scan.queue.get_nowait()
                except queue.Empty:
                    break
                if message[0] == "total":
                    self._scan_total = message[1]
                elif message[0] == "batch":
                    self._scan_batch(message[1], message[2])
                elif message[0] == "done":
                    self._scan_done(message[1], message[2])
                    return
            self._render_scan()
        finally:
            if self._scan is scan:
                self._scan_job = self.root.after(100, self._drain_scan)

    def _scan_batch(self, tracks, rows) -> None:
        self._save_rows(rows)
        self._scan_found.extend(tracks)
        if self._scan_mode == "switch" and tracks:
            self.eng.replace_tracks(list(tracks), self._scan_root)
            self._scan_mode = "append"
            self.refresh_playlist(full=True)
            self.refresh_all()
            self.schedule()
        elif self._scan_mode == "append":
            first = len(self.eng.tracks)
            self.eng.tracks.extend(tracks)
            self._insert_rows(first)
            if first == 0:
                self.refresh_transport()
            self._load_first(first)

    def _save_rows(self, rows) -> None:
        """Save what the scan found, along with anything that could not be saved before."""
        rows = self._unsaved + rows
        if not rows:
            return
        if not self.eng.store.save_scan(rows):
            if not self._unsaved and not self._closed:
                self.root.after(SAVE_AGAIN_MS, self._save_again)
            self._unsaved = rows
            self.status("could not save the library")
            return
        self._unsaved = []
        renamed = {row[7]: row[0] for row in rows if row[7]}
        if renamed:
            self.eng.rename_tracks(renamed)
            if self._first is not None:
                self._first = (renamed.get(self._first[0], self._first[0]), *self._first[1:])
        elif any(row[8] for row in rows):
            self.eng.reload_progress()

    def _save_again(self) -> None:
        if self._unsaved and not self._closed:
            rows, self._unsaved = self._unsaved, []
            self._save_rows(rows)

    def _scan_done(self, error, gone) -> None:
        self._save_rows([])
        found, mode, root = self._scan_found, self._scan_mode, self._scan_root
        self._scan, self._scan_found = None, []
        self.eng.store.forget(gone)
        if error is not None:
            self.status(f"could not read {root.name or root}")
        elif mode == "replace":
            now = self.eng.tracks
            if len(found) != len(now) or any(a is not b for a, b in zip(found, now)):
                self.eng.replace_tracks(found, root)
                self.refresh_playlist(full=True)
                self.refresh_all()
                self.schedule()
        elif mode == "switch":
            self.status(f"no playable audio files in {root.name or root}")
        self._load_first(last_call=True)
        self._first = None
        self._render_scan()

    def load_first(self, wanted: str | None, *, play_wanted: bool, play_any: bool, resume: bool) -> None:
        """Load a track once the window is showing, or once the scan has found it. Opening a long
        file can take a moment, and a folder that was never opened before has no tracks yet."""
        self._first = (wanted, play_wanted, play_any, resume)
        if self.eng.tracks:
            self.root.after(60, lambda: self._load_first(last_call=True))

    def _load_first(self, since: int = 0, *, last_call: bool = False) -> None:
        tracks = self.eng.tracks
        if self._first is None or self._closed or not tracks:
            return
        wanted, play_wanted, play_any, resume = self._first
        if self.eng.track is None:
            index = 0
            if wanted is not None:
                index = next((i for i in range(since, len(tracks)) if tracks[i].id == wanted), -1)
                if index < 0 and not last_call:
                    return
            found = index >= 0 and wanted is not None
            opened = self.eng.load(max(0, index), autostart=play_any or (found and play_wanted), resume=resume)
            if not opened and self._scan is not None:
                self.status_text = ""
                return  # It may have been moved. The scan will tell.
            self.refresh_transport()
            self.schedule()
        self._first = None

    def _render_scan(self) -> None:
        count = len(self.eng.tracks)
        text = f"PLAYLIST · {count:,} TRACK{'S' if count != 1 else ''}"
        if self._scan is not None:
            done, total = len(self._scan_found), self._scan_total
            text += f" · SCANNING {done * 100 // total}%" if total else " · SCANNING"
        self.lbl_pl.config(text=text)

    def toggle_drawer(self) -> None:
        self.set_drawer(not self.var_list.get())

    def set_drawer(self, open_: bool, *, animate: bool = True) -> None:
        self.var_list.set(bool(open_))
        self._drawer_target = float(self.px(DRAWER_H)) if open_ else 0.0
        if open_ and not self._drawer_packed:
            self.drawer.pack(side=tk.TOP, fill=tk.X)
            self._drawer_packed = True
        if not (animate and self.animations):
            self._drawer_h = self._drawer_target
        self._apply_drawer()
        self._render_buttons()
        self.schedule()

    def _apply_drawer(self) -> None:
        height = int(round(self._drawer_h))
        if height <= 0 and self._drawer_target <= 0:
            if self._drawer_packed:
                self.drawer.pack_forget()
                self._drawer_packed = False
            return
        self.drawer.config(height=max(1, height))

    def apply_topmost(self) -> None:
        try:
            self.root.attributes("-topmost", bool(self.var_top.get()))
        except tk.TclError:
            pass

    def apply_autoplay(self) -> None:
        from dataclasses import replace

        on = bool(self.var_autoplay.get())
        self.eng.cfg = replace(self.eng.cfg, autoplay_next=on)
        self.eng.store.set_meta("autoplay_next", int(on))
        self.refresh_transport()

    def apply_animations(self) -> None:
        self.animations = bool(self.var_anim.get())
        if not self.animations:
            self._levels = [0.0] * SPEC_BARS
            self._peaks = [0.0] * SPEC_BARS
            self._boot_until = 0.0
            self._drawer_h = self._drawer_target
            self._knob_shown = self._shown_volume()
            self._apply_drawer()
        self.status("animations on" if self.animations else "low power: animations off")
        self._render_frame(time.monotonic())
        self.schedule()

    def apply_theme(self, name: str) -> None:
        if name not in THEMES:
            return
        self.theme_name = name
        self.t = _derive(THEMES[name])
        self.var_theme.set(name)
        self._fills.clear()
        self._spec_fills.clear()
        self._clock_key = self._ticks_lit = self._ring_lit = None
        self._bar_keys = [None] * SPEC_BARS
        for menu in self._menus:
            menu.config(activebackground=self.t["lit"], selectcolor=self.t["lit"])
        self._color_lists()
        self.refresh_playlist()
        self.refresh_all()
        self._render_frame(time.monotonic())

    def set_engine(self, name: str) -> None:
        from .audio import open_backend

        current = self.eng.backend.name
        self.var_engine.set(name)
        if name != "auto" and name == current:
            self.eng.store.set_meta("backend", name)
            return
        try:
            backend = open_backend(None if name == "auto" else name)
        except Exception as exc:
            self.var_engine.set(self.eng.store.get_meta("backend", "auto") or "auto")
            messagebox.showerror(
                APP_NAME, f"Could not start the {ENGINE_NAMES.get(name, name)} audio engine.\n\n{exc}",
                parent=self.root,
            )
            return
        self.eng.store.set_meta("backend", name)
        if backend.name == current and name == "auto":
            backend.close()
            return
        before = self.eng.backend.extensions
        self.eng.swap_backend(backend)
        if backend.extensions != before:
            self._load_folder(self.eng.root)
        self.refresh_all()
        self.schedule()

    def cycle_theme(self) -> None:
        names = list(THEMES)
        self.apply_theme(names[(names.index(self.theme_name) + 1) % len(names)])
        self.status(THEME_LABELS[self.theme_name])

    def about(self) -> None:
        messagebox.showinfo(
            f"About {APP_NAME}",
            f"{APP_NAME} {__version__}\n"
            "A retro car-stereo player that never loses your place.\n\n"
            f"Audio engine: {ENGINE_NAMES.get(self.eng.backend.name, self.eng.backend.name)}\n"
            f"Data folder: {DATA_DIR}\n\n"
            "Space play/pause  ← → seek  , . skip 30 s\n"
            "N / P track   + / - volume   M mute   [ ] speed\n"
            "1-6 presets   B bookmark   L playlist   R repeat   S random\n"
            "D elapsed/remaining   T display colour   Ctrl+O open",
            parent=self.root,
        )

    def _hit(self, event) -> str | None:
        x, y = event.x / self.s, event.y / self.s
        for name, button in self.buttons.items():
            x1, y1, x2, y2 = button["box"]
            if x1 <= x <= x2 and y1 <= y <= y2 + 2:
                return name
        if MARQUEE_X - 4 <= x <= 634 and 136 <= y <= 182:
            return "dial"
        if 158 <= x <= 342 and CLOCK_Y - 3 <= y <= CLOCK_Y + DIGIT_H + 3:
            return "clock"
        if math.hypot(x - KNOB_X, y - KNOB_Y) <= KNOB_R + 4:
            return "knob"
        return None

    def _set_hover(self, name: str | None) -> None:
        if not self._live(name):
            name = None
        button = name if name in self.buttons else None
        if button != self._hover:
            self._hover = button
            self._render_buttons()
        cursor = "hand2" if name else ""
        if cursor != self._cursor:
            self._cursor = cursor
            self.c.config(cursor=cursor)

    def _on_motion(self, event) -> None:
        self._set_hover(self._hit(event))

    def _on_press(self, event) -> None:
        target = self._hit(event)
        if target is not None and not self._live(target):
            self._grab = None
            return
        self._grab = target
        if target is None:
            self._grab = "window"
            self._drag_from = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())
        elif target in self.buttons:
            self._on_button_press(target)
        elif target == "dial":
            self._on_dial_press(event)
        elif target == "knob":
            self._on_knob_press(event)
        elif target == "clock":
            self.toggle_remaining()

    def _on_drag(self, event) -> None:
        if self._grab == "window":
            dx, dy = self._drag_from
            self.root.geometry(f"+{event.x_root - dx}+{event.y_root - dy}")
        elif self._grab == "dial":
            self._on_dial_drag(event)
        elif self._grab == "knob":
            self._on_knob_drag(event)

    def _on_release(self, event) -> None:
        target, self._grab = self._grab, None
        if target in self.buttons:
            self._on_button_release(target, event)
        elif target == "dial":
            self._on_dial_release(event)
        elif target == "knob":
            self._on_knob_release(event)

    def _press_visual(self, name: str, down: bool) -> None:
        button = self.buttons[name]
        if button["down"] == down:
            return
        button["down"] = down
        dy = self.s if down else -self.s
        for item in button["moving"]:
            self.c.move(item, 0, dy)
        self._fill(button["face"], BTN_PRESSED if down else BTN_FACE)

    def _on_button_press(self, name: str) -> None:
        self._pressed = name
        self._press_visual(name, True)

    def _on_button_release(self, name: str, event=None) -> None:
        was = self._pressed
        self._pressed = None
        self._press_visual(name, False)
        if was != name:
            return
        if event is not None:
            x1, y1, x2, y2 = self.buttons[name]["box"]
            ex, ey = event.x / self.s, event.y / self.s
            if not (x1 - 2 <= ex <= x2 + 2 and y1 - 2 <= ey <= y2 + 4):
                return
        self.buttons[name]["command"]()

    def invoke(self, name: str) -> None:
        self._on_button_press(name)
        self._on_button_release(name)

    def _dial_fraction(self, x: float) -> float:
        return max(0.0, min(1.0, (x / self.s - DIAL_X0) / (DIAL_X1 - DIAL_X0)))

    def _on_dial_press(self, event) -> None:
        if self.eng.track is None or self.eng.duration <= 0:
            return
        self._dragging = True
        self._preview = self._dial_fraction(event.x) * self.eng.duration
        self._render_frame(time.monotonic())

    def _on_dial_drag(self, event) -> None:
        if not self._dragging:
            return
        self._preview = self._dial_fraction(event.x) * self.eng.duration
        self._render_frame(time.monotonic())

    def _on_dial_release(self, event) -> None:
        if not self._dragging:
            return
        self._dragging = False
        self.eng.seek_fraction(self._dial_fraction(event.x))
        self.refresh_transport()
        self.schedule()

    def _on_knob_press(self, event) -> None:
        self._knob_drag = (event.y, self.eng.volume)
        self._knob_moved = False

    def _on_knob_drag(self, event) -> None:
        if self._knob_drag is None:
            return
        y0, v0 = self._knob_drag
        dy = (y0 - event.y) / self.s
        if abs(dy) > 3:
            self._knob_moved = True
        if self._knob_moved:
            self.set_volume(v0 + dy / 150.0)

    def _on_knob_release(self, _event) -> None:
        if self._knob_drag is not None and not self._knob_moved:
            self.toggle_mute()
        self._knob_drag = None

    def _on_wheel(self, event, direction: int | None = None) -> str:
        if direction is None:
            direction = 1 if getattr(event, "delta", 0) > 0 else -1
        x, y = event.x / self.s, event.y / self.s
        if MARQUEE_X - 4 <= x <= 634 and 136 <= y <= 182 and self.eng.track is not None:
            self.seek_by(direction * self.eng.cfg.seek_small)
        else:
            self.set_volume(self.eng.volume + direction * 0.02)
        return "break"

    def status(self, message: str) -> None:
        self.status_text = message
        self._overlay = message.upper()
        self._overlay_until = max(time.monotonic(), self._boot_until) + OVERLAY_SECONDS
        if not self._closed:
            self._render_marquee(time.monotonic())
            self.schedule()

    def _shown_volume(self) -> float:
        return 0.0 if self.eng.muted else self.eng.volume

    def _display_position(self, now: float) -> float:
        if self._dragging:
            return self._preview
        pos = self._pos_base
        if self.eng.is_playing:
            if self.eng.backend.exact:
                pos = self.eng.live_position
            else:
                pos += (now - self._pos_time) * self.eng.speed
        if self.eng.duration > 0:
            pos = min(pos, self.eng.duration)
        return max(0.0, pos)

    def refresh_transport(self) -> None:
        self._pos_base = self.eng.live_position
        self._pos_time = time.monotonic()
        if not self._visible:
            return
        self._render_status()
        self._render_buttons()
        self._render_frame(self._pos_time)

    def refresh_bookmarks(self) -> None:
        self.bm.delete(0, tk.END)
        for i, mark in enumerate(self.eng.bookmarks):
            self.bm.insert(tk.END, f" {i + 1:>2}  {fmt_time(mark.position):>7}  {mark.label or '-'}")
        count = len(self.eng.bookmarks)
        self.lbl_bm.config(text=f"BOOKMARKS · {count}" if count else "BOOKMARKS")
        self._rebuild_dial_marks()
        self._render_status()
        self._render_buttons()
        if 0 <= self.eng.index < self.pl.size():
            self._render_playlist_row(self.eng.index)

    def _playlist_row(self, i: int) -> str:
        track = self.eng.tracks[i]
        position, duration, finished = self.eng.progress.get(track.id, (0.0, track.duration, 0))
        duration = duration or track.duration
        flag = "►" if i == self.eng.index else " "
        if finished:
            state = "  ●"
        elif duration > 0 and position > 5.0:
            state = f"{min(99, int(position / duration * 100)):>3d}%"
        else:
            state = ""
        count = self.eng.bookmark_counts.get(track.id, 0)
        marks = f"♦{count}" if count else ""
        width = self._pl_chars
        name = track.display
        if len(name) > width:
            name = name[: width - 1] + "…"
        # Tk measures every row again when the widest one is replaced. A space after the last
        # row keeps that one the widest, so that changing any other row costs nothing.
        pad = " " if i == len(self.eng.tracks) - 1 else ""
        return f" {flag}{i + 1:>3}  {name:<{width}} {marks:>3} {state:>4} {fmt_time(duration):>7}{pad}"

    def _insert_rows(self, first: int) -> None:
        for start in range(first, len(self.eng.tracks), 250):
            stop = min(start + 250, len(self.eng.tracks))
            self.pl.insert(tk.END, *(self._playlist_row(i) for i in range(start, stop)))

    def _refresh_row(self, track_id: str) -> None:
        for i, track in enumerate(self.eng.tracks):
            if track.id == track_id:
                self._render_playlist_row(i)

    def _render_playlist_row(self, i: int) -> None:
        if not 0 <= i < self.pl.size():
            return
        selected = i in self.pl.curselection()
        self.pl.delete(i)
        self.pl.insert(i, self._playlist_row(i))
        if i == self.eng.index:
            self.pl.itemconfig(i, fg=self.t["lit"])
        if selected:
            self.pl.selection_set(i)

    def _color_lists(self) -> None:
        # Setting an option makes Tk measure every row, so only do it when the colours change.
        self.pl.config(fg=self.t["mid"], selectbackground=self.t["dim"], selectforeground="#ffffff")
        self.bm.config(fg=self.t["mid"], selectbackground=self.t["dim"], selectforeground="#ffffff")
        self.lbl_pl.config(fg=self.t["lit"])
        self.lbl_bm.config(fg=self.t["lit"])
        self.pl_scroll.recolor(self.t["thumb"])
        self.bm_scroll.recolor(self.t["thumb"])

    def refresh_playlist(self, *, full: bool = False) -> None:
        if full or self.pl.size() != len(self.eng.tracks):
            self.pl.delete(0, tk.END)
            self._insert_rows(0)
            if 0 <= self.eng.index < self.pl.size():
                self.pl.itemconfig(self.eng.index, fg=self.t["lit"])
            self._render_scan()
        else:
            for i in {self._pl_index, self.eng.index}:
                self._render_playlist_row(i)
        self._pl_index = self.eng.index
        if 0 <= self.eng.index < self.pl.size():
            self.pl.selection_clear(0, tk.END)
            self.pl.selection_set(self.eng.index)
            self.pl.see(self.eng.index)

    def refresh_all(self) -> None:
        track = self.eng.track
        self.root.title(f"{track.display} - {APP_NAME}" if track else APP_NAME)
        self._rebuild_dial()
        self.refresh_playlist()
        self.refresh_bookmarks()
        self.refresh_transport()

    def _render_status(self) -> None:
        t = self.t
        eng = self.eng
        booting = time.monotonic() < self._boot_until
        off = t["off"]
        on = lambda flag: t["lit"] if (flag or booting) else off
        playing = eng.is_playing
        state = "STOP" if eng.track is None else ("PLAY" if playing else "PAUSE")
        self._text(self.ann["state"], state)
        self._fill(self.ann["state"], t["lit"])
        self._fill(self.state_icon, t["lit"] if playing or booting else t["dim"])
        trk = f"TRK {eng.index + 1:02d}/{len(eng.tracks):02d}" if eng.track else "TRK --/--"
        self._text(self.ann["trk"], trk)
        self._fill(self.ann["trk"], on(eng.track is not None))
        self._fill(self.ann["rpt"], on(eng.repeat_one))
        self._fill(self.ann["rdm"], on(eng.shuffle))
        self._fill(self.ann["auto"], on(eng.cfg.autoplay_next))
        self._fill(self.ann["mute"], on(eng.muted))
        self._fill(self.ann["rem"], on(self.remaining))
        self._text(self.ann["spd"], f"{eng.speed:.2f}x" if eng.supports_speed else "SPD N/A")
        self._fill(self.ann["spd"], on(eng.supports_speed and abs(eng.speed - 1.0) > 0.001))
        self._text(self.ann["marks"], f"♦ {len(eng.bookmarks)}")
        self._fill(self.ann["marks"], on(bool(eng.bookmarks)))
        self._text(self.lbl_total, fmt_time(eng.duration) if eng.track else "--:--")
        self._fill(self.lbl_total, t["mid"])
        self._fill(self.lbl_total_caption, t["dim"])

    def _render_buttons(self) -> None:
        t = self.t
        leds = {
            "list": bool(self.var_list.get()),
            "rpt": self.eng.repeat_one,
            "rdm": self.eng.shuffle,
            "spd": abs(self.eng.speed - 1.0) > 0.001,
        }
        for name, button in self.buttons.items():
            color = t["lit"] if name == self._hover else t["mid"]
            if name.startswith("p") and name[1:].isdigit():
                if self._live(name):
                    color = t["glow"] if name == self._hover else t["lit"]
                else:
                    color = t["unlit"]
            elif name == "close" and name == self._hover:
                color = t["needle"]
            for item in button["ink"]:
                self._fill(item, color)
            if button["led"] is not None:
                self._fill(button["led"], t["lit"] if leds.get(name) else LED_OFF)
        playing = self.eng.is_playing
        self.c.itemconfig(self.icon_play, state="hidden" if playing else "normal")
        for item in self.icon_pause:
            self.c.itemconfig(item, state="normal" if playing else "hidden")

    def _rebuild_dial(self) -> None:
        duration = self.eng.duration if self.eng.track else 0.0
        if abs(duration - self._dial_duration) < 0.5:
            return
        self._dial_duration = duration
        c = self.c
        for _x, item in self.dial_ticks:
            self._fills.pop(item, None)
            self._texts.pop(item, None)
        c.delete("dial")
        self.dial_ticks = []
        span = DIAL_X1 - DIAL_X0
        tiny = self.font(SANS, 7)
        if duration <= 0:
            for i, mhz in enumerate(range(88, 109, 1)):
                x = DIAL_X0 + span * i / 20
                major = mhz % 4 == 0
                item = c.create_line(x, DIAL_BASE - (11 if major else 6), x, DIAL_BASE, tags=("dial",))
                self.dial_ticks.append((x, item))
                if major:
                    self.dial_ticks.append((x, c.create_text(x, 146, text=str(mhz), font=tiny, tags=("dial",))))
            self.dial_ticks.append((DIAL_X1 + 8, c.create_text(DIAL_X1 + 10, 146, text="MHz", anchor="w",
                                                                font=tiny, tags=("dial",))))
        else:
            major, minor = _dial_scale(duration)
            long = duration >= 3600
            steps = int(duration / minor) + 1
            for i in range(steps):
                sec = i * minor
                x = DIAL_X0 + span * sec / duration
                is_major = i % 5 == 0
                item = c.create_line(x, DIAL_BASE - (11 if is_major else 6), x, DIAL_BASE, tags=("dial",))
                self.dial_ticks.append((x, item))
                if is_major and (duration - sec) / major > 0.35:
                    label = c.create_text(x, 146, text=_dial_label(sec, long), font=tiny, tags=("dial",))
                    self.dial_ticks.append((x, label))
            end = c.create_line(DIAL_X1, DIAL_BASE - 11, DIAL_X1, DIAL_BASE, tags=("dial",))
            self.dial_ticks.append((DIAL_X1, end))
        if self.s != 1.0:
            c.scale("dial", 0, 0, self.s, self.s)
        self._tick_xs = [tx for tx, _item in self.dial_ticks]
        self._ticks_lit = None
        c.tag_raise(self.needle_glow)
        c.tag_raise(self.needle)
        self._needle_x = -1.0
        self._rebuild_dial_marks()

    def _rebuild_dial_marks(self) -> None:
        c = self.c
        for item in self.dial_marks:
            self._fills.pop(item, None)
        c.delete("dialmark")
        self.dial_marks = []
        duration = self.eng.duration
        if duration > 0:
            span = DIAL_X1 - DIAL_X0
            for mark in self.eng.bookmarks:
                x = DIAL_X0 + span * max(0.0, min(1.0, mark.position / duration))
                self.dial_marks.append(c.create_polygon(x, DIAL_BASE + 3, x - 4, DIAL_BASE + 10, x + 4,
                                                        DIAL_BASE + 10, outline="", tags=("dialmark",)))
            if self.s != 1.0:
                c.scale("dialmark", 0, 0, self.s, self.s)
        for item in self.dial_marks:
            self._fill(item, self.t["lit"])

    def _render_frame(self, now: float) -> None:
        if self._boot_until and now >= self._boot_until:
            self._boot_until = 0.0
            self._render_status()
        booting = now < self._boot_until
        t = self.t
        pos = self._display_position(now)

        if booting:
            digits, colon = "88888", True
        elif self.eng.track is None:
            digits, colon = " 0000", False
        elif self.remaining and not self._dragging and self.eng.duration > 0:
            digits, colon = _clock_digits(self.eng.duration - pos, negative=True)
        else:
            digits, colon = _clock_digits(pos)
        key = (digits, colon, self.eng.track is not None or booting)
        if key != self._clock_key:
            self._clock_key = key
            for slot, ch in zip(self.segs, digits):
                lit = DIGITS.get(ch, "")
                for seg, item in slot.items():
                    self._fill(item, t["lit"] if seg in lit else t["ghost"])
            for i, dots in enumerate(self.colons):
                state = colon if i == 0 else key[2]
                for item in dots:
                    self._fill(item, t["lit"] if state else t["ghost"])

        duration = self.eng.duration
        frac = 0.0 if duration <= 0 else max(0.0, min(1.0, pos / duration))
        if booting:
            frac = min(1.0, 1.0 - (self._boot_until - now) / BOOT_SECONDS)
        x = DIAL_X0 + (DIAL_X1 - DIAL_X0) * frac
        if abs(x - self._needle_x) >= 0.2:
            self._needle_x = x
            sx = x * self.s
            self.c.coords(self.needle_glow, sx, self.px(139), sx, self.px(180))
            self.c.coords(self.needle, sx, self.px(139), sx, self.px(180))
        self._fill(self.needle, t["needle"])
        self._fill(self.needle_glow, t["needle_glow"])
        if booting:
            lit = len(self.dial_ticks)
        elif duration > 0:
            lit = bisect_right(self._tick_xs, x + 0.5)
        else:
            lit = 0
        old = self._ticks_lit
        if lit != old:
            lo, hi = (0, len(self.dial_ticks)) if old is None else (min(lit, old), max(lit, old))
            for i in range(lo, hi):
                self._fill(self.dial_ticks[i][1], t["lit"] if i < lit else t["dim"])
            self._ticks_lit = lit

        self._render_spectrum(now, booting)
        self._render_marquee(now)
        self._render_knob(booting)

        if abs(self._drawer_h - self._drawer_target) > 0.5:
            self._drawer_h += (self._drawer_target - self._drawer_h) * 0.38
            if abs(self._drawer_h - self._drawer_target) <= 1.5:
                self._drawer_h = self._drawer_target
            self._apply_drawer()

    def _render_spectrum(self, now: float, booting: bool) -> None:
        t = self.t
        levels, peaks, holds = self._levels, self._peaks, self._holds
        alive = self.animations and self.eng.is_playing and not self.eng.muted and not booting
        if alive:
            level = self.eng.backend.level
            if level is None:
                loud = 0.35 + 0.65 * self.eng.volume
            else:
                self._loud = max(level, self._loud * 0.55)
                loud = min(1.0, 0.1 + 1.25 * self._loud)
            kick = 0.0
            if now >= self._beat:
                self._beat = now + self._rng.uniform(0.38, 0.52)
                kick = 1.0
            rnd = self._rng.random
            for i in range(SPEC_BARS):
                shape = 0.66 * (1.0 - i / SPEC_BARS) ** 0.7 + 0.3
                target = shape * (0.45 + 0.6 * rnd()) + kick * max(0.0, 1.0 - i / 5) * 0.5
                target = min(1.0, target * loud)
                level = levels[i]
                levels[i] = level + (target - level) * 0.75 if target > level else level * 0.62
        elif not booting:
            for i in range(SPEC_BARS):
                levels[i] *= 0.72
                if levels[i] < 0.01:
                    levels[i] = 0.0
        for i in range(SPEC_BARS):
            if levels[i] >= peaks[i]:
                peaks[i], holds[i] = levels[i], 8
            elif holds[i] > 0:
                holds[i] -= 1
            else:
                peaks[i] = max(0.0, peaks[i] - 0.045)
            lit = int(levels[i] * SPEC_ROWS + 0.5)
            peak = min(SPEC_ROWS - 1, int(peaks[i] * SPEC_ROWS)) if peaks[i] > 0.06 else -1
            old = self._bar_keys[i]
            if old == (lit, peak):
                continue
            self._bar_keys[i] = (lit, peak)
            if old is None:
                rows = range(SPEC_ROWS)
            else:
                rows = set(range(min(lit, old[0]), max(lit, old[0])))
                rows.update(r for r in (peak, old[1]) if r >= 0)
            column = self.blocks[i]
            fills, config = self._spec_fills, self.spec.itemconfig
            for row in rows:
                if row < lit:
                    color = t["lit"] if row < SPEC_ROWS - 2 else t["hot"]
                elif row == peak:
                    color = t["mid"]
                else:
                    color = t["ghost"]
                item = column[row]
                if fills.get(item) != color:
                    fills[item] = color
                    config(item, fill=color)

    def _marquee_source(self) -> str:
        track = self.eng.track
        if track is None:
            if self.eng.tracks:
                return "READY - PRESS PLAY"
            return "SCANNING FOLDER" if self._scan is not None else "NO MEDIA - PRESS OPEN"
        return f"{track.display}  -  {track.subtitle}" if track.subtitle else track.display

    def _render_marquee(self, now: float) -> None:
        width = self._marquee_chars
        color = self.t["lit"]
        if now < self._boot_until:
            text = f"{APP_NAME.upper()}  {__version__}".center(width).rstrip()
        elif self._overlay and now < self._overlay_until:
            text = self._overlay[:width]
            color = self.t["glow"]
        else:
            self._overlay = ""
            source = self._marquee_source()
            if source != self._marquee_src:
                self._marquee_src = source
                self._marquee_off = 0
                self._marquee_next = now + MARQUEE_HOLD
            if len(source) <= width:
                text = source
            elif self.animations and self.eng.is_playing:
                loop = source + "   •   "
                if now >= self._marquee_next:
                    self._marquee_off = (self._marquee_off + 1) % len(loop)
                    hold = MARQUEE_HOLD if self._marquee_off == 0 else MARQUEE_STEP
                    self._marquee_next = now + hold
                text = (loop + loop)[self._marquee_off: self._marquee_off + width]
            else:
                text = source[: width - 1] + "…"
        self._text(self.marquee, text)
        self._fill(self.marquee, color)

    def _render_knob(self, booting: bool) -> None:
        target = self._shown_volume()
        if self.animations and not booting:
            self._knob_shown += (target - self._knob_shown) * 0.45
            if abs(target - self._knob_shown) < 0.004:
                self._knob_shown = target
        else:
            self._knob_shown = target
        level = 1.0 if booting else self._knob_shown
        lit = int(round(level * (RING_DOTS - 1))) + (1 if level > 0.001 else 0)
        if lit != self._ring_lit:
            self._ring_lit = lit
            for i, item in enumerate(self.ring):
                self._fill(item, self.t["lit"] if i < lit else LED_OFF)
        angle = math.radians(225 - 270 * self._knob_shown)
        cx, cy = KNOB_X, KNOB_Y
        coords = [(cx + 10 * math.cos(angle)) * self.s, (cy - 10 * math.sin(angle)) * self.s,
                  (cx + 21 * math.cos(angle)) * self.s, (cy - 21 * math.sin(angle)) * self.s]
        if coords != getattr(self, "_knob_coords", None):
            self._knob_coords = coords
            self.c.coords(self.knob_mark, *coords)
        self._fill(self.knob_mark, self.t["dim"] if self.eng.muted else self.t["lit"])

    def _restore_geometry(self) -> None:
        saved = self.eng.store.get_meta("window_pos")
        if not saved:
            try:
                self.root.update_idletasks()
                sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
                w, h = self.root.winfo_reqwidth(), self.root.winfo_reqheight()
                self.root.geometry(f"+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
            except (tk.TclError, TypeError):
                pass
            return
        try:
            x, y = (int(v) for v in saved.lstrip("+").split("+", 1))
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        except (ValueError, TypeError, tk.TclError):
            return
        if not _on_a_screen(x + self.px(100), y + self.px(20)):
            x = max(0, min(x, sw - self.px(200)))
            y = max(0, min(y, sh - self.px(120)))
        try:
            self.root.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass

    def close(self) -> None:
        if self._closed:
            return
        self._cancel()
        self._cancel_scan()
        self._save_rows([])
        self._closed = True
        store = self.eng.store
        try:
            x, y = self.root.winfo_x(), self.root.winfo_y()
            if x > -30000:  # where Windows parks a minimised window
                store.set_meta("window_pos", f"+{x}+{y}")
            store.set_meta("ui_theme", self.theme_name)
            store.set_meta("ui_anim", int(self.animations))
            store.set_meta("ui_drawer", int(bool(self.var_list.get())))
            store.set_meta("ui_topmost", int(bool(self.var_top.get())))
            store.set_meta("ui_remaining", int(self.remaining))
        except Exception:
            pass
        self.eng.shutdown()
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self, *, autostart: bool = False) -> None:
        if autostart:
            self.eng.play()
        self.refresh_transport()
        self.schedule()
        self.root.update_idletasks()
        self._frame_window()
        self.root.mainloop()

    def _user32(self):
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetParent.restype = wintypes.HWND
        user32.GetParent.argtypes = [wintypes.HWND]
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.SetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HANDLE, wintypes.BOOL]
        return user32

    def _frame_window(self) -> None:
        if not self._frameless or self._hwnd is not None:
            return
        try:
            import ctypes

            user32 = self._user32()
            hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            ex_style = user32.GetWindowLongW(hwnd, -20)
            ex_style = (ex_style & ~0x00000080) | 0x00040000
            user32.SetWindowLongW(hwnd, -20, ex_style)
            self._hwnd = hwnd
            preference = ctypes.c_int(2)
            dwm = ctypes.WinDLL("dwmapi")
            rounded = dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(preference), 4) == 0
        except Exception:
            return
        if not rounded:
            self._clip_corners()
            self.root.bind("<Configure>", lambda _e: self._clip_corners(), add="+")
        self.root.withdraw()
        self.root.after(20, self._reshow)

    def _reshow(self) -> None:
        self.root.deiconify()
        self.root.focus_force()

    def _clip_corners(self) -> None:
        size = (self.root.winfo_width(), self.root.winfo_height())
        if self._hwnd is None or size == self._region_size or min(size) < 10:
            return
        self._region_size = size
        try:
            import ctypes
            from ctypes import wintypes

            gdi32 = ctypes.WinDLL("gdi32")
            gdi32.CreateRoundRectRgn.restype = wintypes.HANDLE
            radius = self.px(16)
            region = gdi32.CreateRoundRectRgn(0, 0, size[0] + 1, size[1] + 1, radius, radius)
            self._user32().SetWindowRgn(self._hwnd, region, True)
        except Exception:
            pass

    def minimize(self) -> None:
        if self._hwnd is not None:
            # Posted, not called. ShowWindow would run Tk's handlers before it returns, while
            # ctypes has let go of the interpreter lock, and that ends the whole program.
            self._user32().PostMessageW(self._hwnd, 0x0112, 0xF020, 0)  # WM_SYSCOMMAND, SC_MINIMIZE
        else:
            try:
                self.root.iconify()
            except tk.TclError:
                pass

    def _report_error(self, exc_type, exc, tb) -> None:
        from .__main__ import log_crash

        log_crash(exc_type, exc, tb)
        self.status(f"error: {exc}")


def _on_a_screen(x: int, y: int) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")
        user32.MonitorFromPoint.restype = wintypes.HANDLE
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        return bool(user32.MonitorFromPoint(wintypes.POINT(x, y), 0))
    except Exception:
        return False


def _prepare_windows_process() -> None:
    if sys.platform != "win32":
        return
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Peeksxx.MP3Lite")
    except Exception:
        pass
