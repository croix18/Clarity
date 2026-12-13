"""Locating and running the bundled command-line tools (FFmpeg, FFprobe, ExifTool).

Search order for each tool:
  1. the folder named by the CLARITY_BIN environment variable
  2. a ``bin`` folder beside the Python runtime (the portable Windows build)
  3. a ``bin`` folder beside the app package (a source checkout)
  4. the system PATH
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from functools import lru_cache
from pathlib import Path

IS_WINDOWS = os.name == "nt"

# Never let a child process open a console window on Windows.
_CREATIONFLAGS = 0x08000000 if IS_WINDOWS else 0  # CREATE_NO_WINDOW


class ToolMissing(RuntimeError):
    pass


class Cancelled(Exception):
    pass


def _candidate_dirs() -> list[Path]:
    dirs: list[Path] = []
    env = os.environ.get("CLARITY_BIN")
    if env:
        dirs.append(Path(env))
    prefix = Path(sys.prefix)
    dirs.append(prefix.parent / "bin")
    dirs.append(Path(__file__).resolve().parents[2] / "bin")
    return dirs


@lru_cache(maxsize=None)
def find_tool(name: str) -> str:
    exe = name + (".exe" if IS_WINDOWS else "")
    for d in _candidate_dirs():
        p = d / exe
        if p.is_file():
            return str(p)
    found = shutil.which(name)
    if found:
        return found
    raise ToolMissing(f"{name} was not found")


def tool_status() -> dict[str, str | None]:
    out = {}
    for t in ("ffmpeg", "ffprobe", "exiftool"):
        try:
            out[t] = find_tool(t)
        except ToolMissing:
            out[t] = None
    return out


def run(args: list[str], *, timeout: float | None = None, cancel: threading.Event | None = None,
        input_bytes: bytes | None = None, ok_codes=(0,)) -> subprocess.CompletedProcess:
    """Run a command, capturing stdout and stderr as bytes. Honors a cancel event."""
    proc = subprocess.Popen(
        args,
        stdin=subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=_CREATIONFLAGS,
    )
    if cancel is None:
        try:
            out, err = proc.communicate(input=input_bytes, timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
            return subprocess.CompletedProcess(args, -9, out, err + b"\n[timed out]")
        return subprocess.CompletedProcess(args, proc.returncode, out, err)

    result: dict = {}

    def pump():
        result["out"], result["err"] = proc.communicate(input=input_bytes)

    t = threading.Thread(target=pump, daemon=True)
    t.start()
    waited = 0.0
    while t.is_alive():
        t.join(0.2)
        waited += 0.2
        if cancel.is_set():
            proc.kill()
            t.join()
            raise Cancelled()
        if timeout and waited > timeout:
            proc.kill()
            t.join()
            return subprocess.CompletedProcess(args, -9, result.get("out", b""), b"[timed out]")
    return subprocess.CompletedProcess(args, proc.returncode, result.get("out", b""), result.get("err", b""))


def popen(args: list[str], **kw) -> subprocess.Popen:
    kw.setdefault("stdin", subprocess.DEVNULL)
    return subprocess.Popen(args, creationflags=_CREATIONFLAGS, **kw)


def ffprobe_json(path: str, timeout: float = 120) -> tuple[dict | None, str]:
    args = [find_tool("ffprobe"), "-v", "error", "-hide_banner", "-show_format", "-show_streams",
            "-show_chapters", "-of", "json", "-i", path]
    cp = run(args, timeout=timeout)
    err = cp.stderr.decode("utf-8", "replace").strip()
    if cp.returncode != 0:
        return None, err or f"ffprobe exited with code {cp.returncode}"
    try:
        return json.loads(cp.stdout.decode("utf-8", "replace") or "{}"), err
    except json.JSONDecodeError as e:
        return None, f"unreadable ffprobe output: {e}"


def exiftool_json(paths: list[str], timeout: float = 600) -> dict[str, dict]:
    """Read every tag ExifTool can see for a batch of files. Returns {path: tags}."""
    if not paths:
        return {}
    try:
        exe = find_tool("exiftool")
    except ToolMissing:
        return {}
    # An argument file keeps us clear of command-line length limits and handles any characters.
    argfile_lines = ["-json", "-G1", "-n", "-api", "LargeFileSupport=1", "-charset", "filename=utf8", "-q", "-q"]
    argfile_lines += paths
    data = ("\n".join(argfile_lines) + "\n").encode("utf-8")
    cp = run([exe, "-@", "-"], timeout=timeout, input_bytes=data, ok_codes=(0, 1))
    try:
        items = json.loads(cp.stdout.decode("utf-8", "replace") or "[]")
    except json.JSONDecodeError:
        return {}
    out: dict[str, dict] = {}
    norm = {os.path.normcase(os.path.abspath(p)): p for p in paths}
    for it in items:
        src = it.get("SourceFile", "")
        key = norm.get(os.path.normcase(os.path.abspath(src)), src)
        out[key] = it
    return out


@lru_cache(maxsize=1)
def hardware_encoders() -> dict[str, bool]:
    """Which hardware encoders this FFmpeg build has *and* that actually work on this machine."""
    result = {"qsv": False, "nvenc": False, "amf": False}
    try:
        ff = find_tool("ffmpeg")
    except ToolMissing:
        return result
    names = {"qsv": "h264_qsv", "nvenc": "h264_nvenc", "amf": "h264_amf"}
    for key, enc in names.items():
        cp = run([ff, "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=black:s=256x256:d=0.2",
                  "-c:v", enc, "-f", "null", "-"], timeout=30)
        result[key] = cp.returncode == 0
    return result
