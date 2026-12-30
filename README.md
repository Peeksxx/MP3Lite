<p align="center">
  <img src="mp3player/assets/icon.png" width="96" alt="">
</p>

<h1 align="center">MP3Lite</h1>

<p align="center">
  A small player for your own music and audiobooks, styled after a 90s car stereo.<br>
  It saves your spot while it plays, so closing it costs you nothing and a crash only a few seconds.
</p>

<p align="center">
  <em>I made this specifically as AI-accelerated development practice, as part of a college course.</em>
</p>

<p align="center">
  <a href="https://github.com/Peeksxx/MP3Lite/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/Peeksxx/MP3Lite?label=download&color=ffb43c"></a>
  <a href="https://github.com/Peeksxx/MP3Lite/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/Peeksxx/MP3Lite/actions/workflows/tests.yml/badge.svg"></a>
  <img alt="Windows 10 and 11" src="https://img.shields.io/badge/windows-10%20%7C%2011-2c2e34">
  <a href="LICENSE"><img alt="License: source available" src="https://img.shields.io/badge/license-source%20available-2c2e34"></a>
</p>

<p align="center">
  <img src="docs/images/screenshot.png" width="800" alt="MP3Lite playing a track with the playlist drawer open">
</p>

## Download

Get it from the [latest release](https://github.com/Peeksxx/MP3Lite/releases/latest). There are two
versions of the same program; neither needs anything else installed.

| File | |
|---|---|
| `MP3Lite-<version>-win64-setup.exe` | Installer. Puts MP3Lite in Program Files with a Start menu entry and an uninstaller. |
| `MP3Lite-<version>-win64-portable.exe` | A single file that runs from anywhere, a USB stick included. |

Windows SmartScreen may warn about the download the first time, because the files are not
code-signed. Choose **More info**, then **Run anyway**.

Your library, resume points and bookmarks are kept in `%APPDATA%\MP3Lite`. The portable version
keeps them next to itself instead if there is a folder called `data` beside it.

Only one copy runs at a time for each data folder, because two would overwrite each other's place.

## What it does

- Plays MP3, FLAC, WAV and Ogg Vorbis from a folder and everything under it, streamed from disk.
- Remembers where you stopped in every file, and reopens the last folder at the track you were in,
  even after a crash.
- Playback speed from 0.25x to 4x without changing the pitch of voices.
- Bookmarks, drawn as markers on the tuner dial. The six bookmark buttons jump straight to the first six.
- Instant seeking, even in a 10 hour audiobook.
- Opens straight away however big the library is; new files are picked up in the background.
- Repeat track, random order, mute, and elapsed or remaining time.
- Four display colours: amber, VFD green, ice blue and night red.
- Light on the machine: about 24 MB of memory, about 2% of one CPU core while playing, and nothing
  at all while paused.

## The faceplate

<p align="center">
  <img src="docs/images/demo.gif" width="800" alt="The display animating while a track plays">
</p>

| Control | What it does |
|---|---|
| Volume knob | Scroll over it, or drag up and down. Click it to mute. |
| Clock | Click to switch between elapsed and remaining time. |
| Tuner dial | The seek bar. Click or drag anywhere on it. The small triangles are your bookmarks. |
| Transport row | Previous track, back 30 s, play/pause, stop, forward 30 s, next track. |
| **1** to **6** | Bookmarks 1 to 6. A lit number jumps to that bookmark; a dark one has no bookmark yet. Right-click a lit one to rename or delete it. |
| **DISP** | Elapsed or remaining time. |
| **MARK** | Add a bookmark where you are and give it a name. The spot is taken when you press it, not when you finish typing. |
| **OPEN** | Open a folder. |
| **LIST** | Slide the playlist drawer in or out. |
| **RPT** / **RDM** | Repeat the current track / play in random order. |
| **SPD** | Step through 1x, 1.25x, 1.5x, 1.75x, 2x and 0.75x. |
| **MENU** | Everything else. Right-clicking the faceplate opens the same menu. |
| Top-right buttons | Minimise and close. Drag anywhere on the faceplate to move the window. |

In the drawer, double-click a track to play it and double-click a bookmark to jump to it.

### Keys

| Key | |
|---|---|
| `Space` | play / pause |
| `←` `→` | back / forward 5 seconds |
| `,` `.` | back / forward 30 seconds |
| `N` `P` | next / previous track |
| `+` `-` | volume |
| `M` | mute |
| `[` `]` | speed down / up by 0.1 |
| `\` | back to 1x |
| `1` to `6` | jump to bookmark 1 to 6 |
| `B` | bookmark here |
| `L` | show or hide the playlist |
| `R` `S` | repeat / random |
| `D` | elapsed or remaining time |
| `T` | next display colour |
| `Ctrl+O` | open a folder |
| `F5` | rescan the folder |
| `Esc` | quit |

### Display colours

<p align="center">
  <img src="docs/images/themes.png" width="800" alt="The four display colours: amber, VFD green, ice blue and night red">
</p>

Pick one under **Menu > Display Colour**, or press `T`. **Menu > Animations** turns off the
spectrum, the scrolling title and the sliding drawer for the lowest power use.

## Resource use

Measured on one Windows 11 PC, running from source on Python 3.13 with the window open and a
128 kbps MP3 playing through the sound card. Expect other numbers on other machines, and a little
more for the portable version, which runs as two processes.

| | |
|---|---|
| Memory of its own (private), one file open | 24 MB |
| The same with 5,000 tracks in the library | 30 MB |
| The same with 20,000 tracks in the library | 43 MB |
| Working set, which also counts files shared with other programs | 48 / 52 / 66 MB |
| CPU, playing | 1 to 3% of one core |
| CPU, paused | 0% (no timers run) |
| Start-up, until the window shows | 1.0 s, or 1.4 s with 20,000 tracks |
| Decoding the first sound after a seek, anywhere in a long MP3 | about 1 ms |
| First scan of 1,000 tagged files | 0.2 s once Windows has them in memory; longer from a cold or slow disk |
| Checking 5,000 known tracks for changes, in the background | 0.2 s |
| Library database on disk | about 400 bytes per track |
| Writes while playing | 64 bytes twice a second, database at most every 30 s |
| Download | about 10 MB |

## How it keeps your place

Writing the playhead to a database every second would mean a transaction and a journal write
every second for as long as the player runs. So the position lives in two places.

**A 64-byte heartbeat file** (`session.hb`), overwritten in place twice a second while playing.
It's a single write at offset zero, with no rename and no fsync, so it lands in the operating
system's cache straight away and survives the process being killed. A CRC32 catches a
half-finished write. The record also holds a timestamp and a "was playing" flag, so after an
unclean exit the player adds on the time that passed since the last write, capped at half a
second, which is as far apart as the writes are.

Nothing forces those writes onto the disk itself, because that would keep it awake. After a power
cut you get back whatever Windows had written by then: usually the last half minute at most, but
that is up to Windows and the drive.

**SQLite** holds the rest: each file's resume point, bookmarks, volume, window position. It's
written on pause, seek, track change, bookmark and quit, and while playing at most every 30
seconds, and only if the position moved.

From the test suite, with the player process killed in the middle of a track:

```
killed at 51.91s, database at 50.00s, back at 49.01s
```

The database was behind. The heartbeat had the real position, and the restart landed on it minus
a three second rewind, which helps with spoken audio. After a normal quit there's no rewind and
the position is exact.

Files are recognised by name and size rather than full path, so moving or renaming a folder keeps
its bookmarks and resume points. Editing a file's tags keeps them too: a file that changed size but
stayed where it was counts as the same one if it is as long as before. Files with the same name and
size in different folders each have their own place, told apart by their tags and a few pieces of
their sound, and a copy starts where the original is. A file that can't be opened, or a drive that
is unplugged in the middle of a track, leaves the saved place alone.

## The audio engine

Audio is decoded by [miniaudio](https://miniaud.io) in small blocks straight from disk. Speed
changes use WSOLA time stretching, the method SoundTouch uses: the sound is cut into pieces of
40 to 90 ms, each piece is slid by up to 10 ms until it lines up with the one before, and the
two are joined with an 8 ms crossfade. That keeps voices at their normal pitch.

miniaudio on its own seeks in an MP3 by decoding everything before the target, which takes
about 25 seconds to reach the end of a 10 hour audiobook. MP3Lite reads the frame headers once
when a file is opened (about 30 ms per 20 minutes of audio) and seeks straight to the right
frame instead.

Pausing picks up again from the exact sample you heard, not from what was queued in the sound
card's buffer.

## Running from source

Python 3.10 or newer with Tk:

```bash
git clone https://github.com/Peeksxx/MP3Lite
cd MP3Lite
pip install -r requirements.txt
python run.py ~/Music
```

If `python -c "import tkinter"` fails, install Tk:

| | |
|---|---|
| Ubuntu / Debian / Mint | `sudo apt install python3-tk` |
| Fedora | `sudo dnf install python3-tkinter` |
| Arch | `sudo pacman -S tk` |
| macOS (Homebrew Python) | `brew install python-tk` |
| Windows / macOS (python.org) | already included |

Other ways to start it:

```bash
python run.py               # the folder you opened last, else ~/Music
python run.py lecture.mp3   # a single file
python run.py --play        # start playing straight away
python run.py --tui         # terminal mode
python run.py --backends    # which audio engines are available
```

Run from source, everything is written to `data/` next to `run.py`.

With `python-mpv` or `python-vlc` and the matching program installed, **Menu > Audio Engine**
can switch to mpv or VLC, which adds M4A/AAC, Opus and WMA.

### Terminal mode

`python run.py --tui` is the same player in a terminal, drawn with curses. It shares the
library, resume points and bookmarks with the window. On Windows it needs
`pip install windows-curses`.

## Settings file

A `config.json` in the data folder can change any of these:

```json
{
  "gui_tick_seconds": 0.5,
  "tick_seconds": 1.0,
  "durable_seconds": 30.0,
  "max_recovery_drift": 0.5,
  "resume_rewind": 3.0,
  "seek_small": 5.0,
  "seek_large": 30.0,
  "autoplay_next": true,
  "accent": "cyan"
}
```

`tick_seconds` and `accent` apply to terminal mode, `gui_tick_seconds` to the window. Autoplay can
also be switched in the menu, and from then on the menu's choice counts. A value of the wrong kind
is skipped and noted in `mp3lite.log`, in the same folder.

## Building

On Windows, with Python 3.12:

```bash
pip install -r packaging/requirements-build.txt
pyinstaller --noconfirm --clean packaging/MP3Lite.spec
iscc /DAppVersion=3.3.0 packaging\MP3Lite.iss
```

This gives `dist/MP3Lite-portable.exe`, the folder build in `dist/MP3Lite/`, and the installer.
`MP3Lite.exe --self-test FILE` plays a file through a silent output and checks the engine and
window; the release workflow runs it on every build before publishing. Pushing a tag such as
`v3.3.0` starts that workflow.

## Tests

```bash
python tests/test_player.py
```

No sound card or display needed. The audio engine plays for real into miniaudio's silent output
device, and the window and terminal mode run against stand-ins for tkinter and curses. Covered:
a killed process and restart, every way a track can end, files that won't open or vanish, moved,
edited, replaced and duplicate files, pitch at speeds from 0.25x to 4x, seeking and pausing on the exact
sample, the faceplate controls, and that a paused window really has no timers left.

Runs on Windows and Linux. Four sections drive terminal mode in a real pseudo-terminal and
measure its CPU use; those need Linux and are listed as skipped on Windows. mpv and VLC are only
tested against stand-ins. To run part of it, name a section: `python tests/test_player.py library`.

## Project layout

```
run.py                     launcher
mp3player/
  __main__.py              arguments, startup, crash recovery, self-test
  engine.py                playback, resume logic, saving (no interface code)
  native.py                the built-in audio engine: decoding, MP3 index, time stretching
  audio.py                 engine selection, plus the optional mpv and VLC engines
  base.py                  the interface every engine implements
  gui.py                   the car stereo window
  ui.py                    terminal mode (--tui)
  session.py               the 64-byte heartbeat and the recovery maths
  store.py                 SQLite: tracks, positions, bookmarks, settings
  library.py               folder scanning and tag reading
  config.py                paths and settings
  assets/                  icon
tests/                     test suite, stand-ins for the player, tkinter and curses, test audio
packaging/                 PyInstaller spec, installer script, exact build versions
docs/                      pictures, release notes, license texts
```

## Contributing

Bug reports and pull requests are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MP3Lite is source available. You can use it and share unmodified copies freely; changes are
accepted as pull requests to this repository. See [LICENSE](LICENSE) for the terms and
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for the components the Windows builds include.
