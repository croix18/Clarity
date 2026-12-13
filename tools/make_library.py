"""Build a synthetic, deliberately messy video library for testing Clarity.

Nothing here is real footage. Every clip is generated from FFmpeg's test sources.

    python tools/make_library.py OUTPUT_FOLDER [--big]
"""
from __future__ import annotations

import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

FF = shutil.which("ffmpeg") or "ffmpeg"
EXIF = shutil.which("exiftool")


def ff(*args):
    cmd = [FF, "-nostdin", "-hide_banner", "-v", "error", "-y", *map(str, args)]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode:
        raise RuntimeError(" ".join(cmd) + "\n" + r.stderr.decode())


def exif(*args):
    if not EXIF:
        return
    subprocess.run([EXIF, "-q", "-q", "-overwrite_original", *map(str, args)], check=False, capture_output=True)


def scene_source(kind: str, size: str, dur: float, seed: int = 1) -> list[str]:
    """A lavfi video source with real motion and texture (so look-alike matching has something to grip)."""
    w, h = size.split("x")
    if kind == "mandel":
        src = f"mandelbrot=s={size}:r=30:start_scale=3:end_scale=0.3:maxiter=200"
    elif kind == "life":
        src = f"life=s={int(w)//4}x{int(h)//4}:r=30:seed={seed}:mold=10:ratio=0.2:death_color=#14213d:life_color=#e9d8a6,scale={size}:flags=neighbor"
    elif kind == "cell":
        src = f"cellauto=s={size}:r=30:rule=110:seed={seed},format=yuv420p"
    elif kind == "test":
        src = f"testsrc2=s={size}:r=30"
    elif kind == "bars":
        src = f"smptehdbars=s={size}:r=30,hue=H=t*2"
    elif kind == "grad":
        src = f"gradients=s={size}:r=30:speed=0.03:seed={seed}"
    elif kind == "dark":
        src = (f"color=c=black:s={size}:r=30[bg];color=c=white:s={int(w)//32}x{int(w)//32}:r=30[fg];"
               f"[bg][fg]overlay=x='mod(t*0.11\\,1)*W':y='H*0.5+H*0.3*sin(t)'[out0]")
    elif kind == "dark2":
        src = (f"color=c=black:s={size}:r=30[bg];color=c=gray:s={int(w)//40}x{int(w)//40}:r=30[fg];"
               f"[bg][fg]overlay=x='W*0.33+W*0.2*cos(t*1.3)':y='mod(t*0.09\\,1)*H'[out0]")
    else:
        raise ValueError(kind)
    return ["-f", "lavfi", "-t", dur, "-i", src]


def tone(freq: int, dur: float, ch: int = 2) -> list[str]:
    layout = "stereo" if ch == 2 else ("mono" if ch == 1 else "5.1")
    return ["-f", "lavfi", "-t", dur, "-i", f"sine=frequency={freq}:sample_rate=48000,aformat=channel_layouts={layout}"]


def main(out: str, big: bool = False):
    root = Path(out)
    if root.exists():
        shutil.rmtree(root)
    (root / "Phone").mkdir(parents=True)
    (root / "Old Camcorder").mkdir()
    (root / "Movies").mkdir()
    (root / "Downloads" / "misc").mkdir(parents=True)
    (root / "Backups").mkdir()

    D = 8
    # --- A: one piece of footage in many copies -----------------------------------------------
    a = root / "Phone" / "IMG_0412.MOV"
    ff(*scene_source("mandel", "1920x1080", D), *tone(440, D), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
       "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-shortest", "-metadata", "creation_time=2024-07-04T18:30:00Z",
       "-f", "mov", a)
    exif("-Keys:GPSCoordinates=27.9506 -82.4572 12", "-Keys:Make=Apple", "-Keys:Model=iPhone 15 Pro",
         "-Keys:Software=17.5.1", "-UserData:Make=Apple", "-UserData:Model=iPhone 15 Pro",
         "-XMP:GPSLatitude=27.9506", "-XMP:GPSLongitude=-82.4572", a)
    shutil.copy2(a, root / "Backups" / "IMG_0412 - Copy.MOV")                     # exact duplicate
    ff("-i", a, "-map", "0", "-c", "copy", root / "Backups" / "IMG_0412.mkv")       # same streams, other container
    ff("-i", a, "-vf", "scale=854:480", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-c:a", "aac",
       "-b:a", "96k", root / "Downloads" / "fireworks small.mp4")                     # look-alike, smaller
    ff("-i", root / "Downloads" / "fireworks small.mp4", "-vf", "scale=2560:1440:flags=bicubic", "-c:v", "libx264",
       "-preset", "veryfast", "-crf", "16", "-c:a", "copy", root / "Downloads" / "fireworks 1440p REMASTER.mp4")  # upscale
    ff("-i", a, "-t", "4", "-c", "copy", root / "Downloads" / "fireworks clip.mp4")   # partial (not a duplicate)

    # --- Phone video, rotated, with location -------------------------------------------------
    p = root / "Phone" / "VID_20240812_101500.mp4"
    tmp = root / "Phone" / "_r.mp4"
    ff(*scene_source("grad", "1280x720", D, 4), *tone(523, D), "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
       "-c:a", "aac", "-shortest", tmp)
    ff("-display_rotation", "90", "-i", tmp, "-c", "copy", "-metadata", "location=+40.6892-074.0445/",
       "-metadata", "com.android.version=14", "-metadata", "make=Google", "-metadata", "model=Pixel 8",
       "-movflags", "use_metadata_tags", p)
    tmp.unlink()

    # --- Movie: HEVC 10-bit HDR10 in MKV, two audio tracks, subtitles, chapters ---------------
    m = root / "Movies" / "Sea Trial (2023) [1080p].mkv"
    srt = root / "Movies" / "_s.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:03,000\nAhoy.\n\n2\n00:00:04,000 --> 00:00:06,000\nHold fast.\n")
    chap = root / "Movies" / "_c.txt"
    chap.write_text(";FFMETADATA1\ntitle=Sea Trial\nartist=Harbor Films\ncomment=ripped by someone\n"
                    "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=4000\ntitle=Departure\n"
                    "[CHAPTER]\nTIMEBASE=1/1000\nSTART=4000\nEND=8000\ntitle=Return\n")
    ff(*scene_source("life", "1920x1080", D, 7), *tone(330, D), *tone(660, D, 1), "-i", srt, "-i", chap,
       "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:s", "-map_metadata", "4", "-map_chapters", "4",
       "-c:v", "libx265", "-preset", "ultrafast", "-crf", "26", "-pix_fmt", "yuv420p10le",
       "-x265-params", "log-level=error:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc:hdr10=1",
       "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc",
       "-c:a:0", "aac", "-c:a:1", "ac3", "-c:s", "srt", "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=spa",
       "-metadata:s:s:0", "language=eng", m)
    srt.unlink(); chap.unlink()

    # --- Old formats -----------------------------------------------------------------------------
    cam = root / "Old Camcorder"
    ff(*scene_source("cell", "640x480", D, 3), *tone(220, D), "-c:v", "mpeg4", "-vtag", "XVID", "-q:v", "4",
       "-c:a", "libmp3lame", "-b:a", "128k", "-shortest", cam / "christmas 2006.avi")
    ff(*scene_source("bars", "640x480", D), *tone(300, D), "-c:v", "wmv2", "-b:v", "1500k", "-c:a", "wmav2",
       "-shortest", cam / "graduation.wmv")
    ff(*scene_source("test", "720x480", D), *tone(250, D), "-c:v", "mpeg2video", "-b:v", "5M", "-c:a", "mp2",
       "-shortest", "-f", "mpeg", cam / "DVD_TITLE_01.mpg")
    ff(*scene_source("grad", "352x288", D, 5), *tone(800, D, 1), "-c:v", "h263", "-c:a", "aac", "-b:a", "32k",
       "-ar", "16000", "-ac", "1", "-shortest", cam / "old phone.3gp")
    ff(*scene_source("dark2", "640x360", D), *tone(900, D), "-c:v", "flv", "-c:a", "libmp3lame", "-ar", "44100",
       "-shortest", root / "Downloads" / "funny clip.flv")

    # --- Wrong extensions and impostors ------------------------------------------------------------
    dl = root / "Downloads"
    shutil.copy2(m, dl / "trailer.mp4")                    # really Matroska
    ff(*scene_source("test", "640x360", 5), *tone(600, 5), "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac",
       "-shortest", dl / "_x.mp4")
    os.replace(dl / "_x.mp4", dl / "lecture.avi")          # really MP4
    shutil.copy2(dl / "lecture.avi", dl / "misc" / "video_export.dat")  # a video hiding as .dat
    ff("-f", "lavfi", "-i", "testsrc2=s=320x240", "-frames:v", "1", dl / "_p.jpg")
    os.replace(dl / "_p.jpg", dl / "thumbnail.mp4")        # a JPEG named .mp4
    (dl / "readme.mov").write_bytes(b"This is not a video, just text pretending to be one.\n" * 2000)
    (dl / "empty.mp4").write_bytes(b"")

    # --- Damage ---------------------------------------------------------------------------------
    full = dl / "_full.mp4"
    ff(*scene_source("cell", "1280x720", 10, 9), *tone(700, 10), "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac",
       "-shortest", full)
    data = full.read_bytes()
    (dl / "recording cut off.mp4").write_bytes(data[: len(data) // 2])   # index at the end: unopenable
    ff("-i", full, "-c", "copy", "-movflags", "+faststart", dl / "_fs.mp4")
    data = (dl / "_fs.mp4").read_bytes()
    (dl / "download interrupted.mp4").write_bytes(data[: int(len(data) * 0.7)])  # index at front: tail missing
    (dl / "_fs.mp4").unlink()
    ff("-i", full, "-c", "copy", "-f", "mpegts", dl / "_t.ts")
    b = bytearray((dl / "_t.ts").read_bytes())
    rnd = random.Random(42)
    for _ in range(60):
        pos = rnd.randrange(len(b) // 4, len(b) * 3 // 4)
        b[pos:pos + 400] = bytes(rnd.randrange(256) for _ in range(400))
    (root / "Old Camcorder" / "00012.MTS").write_bytes(bytes(b))
    (dl / "_t.ts").unlink()
    full.unlink()

    # --- Messy names -----------------------------------------------------------------------------
    ff(*scene_source("grad", "640x360", 6, 11), *tone(500, 6), "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac",
       "-shortest", dl / "_n.mp4")
    shutil.copy2(dl / "_n.mp4", dl / "Copy of   beach__day (1).MP4")
    os.replace(dl / "_n.mp4", dl / "café ñ 日本  .mp4")

    # --- Distinct clips that must NOT be matched as duplicates -----------------------------------
    ff(*scene_source("dark", "1280x720", D), *tone(440, D), "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac",
       "-shortest", root / "Movies" / "night sky.mp4")
    ff(*scene_source("dark2", "1280x720", D), *tone(440, D), "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac",
       "-shortest", root / "Movies" / "night road.mp4")

    # --- Bloated encode (a real candidate for Space Saver) --------------------------------------------
    if big:
        ff(*scene_source("life", "1920x1080", 25, 21), *tone(350, 25), "-c:v", "libx264", "-preset", "ultrafast",
           "-b:v", "45M", "-maxrate", "45M", "-bufsize", "90M", "-c:a", "aac", "-shortest", root / "Movies" / "screen capture.mp4")
    print(f"Synthetic library written to {root}")


if __name__ == "__main__":
    main(sys.argv[1], "--big" in sys.argv)
