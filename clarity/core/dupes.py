"""Phase 3: find duplicate videos, decide which copy to keep, and move the rest to Quarantine.

Three kinds of match, from strictest to loosest:
  identical      the same bytes (hash match)
  same video     the same compressed picture in a different container (e.g. MOV and MKV)
  look-alike     the same footage encoded differently: other resolution, codec or compression

A look-alike is found by sampling frames at fixed points through each video, shrinking each to a tiny
grayscale thumbnail and comparing their brightness patterns. Rotation, resolution and codec don't matter;
different footage of the same length almost never lines up across a dozen points.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable

from .db import Database
from .fsops import batch_label, move, quarantine_dir, remove_empty_dirs, unique_path
from .sanitize import FAULT
from .scan import QUARANTINE_DIR
from .tools import Cancelled, find_tool, run

FP_VERSION = 2
FP_FRAMES = 12
FRAME_BYTES = 72          # 9 x 8 grayscale
MATCH_BITS = 10           # a frame matches when at most this many of 64 bits differ
MIN_INFORMATIVE = 4

Progress = Callable[[str, int, int, str], None]


# ---------------------------------------------------------------------------------------------------
# Hashing and fingerprints
# ---------------------------------------------------------------------------------------------------

def file_hash(path: str, cancel=None) -> str:
    h = hashlib.blake2b(digest_size=20)
    with open(path, "rb") as f:
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            b = f.read(4 * 1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def quick_hash(path: str, size: int) -> str:
    h = hashlib.blake2b(digest_size=16)
    h.update(str(size).encode())
    with open(path, "rb") as f:
        h.update(f.read(1024 * 1024))
        if size > 2 * 1024 * 1024:
            f.seek(size - 1024 * 1024)
            h.update(f.read(1024 * 1024))
    return h.hexdigest()


def fingerprint(path: str, duration: float, cancel=None) -> bytes:
    """FP_FRAMES tiny grayscale frames taken at fixed fractions of the running time (9x8 each).

    Short videos are read in one pass; long ones are sampled by seeking, which is far quicker when a
    file has hours of footage. Both take frames at the same points, so either can be compared."""
    ff = find_tool("ffmpeg")
    step = duration / FP_FRAMES
    if duration <= 120:
        cp = run([ff, "-nostdin", "-hide_banner", "-v", "error", "-skip_loop_filter", "all", "-ss", f"{step / 2:.3f}",
                  "-i", path, "-map", "0:v:0", "-vf",
                  f"fps=fps={1 / step:.6f}:round=near,scale=9:8:flags=area,format=gray",
                  "-frames:v", str(FP_FRAMES), "-f", "rawvideo", "-"], timeout=600, cancel=cancel)
        data = cp.stdout[:FP_FRAMES * FRAME_BYTES]
        if len(data) >= (FP_FRAMES - 1) * FRAME_BYTES:
            return data.ljust(FP_FRAMES * FRAME_BYTES, b"\0")
    out = bytearray()
    for i in range(FP_FRAMES):
        t = step * (i + 0.5)
        cp = run([ff, "-nostdin", "-hide_banner", "-v", "error", "-skip_loop_filter", "all", "-ss", f"{t:.3f}",
                  "-i", path, "-map", "0:v:0", "-frames:v", "1", "-vf", "scale=9:8:flags=area,format=gray",
                  "-f", "rawvideo", "-"], timeout=120, cancel=cancel)
        frame = cp.stdout[:FRAME_BYTES]
        out += frame if len(frame) == FRAME_BYTES else bytes(FRAME_BYTES)
    return bytes(out)


@dataclass
class Frame:
    bits: int                   # dHash: which neighbouring pixels get brighter or darker
    norm: tuple                 # pixels with brightness and contrast taken out
    informative: bool


def _frame(frame: bytes) -> Frame:
    """One 9x8 grayscale frame, reduced to what survives re-encoding and resizing."""
    bits = 0
    for y in range(8):
        row = frame[y * 9:(y + 1) * 9]
        for x in range(8):
            bits = (bits << 1) | (1 if row[x] > row[x + 1] else 0)
    mean = sum(frame) / len(frame)
    sd = math.sqrt(sum((p - mean) ** 2 for p in frame) / len(frame))
    norm = tuple((p - mean) / sd for p in frame) if sd > 0 else tuple(0.0 for _ in frame)
    return Frame(bits, norm, sd > 3.5)


def decode_fp(fp: bytes) -> list[Frame]:
    return [_frame(fp[i * FRAME_BYTES:(i + 1) * FRAME_BYTES]) for i in range(len(fp) // FRAME_BYTES)]


def _frames_match(a: Frame, b: Frame) -> bool:
    if bin(a.bits ^ b.bits).count("1") > MATCH_BITS:
        return False
    # The gradient pattern alone is too forgiving on mostly-flat frames (a dark shot with one small
    # light in it), so the picture itself must also line up.
    corr = sum(x * y for x, y in zip(a.norm, b.norm)) / len(a.norm)
    return corr >= 0.6


def similarity(a: list[Frame], b: list[Frame]) -> float:
    """Share of informative frames that match. 0 when there isn't enough to judge."""
    n = good = 0
    for fa, fb in zip(a, b):
        if not (fa.informative and fb.informative):
            continue
        n += 1
        if _frames_match(fa, fb):
            good += 1
    if n < MIN_INFORMATIVE:
        return 0.0
    return good / n


def video_packet_hash(path: str, cancel=None) -> str | None:
    """Hash of the compressed picture data alone (ignores the container)."""
    ff = find_tool("ffmpeg")
    cp = run([ff, "-nostdin", "-hide_banner", "-v", "error", "-i", path, "-map", "0:v:0", "-c", "copy",
              "-f", "streamhash", "-hash", "md5", "-"], cancel=cancel)
    m = re.search(rb"MD5=([0-9a-f]+)", cp.stdout)
    return m.group(1).decode() if m else None


def upscale_ssim(path: str, duration: float, w: int, h: int, to_w: int, to_h: int, cancel=None) -> float | None:
    """How well this video survives being shrunk to to_w x to_h and blown back up.

    Real detail is lost in that round trip; a video that was itself blown up from that size loses
    almost nothing, so a score near 1.0 means the extra pixels carry no extra detail. Very plain
    pictures (a dark shot, a slide) survive any round trip, so for those the answer is None:
    there is no way to tell."""
    ff = find_tool("ffmpeg")
    to_w -= to_w % 2
    to_h -= to_h % 2
    hw, hh = max(16, (to_w // 4) // 2 * 2), max(16, (to_h // 4) // 2 * 2)
    scores, harsh = [], []
    for frac in (0.3, 0.5, 0.7):
        cp = run([ff, "-nostdin", "-hide_banner", "-v", "info", "-noautorotate", "-ss", f"{duration * frac:.3f}",
                  "-i", path, "-frames:v", "1", "-filter_complex",
                  f"[0:v:0]format=yuv420p,split=4[a][b][c][d];"
                  f"[b]scale={to_w}:{to_h}:flags=area,scale={w}:{h}:flags=bicubic[e];[a][e]ssim[o1];"
                  f"[d]scale={hw}:{hh}:flags=area,scale={w}:{h}:flags=bicubic[f];[c][f]ssim[o2]",
                  "-map", "[o1]", "-f", "null", "-", "-map", "[o2]", "-f", "null", "-"],
                 timeout=120, cancel=cancel)
        m = sorted((int(i), float(v)) for i, v in re.findall(rb"Parsed_ssim_(\d+)[^\n]*?All:([0-9.]+)", cp.stderr))
        if len(m) >= 2:
            scores.append(m[0][1])
            harsh.append(m[1][1])
    if not scores:
        return None
    if sum(harsh) / len(harsh) >= 0.97:
        return None
    return sum(scores) / len(scores)


# ---------------------------------------------------------------------------------------------------
# Choosing a keeper
# ---------------------------------------------------------------------------------------------------

CODEC_EFFICIENCY = {"av1": 1.9, "hevc": 1.6, "vp9": 1.5, "h264": 1.0, "vp8": 0.9, "mpeg4": 0.7, "wmv3": 0.75,
                    "vc1": 0.75, "wmv2": 0.55, "wmv1": 0.5, "msmpeg4v3": 0.55, "mpeg2video": 0.5, "mpeg1video": 0.4,
                    "flv1": 0.45, "h263": 0.45, "mjpeg": 0.25, "dvvideo": 0.3}
LEGACY = {"avi", "wmv", "flv", "mpg", "rm", "3gp"}


@dataclass
class Member:
    rec: dict
    relation: str = ""          # identical | same video | look-alike (relative to the keeper)
    score: float = 0.0
    effective_height: int | None = None
    upscaled_from: int | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def path(self):
        return self.rec["path"]


@dataclass
class Group:
    id: int
    members: list[Member]
    keep: str
    reasons: list[str]
    kind: str                   # identical | same video | look-alike
    reclaim: int


def _short(h):
    return f"{h}p" if h else "unknown size"


def _score(m: Member, longest: float) -> float:
    r = m.rec
    w, h = r.get("width") or 0, r.get("height") or 0
    short_side = min(w, h) if w and h else 0
    eff_short = m.effective_height or short_side
    fps = min(r.get("fps") or 30, 60)
    vbr = r.get("vbitrate") or r.get("bitrate") or 0
    eff = CODEC_EFFICIENCY.get(r.get("vcodec") or "", 0.6)
    pixels_eff = max(eff_short, 1) ** 2 * (16 / 9)
    bpp = vbr * eff / max(pixels_eff * fps, 1)
    adequacy = min(1.0, bpp / 0.09)
    s = math.log2(max(eff_short, 1)) * 1.0 + adequacy * 1.6
    if r.get("duration") and longest:
        missing = max(0.0, longest - r["duration"])
        if missing > max(1.0, longest * 0.01):
            s -= 2.0 + 4.0 * missing / longest
    s += 0.25 * min((r.get("audio_count") or 0), 3)
    try:
        s += 0.15 * max(int(c or 0) for c in (r.get("achannels") or "0").split(",")) / 6
    except ValueError:
        pass
    s += 0.1 * min(r.get("sub_count") or 0, 3)
    if r.get("hdr"):
        s += 0.4
    if r.get("status") == "damaged":
        s -= 6.0
    if r.get("real_format") in LEGACY:
        s -= 0.15
    if r.get("creation_time"):
        s += 0.1
    m.score = s
    return s


def _reasons(keep: Member, others: list[Member], longest: float) -> list[str]:
    r = keep.rec
    out = []
    kh = min(r.get("width") or 0, r.get("height") or 0)
    higher = [o for o in others if min(o.rec.get("width") or 0, o.rec.get("height") or 0) > kh]
    for o in higher:
        if o.upscaled_from:
            out.append(f"“{o.rec['name']}” is {_short(min(o.rec['width'], o.rec['height']))} but looks "
                       f"enlarged from about {_short(o.upscaled_from)}, so it holds no extra detail.")
        elif o.rec.get("status") == "damaged":
            out.append(f"“{o.rec['name']}” is higher resolution but damaged.")
        elif longest and (o.rec.get("duration") or 0) < longest - 1:
            out.append(f"“{o.rec['name']}” is higher resolution but shorter.")
        else:
            out.append(f"“{o.rec['name']}” is higher resolution but more heavily compressed.")
    if not higher and kh:
        if any(min(o.rec.get("width") or 0, o.rec.get("height") or 0) < kh for o in others):
            out.append(f"Highest real resolution ({_short(keep.effective_height or kh)}).")
    if any(o.rec.get("status") == "damaged" for o in others) and r.get("status") != "damaged":
        out.append("Plays cleanly; another copy is damaged.")
    if longest and any((o.rec.get("duration") or 0) < longest - 1 for o in others):
        out.append("Full length; another copy is cut short.")
    if (r.get("audio_count") or 0) > max((o.rec.get("audio_count") or 0) for o in others):
        out.append(f"Has {r['audio_count']} audio tracks.")
    if (r.get("sub_count") or 0) > max((o.rec.get("sub_count") or 0) for o in others):
        out.append("Has subtitles the others lack.")
    if r.get("hdr") and not all(o.rec.get("hdr") for o in others):
        out.append(f"Keeps {r['hdr']}.")
    same = [o for o in others if o.relation == "identical"]
    if same and len(same) == len(others):
        out.append("All copies are byte-for-byte identical; this one has the tidiest name and location.")
    elif not out:
        kb = r.get("vbitrate") or r.get("bitrate") or 0
        out.append("Best overall quality of the copies." if kb else "Best overall of the copies.")
    return out


# ---------------------------------------------------------------------------------------------------
# Finding groups
# ---------------------------------------------------------------------------------------------------

class _UF:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def find_duplicates(db: Database, root_id: int, lookalikes: bool = True, progress: Progress | None = None,
                    cancel: threading.Event | None = None, workers: int | None = None) -> list[Group]:
    progress = progress or (lambda *a: None)
    rows = [dict(r) for r in db.query(
        "SELECT * FROM files WHERE root_id=? AND status IN ('ok','damaged') AND size>0", (root_id,))]
    by_path = {r["path"]: r for r in rows}
    workers = workers or max(2, min(6, os.cpu_count() or 4))

    # 1. Identical files: same size, then same quick hash, then same full hash.
    by_size: dict[int, list[dict]] = {}
    for r in rows:
        by_size.setdefault(r["size"], []).append(r)
    need_full = [r for grp in by_size.values() if len(grp) > 1 for r in grp]
    for i, r in enumerate(need_full):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        progress("Comparing files", i, len(need_full), r["name"])
        if not r.get("quick_hash"):
            r["quick_hash"] = quick_hash(r["path"], r["size"])
            db.execute("UPDATE files SET quick_hash=? WHERE path=?", (r["quick_hash"], r["path"]))
    qgroups: dict[str, list[dict]] = {}
    for r in need_full:
        qgroups.setdefault(r["quick_hash"], []).append(r)
    to_hash = [r for g in qgroups.values() if len(g) > 1 for r in g if not r.get("full_hash")]
    for i, r in enumerate(to_hash):
        progress("Comparing files", i, len(to_hash), r["name"])
        r["full_hash"] = file_hash(r["path"], cancel)
        db.execute("UPDATE files SET full_hash=? WHERE path=?", (r["full_hash"], r["path"]))
    uf = _UF()
    edges: dict[tuple[str, str], str] = {}
    ignored = {(a, b) for a, b in ((r["a"], r["b"]) for r in db.query("SELECT a, b FROM not_duplicates"))}

    def link(a, b, kind):
        key = tuple(sorted((a, b)))
        if key in ignored:
            return
        if key not in edges or kind == "identical":
            edges[key] = kind
        uf.union(a, b)

    hgroups: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("full_hash"):
            hgroups.setdefault(r["full_hash"], []).append(r)
    for g in hgroups.values():
        for o in g[1:]:
            link(g[0]["path"], o["path"], "identical")

    # 2. Look-alikes from frame fingerprints.
    if lookalikes:
        cands = sorted((r for r in rows if r.get("duration") and r["duration"] >= 1.0 and r.get("width")),
                       key=lambda r: r["duration"])
        # A video can only look like another of about the same length, so skip the loners.
        keep = set()
        for i in range(len(cands) - 1):
            a, b = cands[i], cands[i + 1]
            if b["duration"] - a["duration"] <= max(1.5, a["duration"] * 0.03):
                keep.update((i, i + 1))
        cands = [cands[i] for i in sorted(keep)]
        need_fp = [r for r in cands if not r.get("fingerprint") or r.get("fp_version") != FP_VERSION]
        done = 0
        if need_fp:
            progress("Fingerprinting videos", 0, len(need_fp), "")
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = {pool.submit(fingerprint, r["path"], r["duration"], cancel): r for r in need_fp}
                for fut in as_completed(futs):
                    r = futs[fut]
                    try:
                        r["fingerprint"] = fut.result()
                        db.execute("UPDATE files SET fingerprint=?, fp_version=? WHERE path=?",
                                   (r["fingerprint"], FP_VERSION, r["path"]))
                    except Cancelled:
                        for f in futs:
                            f.cancel()
                        raise
                    except Exception:
                        r["fingerprint"] = None
                    done += 1
                    progress("Fingerprinting videos", done, len(need_fp), r["name"])
        decoded = {r["path"]: decode_fp(r["fingerprint"]) for r in cands if r.get("fingerprint")}
        cands = sorted((r for r in cands if r["path"] in decoded), key=lambda r: r["duration"])
        progress("Matching", 0, len(cands), "")
        for i, a in enumerate(cands):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            da = a["duration"]
            tol = max(1.5, da * 0.03)
            for b in cands[i + 1:]:
                if b["duration"] - da > tol:
                    break
                if uf.find(a["path"]) == uf.find(b["path"]) and tuple(sorted((a["path"], b["path"]))) in edges:
                    continue
                if similarity(decoded[a["path"]], decoded[b["path"]]) >= 0.75:
                    link(a["path"], b["path"], "look-alike")

    # 3. Assemble groups.
    comps: dict[str, list[str]] = {}
    for p in list(uf.p):
        comps.setdefault(uf.find(p), []).append(p)
    groups: list[Group] = []
    comp_list = [sorted(v) for v in comps.values() if len(v) > 1]
    for gi, paths in enumerate(comp_list, 1):
        progress("Judging quality", gi, len(comp_list), "")
        members = [Member(by_path[p]) for p in paths]
        _judge(db, members, cancel)
        longest = max((m.rec.get("duration") or 0) for m in members)
        for m in members:
            _score(m, longest)
        members.sort(key=lambda m: (-m.score, (m.rec.get("ctime") or 0), len(m.path), m.path))
        keep = members[0]
        for m in members[1:]:
            k = tuple(sorted((keep.path, m.path)))
            m.relation = edges.get(k) or "look-alike"
            if m.relation == "identical":
                pass
            elif m.relation == "look-alike" and _same_stream(keep, m, cancel):
                m.relation = "same video"
        keep.relation = "keep"
        others = members[1:]
        kinds = {m.relation for m in others}
        kind = "identical" if kinds == {"identical"} else ("same video" if kinds <= {"identical", "same video"} else "look-alike")
        groups.append(Group(gi, members, keep.path, _reasons(keep, others, longest), kind,
                            sum(m.rec["size"] for m in others)))
    groups.sort(key=lambda g: -g.reclaim)
    for i, g in enumerate(groups, 1):
        g.id = i
    return groups


def _same_stream(a: Member, b: Member, cancel) -> bool:
    ra, rb = a.rec, b.rec
    if ra.get("vcodec") != rb.get("vcodec") or ra.get("width") != rb.get("width") or ra.get("height") != rb.get("height"):
        return False
    if abs((ra.get("duration") or 0) - (rb.get("duration") or 0)) > 0.25:
        return False
    ha = video_packet_hash(a.path, cancel)
    return bool(ha) and ha == video_packet_hash(b.path, cancel)


def _judge(db: Database, members: list[Member], cancel) -> None:
    """Spot copies whose resolution is bigger than their real detail."""
    sizes = sorted({min(m.rec.get("width") or 0, m.rec.get("height") or 0) for m in members if m.rec.get("width")})
    if len(sizes) < 2:
        return
    for m in members:
        r = m.rec
        if not r.get("width"):
            continue
        short_side = min(r["width"], r["height"])
        for smaller in sizes:
            if smaller * 1.3 > short_side:
                break
            ratio = smaller / short_side
            tw, th = int(r["width"] * ratio), int(r["height"] * ratio)
            try:
                cache = json.loads(r.get("upscale_ssim") or "{}")
                cache = cache if isinstance(cache, dict) else {}
            except (TypeError, ValueError):
                cache = {}
            key = str(smaller)
            if key in cache:
                s = cache[key]
            else:
                s = upscale_ssim(r["path"], r.get("duration") or 1, r["width"], r["height"], tw, th, cancel)
                cache[key] = s
                r["upscale_ssim"] = json.dumps(cache)
                db.execute("UPDATE files SET upscale_ssim=? WHERE path=?", (r["upscale_ssim"], r["path"]))
            if s is not None and s >= 0.985:
                m.effective_height = smaller
                m.upscaled_from = smaller
                m.notes.append(f"Looks enlarged from about {smaller}p.")
                break


# ---------------------------------------------------------------------------------------------------
# Acting on a group
# ---------------------------------------------------------------------------------------------------

def quarantine(db: Database, root: str, paths: list[str], reason: str = "Duplicate") -> tuple[int, list[str]]:
    """Move files into the Quarantine folder (same drive, nothing deleted). Journaled and undoable."""
    root = os.path.normpath(os.path.abspath(root))
    label = batch_label()
    cur = db.execute("INSERT INTO batches(root_id, kind, label, created_at) VALUES (?,?,?,?)",
                     (db.root_id(root), "quarantine", "Moved duplicates to Quarantine", time.time()))
    batch_id = cur.lastrowid
    notes = []
    for p in paths:
        try:
            st = os.stat(p)
        except OSError:
            notes.append(f"{os.path.basename(p)} is no longer there.")
            continue
        target = unique_path(os.path.join(quarantine_dir(root, label), os.path.relpath(p, root)))
        # The destination is written down before the move, so an interrupted move can always be traced.
        op = db.execute("INSERT INTO operations(batch_id, kind, state, src_path, held_path, src_size, src_mtime_ns,"
                        " detail, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                        (batch_id, "quarantine", "planned", p, target, st.st_size, st.st_mtime_ns,
                         json.dumps({"reason": reason}), time.time())).lastrowid
        try:
            if FAULT["at"] == "before_quarantine":
                raise SystemExit("simulated crash")
            held = move(p, target)
            if FAULT["at"] == "after_quarantine":
                raise SystemExit("simulated crash")
            db.execute("UPDATE operations SET state='done', held_path=?, finished_at=? WHERE id=?", (held, time.time(), op))
            db.execute("DELETE FROM files WHERE path=?", (p,))
        except OSError as e:
            db.execute("UPDATE operations SET state='failed', error=?, finished_at=? WHERE id=?", (str(e), time.time(), op))
            notes.append(f"{os.path.basename(p)}: {e}")
    db.execute("UPDATE batches SET finished_at=? WHERE id=?", (time.time(), batch_id))
    return batch_id, notes


def mark_not_duplicates(db: Database, paths: list[str]) -> None:
    for i, a in enumerate(paths):
        for b in paths[i + 1:]:
            x, y = sorted((a, b))
            db.execute("INSERT OR IGNORE INTO not_duplicates(a, b) VALUES (?, ?)", (x, y))


def thumbnail(path: str, duration: float | None, cache_dir: str, width: int = 360) -> str | None:
    """A JPEG still from a third of the way in, cached by path, size and date."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = hashlib.blake2b(f"{path}|{st.st_size}|{st.st_mtime_ns}|{width}".encode(), digest_size=12).hexdigest()
    os.makedirs(cache_dir, exist_ok=True)
    out = os.path.join(cache_dir, key + ".jpg")
    if os.path.exists(out):
        return out
    t = (duration or 0) * 0.33
    ff = find_tool("ffmpeg")
    run([ff, "-nostdin", "-hide_banner", "-v", "error", "-ss", f"{t:.2f}", "-i", path, "-map", "0:v:0", "-frames:v", "1",
         "-vf", f"scale={width}:-2", "-q:v", "4", "-y", out], timeout=60)
    return out if os.path.exists(out) else None
