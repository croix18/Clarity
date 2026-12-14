#!/usr/bin/env bash
# Build Clarity for Windows (x64) on Linux.
#
# Produces, in $OUT_DIR:
#   Clarity/                       the ready-to-run folder (Clarity.exe inside)
#   Clarity-<ver>-windows.zip      that folder, zipped
#   Clarity-<ver>-setup.exe        a per-user installer (no admin rights needed)
#
# Inputs (downloaded once; see packaging/README.md):
#   PY_NUPKG     python.nupkg from nuget.org (CPython 3.13, x64)
#   WHEELS_DIR   pyside6_essentials and shiboken6 win_amd64 wheels
#   FFMPEG_EXE   a static Windows ffmpeg.exe with Quick Sync, NVENC and AMF (the gyan.dev build that the
#                imageio-ffmpeg win_amd64 wheel carries)
#   FF_PREFIX    a conda-forge win-64 ffmpeg environment, for ffprobe.exe and the DLLs it loads
#   EXIFTOOL_ZIP the Windows 64-bit ExifTool zip from exiftool.org
# Needs: unzip, zip, python3 (3.13, for byte-compiling), x86_64-w64-mingw32-gcc/windres/objdump, makensis.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
VERSION="${VERSION:-1.2.0}"
DL="${DL:-$SRC/build-inputs}"
PY_NUPKG="${PY_NUPKG:-$DL/winpy/python.nupkg}"
WHEELS_DIR="${WHEELS_DIR:-$DL/wheels}"
FF_PREFIX="${FF_PREFIX:-$DL/ffwin}"
FFMPEG_EXE="${FFMPEG_EXE:-$(ls "$DL"/iio/x/imageio_ffmpeg/binaries/ffmpeg-win-x86_64-*.exe 2>/dev/null | head -1)}"
EXIFTOOL_ZIP="${EXIFTOOL_ZIP:-$DL/exiftool/exiftool.zip}"
OUT_DIR="${OUT_DIR:-$SRC/dist}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

APP="$OUT_DIR/Clarity"
echo "Building Clarity $VERSION into $APP"
rm -rf "$APP"
mkdir -p "$APP"/{runtime,app,bin,licenses}

# --- Python runtime ---------------------------------------------------------------------------
unzip -q "$PY_NUPKG" 'tools/*' -d "$WORK/py"
cp -r "$WORK/py/tools/." "$APP/runtime/"
rm -rf "$APP/runtime"/{include,libs,Scripts}
rm -rf "$APP/runtime/Lib/site-packages"/*
rm -rf "$APP/runtime/Lib"/{ensurepip,idlelib,tkinter,turtledemo,venv,pydoc_data,_pyrepl,lib2to3,test}
rm -f "$APP/runtime/DLLs"/{_tkinter.pyd,tcl*.dll,tk*.dll}
PYVER="$(ls "$APP/runtime" | sed -n 's/^python\(3[0-9][0-9]*\)\.dll$/\1/p')"
# A ._pth file makes the runtime ignore any Python installed on the PC and its settings.
cat > "$APP/runtime/python${PYVER}._pth" <<EOF
Lib
DLLs
Lib\\site-packages
..\\app
EOF
mv "$APP/runtime/LICENSE.txt" "$APP/licenses/Python.txt"

# --- PySide6 (only what Clarity uses) ---------------------------------------------------------
SP="$APP/runtime/Lib/site-packages"
for w in "$WHEELS_DIR"/shiboken6-*win_amd64.whl "$WHEELS_DIR"/pyside6_essentials-*win_amd64.whl; do
  unzip -q -o "$w" -d "$SP"
done
QT="$SP/PySide6"
KEEP_QT="Core Gui Widgets Svg"
for f in "$QT"/Qt6*.dll; do
  name="$(basename "$f" .dll)"; name="${name#Qt6}"
  case " $KEEP_QT " in *" $name "*) ;; *) rm -f "$f" ;; esac
done
for f in "$QT"/Qt*.pyd; do
  name="$(basename "$f" .pyd)"; name="${name#Qt}"
  case " $KEEP_QT " in *" $name "*) ;; *) rm -f "$f" "$QT/Qt$name.pyi" ;; esac
done
rm -rf "$QT"/{translations,qml,include,typesystems,glue,scripts,metatypes,resources,doc}
rm -f "$QT"/*.exe "$QT"/*.pyi "$QT"/qt.conf.bak "$QT"/opengl32sw.dll "$QT"/d3dcompiler_47.dll
find "$QT/plugins" -mindepth 1 -maxdepth 1 -type d \
  ! -name platforms ! -name styles ! -name imageformats ! -name iconengines -exec rm -rf {} +
find "$QT/plugins/imageformats" -type f ! -name 'qsvg.dll' ! -name 'qjpeg.dll' ! -name 'qico.dll' -delete
find "$QT/plugins/platforms" -type f ! -name 'qwindows.dll' ! -name 'qoffscreen.dll' -delete
rm -rf "$SP"/*.dist-info/RECORD
mkdir -p "$APP/licenses/Qt"
cp "$SP"/pyside6_essentials-*.dist-info/licenses/* "$APP/licenses/Qt/" 2>/dev/null || true
cp "$SP"/shiboken6-*.dist-info/licenses/* "$APP/licenses/Qt/" 2>/dev/null || true

# --- The app ----------------------------------------------------------------------------------
cp -r "$SRC/clarity" "$APP/app/clarity"
find "$APP/app" -name __pycache__ -prune -exec rm -rf {} +
cp "$SRC/clarity/assets/fonts/OFL.txt" "$APP/licenses/DM-fonts-OFL.txt"

mkdir -p "$APP/licenses/FFmpeg"
# --- FFmpeg (static, with hardware encoders) and ffprobe with only the DLLs it loads ----------
FFBIN="$FF_PREFIX/Library/bin"
python3 - "$FF_PREFIX" "$APP/bin" <<'PY'
import os, re, shutil, subprocess, sys
prefix, out = sys.argv[1], sys.argv[2]
search = [os.path.join(prefix, "Library", "bin"), prefix]
index = {}
for d in search:
    for f in os.listdir(d):
        if f.lower().endswith((".dll", ".exe")):
            index.setdefault(f.lower(), os.path.join(d, f))
need, todo = set(), ["ffprobe.exe"]
while todo:
    name = todo.pop().lower()
    if name in need or name not in index:
        continue
    need.add(name)
    dump = subprocess.run(["x86_64-w64-mingw32-objdump", "-p", index[name]], capture_output=True, text=True).stdout
    todo += [m.lower() for m in re.findall(r"DLL Name: (\S+)", dump)]
for n in sorted(need):
    shutil.copy2(index[n], os.path.join(out, os.path.basename(index[n])))
print(f"  ffprobe: {len(need)} files")
PY
cp "$FFMPEG_EXE" "$APP/bin/ffmpeg.exe"
cat > "$APP/licenses/FFmpeg/ffmpeg.exe.txt" <<'TXT'
ffmpeg.exe is the "essentials" static build from gyan.dev, licensed under the GNU GPL version 3.
ffprobe.exe and its DLLs come from conda-forge. FFmpeg's source code is at https://ffmpeg.org.
TXT
cp -r "$FF_PREFIX/Library/share/licenses/ffmpeg/." "$APP/licenses/FFmpeg/" 2>/dev/null || true
if [ -d "$FF_PREFIX/info/licenses" ]; then cp -r "$FF_PREFIX/info/licenses/." "$APP/licenses/FFmpeg/"; fi

# --- ExifTool ---------------------------------------------------------------------------------
unzip -q "$EXIFTOOL_ZIP" -d "$WORK/exif"
ET="$(find "$WORK/exif" -maxdepth 1 -mindepth 1 -type d | head -1)"
cp "$ET/exiftool(-k).exe" "$APP/bin/exiftool.exe"   # without "(-k)" it doesn't wait for a key press
cp -r "$ET/exiftool_files" "$APP/bin/"
cp "$ET/exiftool_files/LICENSE" "$APP/licenses/ExifTool.txt" 2>/dev/null || true

# --- Launcher ---------------------------------------------------------------------------------
cp "$SRC/clarity/assets/clarity.ico" "$WORK/clarity.ico"
cp "$HERE/launcher/launcher.c" "$HERE/launcher/launcher.rc" "$WORK/"
(cd "$WORK" && x86_64-w64-mingw32-windres launcher.rc -O coff -o res.o \
   && x86_64-w64-mingw32-gcc -O2 -s -municode -mwindows -o "$APP/Clarity.exe" launcher.c res.o)

# --- Byte-compile so the first start is quick even from a read-only folder ---------------------
python3 -m compileall -q -j 0 --invalidation-mode unchecked-hash "$APP/runtime/Lib" "$APP/app" >/dev/null || true

cp "$HERE/README-windows.txt" "$APP/Read me.txt"

# --- Zip and installer ------------------------------------------------------------------------
(cd "$OUT_DIR" && rm -f "Clarity-$VERSION-windows.zip" && zip -qr -9 "Clarity-$VERSION-windows.zip" Clarity)
makensis -V2 -DVERSION="$VERSION" -DSRCDIR="$APP" -DICON="$SRC/clarity/assets/clarity.ico" \
  -DOUTFILE="$OUT_DIR/Clarity-$VERSION-setup.exe" "$HERE/installer.nsi"
du -sh "$APP" "$OUT_DIR"/Clarity-"$VERSION"-*
