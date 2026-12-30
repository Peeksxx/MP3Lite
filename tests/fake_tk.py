from __future__ import annotations

import sys
import types

END = "end"
X = "x"
Y = "y"
BOTH = "both"
LEFT = "left"
RIGHT = "right"
TOP = "top"
BOTTOM = "bottom"
VERTICAL = "vertical"
HORIZONTAL = "horizontal"
SUNKEN = "sunken"
RAISED = "raised"
GROOVE = "groove"
RIDGE = "ridge"
FLAT = "flat"
NORMAL = "normal"
DISABLED = "disabled"
ACTIVE = "active"


class TclError(Exception):
    pass


class Event:
    def __init__(self, x=0, y=0, width=0, height=0, delta=0):
        self.x = x
        self.y = y
        self.x_root = x
        self.y_root = y
        self.width = width
        self.height = height
        self.delta = delta


class Widget:
    def __init__(self, master=None, **kw):
        self.master = master
        self.kw = dict(kw)
        self.children: list[Widget] = []
        self.bindings: dict[str, object] = {}
        self.packed = False
        if isinstance(master, Widget):
            master.children.append(self)

    def pack(self, **kw):
        self.packed = True

    def pack_forget(self):
        self.packed = False

    def pack_propagate(self, flag=None):
        pass

    def grid_columnconfigure(self, index, **kw):
        pass

    def grid_rowconfigure(self, index, **kw):
        pass

    def grid(self, **kw):
        self.packed = True

    def place(self, **kw):
        self.packed = True

    def config(self, **kw):
        self.kw.update(kw)

    configure = config

    def cget(self, key):
        return self.kw.get(key)

    def __getitem__(self, key):
        return self.kw.get(key)

    def bind(self, sequence, func, add=None):
        self.bindings[sequence] = func

    def fire(self, sequence, event=None):
        func = self.bindings.get(sequence)
        if func is None:
            raise AssertionError(f"nothing bound to {sequence}")
        return func(event if event is not None else Event())

    def winfo_width(self):
        return int(self.kw.get("width", 500) or 500)

    def winfo_height(self):
        return 16

    def winfo_x(self):
        return 120

    def winfo_y(self):
        return 80

    def winfo_rootx(self):
        return 120

    def winfo_rooty(self):
        return 80

    def winfo_fpixels(self, spec):
        return 96.0

    def winfo_screenwidth(self):
        return 1920

    def winfo_screenheight(self):
        return 1080

    def winfo_reqwidth(self):
        return 800

    def winfo_reqheight(self):
        return 460

    def update_idletasks(self):
        pass

    def focus_set(self):
        pass

    def destroy(self):
        pass


class Frame(Widget):
    pass


class LabelFrame(Widget):
    pass


class Label(Widget):
    @property
    def text(self):
        return self.kw.get("text", "")


class Button(Widget):
    def invoke(self):
        command = self.kw.get("command")
        return command() if command else None

    @property
    def text(self):
        return self.kw.get("text", "")


class Scrollbar(Widget):
    def set(self, *args):
        pass


class Listbox(Widget):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self.items: list[str] = []
        self.selected: set[int] = set()
        self.colors: dict[int, dict] = {}

    def insert(self, index, *items):
        at = len(self.items) if index == END else int(index)
        self.items[at:at] = items

    def delete(self, first, last=None):
        if first == 0 and last == END:
            self.items.clear()
            self.selected.clear()
            self.colors.clear()
        else:
            del self.items[int(first)]

    def size(self):
        return len(self.items)

    def curselection(self):
        return tuple(sorted(self.selected))

    def selection_set(self, index, last=None):
        self.selected = {int(index)}

    def selection_clear(self, first, last=None):
        self.selected.clear()

    def see(self, index):
        pass

    def yview_moveto(self, fraction):
        pass

    def nearest(self, y):
        return max(0, min(len(self.items) - 1, y // 16))

    def itemconfig(self, index, **kw):
        self.colors[int(index)] = kw

    def yview(self, *args):
        pass


class Canvas(Widget):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self.items: dict[int, dict] = {}
        self._next = 0
        self.config_calls = 0

    def _create(self, kind, coords, kw):
        self._next += 1
        flat = []
        for c in coords:
            if isinstance(c, (list, tuple)):
                flat.extend(c)
            else:
                flat.append(c)
        tags = kw.pop("tags", ())
        if isinstance(tags, str):
            tags = (tags,)
        self.items[self._next] = {"type": kind, "coords": flat, "kw": dict(kw), "tags": tuple(tags)}
        return self._next

    def create_rectangle(self, *coords, **kw):
        return self._create("rect", coords, kw)

    def create_line(self, *coords, **kw):
        return self._create("line", coords, kw)

    def create_oval(self, *coords, **kw):
        return self._create("oval", coords, kw)

    def create_polygon(self, *coords, **kw):
        return self._create("polygon", coords, kw)

    def create_arc(self, *coords, **kw):
        return self._create("arc", coords, kw)

    def create_text(self, *coords, **kw):
        return self._create("text", coords, kw)

    def create_window(self, *coords, **kw):
        return self._create("window", coords, kw)

    def _ids(self, tag):
        if tag == "all":
            return list(self.items)
        if isinstance(tag, int):
            return [tag] if tag in self.items else []
        return [i for i, item in self.items.items() if tag in item["tags"]]

    def find_withtag(self, tag):
        return tuple(self._ids(tag))

    def itemconfig(self, tag, **kw):
        self.config_calls += 1
        for i in self._ids(tag):
            self.items[i]["kw"].update(kw)

    itemconfigure = itemconfig

    def itemcget(self, tag, key):
        ids = self._ids(tag)
        return self.items[ids[0]]["kw"].get(key) if ids else None

    def coords(self, tag, *coords):
        ids = self._ids(tag)
        if coords:
            for i in ids:
                self.items[i]["coords"] = list(coords)
            return None
        return list(self.items[ids[0]]["coords"]) if ids else []

    def move(self, tag, dx, dy):
        for i in self._ids(tag):
            c = self.items[i]["coords"]
            self.items[i]["coords"] = [v + (dx if n % 2 == 0 else dy) for n, v in enumerate(c)]

    def scale(self, tag, x0, y0, sx, sy):
        for i in self._ids(tag):
            c = self.items[i]["coords"]
            self.items[i]["coords"] = [
                (x0 + (v - x0) * sx) if n % 2 == 0 else (y0 + (v - y0) * sy)
                for n, v in enumerate(c)
            ]

    def tag_raise(self, tag, above=None):
        pass

    def delete(self, tag):
        for i in self._ids(tag):
            del self.items[i]

    def texts(self):
        return [item["kw"].get("text", "") for item in self.items.values() if item["type"] == "text"]


class Scale(Widget):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self.value = 0

    def set(self, value):
        if self.kw.get("state") == DISABLED:
            return
        self.value = int(value)
        command = self.kw.get("command")
        if command:
            command(str(self.value))

    def get(self):
        return self.value


class Menu(Widget):
    def __init__(self, master=None, **kw):
        super().__init__(master, **kw)
        self.entries: list[dict] = []

    def add_command(self, **kw):
        self.entries.append({"type": "command", **kw})

    def add_checkbutton(self, **kw):
        self.entries.append({"type": "check", **kw})

    def add_separator(self, **kw):
        self.entries.append({"type": "separator"})

    def add_cascade(self, **kw):
        self.entries.append({"type": "cascade", **kw})

    def add_radiobutton(self, **kw):
        self.entries.append({"type": "radio", **kw})

    def invoke(self, label):
        for entry in self.entries:
            if entry.get("label") == label and entry.get("command"):
                return entry["command"]()
        raise AssertionError(f"no menu entry {label!r}")

    def labels(self):
        return [e.get("label") for e in self.entries if e.get("label")]

    def tk_popup(self, x, y):
        self.popped = (x, y)

    def grab_release(self):
        pass


class PhotoImage:
    def __init__(self, **kw):
        self.kw = kw


class Variable:
    def __init__(self, value=None):
        self._value = value

    def get(self):
        return self._value

    def set(self, value):
        self._value = value


BooleanVar = IntVar = StringVar = DoubleVar = Variable


class Tk(Widget):
    def __init__(self, **kw):
        super().__init__(None, **kw)
        self.timers: dict[str, tuple[int, object]] = {}
        self._seq = 0
        self.title_text = ""
        self.geometry_calls: list[str] = []
        self.attrs: dict = {}
        self.protocols: dict = {}
        self.destroyed = False
        self.menu = None

    def title(self, text=None):
        if text is not None:
            self.title_text = text
        return self.title_text

    def geometry(self, spec=None):
        if spec:
            self.geometry_calls.append(spec)
        return "800x460+120+80"

    def resizable(self, *a):
        pass

    def overrideredirect(self, flag=None):
        self.frameless = flag

    def iconify(self):
        self.iconified = True

    def iconphoto(self, default, *images):
        self.icon = images

    def protocol(self, name, func):
        self.protocols[name] = func

    def attributes(self, name, value=None):
        self.attrs[name] = value

    def after(self, ms, func=None):
        self._seq += 1
        key = f"timer{self._seq}"
        self.timers[key] = (ms, func)
        return key

    def after_cancel(self, key):
        self.timers.pop(key, None)

    def config(self, **kw):
        if "menu" in kw:
            self.menu = kw["menu"]
        self.kw.update(kw)

    configure = config

    def mainloop(self):
        return None

    def destroy(self):
        self.destroyed = True

    def run_timer(self, key):
        entry = self.timers.pop(key, None)
        if entry and entry[1]:
            return entry[1]()
        return None

    def run_timers(self, ms=None):
        fired = 0
        for key, (delay, _fn) in list(self.timers.items()):
            if ms is None or delay == ms:
                self.run_timer(key)
                fired += 1
        return fired

    def pending(self):
        return list(self.timers)


class _Dialogs:
    string_answer: str | None = "label"
    directory_answer: str = ""
    infos: list[tuple[str, str]] = []


def install():
    tk = types.ModuleType("tkinter")
    for name, value in globals().items():
        if not name.startswith("_"):
            setattr(tk, name, value)

    messagebox = types.ModuleType("tkinter.messagebox")
    messagebox.showinfo = lambda title, message, **kw: _Dialogs.infos.append((title, message))
    messagebox.showerror = messagebox.showinfo
    messagebox.askyesno = lambda *a, **kw: True

    simpledialog = types.ModuleType("tkinter.simpledialog")
    simpledialog.askstring = lambda *a, **kw: _Dialogs.string_answer

    filedialog = types.ModuleType("tkinter.filedialog")
    filedialog.askdirectory = lambda **kw: _Dialogs.directory_answer

    tk.messagebox = messagebox
    tk.simpledialog = simpledialog
    tk.filedialog = filedialog

    sys.modules["tkinter"] = tk
    sys.modules["tkinter.messagebox"] = messagebox
    sys.modules["tkinter.simpledialog"] = simpledialog
    sys.modules["tkinter.filedialog"] = filedialog
    return tk, _Dialogs
