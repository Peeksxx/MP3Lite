# Third-party notices

The Windows builds of MP3Lite include the following software. Each component
remains under its own license, reproduced or referenced below.

| Component | Used for | License |
|---|---|---|
| Python | runtime | Python Software Foundation License 2.0 |
| Tcl/Tk | the window | Tcl/Tk license (BSD style) |
| SQLite | library database | public domain |
| zlib | compression inside the runtime | zlib license |
| libffi | runtime (ctypes) | MIT |
| miniaudio | audio decoding and output | public domain (Unlicense) or MIT No Attribution |
| dr_libs (dr_mp3, dr_flac, dr_wav) | decoders inside miniaudio | public domain (Unlicense) or MIT No Attribution |
| stb_vorbis | Ogg Vorbis decoder inside pyminiaudio | MIT or public domain |
| pyminiaudio | Python bindings for miniaudio | MIT |
| cffi | glue between Python and miniaudio | MIT No Attribution |
| audioop | sample arithmetic | Python Software Foundation License 2.0 |
| tinytag | reading tags | MIT |
| PyInstaller bootloader | starts the packaged program | GPL 2.0 or later, with the bootloader exception |
| Microsoft Visual C++ runtime | runtime | Microsoft Software License Terms (redistributable) |

## MIT License

Applies to pyminiaudio, tinytag, libffi and stb_vorbis, with these notices:

- pyminiaudio: Copyright (c) 2019 Irmen de Jong. miniaudio Copyright 2019 David Reid. stb_vorbis Copyright (c) 2017 Sean Barrett.
- tinytag: Copyright (c) 2014-2026 Tom Wallroth, Mat (mathiascode), et al.
- libffi: Copyright (c) 1996-2024 Anthony Green, Red Hat, Inc and others.

```
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## MIT No Attribution

Applies to cffi (Armin Rigo, Maciej Fijalkowski and contributors), and to
miniaudio and dr_libs (David Reid) where that option is taken.

```
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Python Software Foundation License

Python and audioop: Copyright (c) 2001 Python Software Foundation. All rights
reserved. The full license comes with every download as `PYTHON_LICENSE.txt` and is
in this repository as `docs/licenses/Python.txt`.

## Tcl/Tk

Copyright the Regents of the University of California, Sun Microsystems,
Inc., Scriptics Corporation, ActiveState Corporation and other parties. The
full license is at the end of the same file, and at
https://www.tcl.tk/software/tcltk/license.html.

## zlib

Copyright (C) 1995-2024 Jean-loup Gailly and Mark Adler. Distributed under the
zlib license: https://zlib.net/zlib_license.html.

## SQLite

SQLite is in the public domain: https://www.sqlite.org/copyright.html.

## PyInstaller bootloader

The bootloader that starts the packaged program is distributed under the GNU
General Public License 2.0 or later with an exception that allows it to be
used with programs under any license: https://pyinstaller.org/en/stable/license.html.
