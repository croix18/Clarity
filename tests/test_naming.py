"""Reading movie and episode names offline, and moving them into the standard layout with undo."""
import os
import shutil

import pytest

from clarity.core import journal, naming

R = os.path.join(os.sep, "lib")


def plan(rel, arrange=True):
    new, what = naming.plan(os.path.join(R, *rel.split("/")), R, arrange)
    return (os.path.relpath(new, R).replace(os.sep, "/") if new else None), what


@pytest.mark.parametrize("rel, want", [
    ("Inception.2010.1080p.BluRay.x264-SPARKS.mkv", "Movies/Inception (2010)/Inception (2010).mkv"),
    ("Top Gun Maverick [2022] [1080p] [YTS.MX].mp4", "Movies/Top Gun Maverick (2022)/Top Gun Maverick (2022).mp4"),
    ("Downloads/the.matrix.1999.720p.web-dl.mkv", "Movies/The Matrix (1999)/The Matrix (1999).mkv"),
    ("Movies/Heat 1995.mkv", "Movies/Heat (1995)/Heat (1995).mkv"),
    ("The.Office.US.S02E03.The.Fire.720p.HDTV.x264.mkv",
     "Shows/The Office (US)/Season 02/The Office (US) - S02E03 - The Fire.mkv"),
    ("Breaking Bad 2x03.mkv", "Shows/Breaking Bad/Season 02/Breaking Bad - S02E03.mkv"),
    ("Friends.S01E01E02.mkv", "Shows/Friends/Season 01/Friends - S01E01-E02.mkv"),
    ("Bluey/Season 1/03.mkv", "Shows/Bluey/Season 01/Bluey - S01E03.mkv"),
])
def test_names_read(rel, want):
    assert plan(rel)[0] == want


@pytest.mark.parametrize("rel", [
    "IMG_0412.MOV", "VID_20240704_213000.mp4", "Trip to Paris 2019.mp4", "Paris 2019 with Mom.mov",
    "Birthday 2023-05-01.mp4", "PXL_20231225_101010.mp4",
])
def test_home_videos_left_alone(rel):
    assert plan(rel)[0] is None


def test_in_place_when_not_sorting():
    assert plan("Downloads/Inception.2010.1080p.BluRay.x264-SPARKS.mkv", arrange=False)[0] == \
        "Downloads/Inception (2010).mkv"


def test_already_named_well():
    new, what = plan("Movies/Inception (2010)/Inception (2010).mkv")
    assert new is None and "already" in what


def test_organize_moves_subtitles_and_undo_puts_back(scanned, library):
    src = library / "Downloads" / "small version.mp4"
    dl = library / "Downloads" / "Show Downloads"
    dl.mkdir()
    ep = dl / "The.Office.US.S02E03.The.Fire.720p.HDTV.x264.mp4"
    mv = library / "Inception.2010.1080p.BluRay.x264-SPARKS.mp4"
    shutil.copy2(src, ep)
    shutil.copy2(src, mv)
    (dl / "The.Office.US.S02E03.The.Fire.720p.HDTV.x264.en.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n")
    batch, res = naming.organize(scanned, str(library), [str(ep), str(mv)])
    assert [r.outcome for r in res] == ["cleaned", "cleaned"]
    show = library / "Shows" / "The Office (US)" / "Season 02"
    assert (show / "The Office (US) - S02E03 - The Fire.mp4").exists()
    assert (show / "The Office (US) - S02E03 - The Fire.en.srt").exists()
    assert (library / "Movies" / "Inception (2010)" / "Inception (2010).mp4").exists()
    assert not dl.exists()  # the emptied download folder is tidied away
    assert (library / "Downloads").exists()  # but folders that still hold files stay
    journal.undo_batch(scanned, batch)
    assert ep.exists() and mv.exists()
    assert (dl / "The.Office.US.S02E03.The.Fire.720p.HDTV.x264.en.srt").exists()
    assert not (library / "Shows").exists() and not (library / "Movies").exists()
