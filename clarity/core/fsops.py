"""File moves that never lose data, plus the Holding and Quarantine folders."""
from __future__ import annotations

import errno
import os
import shutil
import time

from .scan import HOLDING_DIR, QUARANTINE_DIR


def holding_dir(root: str, batch_label: str) -> str:
    return os.path.join(root, HOLDING_DIR, batch_label)


def quarantine_dir(root: str, batch_label: str) -> str:
    return os.path.join(root, QUARANTINE_DIR, batch_label)


def batch_label(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%d %H.%M.%S", time.localtime(ts or time.time()))


def unique_path(path: str, taken: set[str] | None = None) -> str:
    """path, or 'name (2).ext', 'name (3).ext'... whichever is free."""
    if not os.path.exists(path) and not (taken and os.path.normcase(path) in taken):
        return path
    stem, ext = os.path.splitext(path)
    i = 2
    while True:
        cand = f"{stem} ({i}){ext}"
        if not os.path.exists(cand) and not (taken and os.path.normcase(cand) in taken):
            return cand
        i += 1


def move(src: str, dst: str) -> str:
    """Move a file. Same drive: an instant rename. Different drive: copy, check size, then remove the source.
    Never overwrites: if dst exists, a numbered name is used. Returns the final destination."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    dst = unique_path(dst)
    try:
        os.rename(src, dst)  # os.rename refuses to overwrite on Windows; unique_path guards elsewhere
        return dst
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
    tmp = dst + ".clarity-partial"
    shutil.copy2(src, tmp)
    if os.path.getsize(tmp) != os.path.getsize(src):
        os.remove(tmp)
        raise OSError("Copy to the other drive came out the wrong size; the original was left in place.")
    os.rename(tmp, dst)
    os.remove(src)
    return dst


def free_space(path: str) -> int:
    d = path if os.path.isdir(path) else os.path.dirname(path)
    while d and not os.path.exists(d):
        d = os.path.dirname(d)
    return shutil.disk_usage(d or ".").free


def copy_times(src_stat: os.stat_result, dst: str) -> None:
    """Give dst the original's modified time (and creation time on Windows)."""
    try:
        os.utime(dst, ns=(src_stat.st_atime_ns, src_stat.st_mtime_ns))
    except OSError:
        pass
    if os.name == "nt":
        _set_windows_ctime(dst, getattr(src_stat, "st_birthtime", None) or src_stat.st_ctime)


def _set_windows_ctime(path: str, ctime: float) -> None:
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        h = k32.CreateFileW(path, 0x100, 0x7, None, 3, 0x02000000, None)  # FILE_WRITE_ATTRIBUTES, open existing
        if h == -1:
            return
        t = int((ctime + 11644473600) * 10_000_000)
        ft = wintypes.FILETIME(t & 0xFFFFFFFF, t >> 32)
        k32.SetFileTime(h, ctypes.byref(ft), None, None)
        k32.CloseHandle(h)
    except Exception:
        pass


def list_tree(folder: str) -> list[tuple[str, int]]:
    out = []
    for dp, _dn, fn in os.walk(folder):
        for f in fn:
            p = os.path.join(dp, f)
            try:
                out.append((p, os.path.getsize(p)))
            except OSError:
                pass
    return out


def remove_empty_dirs(folder: str) -> None:
    for dp, dn, fn in os.walk(folder, topdown=False):
        if not dn and not fn and dp != folder:
            try:
                os.rmdir(dp)
            except OSError:
                pass
