"""Phase 1: walk a folder, read every video, and store what we learn. Changes nothing on disk."""
from __future__ import annotations

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable

from . import media
from .db import Database
from .tools import Cancelled, ToolMissing, exiftool_json, ffprobe_json, find_tool, run

HOLDING_DIR = "_Clarity Holding"
QUARANTINE_DIR = "_Clarity Quarantine"
TMP_PREFIX = ".clarity-tmp-"
SKIP_DIRS = {"$recycle.bin", "system volume information", "$windows.~bt", "$windows.~ws", "windows", "program files",
             "program files (x86)", "programdata", "appdata", "node_modules", ".git"}

Progress = Callable[[str, int, int, str], None]  # (phase, done, total, current item)


@dataclass
class ScanResult:
    root_id: int
    found: int = 0
    probed: int = 0
    unchanged: int = 0
    removed: int = 0
    errors: list[str] = field(default_factory=list)
    seconds: float = 0.0


def is_clarity_dir(name: str) -> bool:
    return name.startswith("_Clarity ")


def walk_videos(root: str, cancel: threading.Event | None = None):
    """Yield (path, stat, sniffed_format, nonvideo_desc) for candidate videos under root."""
    stack = [root]
    while stack:
        d = stack.pop()
        if cancel and cancel.is_set():
            raise Cancelled()
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    nm = e.name
                    if is_clarity_dir(nm) or nm.lower() in SKIP_DIRS or nm.startswith("."):
                        continue
                    stack.append(e.path)
                    continue
                if not e.is_file(follow_symlinks=False):
                    continue
                if e.name.startswith(TMP_PREFIX):
                    continue
                ext = os.path.splitext(e.name)[1].lower()
                st = e.stat(follow_symlinks=False)
                if ext in media.VIDEO_EXTS:
                    yield e.path, st, None, None
                elif st.st_size >= 64 * 1024 and ext not in _NEVER_SNIFF:
                    fmt, _ = media.sniff(e.path)
                    if fmt:  # a video hiding behind the wrong extension
                        yield e.path, st, fmt, None
            except OSError:
                continue


# Extensions that can never be a mislabeled video and are numerous on a typical drive.
_NEVER_SNIFF = {".exe", ".dll", ".sys", ".msi", ".zip", ".7z", ".rar", ".pdf", ".docx", ".xlsx", ".pptx", ".iso",
                ".jpg", ".jpeg", ".png", ".heic", ".gif", ".mp3", ".flac", ".wav", ".m4a", ".aac", ".ogg", ".opus",
                ".db", ".sqlite", ".json", ".txt", ".srt", ".ass", ".vtt", ".nfo", ".cab", ".pak", ".bin", ".img",
                ".vhdx", ".vmdk", ".psd", ".raw", ".cr2", ".nef", ".arw", ".dng", ".lnk", ".ini", ".log", ".html",
                ".js", ".css", ".py", ".ttf", ".otf", ".woff", ".woff2"}


INDEXED_FORMATS = {"mp4", "mov", "3gp", "mkv", "webm", "avi", "wmv"}


def quick_integrity(path: str, duration: float | None, real_format: str | None = None, cancel=None) -> str:
    """Decode the first and last few seconds. Returns error text ('' when clean).

    Formats without an index (MPEG-TS, MPEG-PS, FLV...) can't be seeked cleanly; a jump lands mid-frame and the
    decoder complains even on a perfect file. Those are decoded in full when reasonably short instead.
    """
    ff = find_tool("ffmpeg")
    errs = []
    base = [ff, "-nostdin", "-hide_banner", "-v", "error", "-threads", "2"]
    if real_format in ("mp4", "mov", "3gp") and media.mp4_truncated(path):
        return "partial file: truncated"
    if real_format not in INDEXED_FORMATS:
        if not duration or duration <= 1200:
            return deep_integrity(path, cancel)
        cp = run(base + ["-t", "4", "-i", path, "-map", "0:v:0?", "-map", "0:a:0?", "-f", "null", "-"], timeout=120,
                 cancel=cancel)
        return cp.stderr.decode("utf-8", "replace").strip()
    cp = run(base + ["-t", "2", "-i", path, "-map", "0:v:0?", "-map", "0:a:0?", "-f", "null", "-"], timeout=120, cancel=cancel)
    errs.append(cp.stderr.decode("utf-8", "replace").strip())
    if duration and duration > 6:
        cp = run(base + ["-sseof", "-3", "-i", path, "-map", "0:v:0?", "-map", "0:a:0?", "-f", "null", "-"], timeout=120,
                 cancel=cancel)
        errs.append(cp.stderr.decode("utf-8", "replace").strip())
    return "\n".join(e for e in errs if e)


def deep_integrity(path: str, cancel=None) -> str:
    ff = find_tool("ffmpeg")
    cp = run([ff, "-nostdin", "-hide_banner", "-v", "error", "-i", path, "-map", "0:v?", "-map", "0:a?", "-f", "null", "-"],
             cancel=cancel)
    return cp.stderr.decode("utf-8", "replace").strip()


# Rough bits needed per pixel per frame for good quality, by codec (lower = more efficient codec).
CODEC_BPP = {"h264": 0.10, "hevc": 0.06, "av1": 0.05, "vp9": 0.065, "vp8": 0.11, "mpeg4": 0.16, "mpeg2video": 0.22,
             "mpeg1video": 0.25, "wmv3": 0.15, "wmv2": 0.18, "wmv1": 0.2, "vc1": 0.14, "msmpeg4v3": 0.18, "flv1": 0.2,
             "mjpeg": 1.0, "dvvideo": 1.0, "prores": 1.0}
HEVC_TARGET_BPP = 0.055


def shrink_estimate(rec: dict) -> int:
    """Estimated bytes saved by re-encoding to HEVC at good quality; 0 when not worth it."""
    w, h, fps, vbr, dur = rec.get("width"), rec.get("height"), rec.get("fps"), rec.get("vbitrate"), rec.get("duration")
    if not (w and h and fps and vbr and dur) or rec.get("vcodec") in ("hevc", "av1"):
        return 0
    if rec.get("hdr"):
        return 0
    pixels = w * h * min(fps, 60)
    target = pixels * HEVC_TARGET_BPP * (1.4 if (rec.get("bit_depth") or 8) > 8 else 1.0)
    if vbr <= target * 1.6:
        return 0
    saved = int((vbr - target) * dur / 8)
    return saved if saved > 0 else 0


def compute_issues(rec: dict) -> list[str]:
    issues = []
    st = rec.get("status")
    if st == "unreadable":
        issues.append("unreadable")
    elif st == "damaged":
        issues.append("damaged")
    elif st == "not_video":
        issues.append("not_video")
    if rec.get("size") == 0:
        issues.append("empty")
    if rec.get("mislabeled"):
        issues.append("mislabeled")
    ident = rec.get("_ident") or {}
    if rec.get("has_gps"):
        issues.append("gps")
    if ident.get("device") or ident.get("people"):
        issues.append("identifying")
    if st in ("ok", "damaged"):
        if rec.get("real_format") in media.LEGACY_FORMATS or (rec.get("vcodec") or "") in media.LEGACY_VCODECS:
            issues.append("compat")
        if rec.get("faststart") == 0:
            issues.append("slow_start")
        if shrink_estimate(rec) >= max(50 * 1024 * 1024, 0.35 * (rec.get("size") or 0)):
            issues.append("large")
    if media.name_problems(rec.get("name") or ""):
        issues.append("name")
    return issues


def analyze_file(path: str, st: os.stat_result, sniffed_hint: str | None, exif: dict | None, deep: bool = False,
                 cancel=None) -> dict:
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()
    rec: dict = {"path": path, "name": name, "ext": ext, "size": st.st_size, "mtime_ns": st.st_mtime_ns,
                 "ctime": getattr(st, "st_birthtime", None) or st.st_ctime, "scanned_at": time.time(), "errors": None}
    sniffed, nonvideo = media.sniff(path)
    sniffed = sniffed or sniffed_hint
    if st.st_size == 0:
        rec.update(status="unreadable", errors="The file is empty (0 bytes).")
        rec["issues"] = compute_issues(rec)
        return rec
    if nonvideo and nonvideo != "Empty or nearly empty file":
        rec.update(status="not_video", errors=f"This is a {nonvideo}, not a video.", real_format=None)
        rec["issues"] = compute_issues(rec)
        return rec
    probe, perr = ffprobe_json(path)
    has_av = bool(probe) and any(s.get("codec_type") in ("video", "audio") for s in probe.get("streams", []))
    if probe is None or not has_av:
        if nonvideo:
            rec.update(status="not_video", errors=f"This is a {nonvideo}, not a video.", real_format=None)
        else:
            rec.update(status="unreadable", errors=media.explain_error(perr), real_format=sniffed)
        rec["issues"] = compute_issues(rec)
        return rec
    summary = media.summarize_probe(probe)
    has_video = any(s["kind"] == "video" for s in summary["streams"])
    if not has_video:
        rec.update(status="not_video", errors="Audio only: there's no picture in this file.")
    real = media.format_from_probe(summary.get("format_name") or "", sniffed)
    rec["real_format"] = real
    rec["mislabeled"] = int(bool(real) and not media.ext_matches(ext, real) and
                            not any(media.same_family(real, f) and media.ext_matches(ext, f) for f in media.FORMAT_EXTS))
    for k in ("format_long", "duration", "bitrate", "width", "height", "fps", "vcodec", "vprofile", "pix_fmt", "bit_depth",
              "hdr", "rotation", "vbitrate", "audio_count", "sub_count", "data_count", "attach_count", "acodecs", "alangs",
              "achannels", "creation_time"):
        rec[k] = summary.get(k)
    rec["streams"] = json.dumps(summary["streams"])
    if real in ("mp4", "mov", "3gp"):
        rec["faststart"] = media.mp4_faststart(path)
    ident, shown = media.identifying_tags(exif, probe)
    telem = media.telemetry_streams(probe)
    if telem:
        ident.setdefault("gps", []).extend(f"{t} (location track)" for t in telem)
    rec["_ident"] = ident
    rec["ident"] = json.dumps(ident)
    rec["tags"] = json.dumps(shown)
    rec["has_gps"] = int(bool(ident.get("gps")))
    rec["gps"] = (ident.get("gps") or [None])[0]
    if has_video:
        err = deep_integrity(path, cancel) if deep else quick_integrity(path, rec.get("duration"), real, cancel)
        if err:
            rec["status"] = "damaged"
            rec["errors"] = media.explain_error(err)
        else:
            rec["status"] = "ok"
    rec["issues"] = compute_issues(rec)
    return rec


FILE_COLUMNS = ["root_id", "path", "rel_path", "name", "size", "mtime_ns", "ctime", "scanned_at", "status", "ext",
                "real_format", "mislabeled", "format_long", "duration", "bitrate", "width", "height", "fps", "vcodec",
                "vprofile", "pix_fmt", "bit_depth", "hdr", "rotation", "vbitrate", "audio_count", "sub_count",
                "data_count", "attach_count", "acodecs", "alangs", "achannels", "creation_time", "has_gps", "gps",
                "ident", "tags", "streams", "faststart", "errors", "issues"]


def save_record(db: Database, root_id: int, root: str, rec: dict) -> None:
    rec = dict(rec)
    rec["root_id"] = root_id
    rec["rel_path"] = os.path.relpath(rec["path"], root)
    rec["issues"] = json.dumps(rec.get("issues") or [])
    vals = [rec.get(c) for c in FILE_COLUMNS]
    cols = ",".join(FILE_COLUMNS)
    qs = ",".join("?" * len(FILE_COLUMNS))
    upd = ",".join(f"{c}=excluded.{c}" for c in FILE_COLUMNS if c != "path")
    # Content changed: forget hashes and fingerprints so they are recomputed.
    db.execute(f"INSERT INTO files({cols}) VALUES ({qs}) ON CONFLICT(path) DO UPDATE SET {upd}, "
               f"quick_hash=NULL, full_hash=NULL, fingerprint=NULL, fp_version=NULL, upscale_ssim=NULL", vals)


def rescan_paths(db: Database, root: str, paths: list[str]) -> None:
    """Re-read specific files after Clarity changed them (cheap, keeps the database honest)."""
    root_id = db.root_id(root)
    for p in paths:
        db.execute("DELETE FROM files WHERE path=?", (p,))
        if not os.path.isfile(p):
            continue
        st = os.stat(p)
        exif = exiftool_json([p]).get(p)
        rec = analyze_file(p, st, None, exif)
        save_record(db, root_id, root, rec)


def scan(db: Database, root: str, progress: Progress | None = None, cancel: threading.Event | None = None,
         deep: bool = False, workers: int | None = None) -> ScanResult:
    t0 = time.time()
    root = os.path.normpath(os.path.abspath(root))
    if not os.path.isdir(root):
        raise FileNotFoundError(root)
    find_tool("ffprobe")
    find_tool("ffmpeg")
    root_id = db.root_id(root)
    res = ScanResult(root_id=root_id)
    progress = progress or (lambda *a: None)

    progress("Finding videos", 0, 0, root)
    found = []
    for i, item in enumerate(walk_videos(root, cancel)):
        found.append(item)
        if i % 200 == 0:
            progress("Finding videos", len(found), 0, item[0])
    res.found = len(found)

    known = {r["path"]: (r["size"], r["mtime_ns"]) for r in
             db.query("SELECT path, size, mtime_ns FROM files WHERE root_id=?", (root_id,))}
    present = {p for p, *_ in found}
    gone = [p for p in known if p not in present]
    for p in gone:
        db.execute("DELETE FROM files WHERE path=?", (p,))
    res.removed = len(gone)

    todo = [(p, st, hint) for p, st, hint, _ in found if known.get(p) != (st.st_size, st.st_mtime_ns)]
    res.unchanged = len(found) - len(todo)
    total = len(todo)
    progress("Reading videos", 0, total, "")
    if total:
        workers = workers or max(2, min(8, (os.cpu_count() or 4) // 2))
        done = 0
        lock = threading.Lock()
        # ExifTool is fastest in batches; ffprobe/ffmpeg run in parallel.
        for start in range(0, total, 40):
            if cancel and cancel.is_set():
                raise Cancelled()
            chunk = todo[start:start + 40]
            exif = exiftool_json([p for p, _, _ in chunk])
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = {pool.submit(analyze_file, p, st, hint, exif.get(p), deep, cancel): p for p, st, hint in chunk}
                for fut in as_completed(futs):
                    p = futs[fut]
                    try:
                        rec = fut.result()
                        save_record(db, root_id, root, rec)
                        res.probed += 1
                    except Cancelled:
                        raise
                    except Exception as e:  # keep going; one bad file shouldn't stop a scan
                        res.errors.append(f"{p}: {e}")
                    with lock:
                        done += 1
                        progress("Reading videos", done, total, os.path.basename(p))
    db.execute("UPDATE roots SET last_scan_at=? WHERE id=?", (time.time(), root_id))
    res.seconds = time.time() - t0
    return res
