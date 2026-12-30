from __future__ import annotations

import json
import math
import os
import sys
from dataclasses import dataclass, fields, replace
from pathlib import Path

APP_NAME = "MP3Lite"
FROZEN = bool(getattr(sys, "frozen", False))

APP_DIR = (
    Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent.parent
)
ASSET_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "assets"


def _data_dir() -> Path:
    override = os.environ.get("MP3LITE_DATA")
    if override:
        return Path(override).expanduser()
    if not FROZEN or (APP_DIR / "data").is_dir():
        return APP_DIR / "data"
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return base / APP_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / APP_NAME.lower()


DATA_DIR = _data_dir()
DB_PATH = DATA_DIR / "library.db"
HEARTBEAT_PATH = DATA_DIR / "session.hb"
CONFIG_PATH = DATA_DIR / "config.json"
LOG_PATH = DATA_DIR / "mp3lite.log"

AUDIO_EXTENSIONS = frozenset(
    {".mp3", ".m4a", ".mp4", ".aac", ".flac", ".ogg", ".oga", ".opus", ".wav", ".wma"}
)


@dataclass(frozen=True, slots=True)
class Config:
    tick_seconds: float = 1.0
    gui_tick_seconds: float = 0.5
    durable_seconds: float = 30.0
    durable_min_delta: float = 2.0

    max_recovery_drift: float = 0.5
    resume_rewind: float = 3.0

    seek_small: float = 5.0
    seek_large: float = 30.0
    volume: float = 0.8
    autoplay_next: bool = True

    color: bool = True
    accent: str = "cyan"


def log(text: str) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8", errors="replace") as fh:
            fh.write(text.rstrip("\n") + "\n")
    except OSError:
        pass


def _fits(value, default) -> bool:
    if isinstance(default, float):
        try:
            return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
        except OverflowError:
            return False
    return type(value) is type(default)


def load_config(**overrides) -> Config:
    cfg = Config()
    raw = {}
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            raise ValueError("it should be a list of names and values in { }")
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        log(f"config.json was not used: {exc}")
        raw = {}
    good = {}
    for field in fields(Config):
        if field.name in raw:
            if _fits(raw[field.name], field.default):
                good[field.name] = raw[field.name]
            else:
                log(f"config.json: {field.name} was not used, {raw[field.name]!r} is the wrong kind of value")
    cfg = replace(cfg, **good)
    clean = {k: v for k, v in overrides.items() if v is not None}
    return replace(cfg, **clean) if clean else cfg
