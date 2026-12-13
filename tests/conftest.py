"""A small synthetic library built once per test run. Tests work on private copies of it."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clarity.core.tools import find_tool  # noqa: E402


def _ff(*args):
    subprocess.run([find_tool("ffmpeg"), "-nostdin", "-hide_banner", "-v", "error", "-y", *map(str, args)], check=True)


SOURCES = {
    "mandel": "mandelbrot=s={size}:r=25:start_scale=3:end_scale=0.4:maxiter=120",
    "test": "testsrc2=s={size}:r=25",
    "life": "life=s={size}:r=25:seed=4:mold=10:ratio=0.2:death_color=#14213d:life_color=#e9d8a6",
    "cell": "cellauto=s={size}:r=25:rule=110:seed=9,format=yuv420p",
    "grad": "gradients=s={size}:r=25:speed=0.05:seed=3",
}


def _src(size, dur=4, kind="mandel"):
    return ["-f", "lavfi", "-t", dur, "-i", SOURCES[kind].format(size=size),
            "-f", "lavfi", "-t", dur, "-i", "sine=frequency=440:sample_rate=48000"]


@pytest.fixture(scope="session")
def library_template(tmp_path_factory):
    lib = tmp_path_factory.mktemp("template")
    (lib / "Phone").mkdir()
    (lib / "Downloads").mkdir()
    phone = lib / "Phone" / "IMG_0001.MOV"
    _ff(*_src("640x360"), "-c:v", "libx264", "-preset", "veryfast", "-g", "25", "-c:a", "aac", "-shortest",
        "-metadata", "creation_time=2024-07-04T21:30:00Z", "-f", "mov", phone)
    subprocess.run([find_tool("exiftool"), "-q", "-q", "-overwrite_original", "-Keys:GPSCoordinates=40.7 N, 74.0 W, 10",
                    "-Keys:Make=Apple", "-Keys:Model=iPhone 15", str(phone)], check=False)
    shutil.copy2(phone, lib / "Downloads" / "IMG_0001 - Copy.MOV")
    _ff("-i", phone, "-vf", "scale=320:180", "-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-g", "25",
        "-c:a", "aac", lib / "Downloads" / "small version.mp4")
    _ff(*_src("480x270", 3, "test"), "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-shortest",
        lib / "Downloads" / "été 日本.mp4")
    _ff(*_src("480x272", 3, "life"), "-c:v", "mpeg4", "-q:v", "5", "-c:a", "libmp3lame", "-shortest",
        "-f", "avi", lib / "Downloads" / "old.avi")
    _ff(*_src("320x240", 3, "cell"), "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-shortest",
        "-f", "matroska", lib / "Downloads" / "really mkv.mp4")
    # A download cut off halfway.
    full = lib / "_full.mp4"
    _ff(*_src("320x240", 3, "grad"), "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-shortest",
        "-movflags", "+faststart", full)
    data = full.read_bytes()
    (lib / "Downloads" / "cut off.mp4").write_bytes(data[: len(data) * 6 // 10])
    full.unlink()
    (lib / "Downloads" / "not a video.mp4").write_text("hello\n" * 50)
    return lib


@pytest.fixture
def library(library_template, tmp_path, monkeypatch):
    lib = tmp_path / "Videos"
    shutil.copytree(library_template, lib)
    monkeypatch.setenv("CLARITY_HOME", str(tmp_path / "home"))
    return lib


@pytest.fixture
def db(library):
    from clarity.core.db import Database
    return Database()


@pytest.fixture
def scanned(db, library):
    from clarity.core import scan
    scan.scan(db, str(library))
    return db


def tree(root):
    """{relative path: bytes} for every file under root, Clarity folders included."""
    out = {}
    for dp, _, fs in os.walk(root):
        for f in fs:
            p = os.path.join(dp, f)
            out[os.path.relpath(p, root)] = Path(p).read_bytes()
    return out
