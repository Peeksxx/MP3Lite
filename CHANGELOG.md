# Changelog

## 3.3.0

### Fixed: keeping your place

- A track could stop at its end without the next one starting.
- A file that would not open, or a drive that was unplugged, could reset the place in the track
  that was playing. Next now steps over files that will not open.
- Every normal start went back three seconds, and that added up. Only a crash rewinds now.
- After a crash, the saved place could be lost when the player was started with another folder.
- A bookmark is placed where you pressed MARK, not where playback had got to after you typed the name.
- Editing a file's tags no longer loses its place. Files with the same name and size in different
  folders no longer share one, and a copy starts where the original is.
- The last track is remembered for each folder, also when you come back to it with OPEN.
- Starting a second copy could overwrite the place of the first. Only one runs at a time now.
- If the library cannot be written when you quit, the window still closes, and the next start
  recovers the place.

### Fixed: the window

- The minimise button could crash the player.
- The first start with a new folder, `--play` included, showed the list but loaded nothing.
- Keyboard shortcuts work with Caps Lock on.
- Rescanning while a drive is unplugged keeps the playlist.
- The window no longer opens off screen after a monitor is removed, or after closing it minimised.
- The autoplay setting is remembered.
- Files you deleted no longer show up in the list at every start.

### Fixed: sound

- The clock and level meter follow the sound card, also after a seek and after the computer has slept.
- Going back to 1x speed no longer leaves a short gap.
- Seeking far into a long Ogg Vorbis file is immediate.
- MP3 files with large cover art show their real length.
- MP3 files joined from several others play to their real end, also if the parts differ in sample
  rate or in mono and stereo.
- Pausing in the last moment of a track no longer makes Play fail.
- Files with very high sample rates play without gaps.
- mpv and VLC report a file they cannot play instead of waiting on it.

### Improved

- Less memory: 24 MB instead of 28 MB with one file open, and 43 MB instead of 66 MB with 20,000
  tracks. Nothing was removed for it.
- Folders starting with the same word sort in the expected order, macOS `._` files are left out, and
  looping folder links are followed only once.
- Bad values in `config.json` are skipped and noted in the log.
- In terminal mode, bookmark names can hold any letter, and messages show while paused.
- The tests also run on Windows, and releases are only built after they pass.

The first start after updating reads every file's tags once more, in the background. Until then the
list shows file names instead of titles.

## 3.2.1

### Fixed

- The level meter beside the clock ran about half a second ahead of the sound, because it
  showed each block of audio when it was queued for the sound card rather than when it was
  heard. It now follows the audio you are hearing, in 10 ms steps, and falls back between
  words instead of hanging on.

## 3.2.0

### Changed

- The window has no title bar on Windows: the faceplate is the whole window, with its own
  minimise and close buttons and rounded corners. Drag the faceplate to move it.
- The six numbered buttons are bookmark buttons: a lit number jumps to that bookmark, a dark
  one does nothing. New bookmarks come from MARK.
- The window opens centred the first time.
- Bookmarks in the drawer are numbered to match the buttons.

## 3.1.1

### Fixed

- Opening a large folder froze the window until every file had been read. The window now opens
  at once with the library it already knows, and the folder is scanned in the background, with
  new tracks appearing as they are found.
- Open Folder could hang on Windows: the sound device set up COM on the main thread in a mode
  the folder dialog cannot work with. Device calls now run on a thread of their own.

### Changed

- The engine name is no longer shown on the faceplate.

## 3.1.0

### New

- Built-in audio engine (miniaudio with audioop): no VLC, mpv or other software needed.
- Pitch-preserving speed control from 0.5x to 3x (WSOLA time stretching).
- MP3 frame index for instant seeks anywhere in a file.
- Pause resumes from the exact sample heard.
- Spectrum follows the playing signal's level.
- Windows installer (Inno Setup) alongside the portable build.
- `--self-test FILE` release check, run on every build.

### Improved

- Window draws nothing while minimised; per-frame work only touches changed items.
- Spectrum drawn on its own canvas to keep repaints small.
- Track paths kept as strings, SQLite cache reduced: lower memory for large libraries.
- MP3 index read in 1 MB blocks, so memory stays flat for any file size.
- Unused runtime modules and Tcl/Tk data left out of the Windows builds.
- The playlist lists only formats the active engine can play.

### Changed

- Licensed under the MP3Lite License (source available).
- just_playback is no longer used; mpv and VLC are optional engines when running from source.

## 3.0.0

### New

- Car stereo faceplate: seven-segment clock, spectrum bars, scrolling track name, and a
  tuner dial that works as the seek bar with bookmarks marked on it.
- Volume knob and six preset buttons for bookmarks.
- Repeat track, random order, mute, elapsed or remaining time.
- Four display colours: amber, VFD green, ice blue, night red.
- Sliding playlist drawer with progress, finished tracks and bookmark counts.
- Menu > Audio Engine switches backend while playing and remembers the choice.
- High-DPI support and an app icon.
- Reopens the last folder used.
- Windows .exe built by GitHub Actions for each release tag.

### Fixed

- Crash recovery on Windows: the heartbeat file is now opened in binary mode.
- Resume position lost on just_playback (play() restarted from zero) and on VLC
  (set_time ignored before playback started).
- libmpv-2.dll next to run.py or the .exe is now found.
- Opening a folder while playing no longer leaves orphaned audio.
- The folder chosen with Open Folder is remembered.
- The outgoing track's position is read fresh when changing tracks.
- Replaying a finished track clears its finished flag.
- The saved window position is kept on screen.
- Natural sort order in the playlist.

### Changed

- Folder scans run in one transaction with one bulk lookup.
- Playlist updates only touch changed rows.
- mpv read-ahead capped at 4 MiB.
- Tags are read with tinytag first, mutagen as a fallback.
