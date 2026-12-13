"""The main window: a start screen, then the library with its pages."""
from __future__ import annotations

import logging
import os
import sys

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QFont, QGuiApplication, QIcon
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFileDialog, QFrame, QHBoxLayout, QListWidget,
                               QListWidgetItem, QMainWindow, QProgressBar, QStackedWidget, QVBoxLayout, QWidget)

from ..core import journal, scan
from ..core.db import data_dir
from ..core.tools import ToolMissing, tool_status
from . import theme
from .state import State
from .widgets import Job, button, hbox, info, label, start, vbox

log = logging.getLogger("clarity")


# ---------------------------------------------------------------------------------------------------

class StartPage(QWidget):
    def __init__(self, state: State, choose):
        super().__init__()
        self.setObjectName("Start")
        self.state, self.choose = state, choose
        self.setAcceptDrops(True)
        title = label("Clarity", "display")
        title.setAlignment(Qt.AlignCenter)
        pick = button("Choose a folder", "primary", self._pick)
        pick.setMinimumWidth(220)
        pick.setMinimumHeight(40)
        self.recent = QListWidget()
        self.recent.setMaximumWidth(520)
        self.recent.setMinimumWidth(420)
        self.recent.itemActivated.connect(lambda it: self.choose(it.data(Qt.UserRole)))
        self.recent.itemClicked.connect(lambda it: self.choose(it.data(Qt.UserRole)))
        self.recent_title = label("Recent", "faint")
        col = vbox(None, title, 18, hbox(None, pick, None), 36, hbox(None, self.recent_title, None),
                   hbox(None, self.recent, None), None, spacing=6, margins=(40, 40, 40, 40))
        self.setLayout(col)
        self.refresh()

    def refresh(self):
        self.recent.clear()
        roots = [r for r in (self.state.setting("recent", []) or []) if os.path.isdir(r)]
        for r in roots[:6]:
            it = QListWidgetItem(f"{os.path.basename(r) or r}\n{r}")
            it.setData(Qt.UserRole, r)
            self.recent.addItem(it)
        self.recent.setVisible(bool(roots))
        self.recent_title.setVisible(bool(roots))
        self.recent.setFixedHeight(min(6, len(roots)) * 58 + 8)

    def _pick(self):
        d = QFileDialog.getExistingDirectory(self, "Choose a folder of videos")
        if d:
            self.choose(d)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if os.path.isdir(p):
                self.choose(p)
                return


class ScanPage(QWidget):
    """Shown while a folder is read."""

    def __init__(self, cancel):
        super().__init__()
        self.setObjectName("Page")
        self.title = label("Reading your videos", "title")
        self.title.setAlignment(Qt.AlignCenter)
        self.bar = QProgressBar()
        self.bar.setFixedWidth(420)
        self.detail = label("", "muted")
        self.detail.setAlignment(Qt.AlignCenter)
        self.detail.setFixedWidth(520)
        self.cancel_btn = button("Cancel", None, cancel)
        self.setLayout(vbox(None, self.title, 18, hbox(None, self.bar, None), hbox(None, self.detail, None), 18,
                            hbox(None, self.cancel_btn, None), None, margins=(40, 40, 40, 40)))

    def update(self, phase, done, total, item):
        name = os.path.basename(item) if item else ""
        if not total:
            self.bar.setMaximum(0)
            self.detail.setText(f"Looking for videos · {done:,} found" if done else "Looking for videos")
            return
        self.bar.setMaximum(total)
        self.bar.setValue(done)
        self.detail.setText(f"{done:,} of {total:,}" + (f" · {name}" if name else ""))


# ---------------------------------------------------------------------------------------------------

PAGES = [("overview", "Overview"), ("files", "Files"), ("clean", "Clean up"), ("dupes", "Duplicates"),
         ("history", "History"), ("aside", "Set aside"), ("settings", "Settings")]


class LibraryView(QWidget):
    def __init__(self, state: State, change_folder, rescan):
        super().__init__()
        self.state = state
        from .pages.cleanup import CleanupPage
        from .pages.duplicates import DuplicatesPage
        from .pages.files import FilesPage
        from .pages.history import AsidePage, HistoryPage
        from .pages.overview import OverviewPage
        from .pages.settings import SettingsPage
        self.pages = {
            "overview": OverviewPage(state, rescan), "files": FilesPage(state), "clean": CleanupPage(state),
            "dupes": DuplicatesPage(state), "history": HistoryPage(state), "aside": AsidePage(state),
            "settings": SettingsPage(state),
        }
        side = QFrame()
        side.setObjectName("Sidebar")
        side.setFixedWidth(208)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(14, 22, 14, 16)
        sl.setSpacing(2)
        self.folder_name = label("", "heading", wrap=True)
        sl.addWidget(self.folder_name)
        sl.addSpacing(14)
        self.nav = QButtonGroup(self)
        self.nav_buttons = {}
        for key, name in PAGES:
            b = button(name, "nav")
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self.show_page(k))
            self.nav.addButton(b)
            self.nav_buttons[key] = b
            if key == "settings":
                sl.addStretch(1)
            sl.addWidget(b)
        sl.addSpacing(6)
        sl.addWidget(button("Change folder", "quiet", change_folder), 0, Qt.AlignLeft)
        self.stack = QStackedWidget()
        for p in self.pages.values():
            self.stack.addWidget(p)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(side)
        lay.addWidget(self.stack, 1)
        state.go.connect(self.show_page)
        state.folder_opened.connect(lambda r: self.folder_name.setText(os.path.basename(r) or r))

    def show_page(self, key):
        self.nav_buttons[key].setChecked(True)
        page = self.pages[key]
        self.stack.setCurrentWidget(page)
        if hasattr(page, "shown"):
            page.shown()


class MainWindow(QMainWindow):
    def __init__(self, state: State):
        super().__init__()
        self.state = state
        self.setWindowTitle("Clarity")
        self.resize(1280, 820)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            w = max(1280, min(1600, int(avail.width() * 0.85)))
            h = max(820, min(1000, int(avail.height() * 0.85)))
            self.resize(min(w, avail.width()), min(h, avail.height()))
        self.setMinimumSize(980, 640)
        self.stack = QStackedWidget()
        self.start_page = StartPage(state, self.open_folder)
        self.scan_page = ScanPage(self._cancel_scan)
        self.library = LibraryView(state, self.change_folder, self.rescan)
        for w in (self.start_page, self.scan_page, self.library):
            self.stack.addWidget(w)
        self.setCentralWidget(self.stack)
        self.job = None

    def change_folder(self):
        self.start_page.refresh()
        self.stack.setCurrentWidget(self.start_page)

    def open_folder(self, path: str):
        if not os.path.isdir(path):
            info(self, "Folder not found", "That folder isn't there any more.")
            return
        self.state.open(path)
        self.rescan(first=True)

    def rescan(self, first=False):
        self.scan_page.title.setText("Reading your videos")
        self.scan_page.update("", 0, 0, "")
        self.stack.setCurrentWidget(self.scan_page)
        deep = bool(self.state.setting("deep_check", False))
        self.job = start(Job(scan.scan, self.state.db, self.state.root, deep=deep),
                         on_done=self._scanned, on_progress=lambda a: self.scan_page.update(*a),
                         on_failed=self._scan_failed)

    def _cancel_scan(self):
        if self.job:
            self.job.cancel.set()
            self.scan_page.detail.setText("Stopping…")

    def _scanned(self, result):
        self.job = None
        self.state.library_changed.emit()
        self.stack.setCurrentWidget(self.library)
        self.library.show_page("overview")
        if result.errors:
            log.warning("Scan problems: %s", result.errors[:20])

    def _scan_failed(self, msg):
        self.job = None
        if msg != "cancelled":
            info(self, "Couldn't read the folder", msg)
        self.state.library_changed.emit()
        if self.state.db.one("SELECT 1 FROM files WHERE root_id=? LIMIT 1", (self.state.root_id,)):
            self.stack.setCurrentWidget(self.library)
            self.library.show_page("overview")
        else:
            self.change_folder()


# ---------------------------------------------------------------------------------------------------

def apply_theme(app: QApplication, state: State):
    c = theme.colors(state.setting("theme", "system"))
    app.setPalette(theme.palette(c))
    app.setStyleSheet(theme.stylesheet(c))
    app.setProperty("clarity_colors", c)
    state.theme_changed.emit()


def setup_logging():
    d = data_dir()
    d.mkdir(parents=True, exist_ok=True)
    from logging.handlers import RotatingFileHandler
    handler = RotatingFileHandler(d / "clarity.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8")
    logging.basicConfig(handlers=[handler], level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv
    setup_logging()
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv)
    app.setApplicationName("Clarity")
    app.setOrganizationName("Clarity")
    app.setStyle("Fusion")
    icon = os.path.join(os.path.dirname(theme.FONTS), "clarity.ico")
    if os.path.exists(icon):
        app.setWindowIcon(QIcon(icon))
    theme.load_fonts()
    app.setFont(QFont(theme.SANS, 10))
    state = State()
    apply_theme(app, state)
    state.theme_changed.connect(lambda: None)
    try:
        QGuiApplication.styleHints().colorSchemeChanged.connect(
            lambda *_: state.setting("theme", "system") == "system" and apply_theme(app, state))
    except AttributeError:
        pass
    app.setProperty("clarity_apply_theme", None)
    win = MainWindow(state)
    state.reapply_theme = lambda: apply_theme(app, state)
    win.show()

    missing = [k for k, v in tool_status().items() if not v]
    if missing:
        info(win, "Missing parts", "Clarity can't find " + ", ".join(missing) + ".",
             "Reinstall Clarity, or put them in the bin folder next to it.")
    notes = journal.recover(state.db)
    if notes:
        info(win, "Finished an interrupted job", "Clarity was closed partway through a job last time. "
             "Everything has been put right and nothing was lost.", "\n".join(notes[:12]))
    if len(argv) > 1 and os.path.isdir(argv[1]):
        QTimer.singleShot(0, lambda: win.open_folder(argv[1]))
    return app.exec()
