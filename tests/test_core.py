import hashlib
import os
import subprocess

import pytest

from clarity.core import dupes, journal, report, sanitize, scan
from clarity.core.scan import HOLDING_DIR, QUARANTINE_DIR, TMP_PREFIX
from clarity.core.tools import exiftool_json, find_tool

from conftest import tree


def rows(db):
    return {r["name"]: dict(r) for r in db.query("SELECT * FROM files")}


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def video_files(lib):
    return {k: v for k, v in tree(lib).items() if not k.startswith(("_Clarity",))}


# --- Scanning --------------------------------------------------------------------------------------

def test_scan_reports_real_problems(scanned, library):
    r = rows(scanned)
    assert r["IMG_0001.MOV"]["status"] == "ok"
    issues = r["IMG_0001.MOV"]["issues"]
    assert "gps" in issues and "identifying" in issues
    assert r["cut off.mp4"]["status"] in ("damaged", "unreadable")
    assert r["not a video.mp4"]["status"] == "not_video"
    assert r["really mkv.mp4"]["real_format"] == "mkv" and "mislabeled" in r["really mkv.mp4"]["issues"]
    assert r["été 日本.mp4"]["status"] == "ok"
    h = report.build(scanned, scanned.root_id(str(library), False))
    assert h.videos >= 5 and "gps" in h.issues and "mislabeled" in h.issues


def test_scan_never_changes_files(db, library):
    before = tree(library)
    scan.scan(db, str(library))
    assert tree(library) == before


def test_rescan_skips_unchanged(scanned, library):
    again = scan.scan(scanned, str(library))
    assert again.probed == 0 and again.unchanged == again.found
    p = library / "Downloads" / "old.avi"
    os.utime(p, ns=(p.stat().st_atime_ns, p.stat().st_mtime_ns + 10**9))
    again = scan.scan(scanned, str(library))
    assert again.probed == 1


# --- Cleaning --------------------------------------------------------------------------------------

def _clean(db, library, names, prof, out_dir=None):
    paths = [r["path"] for r in db.query("SELECT path, name FROM files") if r["name"] in names]
    return sanitize.clean_files(db, str(library), paths, sanitize.profile(prof), prof, out_dir=out_dir)


@pytest.mark.parametrize("prof", ["preservation", "clean", "private", "compatibility"])
def test_profiles_clean_and_keep_originals(scanned, library, prof):
    phone = library / "Phone" / "IMG_0001.MOV"
    original = sha(phone)
    batch, res = _clean(scanned, library, ["IMG_0001.MOV", "old.avi", "été 日本.mp4"], prof)
    assert all(r.outcome == "cleaned" for r in res), [(r.path, r.message) for r in res]
    held = [p for p in tree(library / HOLDING_DIR)]
    assert any(p.endswith("IMG_0001.MOV") for p in held)
    held_phone = next(library / HOLDING_DIR / p for p in held if p.endswith("IMG_0001.MOV"))
    assert sha(held_phone) == original
    assert not any(TMP_PREFIX in p for p in tree(library))


def test_private_removes_location_and_device(scanned, library):
    _, res = _clean(scanned, library, ["IMG_0001.MOV"], "private")
    out = res[0].new_path
    tags = exiftool_json([out])
    tags = tags.get(out) or next(iter(tags.values()))
    flat = " ".join(f"{k}={v}" for k, v in tags.items()).lower()
    assert "gpscoordinates" not in flat and "iphone" not in flat and "apple" not in flat


def test_compatibility_makes_mp4(scanned, library):
    _, res = _clean(scanned, library, ["old.avi"], "compatibility")
    assert res[0].new_path.endswith(".mp4")
    probe = subprocess.run([find_tool("ffprobe"), "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0",
                            res[0].new_path], capture_output=True, text=True).stdout.split()
    assert "h264" in probe and ("aac" in probe or "mp3" in probe)   # MP3 plays everywhere, so it's kept as is


def test_copy_to_folder_leaves_library_alone(scanned, library, tmp_path):
    before = video_files(library)
    out = tmp_path / "Cleaned"
    _, res = _clean(scanned, library, ["IMG_0001.MOV", "old.avi"], "clean", out_dir=str(out))
    assert all(r.outcome == "cleaned" for r in res)
    assert video_files(library) == before
    assert len(tree(out)) == 2


def test_failed_verification_leaves_original(scanned, library, monkeypatch):
    before = video_files(library)

    def bad_verify(*a, **k):
        raise sanitize.VerifyFailed("Picture doesn't match the original.")
    monkeypatch.setattr(sanitize, "verify", bad_verify)
    _, res = _clean(scanned, library, ["IMG_0001.MOV"], "clean")
    assert res[0].outcome == "failed" and "match" in res[0].message
    assert video_files(library) == before


def test_undo_restores_originals(scanned, library):
    before = video_files(library)
    batch, res = _clean(scanned, library, ["IMG_0001.MOV", "old.avi", "really mkv.mp4"], "compatibility")
    assert all(r.outcome == "cleaned" for r in res)
    assert video_files(library) != before
    assert journal.undo_batch(scanned, batch) == []
    assert video_files(library) == before


# --- Interruptions and low disk space --------------------------------------------------------------

@pytest.mark.parametrize("step", ["after_write", "after_hold", "after_place"])
def test_crash_then_recover_loses_nothing(scanned, library, step):
    phone = library / "Phone" / "IMG_0001.MOV"
    original = sha(phone)
    sanitize.FAULT["at"] = step
    try:
        with pytest.raises(SystemExit):
            _clean(scanned, library, ["IMG_0001.MOV"], "private")
    finally:
        sanitize.FAULT["at"] = None
    journal.recover(scanned)
    files = tree(library)
    assert not any(TMP_PREFIX in p for p in files)
    hashes = {hashlib.sha256(b).hexdigest() for b in files.values()}
    assert original in hashes                      # the original survives, in place or in Holding
    unfinished = scanned.one("SELECT COUNT(*) n FROM operations WHERE state NOT IN ('done','rolled_back','failed','skipped','undone')")
    assert unfinished["n"] == 0
    if step == "after_write":
        assert sha(phone) == original              # rolled back: untouched in place
    else:
        assert phone.exists() and sha(phone) != original   # finished: cleaned file in place


def test_not_enough_space_is_refused_up_front(scanned, library, monkeypatch):
    before = video_files(library)
    monkeypatch.setattr(sanitize, "free_space", lambda p: 10 * 1024 * 1024)
    _, res = _clean(scanned, library, ["IMG_0001.MOV"], "clean")
    assert res[0].outcome == "skipped" and "free space" in res[0].message
    assert video_files(library) == before


@pytest.mark.skipif(os.name != "posix" or os.geteuid() != 0, reason="needs a tiny RAM drive")
def test_drive_filling_up_mid_write(library_template, tmp_path, monkeypatch):
    from clarity.core.db import Database
    src_size = (library_template / "Phone" / "IMG_0001.MOV").stat().st_size
    mnt = tmp_path / "tiny"
    mnt.mkdir()
    subprocess.run(["mount", "-t", "tmpfs", "-o", f"size={src_size // 1024 + 300}k", "tmpfs", str(mnt)], check=True)
    try:
        monkeypatch.setenv("CLARITY_HOME", str(tmp_path / "home"))
        lib = mnt / "lib"
        lib.mkdir()
        src = library_template / "Phone" / "IMG_0001.MOV"
        (lib / "IMG_0001.MOV").write_bytes(src.read_bytes()[:])
        db = Database()
        scan.scan(db, str(lib))
        monkeypatch.setattr(sanitize, "free_space", lambda p: 10**12)   # pretend the up-front check passed
        before = sha(lib / "IMG_0001.MOV")
        _, res = sanitize.clean_files(db, str(lib), [str(lib / "IMG_0001.MOV")], sanitize.profile("compatibility"), "compatibility")
        assert res[0].outcome == "failed"
        assert "space" in res[0].message.lower()
        assert sha(lib / "IMG_0001.MOV") == before
        assert not any(TMP_PREFIX in p for p in tree(lib))
    finally:
        subprocess.run(["umount", str(mnt)], check=False)


# --- Renaming --------------------------------------------------------------------------------------

def test_rename_and_undo(scanned, library):
    p = library / "Downloads" / "IMG_0001 - Copy.MOV"
    new = sanitize.rename_plan(str(p), "mov")
    assert new and "Copy" not in new
    batch, res = sanitize.rename_files(scanned, str(library), [(str(p), new)])
    assert res[0].outcome == "cleaned" and not p.exists()
    journal.undo_batch(scanned, batch)
    assert p.exists()


# --- Duplicates ------------------------------------------------------------------------------------

def test_duplicates_found_and_best_kept(scanned, library):
    rid = scanned.root_id(str(library), False)
    groups = dupes.find_duplicates(scanned, rid)
    assert len(groups) == 1
    g = groups[0]
    names = sorted(os.path.basename(m.path) for m in g.members)
    assert names == ["IMG_0001 - Copy.MOV", "IMG_0001.MOV", "small version.mp4"]
    assert os.path.basename(g.keep) in ("IMG_0001.MOV", "IMG_0001 - Copy.MOV")
    assert g.reasons


def test_distinct_videos_not_matched(scanned, library):
    rid = scanned.root_id(str(library), False)
    for g in dupes.find_duplicates(scanned, rid):
        names = {os.path.basename(m.path) for m in g.members}
        assert not names & {"été 日本.mp4", "old.avi", "really mkv.mp4"}


def test_not_duplicates_remembered(scanned, library):
    rid = scanned.root_id(str(library), False)
    g = dupes.find_duplicates(scanned, rid)[0]
    small = next(m.path for m in g.members if m.path.endswith("small version.mp4"))
    dupes.mark_not_duplicates(scanned, [g.keep, small])
    dupes.mark_not_duplicates(scanned, [m.path for m in g.members if m.path != g.keep and m.path != small] + [small])
    names = [{os.path.basename(m.path) for m in x.members} for x in dupes.find_duplicates(scanned, rid)]
    assert all("small version.mp4" not in n for n in names)


def test_quarantine_restore_and_purge_rules(scanned, library):
    copy = library / "Downloads" / "IMG_0001 - Copy.MOV"
    data = copy.read_bytes()
    batch, notes = dupes.quarantine(scanned, str(library), [str(copy)])
    assert not notes and not copy.exists()
    items = journal.held_items(scanned, str(library))
    q = [i for i in items if i.area == "quarantine"]
    assert len(q) == 1 and open(q[0].path, "rb").read() == data
    # Undo puts it back.
    journal.undo_batch(scanned, batch)
    assert copy.read_bytes() == data
    # Purge needs confirmation and never touches anything outside the Clarity folders.
    dupes.quarantine(scanned, str(library), [str(copy)])
    q = [i for i in journal.held_items(scanned, str(library)) if i.area == "quarantine"]
    with pytest.raises(PermissionError):
        journal.purge_items(scanned, str(library), q, confirmed=False)
    outside = journal.HeldItem(str(library / "Phone" / "IMG_0001.MOV"), 1, "quarantine", None, None, "")
    n, freed, notes = journal.purge_items(scanned, str(library), [outside], confirmed=True)
    assert n == 0 and notes and (library / "Phone" / "IMG_0001.MOV").exists()
    sneaky = journal.HeldItem(str(library / QUARANTINE_DIR / ".." / "Phone" / "IMG_0001.MOV"), 1, "quarantine", None, None, "")
    n, _, _ = journal.purge_items(scanned, str(library), [sneaky], confirmed=True)
    assert n == 0 and (library / "Phone" / "IMG_0001.MOV").exists()
    n, freed, notes = journal.purge_items(scanned, str(library), q, confirmed=True)
    assert n == 1 and not os.path.exists(q[0].path)


def test_interrupted_quarantine_recovers(scanned, library):
    copy = library / "Downloads" / "IMG_0001 - Copy.MOV"
    sanitize.FAULT["at"] = "after_quarantine"
    try:
        with pytest.raises(SystemExit):
            dupes.quarantine(scanned, str(library), [str(copy)])
    finally:
        sanitize.FAULT["at"] = None
    journal.recover(scanned)
    op = scanned.one("SELECT * FROM operations WHERE kind='quarantine'")
    assert op["state"] == "done" and os.path.exists(op["held_path"])


# --- Convert to MP4 ---------------------------------------------------------------------------------

def _ff(*args):
    subprocess.run([find_tool("ffmpeg"), "-nostdin", "-v", "error", "-y", *map(str, args)], check=True)


def _probe(path, what="stream=codec_name"):
    return subprocess.run([find_tool("ffprobe"), "-v", "error", "-show_entries", what, "-of", "csv=p=0", str(path)],
                          capture_output=True, text=True).stdout.replace(",", " ").split()


def _frames(path, m):
    out = subprocess.run([find_tool("ffmpeg"), "-v", "error", "-i", str(path), "-map", m, "-c", "copy", "-f", "framemd5", "-"],
                         capture_output=True, text=True, check=True).stdout
    return [",".join(x.split(",")[4:6]).strip() for x in out.splitlines() if x and not x.startswith("#")]


def test_convert_to_mp4_copies_the_picture_and_fixes_the_sound(db, library, tmp_path):
    movies = library / "Movies"
    movies.mkdir()
    srt = tmp_path / "s.srt"
    srt.write_text("1\n00:00:00,500 --> 00:00:02,000\nHello\n")
    mkv = movies / "Night Film (2019).mkv"
    _ff("-f", "lavfi", "-t", 3, "-i", "testsrc2=s=320x240:r=24", "-f", "lavfi", "-t", 3, "-i", "sine=f=440:sample_rate=48000",
        "-i", srt, "-map", "0:v", "-map", "1:a", "-map", "1:a", "-map", "2:s",
        "-c:v", "libx264", "-preset", "veryfast", "-bf", "2", "-c:a:0", "ac3", "-c:a:1", "dca", "-strict", "-2",
        "-c:s", "srt", "-metadata:s:a:1", "language=fre", "-metadata", "title=Night Film", mkv)
    original = sha(mkv)
    picture = _frames(mkv, "0:v")
    scan.scan(db, str(library))
    batch, res = _clean(db, library, ["Night Film (2019).mkv"], "mp4")
    assert res[0].outcome == "cleaned", res[0].message
    out = res[0].new_path
    assert out.endswith("Night Film (2019).mp4")
    assert _probe(out) == ["h264", "ac3", "aac", "mov_text"]
    assert _frames(out, "0:v") == picture                     # the picture is copied, frame for frame
    assert _frames(out, "0:a:0") == _frames(next(library.rglob("Night Film (2019).mkv")), "0:a:0")
    assert "Night Film" in " ".join(_probe(out, "format_tags=title"))   # Convert keeps the details
    held = [p for p in tree(library / HOLDING_DIR) if p.endswith(".mkv")]
    assert held and sha(library / HOLDING_DIR / held[0]) == original
    assert journal.undo_batch(db, batch) == []
    assert sha(mkv) == original and not (movies / "Night Film (2019).mp4").exists()


def test_convert_to_mp4_explains_what_it_leaves_alone(db, library):
    _ff("-f", "lavfi", "-t", 1, "-i", "testsrc2=s=160x120:r=15", "-c:v", "libvpx", "-b:v", "200k", library / "clip.webm")
    scan.scan(db, str(library))
    paths = {r["name"]: r["path"] for r in db.query("SELECT path, name FROM files")}
    opts = sanitize.profile("mp4")
    assert "Compatibility" in sanitize.plan_file(paths["clip.webm"], opts).skip
    assert sanitize.plan_file(paths["été 日本.mp4"], opts).skip == "Already MP4."
    assert sanitize.plan_file(paths["really mkv.mp4"], opts).out_fmt == "mp4"   # an MKV with the wrong extension
