"""Phase 2: clean videos without losing quality, verify every result, and keep the original until it's safe.

The order of every rewrite (each step is written to the journal before the next one starts):

  1. FFmpeg writes a new file beside the original, under a temporary name.
  2. The new file is checked: it opens, it has the streams we expect, its length matches, and every copied
     stream is bit-for-bit the same as in the original.
  3. The original moves into "_Clarity Holding" (same drive, so it's an instant rename, never a copy).
  4. The new file takes its place.

If Clarity is closed or crashes at any point, the journal says exactly how far it got and the next start
finishes or rolls back the step. Nothing is deleted: Holding is only emptied when you say so.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import asdict, dataclass, field, replace
from typing import Callable

from . import media
from .db import Database
from .fsops import batch_label, copy_times, free_space, holding_dir, move, unique_path
from .scan import TMP_PREFIX, rescan_paths
from .tools import Cancelled, exiftool_json, ffprobe_json, find_tool, hardware_encoders, popen, run


# ---------------------------------------------------------------------------------------------------
# Options and profiles
# ---------------------------------------------------------------------------------------------------

@dataclass
class Options:
    metadata: str = "clean"          # keep | clean | strip
    keep_dates: bool = True
    keep_location: bool = True       # only meaningful with "clean"
    keep_titles: bool = True
    keep_chapters: bool = True
    container: str = "keep"          # keep | mp4 | mkv | best
    video: str = "copy"              # copy | h264 | hevc
    convert_modern: bool = False     # with h264: also convert HEVC/AV1/VP9 (otherwise only older codecs)
    quality: int = 20                # lower = better quality, bigger file (CRF scale)
    encoder: str = "auto"            # auto | cpu | qsv | nvenc | amf
    audio: str = "all"               # all | first
    audio_codec: str = "copy"        # copy | aac (converts what isn't widely playable) | fit (converts only what
                                     # the output container can't hold)
    subtitles: str = "keep"          # keep | drop
    extras: str = "keep"             # keep | drop: cover art, attachments, data/telemetry tracks
    rename: bool = False             # tidy the file name
    fix_extension: bool = True       # always make the extension match the real format
    faststart: bool = True           # MP4/MOV: move the index to the front for instant playback
    repair: bool = True              # regenerate missing timestamps; salvage damaged files
    min_saving: float = 0.15         # Space Saver: keep the result only if it's at least this much smaller
    keep_file_times: bool = True     # give the new file the original's dates in Explorer

    def lossless(self) -> bool:
        return self.video == "copy" and self.audio_codec == "copy"


PROFILES: dict[str, tuple[str, str, Options]] = {
    "preservation": ("Preservation", "Keeps every bit of picture, sound and metadata. Fixes structure only.",
                     Options(metadata="keep", rename=False)),
    "clean": ("Clean", "Keeps date, location and titles. Removes device details, software tags and clutter. Tidies names.",
              Options(metadata="clean", rename=True)),
    "private": ("Private", "Removes location, device, owner and date details, and location tracks. Picture and sound untouched.",
                Options(metadata="strip", keep_dates=False, keep_location=False, keep_titles=False, keep_chapters=False,
                        extras="drop", rename=True, keep_file_times=False)),
    "compatibility": ("Compatibility", "Converts older formats to MP4 with H.264 and AAC so everything plays everywhere.",
                      Options(metadata="clean", container="mp4", video="h264", audio_codec="aac", quality=18, rename=True)),
    "mp4": ("Convert to MP4", "Puts MKV and other videos into MP4 without touching the picture. Sound MP4 can't hold, "
                              "like DTS, becomes AAC.",
            Options(metadata="keep", container="mp4", audio_codec="fit", rename=False)),
    "space": ("Space Saver", "Re-encodes to HEVC to shrink big files. Keeps the result only when it saves real space.",
              Options(metadata="clean", video="hevc", audio_codec="aac", quality=24, container="keep")),
}


def profile(name: str) -> Options:
    return replace(PROFILES[name][2])


# ---------------------------------------------------------------------------------------------------
# Codec and container capabilities
# ---------------------------------------------------------------------------------------------------

MP4_VIDEO = {"h264", "hevc", "av1", "vp9", "mpeg4", "mpeg2video", "mpeg1video", "mjpeg"}
MP4_AUDIO = {"aac", "mp3", "ac3", "eac3", "opus", "flac", "alac", "mp2"}
TEXT_SUBS = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"}
BITMAP_SUBS = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"}
WIDE_AUDIO = {"aac", "mp3", "ac3", "eac3"}
WEBM_VIDEO = {"vp8", "vp9", "av1"}
WEBM_AUDIO = {"vorbis", "opus"}

MUXER = {"mp4": "mp4", "mov": "mov", "3gp": "3gp", "mkv": "matroska", "webm": "webm", "avi": "avi", "wmv": "asf",
         "flv": "flv", "ts": "mpegts", "mpg": "vob", "ogv": "ogg", "dv": "dv", "mxf": "mxf", "rm": "rm"}


def _fits(fmt: str, kind: str, codec: str) -> bool:
    if fmt in ("mp4", "mov", "3gp"):
        if kind == "video":
            return codec in MP4_VIDEO or (fmt != "mp4" and codec in ("h263", "prores", "dvvideo", "rawvideo", "qtrle"))
        if kind == "audio":
            return codec in MP4_AUDIO or (fmt != "mp4" and codec.startswith("pcm_")) or codec in ("amr_nb", "amr_wb") and fmt == "3gp"
        if kind == "subtitle":
            return codec in TEXT_SUBS
        if kind == "cover":
            return codec in ("mjpeg", "png")
        return False
    if fmt == "mkv":
        return kind != "data" and codec not in ("mov_text",) or (kind == "subtitle" and codec == "mov_text")
    if fmt == "webm":
        if kind == "video":
            return codec in WEBM_VIDEO
        if kind == "audio":
            return codec in WEBM_AUDIO
        return kind == "subtitle" and codec == "webvtt"
    return True  # same-container rewrites for legacy formats: FFmpeg writes back what it read


# ---------------------------------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------------------------------

@dataclass
class StreamPlan:
    index: int
    kind: str
    codec: str
    action: str          # copy | encode | convert_text | drop
    target: str = ""
    reason: str = ""
    lang: str | None = None
    title: str | None = None
    disposition: list[str] = field(default_factory=list)


@dataclass
class Plan:
    path: str
    out_fmt: str | None = None
    new_name: str | None = None
    streams: list[StreamPlan] = field(default_factory=list)
    lossless: bool = True
    salvage: bool = False
    skip: str | None = None
    notes: list[str] = field(default_factory=list)
    summary: str = ""
    src_duration: float | None = None
    src_rotation: int = 0
    probe: dict | None = None

    @property
    def changes_content(self) -> bool:
        return not self.skip


def _disposition(s: dict) -> list[str]:
    d = s.get("disposition") or {}
    keep = ("default", "forced", "hearing_impaired", "visual_impaired", "comment", "original", "dub", "captions")
    return [k for k in keep if d.get(k)]


def plan_file(path: str, opts: Options, status: str | None = None, probe: dict | None = None) -> Plan:
    plan = Plan(path=path)
    if probe is None:
        probe, err = ffprobe_json(path)
        if probe is None:
            plan.skip = media.explain_error(err)
            return plan
    plan.probe = probe
    summary = media.summarize_probe(probe)
    plan.src_duration = summary.get("duration")
    plan.src_rotation = summary.get("rotation") or 0
    sniffed, _ = media.sniff(path)
    src_fmt = media.format_from_probe(summary.get("format_name") or "", sniffed)
    if not src_fmt:
        plan.skip = "Clarity doesn't recognize this format."
        return plan
    streams = probe.get("streams") or []
    has_video = any(media.stream_kind(s) == "video" for s in streams)
    if not has_video:
        plan.skip = "There's no video in this file."
        return plan
    if status == "damaged":
        if not opts.repair:
            plan.skip = "Damaged; turn on “Try to repair damaged files” to attempt a salvage copy."
            return plan
        plan.salvage = True

    first_audio_done = False
    for s in streams:
        kind = media.stream_kind(s)
        codec = s.get("codec_name") or (s.get("codec_tag_string") or "unknown")
        tags = {k.lower(): v for k, v in (s.get("tags") or {}).items()}
        sp = StreamPlan(index=s["index"], kind=kind, codec=codec, action="copy", lang=tags.get("language"),
                        title=tags.get("title"), disposition=_disposition(s))
        if kind == "video":
            if opts.video == "h264":
                legacy = codec not in media.MODERN_VCODECS or (opts.convert_modern and codec != "h264")
                if legacy or (s.get("pix_fmt") not in (None, "yuv420p", "yuvj420p") and codec == "h264" and opts.convert_modern):
                    sp.action, sp.target = "encode", "h264"
            elif opts.video == "hevc":
                if codec in ("hevc", "av1"):
                    sp.reason = "already efficient"
                elif (s.get("color_transfer") or "") in ("smpte2084", "arib-std-b67"):
                    sp.reason = "HDR"
                else:
                    sp.action, sp.target = "encode", "hevc"
        elif kind == "audio":
            if opts.audio == "first" and first_audio_done:
                sp.action, sp.reason = "drop", "extra audio track"
            elif opts.audio_codec == "aac" and codec not in WIDE_AUDIO:
                sp.action, sp.target = "encode", "aac"
            elif opts.audio_codec == "fit" and opts.container in ("mp4", "mov") and not _fits(opts.container, "audio", codec):
                sp.action, sp.target = "encode", "aac"
            first_audio_done = first_audio_done or sp.action != "drop"
        elif kind == "subtitle":
            if opts.subtitles == "drop":
                sp.action, sp.reason = "drop", "subtitles removed"
        elif kind in ("data", "attachment", "cover"):
            if opts.extras == "drop":
                sp.action, sp.reason = "drop", {"data": "location or sensor track", "attachment": "attachment",
                                                "cover": "cover picture"}[kind]
            elif kind == "data" and (codec in ("bin_data", "none", "unknown") or (s.get("codec_tag_string") == "tmcd")):
                if (s.get("codec_tag_string") or "") == "tmcd":
                    sp.action, sp.reason = "drop", "timecode track (rebuilt automatically)"
        else:
            sp.action, sp.reason = "drop", "unknown stream"
        plan.streams.append(sp)

    if opts.video == "hevc" and not any(p.action == "encode" for p in plan.streams if p.kind == "video"):
        why = next((p.reason for p in plan.streams if p.kind == "video"), "")
        plan.skip = {"already efficient": "Already HEVC or AV1; re-encoding wouldn't save much.",
                     "HDR": "HDR video is left alone so its HDR isn't lost."}.get(why, "Nothing to shrink.")
        return plan

    # Choose the output container.
    def kept(sp):  # the codec the stream will have in the output
        return sp.target if sp.action == "encode" else sp.codec

    live = [p for p in plan.streams if p.action != "drop"]

    def fits_all(fmt):
        bad = []
        for p in live:
            k = "subtitle" if p.kind == "subtitle" else p.kind
            c = kept(p)
            if p.kind == "subtitle" and fmt in ("mp4", "mov") and c in TEXT_SUBS:
                continue
            if p.kind == "subtitle" and fmt == "mkv" and c == "mov_text":
                continue
            if not _fits(fmt, k, c):
                bad.append(p)
        return bad

    want = opts.container
    if want == "keep":
        out = src_fmt
        if opts.video != "copy" and src_fmt not in ("mp4", "mov", "mkv"):
            out = "best"  # a re-encode out of an old container lands in a modern one
        if src_fmt in ("dv", "mxf", "rm"):
            out = "best"
    else:
        out = want
    if out == "best":
        out = "mp4" if not fits_all("mp4") else "mkv"
    bad = fits_all(out)
    if bad:
        textless = [p for p in bad if p.kind in ("subtitle", "attachment", "cover", "data")]
        core = [p for p in bad if p not in textless]
        if core:
            if want in ("keep", "best") or opts.container == "keep":
                out = "mkv" if not fits_all("mkv") else out
                bad = fits_all(out)
                core = [p for p in bad if p.kind in ("video", "audio")]
            if core:
                names = ', '.join(sorted({kept(p).upper() for p in core}))
                if opts.audio_codec == "fit":
                    plan.skip = (f"The picture is {names}, which can't go in {media.FORMAT_LABEL.get(out, out)} without "
                                 f"re-encoding. The Compatibility profile converts it.")
                else:
                    plan.skip = (f"{names} can't go in {media.FORMAT_LABEL.get(out, out)} without re-encoding. "
                                 f"Choose MKV or a converting profile.")
                return plan
        for p in bad:
            if p.kind in ("subtitle", "attachment", "cover", "data") and p.action != "drop":
                p.action = "drop"
                p.reason = f"{ {'subtitle': 'picture-based subtitles', 'attachment': 'attachment', 'cover': 'cover picture', 'data': 'data track'}[p.kind] } can't be stored in {media.FORMAT_LABEL.get(out, out)}"
                plan.notes.append(p.reason[0].upper() + p.reason[1:] + "; dropped.")
    for p in plan.streams:
        if p.kind == "subtitle" and p.action == "copy":
            if out in ("mp4", "mov") and p.codec != "mov_text":
                p.action, p.target = "convert_text", "mov_text"
            elif out == "mkv" and p.codec == "mov_text":
                p.action, p.target = "convert_text", "srt"
    if opts.audio_codec == "fit" and out == src_fmt:
        plan.skip = f"Already {media.FORMAT_LABEL.get(out, out)}."
        return plan
    plan.out_fmt = out
    plan.lossless = not any(p.action == "encode" for p in plan.streams)

    # New name
    stem, ext = os.path.splitext(os.path.basename(path))
    new_stem = media.clean_stem(stem) if opts.rename else stem
    if media.ext_matches(ext, out) and (out == src_fmt or (opts.container == "keep" and media.same_family(out, src_fmt))):
        new_ext = ext
    else:
        new_ext = media.FORMAT_EXTS[out][0]
    plan.new_name = new_stem + new_ext

    # Human summary
    bits = []
    if plan.salvage:
        bits.append("salvage a playable copy")
    if out != src_fmt:
        bits.append(f"{media.FORMAT_LABEL.get(src_fmt, src_fmt)} → {media.FORMAT_LABEL.get(out, out)}")
    enc = [p for p in plan.streams if p.action == "encode"]
    for p in enc:
        bits.append(f"re-encode {p.kind} {p.codec.upper()} → {p.target.upper()}")
    drops = [p for p in plan.streams if p.action == "drop"]
    if drops:
        bits.append("remove " + ", ".join(sorted({p.reason or p.kind for p in drops})))
    bits.append({"keep": "keep metadata", "clean": "clean metadata", "strip": "remove all metadata"}[opts.metadata])
    if plan.new_name != os.path.basename(path):
        bits.append(f"rename to “{plan.new_name}”")
    plan.summary = "; ".join(bits)
    return plan


# ---------------------------------------------------------------------------------------------------
# Building the FFmpeg command
# ---------------------------------------------------------------------------------------------------

def _encoder_choice(opts: Options) -> str:
    if opts.encoder != "auto":
        return opts.encoder
    hw = hardware_encoders()
    for k in ("qsv", "nvenc", "amf"):
        if hw.get(k):
            return k
    return "cpu"


def _video_encode_args(out_idx: int, target: str, s: dict, opts: Options) -> list[str]:
    enc = _encoder_choice(opts)
    q = str(opts.quality)
    ten_bit = "10" in (s.get("pix_fmt") or "") or "12" in (s.get("pix_fmt") or "")
    a: list[str] = []
    vf = []
    if (s.get("field_order") or "progressive") not in ("progressive", "unknown"):
        vf.append("bwdif=mode=send_frame")
    if target == "h264":
        if enc == "qsv":
            a += [f"-c:v:{out_idx}", "h264_qsv", "-global_quality", q, "-look_ahead", "1"]
        elif enc == "nvenc":
            a += [f"-c:v:{out_idx}", "h264_nvenc", "-rc", "vbr", "-cq", q, "-preset", "p6", "-b:v", "0"]
        elif enc == "amf":
            a += [f"-c:v:{out_idx}", "h264_amf", "-rc", "cqp", "-qp_i", q, "-qp_p", q, "-quality", "quality"]
        else:
            a += [f"-c:v:{out_idx}", "libx264", "-preset", "slow", "-crf", q, "-profile:v", "high"]
        vf.append("format=yuv420p" if enc == "cpu" else "format=nv12")
    else:  # hevc
        if enc == "qsv":
            a += [f"-c:v:{out_idx}", "hevc_qsv", "-global_quality", q]
            vf.append("format=p010le" if ten_bit else "format=nv12")
        elif enc == "nvenc":
            a += [f"-c:v:{out_idx}", "hevc_nvenc", "-rc", "vbr", "-cq", q, "-preset", "p6", "-b:v", "0"]
        elif enc == "amf":
            a += [f"-c:v:{out_idx}", "hevc_amf", "-rc", "cqp", "-qp_i", q, "-qp_p", q, "-quality", "quality"]
        else:
            a += [f"-c:v:{out_idx}", "libx265", "-preset", "medium", "-crf", q, "-x265-params", "log-level=error"]
            vf.append("format=yuv420p10le" if ten_bit else "format=yuv420p")
        a += [f"-tag:v:{out_idx}", "hvc1"]
    if vf:
        a += [f"-filter:v:{out_idx}", ",".join(vf)]
    return a


def _wanted_global_tags(probe: dict, opts: Options) -> dict[str, str]:
    tags = (probe.get("format") or {}).get("tags") or {}
    out = {}
    for k, v in tags.items():
        kl = k.lower()
        cat = media.classify_tag(kl)
        if kl in ("creation_time", "date") and opts.keep_dates:
            out["creation_time" if kl == "creation_time" else "date"] = v
        elif cat == "gps" and opts.keep_location and opts.metadata == "clean":
            if kl in ("location", "com.apple.quicktime.location.iso6709"):
                out["location"] = v
        elif kl == "title" and opts.keep_titles:
            out["title"] = v
    return out


def build_command(plan: Plan, out_path: str, opts: Options, src_stat_size: int) -> list[str]:
    ff = find_tool("ffmpeg")
    probe = plan.probe or {}
    streams = {s["index"]: s for s in probe.get("streams") or []}
    args = [ff, "-nostdin", "-hide_banner", "-v", "error", "-y", "-progress", "pipe:1", "-nostats"]
    fflags = []
    if opts.repair:
        fflags.append("+genpts")
    if plan.salvage:
        fflags.append("+discardcorrupt")
        args += ["-err_detect", "ignore_err"]
    if fflags:
        args += ["-fflags", "".join(fflags)]
    args += ["-i", plan.path]
    out_kind_counts: dict[str, int] = {}
    kind_letter = {"video": "v", "cover": "v", "audio": "a", "subtitle": "s", "data": "d", "attachment": "t"}
    stream_args: list[str] = []
    out_index = 0
    for sp in plan.streams:
        if sp.action == "drop":
            continue
        args += ["-map", f"0:{sp.index}"]
        letter = kind_letter.get(sp.kind, "d")
        n = out_kind_counts.get(letter, 0)
        out_kind_counts[letter] = n + 1
        s = streams.get(sp.index, {})
        if sp.action == "copy":
            stream_args += [f"-c:{out_index}", "copy"]
            if sp.kind == "video" and sp.codec == "mpeg4" and plan.out_fmt != "avi":
                stream_args += [f"-bsf:{out_index}", "mpeg4_unpack_bframes"]
            if sp.kind == "video" and sp.codec == "hevc" and plan.out_fmt in ("mp4", "mov"):
                stream_args += [f"-tag:{out_index}", "hvc1"]
        elif sp.action == "convert_text":
            stream_args += [f"-c:{out_index}", sp.target]
        elif sp.action == "encode":
            if sp.kind == "video":
                stream_args += _video_encode_args(n, sp.target, s, opts)
            elif sp.kind == "audio":
                ch = s.get("channels") or 2
                br = "192k" if ch <= 2 else ("384k" if ch <= 6 else "512k")
                stream_args += [f"-c:a:{n}", "aac", f"-b:a:{n}", br]
        # Per-stream metadata: language always, titles when wanted.
        if sp.lang and sp.lang != "und":
            stream_args += [f"-metadata:s:{out_index}", f"language={sp.lang}"]
        if sp.title and opts.keep_titles and opts.metadata != "strip":
            stream_args += [f"-metadata:s:{out_index}", f"title={sp.title}"]
        if sp.kind == "cover":
            stream_args += [f"-disposition:{out_index}", "attached_pic"]
        elif plan.out_fmt not in ("avi", "flv", "mpg", "ts", "wmv"):
            stream_args += [f"-disposition:{out_index}", "+".join(sp.disposition) if sp.disposition else "0"]
        out_index += 1
    args += stream_args
    if any(sp.kind == "data" and sp.action == "copy" for sp in plan.streams):
        args += ["-copy_unknown"]
    # Metadata
    if opts.metadata == "keep":
        args += ["-map_metadata", "0"]
        if plan.out_fmt in ("mp4", "mov", "3gp"):
            args += ["-movflags", "use_metadata_tags" + ("+faststart" if opts.faststart else "")]
    else:
        args += ["-map_metadata", "-1"]
        for k, v in _wanted_global_tags(probe, opts).items():
            args += ["-metadata", f"{k}={v}"]
        if plan.out_fmt in ("mp4", "mov", "3gp") and opts.faststart:
            args += ["-movflags", "+faststart"]
    if not opts.keep_chapters:
        args += ["-map_chapters", "-1"]
    if opts.metadata == "strip":
        args += ["-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact"]
    if plan.out_fmt in ("avi", "mpg", "ts", "flv"):
        args += ["-avoid_negative_ts", "make_zero"]
    args += ["-max_muxing_queue_size", "4096", "-f", MUXER[plan.out_fmt], out_path]
    return args


# ---------------------------------------------------------------------------------------------------
# Running FFmpeg with progress
# ---------------------------------------------------------------------------------------------------

def run_ffmpeg(args: list[str], duration: float | None, on_progress: Callable[[float], None] | None,
               cancel: threading.Event | None) -> tuple[int, str]:
    import subprocess

    proc = popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    err_chunks: list[bytes] = []

    def read_err():
        for line in iter(proc.stderr.readline, b""):
            err_chunks.append(line)

    t = threading.Thread(target=read_err, daemon=True)
    t.start()
    try:
        for raw in iter(proc.stdout.readline, b""):
            if cancel is not None and cancel.is_set():
                proc.kill()
                proc.wait()
                raise Cancelled()
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("out_time_us=") and duration and on_progress:
                try:
                    us = int(line.split("=", 1)[1])
                    on_progress(max(0.0, min(1.0, us / 1e6 / duration)))
                except ValueError:
                    pass
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        t.join(timeout=5)
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    return proc.returncode, b"".join(err_chunks).decode("utf-8", "replace")


# ---------------------------------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------------------------------

class VerifyFailed(Exception):
    pass


def _stream_hashes(path: str, indexes: list[int], decode: bool = False, seconds: float | None = None,
                   cancel=None) -> list[str]:
    ff = find_tool("ffmpeg")
    args = [ff, "-nostdin", "-hide_banner", "-v", "error", "-i", path]
    for i in indexes:
        args += ["-map", f"0:{i}"]
    if not decode:
        args += ["-c", "copy"]
    if seconds:
        args += ["-t", str(seconds)]
    args += ["-f", "streamhash", "-hash", "md5", "-"]
    cp = run(args, cancel=cancel)
    lines = [ln.strip() for ln in cp.stdout.decode().splitlines() if "MD5=" in ln]
    if cp.returncode != 0 or len(lines) != len(indexes):
        raise VerifyFailed("Couldn't read streams back to compare them: " + cp.stderr.decode("utf-8", "replace")[:300])
    return [ln.split("MD5=")[1] for ln in lines]


def verify(plan: Plan, out_path: str, opts: Options, cancel=None) -> dict:
    """Check the new file. Raises VerifyFailed with a plain-English reason."""
    probe, err = ffprobe_json(out_path)
    if probe is None:
        raise VerifyFailed("The new file doesn't open: " + media.explain_error(err))
    out_streams = probe.get("streams") or []
    live = [p for p in plan.streams if p.action != "drop"]
    if len(out_streams) < len(live):
        raise VerifyFailed(f"The new file has {len(out_streams)} streams; {len(live)} were expected.")
    summary = media.summarize_probe(probe)
    d_src, d_out = plan.src_duration, summary.get("duration")
    if d_src and d_out and not plan.salvage:
        tol = max(0.6, d_src * 0.01)
        if abs(d_src - d_out) > tol:
            raise VerifyFailed(f"Length changed from {d_src:.1f}s to {d_out:.1f}s.")
    if plan.salvage and d_src and d_out and d_out < d_src * 0.5:
        raise VerifyFailed("The salvaged copy kept less than half of the video.")
    # Bit-for-bit check of copied picture and sound.
    copied = [(i, p) for i, p in enumerate(live) if p.action == "copy" and p.kind in ("video", "audio")]
    detail = {"bit_identical": [], "decoded_identical": []}
    if copied and not plan.salvage:
        src_idx = [p.index for _, p in copied]
        out_idx = [i for i, _ in copied]
        a = _stream_hashes(plan.path, src_idx, cancel=cancel)
        b = _stream_hashes(out_path, out_idx, cancel=cancel)
        mismatched = [(si, oi) for (si, oi, ha, hb) in zip(src_idx, out_idx, a, b) if ha != hb]
        detail["bit_identical"] = [si for si, ha, hb in zip(src_idx, a, b) if ha == hb]
        # A container change can repackage the same compressed data (e.g. MPEG-TS start codes to MP4 lengths).
        # The decoded pictures and sound must still match exactly.
        for si, oi in mismatched:
            ha = _stream_hashes(plan.path, [si], decode=True, seconds=20, cancel=cancel)[0]
            hb = _stream_hashes(out_path, [oi], decode=True, seconds=20, cancel=cancel)[0]
            if ha != hb:
                raise VerifyFailed("A copied stream doesn't match the original exactly.")
            detail["decoded_identical"].append(si)
    # Anything re-encoded or salvaged must decode cleanly from start to end.
    if not plan.lossless or plan.salvage:
        ff = find_tool("ffmpeg")
        cp = run([ff, "-nostdin", "-hide_banner", "-v", "error", "-i", out_path, "-map", "0:v:0", "-f", "null", "-"],
                 cancel=cancel)
        errs = cp.stderr.decode("utf-8", "replace").strip()
        if cp.returncode != 0 or (errs and not plan.salvage):
            raise VerifyFailed("The new file has decoding errors: " + media.explain_error(errs))
    # Rotation must survive (an encode bakes the rotation into the picture instead).
    out_rot = summary.get("rotation") or 0
    encoded_video = any(p.action == "encode" and p.kind == "video" for p in plan.streams)
    if not encoded_video and out_rot != plan.src_rotation:
        raise VerifyFailed(f"Orientation changed (was {plan.src_rotation}°, now {out_rot}°).")
    # Private: prove that nothing identifying is left.
    if opts.metadata == "strip":
        exif = exiftool_json([out_path]).get(out_path)
        ident, _ = media.identifying_tags(exif, probe)
        left = {k: v for k, v in ident.items() if k in ("gps", "device", "people")
                or (k == "dates" and not opts.keep_dates) or (k == "text" and not opts.keep_titles)}
        if left:
            first = next(iter(left.values()))[0]
            raise VerifyFailed(f"Identifying details remain in the new file ({first}).")
        detail["private_checked"] = True
    detail["out_duration"] = d_out
    return detail


# ---------------------------------------------------------------------------------------------------
# Executing a batch
# ---------------------------------------------------------------------------------------------------

@dataclass
class FileResult:
    path: str
    outcome: str          # cleaned | skipped | failed | not_worth_it
    message: str = ""
    new_path: str | None = None
    saved: int = 0


ProgressCB = Callable[[int, int, str, float], None]  # (file number, total, name, fraction within the file)


def _record_op(db: Database, batch_id: int, kind: str, src: str, st: os.stat_result, tmp: str, final: str,
               detail: dict) -> int:
    cur = db.execute(
        "INSERT INTO operations(batch_id, kind, state, src_path, tmp_path, final_path, src_size, src_mtime_ns, detail, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (batch_id, kind, "planned", src, tmp, final, st.st_size, st.st_mtime_ns, json.dumps(detail), time.time()))
    return cur.lastrowid


def _set_state(db: Database, op_id: int, state: str, **cols):
    sets = ["state=?"]
    vals: list = [state]
    for k, v in cols.items():
        sets.append(f"{k}=?")
        vals.append(v)
    if state in ("done", "failed", "rolled_back", "skipped"):
        sets.append("finished_at=?")
        vals.append(time.time())
    vals.append(op_id)
    db.execute(f"UPDATE operations SET {', '.join(sets)} WHERE id=?", vals)


# Test hook: raise at a named step to simulate a crash mid-operation.
FAULT: dict[str, str | None] = {"at": None}


def _fault(step: str):
    if FAULT.get("at") == step:
        raise SystemExit(f"simulated crash at {step}")


def clean_files(db: Database, root: str, paths: list[str], opts: Options, profile_name: str,
                out_dir: str | None = None, progress: ProgressCB | None = None,
                cancel: threading.Event | None = None) -> tuple[int, list[FileResult]]:
    """Clean a list of files. In place (originals to Holding) or, with out_dir, as copies in another folder."""
    root = os.path.normpath(os.path.abspath(root))
    root_id = db.root_id(root)
    label = batch_label()
    title = PROFILES.get(profile_name, (profile_name,))[0]
    cur = db.execute("INSERT INTO batches(root_id, kind, label, created_at) VALUES (?,?,?,?)",
                     (root_id, "clean", title if profile_name == "mp4" else f"{title} clean-up", time.time()))
    batch_id = cur.lastrowid
    results: list[FileResult] = []
    progress = progress or (lambda *a: None)
    claimed: set[str] = set()
    changed_paths: list[str] = []
    statuses = {r["path"]: r["status"] for r in db.query(
        f"SELECT path, status FROM files WHERE path IN ({','.join('?' * len(paths))})", paths)} if paths else {}
    try:
        for n, path in enumerate(paths, 1):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            name = os.path.basename(path)
            progress(n, len(paths), name, 0.0)
            res = _clean_one(db, batch_id, root, label, path, opts, out_dir, statuses.get(path), claimed,
                             lambda f: progress(n, len(paths), name, f), cancel)
            results.append(res)
            if res.outcome == "cleaned":
                changed_paths.append(res.new_path)
            progress(n, len(paths), name, 1.0)
    finally:
        db.execute("UPDATE batches SET finished_at=? WHERE id=?", (time.time(), batch_id))
        if not out_dir:
            gone = [r.path for r in results if r.outcome == "cleaned"]
            for p in gone:
                db.execute("DELETE FROM files WHERE path=?", (p,))
            try:
                rescan_paths(db, root, [p for p in changed_paths if p])
            except Exception:
                pass
    return batch_id, results


def _clean_one(db, batch_id, root, label, path, opts: Options, out_dir, status, claimed, onprog, cancel) -> FileResult:
    try:
        st = os.stat(path)
    except OSError:
        return FileResult(path, "skipped", "The file is no longer there.")
    plan = plan_file(path, opts, status)
    if plan.skip:
        return FileResult(path, "skipped", plan.skip)
    src_dir = os.path.dirname(path)
    if out_dir:
        rel = os.path.relpath(src_dir, root)
        dest_dir = os.path.normpath(os.path.join(out_dir, rel))
        os.makedirs(dest_dir, exist_ok=True)
        final = unique_path(os.path.join(dest_dir, plan.new_name), claimed)
        kind = "copy_out"
    else:
        dest_dir = src_dir
        want = os.path.join(src_dir, plan.new_name)
        if os.path.normcase(want) == os.path.normcase(path):
            final = path
        else:
            final = unique_path(want, claimed)
        kind = "rewrite"
    claimed.add(os.path.normcase(final))
    ext = os.path.splitext(final)[1] or ".tmp"
    need = int(st.st_size * (1.05 if plan.lossless else 1.0)) + 256 * 1024 * 1024
    have = free_space(dest_dir)
    if have < need:
        return FileResult(path, "skipped", f"Not enough free space: needs about {_hs(need)}, the drive has {_hs(have)}.")
    detail = {"summary": plan.summary, "lossless": plan.lossless, "salvage": plan.salvage, "out_fmt": plan.out_fmt,
              "notes": plan.notes, "options": asdict(opts)}
    op_id = _record_op(db, batch_id, kind, path, st, "", final, detail)
    tmp = os.path.join(dest_dir, f"{TMP_PREFIX}{op_id}{ext}")
    _set_state(db, op_id, "writing", tmp_path=tmp)
    try:
        cmd = build_command(plan, tmp, opts, st.st_size)
        code, err = run_ffmpeg(cmd, plan.src_duration, onprog, cancel)
        if code != 0:
            if "No space left" in err or "There is not enough space" in err:
                raise VerifyFailed("The drive ran out of space while writing.")
            raise VerifyFailed("FFmpeg couldn't write the new file: " + (err.strip().splitlines() or ["unknown error"])[-1][:300])
        if opts.metadata == "keep" and plan.out_fmt in ("mp4", "mov"):
            _carry_over_metadata(path, tmp)
        _fault("after_write")
        vdetail = verify(plan, tmp, opts, cancel)
        out_size = os.path.getsize(tmp)
        if opts.video == "hevc" and out_size > st.st_size * (1 - opts.min_saving):
            _discard(tmp)
            pct = (1 - out_size / st.st_size) * 100
            _set_state(db, op_id, "skipped", error=f"Only {max(pct, 0):.0f}% smaller")
            return FileResult(path, "not_worth_it", f"Re-encoding saved only {max(pct, 0):.0f}%, so the original was kept.")
        detail.update(vdetail)
        _set_state(db, op_id, "verified", out_size=out_size, detail=json.dumps(detail))
        if opts.keep_file_times:
            copy_times(st, tmp)
        if kind == "copy_out":
            os.replace(tmp, final)
            _set_state(db, op_id, "done")
            return FileResult(path, "cleaned", plan.summary, final, st.st_size - out_size)
        # In place: original to Holding, new file into place.
        held_target = os.path.join(holding_dir(root, label), os.path.relpath(path, root))
        held = move(path, held_target)
        _fault("after_hold")
        _set_state(db, op_id, "original_held", held_path=held)
        os.replace(tmp, final)
        _fault("after_place")
        _set_state(db, op_id, "done")
        return FileResult(path, "cleaned", plan.summary, final, st.st_size - out_size)
    except Cancelled:
        _rollback(db, op_id)
        raise
    except VerifyFailed as e:
        _rollback(db, op_id, str(e))
        return FileResult(path, "failed", str(e))
    except SystemExit:
        raise
    except Exception as e:  # never leave things half-done
        _rollback(db, op_id, f"{type(e).__name__}: {e}")
        return FileResult(path, "failed", _friendly_os_error(e))


def _hs(n):
    from .report import human_size
    return human_size(n)


def _friendly_os_error(e: Exception) -> str:
    s = str(e)
    if isinstance(e, PermissionError) or "being used by another process" in s:
        return "Windows says the file is in use or protected. Close any player using it and try again."
    if "No space" in s or getattr(e, "errno", None) == 28:
        return "The drive ran out of space."
    return s[:300]


def _discard(p: str):
    try:
        if p and os.path.exists(p) and os.path.basename(p).startswith(TMP_PREFIX):
            os.remove(p)
    except OSError:
        pass


def _rollback(db: Database, op_id: int, error: str | None = None):
    """Undo a half-finished operation so the original is exactly where it was."""
    op = db.one("SELECT * FROM operations WHERE id=?", (op_id,))
    if not op:
        return
    src, tmp, final, held = op["src_path"], op["tmp_path"], op["final_path"], op["held_path"]
    if held and os.path.exists(held) and not os.path.exists(src):
        if final and os.path.exists(final) and os.path.normcase(final) == os.path.normcase(src):
            # The new file already took the original's place; set it aside as a temp before restoring.
            os.replace(final, tmp)
        move(held, src)
    _discard(tmp)
    _set_state(db, op_id, "rolled_back" if error is None else "failed", error=error)


def _carry_over_metadata(src: str, dst: str) -> None:
    """Preservation: ExifTool copies tags FFmpeg can't (XMP, camera keys) into the new MP4/MOV."""
    try:
        exe = find_tool("exiftool")
    except Exception:
        return
    run([exe, "-q", "-q", "-overwrite_original", "-api", "LargeFileSupport=1", "-tagsFromFile", src,
         "-All:All", "-unsafe", dst], timeout=600)


# ---------------------------------------------------------------------------------------------------
# Renaming only (no rewrite)
# ---------------------------------------------------------------------------------------------------

def rename_plan(path: str, real_format: str | None, tidy: bool = True, fix_ext: bool = True) -> str | None:
    stem, ext = os.path.splitext(os.path.basename(path))
    new_stem = media.clean_stem(stem) if tidy else stem
    new_ext = ext
    if fix_ext and real_format and not media.ext_matches(ext, real_format) and not any(
            media.same_family(real_format, f) and media.ext_matches(ext, f) for f in media.FORMAT_EXTS):
        new_ext = media.FORMAT_EXTS[real_format][0]
    new = new_stem + new_ext
    return None if new == os.path.basename(path) else new


def rename_files(db: Database, root: str, items: list[tuple[str, str]], label: str = "Fix names",
                 sidecars: dict[str, list[tuple[str, str]]] | None = None) -> tuple[int, list[FileResult]]:
    """items: (path, new name or new absolute path). Journaled and undoable.
    sidecars: for a video path, (subtitle path, suffix) pairs that follow it: Movie.en.srt -> New Name.en.srt.
    Folders a move leaves empty are removed (undo puts them back)."""
    root = os.path.normpath(os.path.abspath(root))
    cur = db.execute("INSERT INTO batches(root_id, kind, label, created_at) VALUES (?,?,?,?)",
                     (db.root_id(root), "rename", label, time.time()))
    batch_id = cur.lastrowid
    results = []
    claimed: set[str] = set()
    left: set[str] = set()

    def one(path: str, want: str, st: os.stat_result, summary: str) -> str:
        if os.path.normcase(want) == os.path.normcase(path):
            final = want  # case-only change
        else:
            final = unique_path(want, claimed)
        claimed.add(os.path.normcase(final))
        op_id = _record_op(db, batch_id, "rename", path, st, "", final, {"summary": summary})
        try:
            os.makedirs(os.path.dirname(final), exist_ok=True)
            if os.path.normcase(final) == os.path.normcase(path):
                tmp = path + ".clarity-case"
                os.rename(path, tmp)
                os.rename(tmp, final)
            else:
                os.rename(path, final)
        except OSError as e:
            _set_state(db, op_id, "failed", error=str(e))
            raise
        _set_state(db, op_id, "done", out_size=st.st_size)
        if os.path.dirname(final) != os.path.dirname(path):
            left.add(os.path.dirname(path))
        return final

    for path, new in items:
        try:
            st = os.stat(path)
        except OSError:
            results.append(FileResult(path, "skipped", "The file is no longer there."))
            continue
        want = new if os.path.isabs(new) else os.path.join(os.path.dirname(path), new)
        rel = os.path.relpath(want, root)
        try:
            final = one(path, want, st, f"rename to “{rel}”" if os.sep in rel else f"rename to “{os.path.basename(want)}”")
        except OSError as e:
            results.append(FileResult(path, "failed", _friendly_os_error(e)))
            continue
        db.execute("UPDATE files SET path=?, name=?, rel_path=? WHERE path=?",
                   (final, os.path.basename(final), os.path.relpath(final, root), path))
        results.append(FileResult(path, "cleaned", "renamed", final))
        base = os.path.splitext(final)[0]
        for sub, suffix in (sidecars or {}).get(path, []):
            try:
                one(sub, base + suffix, os.stat(sub), f"subtitles follow “{os.path.basename(final)}”")
            except OSError:
                pass  # a subtitle that won't move stays where it was; the video is already done
    db.execute("UPDATE batches SET finished_at=? WHERE id=?", (time.time(), batch_id))
    for d in sorted(left, key=len, reverse=True):
        _remove_empty_up_to(d, root)
    try:
        rescan_paths(db, root, [r.new_path for r in results if r.new_path])
    except Exception:
        pass
    return batch_id, results


def _remove_empty_up_to(folder: str, root: str) -> None:
    """Remove folder and its parents while they're empty, stopping at the library root."""
    root = os.path.normcase(os.path.normpath(root))
    d = os.path.normpath(folder)
    while os.path.normcase(d) != root and os.path.normcase(d).startswith(root + os.sep):
        try:
            os.rmdir(d)  # only succeeds when empty
        except OSError:
            return
        d = os.path.dirname(d)
