"""Drive the app window the way a person would: open a folder, clean up, undo, find duplicates,
quarantine, put back, delete for good. Runs offscreen; confirmation dialogs are answered by the test."""
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from conftest import tree  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def wait_until(cond, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        loop = QEventLoop()
        QTimer.singleShot(50, loop.quit)
        loop.exec()
        if cond():
            return True
    raise AssertionError("timed out")


@pytest.fixture
def window(qapp, library, monkeypatch):
    from clarity.ui import app as appmod
    from clarity.ui.pages import cleanup, duplicates, history

    answers = []
    for mod in (cleanup, duplicates, history):
        monkeypatch.setattr(mod, "confirm", lambda *a, **k: answers.append(a[1]) or True)
        monkeypatch.setattr(mod, "info", lambda *a, **k: None)
    state = appmod.State()
    appmod.apply_theme(qapp, state)
    state.reapply_theme = lambda: appmod.apply_theme(qapp, state)
    win = appmod.MainWindow(state)
    win.show()
    before = tree(library)
    win.open_folder(str(library))
    wait_until(lambda: win.stack.currentWidget() is win.library)
    win.answers = answers
    yield win, state, library, before
    win.close()


def _only_media(t):
    from clarity.core.scan import HOLDING_DIR, QUARANTINE_DIR
    return {k: v for k, v in t.items() if not k.startswith((HOLDING_DIR, QUARANTINE_DIR))}


def test_clean_up_and_undo(window):
    win, state, root, before = window
    gps = str(root / "Phone" / "IMG_0001.MOV")
    cp = win.library.pages["clean"]
    state.selection_for_cleanup.emit([gps], "private")
    state.go.emit("clean")
    assert win.library.stack.currentWidget() is cp
    assert cp.profile == "private" and cp._targets() == [gps]
    cp.run()
    wait_until(lambda: cp.job is None)
    assert cp.undo_btn.isVisible()
    assert tree(root)[os.path.relpath(gps, root)] != before[os.path.relpath(gps, root)]
    hist = win.library.pages["history"]
    win.library.show_page("history")
    assert hist.table.rowCount() == 1
    cp._undo()
    assert _only_media(tree(root)) == _only_media(before)
    win.library.show_page("history")
    assert hist.table.item(0, 2).text() == "Undone"


def test_duplicates_quarantine_put_back_and_delete(window):
    win, state, root, before = window
    dp = win.library.pages["dupes"]
    win.library.show_page("dupes")
    dp.lookalikes.setChecked(True)
    dp.find()
    wait_until(lambda: dp.job is None)
    assert len(dp.groups) == 1
    extras = len(dp.groups[0].members) - 1
    dp.quarantine_all()
    assert any("Quarantine" in a for a in win.answers)
    aside = win.library.pages["aside"]
    win.library.show_page("aside")
    assert aside.table.rowCount() == extras
    aside.table.selectAll()
    aside.restore()
    assert _only_media(tree(root)) == _only_media(before)

    dp.find()
    wait_until(lambda: dp.job is None)
    dp.quarantine_all()
    win.library.show_page("aside")
    aside.table.selectAll()
    aside.purge()
    assert aside.table.rowCount() == 0
    assert len(_only_media(tree(root))) == len(_only_media(before)) - extras


def test_files_search_and_issue_filter(window):
    win, state, root, before = window
    fp = win.library.pages["files"]
    win.library.show_page("files")
    total = fp.proxy.rowCount()
    fp.search.setText("img_0001")
    assert fp.proxy.rowCount() == 2
    fp.search.clear()
    assert fp.proxy.rowCount() == total
    state.filter_files.emit("gps")
    assert 0 < fp.proxy.rowCount() < total


def test_movies_and_shows_card(window):
    import shutil
    from clarity.core import scan
    win, state, root, before = window
    ep = root / "Downloads" / "Breaking.Bad.S02E03.Bit.by.a.Dead.Bee.720p.mp4"
    shutil.copy2(root / "Downloads" / "small version.mp4", ep)
    scan.rescan_paths(state.db, str(root), [str(ep)])
    state.library_changed.emit()
    cp = win.library.pages["clean"]
    win.library.show_page("clean")
    cp.pick_profile("library")
    assert cp.arrange.isVisible() and cp.arrange.isChecked()
    assert not cp.custom.isEnabled() and not cp.dest_copy.isVisible()
    cp.pick_profile("clean")
    assert cp.dest_copy.isVisible() and not cp.arrange.isVisible()
    cp.pick_profile("library")
    plans = {}
    cp._show_plan = lambda p: plans.update({os.path.basename(a): (b, c) for a, b, c in p})
    cp.preview()
    wait_until(lambda: plans)
    what, change = plans[ep.name]
    assert change and "Shows" in what and "S02E03" in what
    assert plans["IMG_0001.MOV"][1] is False
    cp.run()
    wait_until(lambda: cp.job is None)
    new = root / "Shows" / "Breaking Bad" / "Season 02" / "Breaking Bad - S02E03 - Bit by a Dead Bee.mp4"
    assert new.exists() and not ep.exists()
    assert (root / "Phone" / "IMG_0001.MOV").exists()
    cp._undo()
    assert ep.exists() and not (root / "Shows").exists()
