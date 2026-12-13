"""Small building blocks shared by the pages."""
from __future__ import annotations

import threading
import traceback

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSizePolicy, QToolButton,
                               QVBoxLayout, QWidget)


def label(text: str = "", role: str | None = None, wrap: bool = False, selectable: bool = False) -> QLabel:
    lab = QLabel(text)
    if role:
        lab.setProperty("role", role)
        if role.startswith("badge"):
            lab.setFixedHeight(20)
            lab.setAlignment(Qt.AlignCenter)
    lab.setWordWrap(wrap)
    if selectable:
        lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return lab


def button(text: str, kind: str | None = None, slot=None) -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setProperty("kind", kind)
    b.setCursor(Qt.PointingHandCursor)
    if slot:
        b.clicked.connect(slot)
    return b


def restyle(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


class Card(QFrame):
    def __init__(self, parent=None, margins=(18, 16, 18, 16), spacing=8):
        super().__init__(parent)
        self.setObjectName("Card")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(*margins)
        self.lay.setSpacing(spacing)


def rule() -> QFrame:
    f = QFrame()
    f.setObjectName("Rule")
    return f


def hbox(*items, spacing=8, margins=(0, 0, 0, 0)) -> QHBoxLayout:
    h = QHBoxLayout()
    h.setSpacing(spacing)
    h.setContentsMargins(*margins)
    for it in items:
        if it is None:
            h.addStretch(1)
        elif isinstance(it, int):
            h.addSpacing(it)
        elif isinstance(it, QWidget):
            h.addWidget(it)
        else:
            h.addLayout(it)
    return h


def vbox(*items, spacing=8, margins=(0, 0, 0, 0)) -> QVBoxLayout:
    v = QVBoxLayout()
    v.setSpacing(spacing)
    v.setContentsMargins(*margins)
    for it in items:
        if it is None:
            v.addStretch(1)
        elif isinstance(it, int):
            v.addSpacing(it)
        elif isinstance(it, QWidget):
            v.addWidget(it)
        else:
            v.addLayout(it)
    return v


class Collapsible(QWidget):
    """A header with a count that opens to show its contents. Starts closed."""

    def __init__(self, title: str, count: int | None = None, alert: bool = False, open_: bool = False, parent=None):
        super().__init__(parent)
        self.toggle = QToolButton()
        self.toggle.setText(title)
        self.toggle.setCheckable(True)
        self.toggle.setChecked(open_)
        self.toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.DownArrow if open_ else Qt.RightArrow)
        self.toggle.setCursor(Qt.PointingHandCursor)
        self.toggle.toggled.connect(self._toggled)
        self.badge = label("", "badge-alert" if alert else "badge")
        self.set_count(count)
        self.body = QWidget()
        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(22, 4, 0, 6)
        self.body_lay.setSpacing(6)
        self.body.setVisible(open_)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(hbox(self.toggle, self.badge, None))
        lay.addWidget(self.body)

    def set_count(self, n):
        self.badge.setVisible(n is not None)
        if n is not None:
            self.badge.setText(f"{n:,}")

    def _toggled(self, on):
        self.toggle.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
        self.body.setVisible(on)


# ---------------------------------------------------------------------------------------------------
# Background work
# ---------------------------------------------------------------------------------------------------

class _Signals(QObject):
    progress = Signal(object)
    done = Signal(object)
    failed = Signal(str)


class Job(QRunnable):
    """Runs fn(progress=..., cancel=...) on a worker thread and reports back on the main thread."""

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.signals = _Signals()
        self.cancel = threading.Event()
        self.setAutoDelete(False)

    def run(self):
        try:
            res = self.fn(*self.args, progress=lambda *a: self.signals.progress.emit(a), cancel=self.cancel,
                          **self.kwargs)
            self.signals.done.emit(res)
        except Exception as e:  # shown to the person in plain words; details go to the log
            from ..core.tools import Cancelled
            if isinstance(e, Cancelled):
                self.signals.failed.emit("cancelled")
            else:
                import logging
                logging.getLogger("clarity").error("Job failed\n%s", traceback.format_exc())
                self.signals.failed.emit(str(e) or type(e).__name__)


_jobs: set[Job] = set()


def start(job: Job, on_done=None, on_progress=None, on_failed=None) -> Job:
    _jobs.add(job)
    if on_done:
        job.signals.done.connect(on_done)
    if on_progress:
        job.signals.progress.connect(on_progress)
    job.signals.failed.connect(on_failed or (lambda msg: None))
    job.signals.done.connect(lambda *_: _jobs.discard(job))
    job.signals.failed.connect(lambda *_: _jobs.discard(job))
    QThreadPool.globalInstance().start(job)
    return job


def busy() -> bool:
    return bool(_jobs)


def confirm(parent, title: str, text: str, ok: str, danger: bool = False, detail: str | None = None) -> bool:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    if detail:
        box.setInformativeText(detail)
    yes = box.addButton(ok, QMessageBox.AcceptRole)
    yes.setProperty("kind", "danger" if danger else "primary")
    box.addButton("Cancel", QMessageBox.RejectRole)
    box.setDefaultButton(box.buttons()[-1] if danger else yes)
    box.exec()
    return box.clickedButton() is yes


def info(parent, title: str, text: str, detail: str | None = None):
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    if detail:
        box.setInformativeText(detail)
    box.exec()


def expanding(w: QWidget) -> QWidget:
    w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    return w
