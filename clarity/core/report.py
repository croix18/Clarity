"""The library health report: what's in a folder and what needs attention."""
from __future__ import annotations

import html
import json
import time
from collections import Counter
from dataclasses import dataclass

from .db import Database
from . import media

# code: (title, one-line explanation, severity 0=alert 1=attention 2=info, what to do)
ISSUES = {
    "unreadable": ("Can't be opened", "These files won't open in any player.", 0,
                   "Check whether you have another copy. Clarity can't repair a file with no readable video."),
    "damaged": ("Damaged", "Some frames or the end of the file can't be read.", 0,
                "A Preservation clean-up often makes these play again; compare before keeping."),
    "empty": ("Empty files", "Files with nothing in them.", 0, "Safe to remove after a look."),
    "gps": ("Location data", "These videos record where they were filmed.", 1,
            "The Private clean-up removes it without touching the picture or sound."),
    "identifying": ("Device or owner details", "Phone or camera model, serial numbers, or names are stored inside.", 1,
                    "The Private clean-up removes them."),
    "mislabeled": ("Wrong file extension", "The extension doesn't match what the file really is.", 1,
                   "Fix names corrects the extension without rewriting the file."),
    "duplicate": ("Exact duplicates", "Byte-for-byte identical copies.", 1,
                  "Duplicates shows which copy to keep and moves the rest to Quarantine."),
    "not_video": ("Not actually video", "Named like a video, but it's something else.", 2, "Worth a look."),
    "compat": ("Older formats", "AVI, WMV, MPEG and similar formats some devices won't play.", 2,
               "The Compatibility clean-up converts them to MP4."),
    "slow_start": ("Slow to start streaming", "The MP4 index sits at the end, so streaming waits for the whole file.", 2,
                   "Any clean-up moves the index to the front, losslessly."),
    "large": ("Could be much smaller", "Encoded far less efficiently than a modern codec would manage.", 2,
              "Space Saver re-encodes to HEVC; you choose the quality."),
    "name": ("Messy file names", "Copy markers, odd characters, or doubled spaces.", 2,
             "Fix names tidies them without touching the contents."),
}
ISSUE_ORDER = ["unreadable", "damaged", "empty", "gps", "identifying", "mislabeled", "duplicate", "not_video", "compat",
               "slow_start", "large", "name"]


def human_size(n: float | int | None) -> str:
    if n is None:
        return "—"
    n = float(n)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            if unit == "bytes":
                return f"{int(n)} bytes"
            return f"{n:.1f} {unit}" if n < 100 else f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def human_duration(s: float | None) -> str:
    if not s:
        return "—"
    s = int(round(s))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h >= 24:
        d, h = divmod(h, 24)
        return f"{d}d {h}h"
    if h:
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m}:{sec:02d}"


def resolution_label(w, h) -> str:
    if not w or not h:
        return "Unknown"
    short = min(w, h)
    if short >= 2000:
        return "4K and above"
    if short >= 1400:
        return "1440p"
    if short >= 1000:
        return "1080p"
    if short >= 700:
        return "720p"
    if short >= 470:
        return "480p"
    return "Below 480p"


@dataclass
class Health:
    root: str
    videos: int
    total_size: int
    total_duration: float
    issues: dict[str, list[dict]]
    by_format: list[tuple[str, int, int]]
    by_codec: list[tuple[str, int, int]]
    by_resolution: list[tuple[str, int, int]]
    last_scan: float | None
    potential_savings: int


def build(db: Database, root_id: int) -> Health:
    from .scan import shrink_estimate

    rows = [dict(r) for r in db.query("SELECT * FROM files WHERE root_id=? ORDER BY rel_path", (root_id,))]
    root = db.root_path(root_id)
    issues: dict[str, list[dict]] = {k: [] for k in ISSUE_ORDER}
    fmt, codec, res = Counter(), Counter(), Counter()
    fmt_size, codec_size, res_size = Counter(), Counter(), Counter()
    total_size = 0
    total_dur = 0.0
    videos = 0
    savings = 0
    for r in rows:
        for code in json.loads(r.get("issues") or "[]"):
            if code in issues:
                issues[code].append(r)
        if r["status"] == "not_video":
            continue
        videos += 1
        total_size += r["size"] or 0
        total_dur += r["duration"] or 0
        f = media.FORMAT_LABEL.get(r.get("real_format") or "", (r.get("real_format") or "Unknown").upper())
        c = (r.get("vcodec") or "Unknown").upper().replace("HEVC", "HEVC (H.265)").replace("H264", "H.264")
        rl = resolution_label(r.get("width"), r.get("height"))
        fmt[f] += 1; fmt_size[f] += r["size"] or 0
        codec[c] += 1; codec_size[c] += r["size"] or 0
        res[rl] += 1; res_size[rl] += r["size"] or 0
        if "large" in json.loads(r.get("issues") or "[]"):
            savings += shrink_estimate(r)
    last = db.one("SELECT last_scan_at FROM roots WHERE id=?", (root_id,))
    order = ["4K and above", "1440p", "1080p", "720p", "480p", "Below 480p", "Unknown"]
    return Health(
        root=root, videos=videos, total_size=total_size, total_duration=total_dur,
        issues={k: v for k, v in issues.items() if v},
        by_format=sorted(((k, fmt[k], fmt_size[k]) for k in fmt), key=lambda t: -t[2]),
        by_codec=sorted(((k, codec[k], codec_size[k]) for k in codec), key=lambda t: -t[2]),
        by_resolution=[(k, res[k], res_size[k]) for k in order if res[k]],
        last_scan=last["last_scan_at"] if last else None,
        potential_savings=savings,
    )


def to_html(h: Health) -> str:
    e = html.escape
    when = time.strftime("%B %d, %Y at %I:%M %p", time.localtime(h.last_scan or time.time())).replace(" 0", " ")

    def table(title, rows):
        body = "".join(f"<tr><td>{e(k)}</td><td class=n>{n:,}</td><td class=n>{human_size(s)}</td></tr>" for k, n, s in rows)
        return f"<section><h2>{title}</h2><table><tr><th></th><th class=n>Videos</th><th class=n>Size</th></tr>{body}</table></section>"

    issue_html = []
    for code in ISSUE_ORDER:
        files = h.issues.get(code)
        if not files:
            continue
        title, expl, sev, todo = ISSUES[code]
        lis = "".join(f"<li>{e(f['rel_path'])}" + (f" <span class=muted>— {e(f['errors'])}</span>" if f.get('errors') and sev == 0 else "")
                      + "</li>" for f in files[:500])
        more = f"<li class=muted>and {len(files) - 500:,} more</li>" if len(files) > 500 else ""
        issue_html.append(f"<details class=sev{sev}><summary><b>{e(title)}</b><span class=count>{len(files):,}</span></summary>"
                          f"<p>{e(expl)} {e(todo)}</p><ul>{lis}{more}</ul></details>")
    issues = "".join(issue_html) or "<p>Nothing needs attention.</p>"
    return f"""<!DOCTYPE html><html lang=en><meta charset=utf-8><title>Clarity report</title>
<style>
body{{font-family:'DM Sans',Segoe UI,system-ui,sans-serif;color:#14213d;background:#fbf7ee;max-width:900px;margin:40px auto;padding:0 24px;line-height:1.45}}
h1{{font-family:'DM Serif Display',Georgia,serif;font-weight:400;font-size:34px;margin:0}}
h2{{font-family:'DM Serif Display',Georgia,serif;font-weight:400;font-size:22px;margin:32px 0 8px}}
.muted{{color:#6b7280}} .stats{{display:flex;gap:16px;margin:24px 0}}
.stat{{background:#fff;border-radius:14px;padding:16px 20px;flex:1;box-shadow:0 1px 2px #0001}}
.stat b{{display:block;font-size:26px;font-weight:600}} .stat span{{color:#6b7280;font-size:13px}}
details{{background:#fff;border-radius:12px;margin:8px 0;padding:12px 16px;box-shadow:0 1px 2px #0001}}
summary{{cursor:pointer;display:flex;justify-content:space-between;list-style:none}}
.count{{background:#e9edf5;border-radius:999px;padding:0 10px;font-size:13px}}
.sev0 .count{{background:#ee6c4d;color:#fff}} .sev1 .count{{background:#2ec4b6;color:#0b2a2a}}
ul{{font-size:13px;margin:8px 0 0;padding-left:18px}} table{{width:100%;border-collapse:collapse;background:#fff;border-radius:12px;overflow:hidden}}
td,th{{padding:8px 14px;border-bottom:1px solid #f0ece2;text-align:left;font-size:14px}} .n{{text-align:right}}
</style>
<h1>Library report</h1><div class=muted>{e(h.root)} · scanned {e(when)}</div>
<div class=stats><div class=stat><b>{h.videos:,}</b><span>videos</span></div>
<div class=stat><b>{human_size(h.total_size)}</b><span>total size</span></div>
<div class=stat><b>{human_duration(h.total_duration)}</b><span>running time</span></div></div>
<h2>Needs attention</h2>{issues}
{table("Formats", h.by_format)}{table("Video codecs", h.by_codec)}{table("Resolutions", h.by_resolution)}
</html>"""
