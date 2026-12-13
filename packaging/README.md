# Building the Windows version

`build_windows.sh` builds Clarity for 64-bit Windows on a Linux machine. It makes:

- `dist/Clarity/`: the ready-to-run folder, with `Clarity.exe` inside
- `dist/Clarity-<version>-windows.zip`: the same folder, zipped
- `dist/Clarity-<version>-setup.exe`: a per-user installer that needs no admin rights

## What goes inside

| Folder | Contents | Source |
| --- | --- | --- |
| `runtime/` | Python 3.13 and PySide6 (Qt Core, Gui, Widgets, Svg only) | nuget.org `python` package; PyPI win_amd64 wheels |
| `app/` | the `clarity` package | this repository |
| `bin/` | `ffmpeg.exe` (static, with Quick Sync, NVENC and AMF) | gyan.dev build, from the `imageio-ffmpeg` win_amd64 wheel |
| `bin/` | `ffprobe.exe` and the DLLs it loads | conda-forge `ffmpeg` for win-64 |
| `bin/` | `exiftool.exe` and `exiftool_files/` | exiftool.org Windows 64-bit zip |
| `licenses/` | Python, Qt, FFmpeg, ExifTool and font licenses | |

`Clarity.exe` is a small launcher (`launcher/launcher.c`) that starts `runtime\pythonw.exe -m clarity`
and tells Clarity where its tools are. A `python313._pth` file keeps the bundled Python away from any
other Python on the PC.

## Tools needed

`unzip`, `zip`, Python 3.13 (to byte-compile), `gcc-mingw-w64-x86-64` and `binutils-mingw-w64`
(launcher and DLL scanning) and `nsis` (installer). Inputs are read from `build-inputs/` (see the top of the script for the exact paths)
and can be overridden with environment variables (`PY_NUPKG`, `WHEELS_DIR`, `FFMPEG_EXE`,
`FF_PREFIX`, `EXIFTOOL_ZIP`, `OUT_DIR`, `VERSION`).

## Testing without Windows

The build was checked under Wine 9: install and uninstall, the launcher, a scan with Unicode file
names, a Private clean-up with ExifTool and FFmpeg verification, undo, duplicates and a Compatibility
conversion. Wine lacks Windows' own `icuuc.dll`, which Qt 6 uses (Windows 10 1903 and later have it),
so the Wine test adds a forwarding shim to a copy of the build. The shipped build doesn't include it.
Hardware encoding can't be tested under Wine.
