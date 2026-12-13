"""Understanding a single video file: real format, technical details, metadata and problems."""
from __future__ import annotations

import os
import re
import struct
from dataclasses import dataclass, field

VIDEO_EXTS = {
    ".mp4", ".m4v", ".mov", ".qt", ".3gp", ".3g2", ".mkv", ".webm", ".avi", ".wmv", ".asf", ".flv", ".f4v",
    ".ts", ".m2ts", ".mts", ".mpg", ".mpeg", ".vob", ".m2v", ".ogv", ".divx", ".xvid", ".rm", ".rmvb", ".dv",
    ".mxf", ".mod", ".tod",
}

# Canonical container -> extensions that are correct for it, first one preferred.
FORMAT_EXTS = {
    "mp4": [".mp4", ".m4v", ".mov", ".3gp", ".3g2"],
    "mov": [".mov", ".qt", ".mp4", ".m4v"],
    "3gp": [".3gp", ".3g2", ".mp4"],
    "mkv": [".mkv"],
    "webm": [".webm", ".mkv"],
    "avi": [".avi", ".divx", ".xvid"],
    "wmv": [".wmv", ".asf"],
    "flv": [".flv", ".f4v"],
    "ts": [".ts", ".m2ts", ".mts"],
    "mpg": [".mpg", ".mpeg", ".vob", ".m2v", ".mod", ".tod"],
    "ogv": [".ogv", ".ogg"],
    "rm": [".rm", ".rmvb"],
    "dv": [".dv"],
    "mxf": [".mxf"],
}

FORMAT_LABEL = {
    "mp4": "MP4", "mov": "QuickTime", "3gp": "3GP", "mkv": "Matroska", "webm": "WebM", "avi": "AVI", "wmv": "Windows Media",
    "flv": "Flash Video", "ts": "MPEG-TS", "mpg": "MPEG", "ogv": "Ogg", "rm": "RealMedia", "dv": "DV", "mxf": "MXF",
}

NON_VIDEO_SIGNATURES = [
    (b"\xff\xd8\xff", "JPEG image"), (b"\x89PNG", "PNG image"), (b"GIF8", "GIF image"), (b"%PDF", "PDF document"),
    (b"PK\x03\x04", "ZIP archive"), (b"ID3", "MP3 audio"), (b"fLaC", "FLAC audio"), (b"Rar!", "RAR archive"),
]

LEGACY_FORMATS = {"avi", "wmv", "flv", "mpg", "rm", "3gp", "ogv", "dv"}
LEGACY_VCODECS = {"mpeg1video", "mpeg2video", "mpeg4", "msmpeg4v1", "msmpeg4v2", "msmpeg4v3", "wmv1", "wmv2", "wmv3", "vc1",
                  "flv1", "vp6", "vp6f", "vp6a", "h263", "theora", "rv10", "rv20", "rv30", "rv40", "cinepak", "indeo3",
                  "indeo4", "indeo5", "svq1", "svq3", "mjpeg", "dvvideo"}
MODERN_VCODECS = {"h264", "hevc", "av1", "vp9", "vp8"}


def sniff(path: str) -> tuple[str | None, str | None]:
    """Identify a file by its first bytes. Returns (video format or None, description of non-video or None)."""
    try:
        with open(path, "rb") as f:
            head = f.read(1024)
    except OSError:
        return None, None
    if len(head) < 12:
        return None, "Empty or nearly empty file" if len(head) == 0 else None
    box = head[4:8]
    if box == b"ftyp":
        brand = head[8:12]
        if brand == b"qt  ":
            return "mov", None
        if brand.startswith(b"3g"):
            return "3gp", None
        return "mp4", None
    if box in (b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot"):
        return "mov", None
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return ("webm" if b"webm" in head[:64] else "mkv"), None
    if head[:4] == b"RIFF" and head[8:12] == b"AVI ":
        return "avi", None
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return None, "WAV audio"
    if head[:8] == b"\x30\x26\xb2\x75\x8e\x66\xcf\x11":
        return "wmv", None
    if head[:3] == b"FLV":
        return "flv", None
    if head[:4] == b"OggS":
        return "ogv", None
    if head[:4] == b".RMF":
        return "rm", None
    if head[:4] == b"\x00\x00\x01\xba" or head[:4] == b"\x00\x00\x01\xb3":
        return "mpg", None
    if len(head) >= 377 and head[0] == 0x47 and head[188] == 0x47 and head[376] == 0x47:
        return "ts", None
    if len(head) >= 389 and head[4] == 0x47 and head[196] == 0x47 and head[388] == 0x47:
        return "ts", None
    if head[:4] == b"\x06\x0e\x2b\x34":
        return "mxf", None
    for sig, desc in NON_VIDEO_SIGNATURES:
        if head.startswith(sig):
            return None, desc
    sample = head[:512]
    if sample and sum(32 <= c < 127 or c in (9, 10, 13) for c in sample) / len(sample) > 0.95:
        return None, "text file"
    return None, None


def format_from_probe(format_name: str, sniffed: str | None) -> str | None:
    fn = (format_name or "").lower()
    if "mp4" in fn or "mov" in fn:
        return sniffed if sniffed in ("mp4", "mov", "3gp") else "mp4"
    if "matroska" in fn or "webm" in fn:
        return sniffed if sniffed in ("mkv", "webm") else "mkv"
    mapping = {"avi": "avi", "asf": "wmv", "flv": "flv", "mpegts": "ts", "mpeg": "mpg", "mpegvideo": "mpg", "ogg": "ogv",
               "rm": "rm", "dv": "dv", "mxf": "mxf"}
    for k, v in mapping.items():
        if fn.split(",")[0] == k:
            return v
    return sniffed


def same_family(a: str, b: str) -> bool:
    iso = {"mp4", "mov", "3gp"}
    mk = {"mkv", "webm"}
    return a == b or (a in iso and b in iso) or (a in mk and b in mk)


def ext_matches(ext: str, fmt: str) -> bool:
    return ext.lower() in FORMAT_EXTS.get(fmt, [])


def mp4_truncated(path: str) -> bool:
    """True when an MP4/MOV's top-level boxes claim more bytes than the file holds (a cut-off copy)."""
    try:
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            pos = 0
            for _ in range(256):
                if pos >= size:
                    return False
                f.seek(pos)
                hdr = f.read(16)
                if len(hdr) < 8:
                    return True
                n, _typ = struct.unpack(">I4s", hdr[:8])
                if n == 1:
                    if len(hdr) < 16:
                        return True
                    n = struct.unpack(">Q", hdr[8:16])[0]
                elif n == 0:
                    return False
                if n < 8:
                    return False
                if pos + n > size:
                    return True
                pos += n
    except OSError:
        return False
    return False


def mp4_faststart(path: str) -> int | None:
    """For MP4/MOV: 1 if the index (moov) comes before the media data, 0 if after, None if unknown."""
    try:
        with open(path, "rb") as f:
            size = os.fstat(f.fileno()).st_size
            pos = 0
            for _ in range(64):
                if pos + 8 > size:
                    return None
                f.seek(pos)
                hdr = f.read(16)
                if len(hdr) < 8:
                    return None
                n, typ = struct.unpack(">I4s", hdr[:8])
                if n == 1 and len(hdr) >= 16:
                    n = struct.unpack(">Q", hdr[8:16])[0]
                elif n == 0:
                    n = size - pos
                if typ == b"moov":
                    return 1
                if typ == b"mdat":
                    return 0
                if n < 8:
                    return None
                pos += n
    except OSError:
        return None
    return None


def _ratio(s: str | None) -> float | None:
    if not s or s in ("0/0",):
        return None
    try:
        if "/" in s:
            a, b = s.split("/")
            return float(a) / float(b) if float(b) else None
        return float(s)
    except ValueError:
        return None


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _float(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def stream_kind(s: dict) -> str:
    t = s.get("codec_type")
    if t == "video" and (s.get("disposition") or {}).get("attached_pic"):
        return "cover"
    return t or "unknown"


def summarize_probe(probe: dict) -> dict:
    """Turn ffprobe JSON into the flat record Clarity stores."""
    fmt = probe.get("format", {}) or {}
    streams = probe.get("streams", []) or []
    rec: dict = {
        "format_long": fmt.get("format_long_name"),
        "format_name": fmt.get("format_name"),
        "duration": _float(fmt.get("duration")),
        "bitrate": _int(fmt.get("bit_rate")),
    }
    compact = []
    video = None
    audios, subs, datas, attach = [], [], [], []
    for s in streams:
        kind = stream_kind(s)
        tags = {k.lower(): v for k, v in (s.get("tags") or {}).items()}
        item = {"index": s.get("index"), "kind": kind, "codec": s.get("codec_name") or s.get("codec_tag_string"),
                "lang": tags.get("language"), "title": tags.get("title"), "handler": tags.get("handler_name"),
                "default": bool((s.get("disposition") or {}).get("default")), "tag": s.get("codec_tag_string")}
        if kind == "video":
            item.update(width=s.get("width"), height=s.get("height"))
            if video is None:
                video = s
        elif kind == "audio":
            item.update(channels=s.get("channels"), layout=s.get("channel_layout"), bitrate=_int(s.get("bit_rate")),
                        sample_rate=_int(s.get("sample_rate")))
            audios.append(s)
        elif kind == "subtitle":
            subs.append(s)
        elif kind == "data":
            datas.append(s)
        elif kind in ("attachment", "cover"):
            attach.append(s)
        compact.append(item)
    rec["streams"] = compact
    if video is not None:
        v = video
        rec["vcodec"] = v.get("codec_name")
        rec["vprofile"] = v.get("profile")
        rec["width"] = v.get("width")
        rec["height"] = v.get("height")
        rec["pix_fmt"] = v.get("pix_fmt")
        bd = _int(v.get("bits_per_raw_sample"))
        if bd is None and v.get("pix_fmt"):
            m = re.search(r"p(\d\d)", v["pix_fmt"])
            bd = int(m.group(1)) if m else 8
        rec["bit_depth"] = bd
        fps = _ratio(v.get("avg_frame_rate")) or _ratio(v.get("r_frame_rate"))
        rec["fps"] = round(fps, 3) if fps and fps < 1000 else None
        rec["vbitrate"] = _int(v.get("bit_rate"))
        rot = 0
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                rot = _int(sd.get("rotation")) or 0
        if not rot:
            rot = _int((v.get("tags") or {}).get("rotate")) or 0
        rec["rotation"] = (-rot) % 360 if rot else 0
        hdr = ""
        trc = (v.get("color_transfer") or "").lower()
        if trc == "smpte2084":
            hdr = "HDR10"
        elif trc == "arib-std-b67":
            hdr = "HLG"
        for sd in v.get("side_data_list", []) or []:
            if "DOVI" in (sd.get("side_data_type") or "") or "Dolby Vision" in (sd.get("side_data_type") or ""):
                hdr = "Dolby Vision"
        rec["hdr"] = hdr
    rec["audio_count"] = len(audios)
    rec["sub_count"] = len(subs)
    rec["data_count"] = len(datas)
    rec["attach_count"] = len(attach)
    rec["acodecs"] = ",".join(a.get("codec_name") or "?" for a in audios)
    rec["alangs"] = ",".join(((a.get("tags") or {}).get("language") or "") for a in audios)
    rec["achannels"] = ",".join(str(a.get("channels") or "") for a in audios)
    if not rec.get("vbitrate") and rec.get("bitrate"):
        abr = sum(_int(a.get("bit_rate")) or 128000 for a in audios)
        rec["vbitrate"] = max(rec["bitrate"] - abr, 0) or None
    ftags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    rec["creation_time"] = ftags.get("creation_time") or ftags.get("com.apple.quicktime.creationdate") or ftags.get("date")
    rec["chapters"] = len(probe.get("chapters", []) or [])
    return rec


# ---- metadata classification ---------------------------------------------------------------------

SKIP_GROUPS = {"System", "File", "ExifTool", "Composite", "SourceFile"}

# Technical tags that are never identifying (lowercase names, group stripped).
BENIGN = {
    "majorbrand", "minorversion", "compatiblebrands", "handlertype", "handlerdescription", "handlervendorid",
    "encoder", "encodedby", "language", "duration", "timescale", "imagewidth", "imageheight", "compressorid",
    "compressorname", "bitdepth", "videoframerate", "audioformat", "audiochannels", "audiobitspersample",
    "audiosamplerate", "matrixstructure", "previewtime", "previewduration", "posterime", "selectiontime",
    "selectionduration", "currenttime", "nexttrackid", "trackid", "trackduration", "tracklayer", "trackvolume",
    "graphicsmode", "opcolor", "xresolution", "yresolution", "mediatimescale", "mediaduration", "medialanguagecode",
    "balance", "mediadataoffset", "mediadatasize", "movieheaderversion", "preferredrate", "preferredvolume",
    "posterTime".lower(), "avgbitrate", "rotation", "sourceimagewidth", "sourceimageheight", "docType".lower(),
    "doctypeversion", "doctypereadversion", "ebmlversion", "ebmlreadversion", "ebmlmaxidlength", "ebmlmaxsizelength",
    "timecodescale", "muxingapp", "writingapp", "codecid", "videoscantype", "displayunit", "trackType".lower(),
    "trackNumber".lower(), "trackuid", "tracklanguage", "trackdefault", "codecname", "defaultduration",
    "framerate", "maxdatarate", "streamcount", "streamtype", "streamnumber", "videocodec", "audiocodec",
    "videocodecname", "audiocodecname", "frameCount".lower(), "framewidth", "frameheight", "planes", "bitcount",
    "numcolors", "numimportantcolors", "compression", "imagelength", "pixelsperMeterX".lower(), "pixelspermetery",
    "sampleRate".lower(), "channels", "bitspersample", "encoding", "numchannels", "avgbytespersec",
    "totalframes", "microsecperframe", "maxdatarate", "paddinggranularity", "flags", "initialframes", "vendorid",
    "colorprimaries", "transfercharacteristics", "matrixcoefficients", "videofullrangeflag", "colorrepresentation",
    "pixelaspectratio", "cleanaperturedimensions", "productionaperturedimensions", "encodedpixelsdimensions",
    "genbalance", "genflags", "genmediaversion", "genopcolor", "gengraphicsmode", "textcolor", "textface",
    "textfont", "textsize", "backgroundcolor", "fontname", "otherformat", "playmode", "filetypes",
    "movieheader", "createdate", "modifydate", "trackcreatedate", "trackmodifydate", "mediacreatedate",
    "mediamodifydate", "datetimeoriginal", "creationdate", "contentcreatedate", "dateutc", "date",
}

DATE_KEYS = {"createdate", "modifydate", "trackcreatedate", "trackmodifydate", "mediacreatedate", "mediamodifydate",
             "datetimeoriginal", "creationdate", "contentcreatedate", "date", "dateutc", "creation_time",
             "com.apple.quicktime.creationdate", "datetimedigitized"}


MUXER_VALUES = re.compile(r"^(lavf|lavc|lavu|libebml|libmatroska|mkvmerge|handbrake|x264|x265|vlc|ffmpeg|"
                          r"isomedia|gpac|google|mainconcept|apple quicktime|\[0\])", re.I)


def classify_tag(name: str) -> str | None:
    """Which privacy category a tag belongs to, or None when it's purely technical."""
    n = name.lower()
    base = n.split(":")[-1]
    if any(k in base for k in ("gps", "location", "iso6709", "latitude", "longitude", "geotag")) or base in ("xyz", "©xyz"):
        return "gps"
    if base in DATE_KEYS:
        return "dates"
    if base in BENIGN or base.startswith(("handler", "compressor", "track", "media", "matrix", "codec", "encod")):
        return None
    if any(k in base for k in ("serial", "make", "model", "software", "firmware", "creatortool", "lens", "camera",
                                "manufacturer", "device", "uniquecameramodel", "hostcomputer")):
        if base in ("makernotes",):
            return "device"
        return "device"
    if any(k in base for k in ("artist", "author", "creator", "copyright", "owner", "byline", "by-line", "publisher",
                                "composer", "rights", "contact", "email")):
        return "people"
    if any(k in base for k in ("title", "comment", "description", "keyword", "subject", "caption", "synopsis",
                                "lyrics", "album", "genre", "rating", "label", "note")):
        return "text"
    if base in BENIGN:
        return None
    return None


def _is_empty_value(v) -> bool:
    if v is None:
        return True
    s = str(v).strip()
    s = s.rstrip("Z").rstrip()
    return s in ("", "0", "0000:00:00 00:00:00", "1904:01:01 00:00:00", "1970-01-01T00:00:00.000000",
                 "0000-00-00T00:00:00.000000", "1601:01:01 00:00:00", "1970:01:01 00:00:00")


def identifying_tags(exif: dict | None, probe: dict | None) -> tuple[dict[str, list[str]], dict]:
    """Return ({category: ["Group:Tag = value", ...]}, filtered tag dict for display)."""
    cats: dict[str, list[str]] = {"gps": [], "device": [], "people": [], "text": [], "dates": []}
    shown: dict = {}
    seen = set()

    def add(label: str, value, cat_hint: str | None = None):
        if _is_empty_value(value):
            return
        cat = cat_hint or classify_tag(label)
        sval = str(value)
        if cat in ("device", "people", "text") and MUXER_VALUES.match(sval.strip()):
            cat = None
        if len(sval) > 160:
            sval = sval[:157] + "..."
        shown[label] = sval
        if cat:
            key = (cat, label.split(":")[-1].lower(), sval)
            if key in seen:
                return
            seen.add(key)
            cats[cat].append(f"{label} = {sval}")

    if exif:
        for k, v in exif.items():
            group = k.split(":")[0] if ":" in k else ""
            if group in SKIP_GROUPS or k == "SourceFile":
                continue
            if isinstance(v, (dict, list)):
                continue
            add(k, v)
    if probe:
        ftags = (probe.get("format") or {}).get("tags") or {}
        for k, v in ftags.items():
            add(f"Container:{k}", v)
        for s in probe.get("streams", []) or []:
            for k, v in (s.get("tags") or {}).items():
                if k.lower() in ("language", "handler_name", "vendor_id", "encoder", "duration", "bps", "number_of_frames",
                                 "number_of_bytes", "_statistics_tags", "_statistics_writing_app",
                                 "_statistics_writing_date_utc", "duration-eng", "bps-eng", "number_of_frames-eng",
                                 "number_of_bytes-eng", "_statistics_tags-eng", "_statistics_writing_app-eng",
                                 "_statistics_writing_date_utc-eng", "timecode", "mimetype", "filename"):
                    continue
                add(f"Stream{s.get('index')}:{k}", v)
    return {k: v for k, v in cats.items() if v}, shown


TELEMETRY_HINTS = ("gpmd", "camm", "gopro met", "djmd", "dbgi", "gps", "telemetry", "meta")


def telemetry_streams(probe: dict | None) -> list[str]:
    out = []
    for s in (probe or {}).get("streams", []) or []:
        if s.get("codec_type") != "data":
            continue
        tag = (s.get("codec_tag_string") or "").lower()
        handler = ((s.get("tags") or {}).get("handler_name") or "").lower()
        if any(h in tag or h in handler for h in TELEMETRY_HINTS) and "timecode" not in handler and tag != "tmcd":
            out.append(f"Stream {s.get('index')}: {s.get('codec_tag_string')} {handler}".strip())
    return out


# ---- filenames -------------------------------------------------------------------------------------

WINDOWS_RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
JUNK_PATTERNS = [
    re.compile(r"\s*-\s*Copy(\s*\(\d+\))?$", re.I),
    re.compile(r"^Copy of\s+", re.I),
    re.compile(r"\s*\(\d{1,2}\)$"),
]


def clean_stem(stem: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFC", stem)
    s = INVALID_CHARS.sub(" ", s)
    s = s.replace("​", "").replace("﻿", "")
    for p in JUNK_PATTERNS:
        s = p.sub("", s)
    s = re.sub(r"[_\s]{2,}", " ", s)
    s = re.sub(r"\.{2,}", ".", s)
    s = re.sub(r"\s+([,.)\]])", r"\1", s)
    s = s.strip(" ._-")
    if not s:
        s = "video"
    if s.lower() in WINDOWS_RESERVED:
        s = s + " video"
    return s[:180]


def name_problems(name: str) -> list[str]:
    stem, ext = os.path.splitext(name)
    probs = []
    if INVALID_CHARS.search(stem):
        probs.append("characters Windows can't use")
    if stem != stem.strip() or stem.endswith("."):
        probs.append("stray spaces or dots")
    if re.search(r"[_\s]{2,}", stem):
        probs.append("doubled spaces or underscores")
    if any(p.search(stem) for p in JUNK_PATTERNS):
        probs.append("copy markers like “- Copy” or “(1)”")
    if stem.lower() in WINDOWS_RESERVED:
        probs.append("a name Windows reserves")
    return probs


# ---- plain-English error messages ------------------------------------------------------------------

def explain_error(err: str) -> str:
    e = (err or "").lower()
    if "moov atom not found" in e:
        return "Incomplete recording: the video's index is missing, usually because recording or copying stopped early."
    if "partial file" in e or "stream ends prematurely" in e or "end of file" in e or "truncat" in e:
        return "Cut off partway through: the end of the file is missing."
    if any(k in e for k in ("error while decoding", "corrupt", "invalid nal", "concealing", "decode_slice",
                            "header missing", "exceeds limit", "error submitting packet", "illegal", "ac-tex damaged",
                            "out of range", "non-existing pps")):
        return "Damaged frames: parts of the picture or sound can't be decoded."
    if "invalid data found when processing input" in e:
        return "The contents aren't a readable video."
    if "no such file" in e:
        return "The file disappeared while Clarity was reading it."
    if "permission denied" in e:
        return "Windows wouldn't let Clarity read this file."
    if not e:
        return "Unreadable."
    first = err.strip().splitlines()[0]
    return first[:200]
