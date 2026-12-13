"""Duplicates: copies of the same video side by side, which one to keep and why."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QHBoxLayout, QListWidget, QListWidgetItem, QProgressBar,
                               QRadioButton, QScrollArea, QSplitter, QVBoxLayout, QWidget)

from ...core import dupes, report
from ..widgets import Card, Job, button, confirm, hbox, info, label, start, vbox

RELATION = {"identical": "Identical copy", "same video": "Same video, different container", "look-alike": "Look-alike"}


class DuplicatesPage(QWidget):
    def __init__(self, state):
        super().__init__()
        self.setObjectName("Page")
        self.state = state
        self.groups: list[dupes.Group] = []
        self.choice: dict[int, str] = {}
        self.job = None
        self.lookalikes = QCheckBox("Include look-alikes")
        self.lookalikes.setChecked(True)
        self.find_btn = button("Find duplicates", "primary", self.find)
        self.all_btn = button("Quarantine all extra copies", None, self.quarantine_all)
        self.all_btn.hide()
        self.bar = QProgressBar()
        self.bar.setFixedWidth(260)
        self.bar.hide()
        self.status = label("", "muted")
        self.list = QListWidget()
        self.list.setMinimumWidth(260)
        self.list.setMaximumWidth(380)
        self.list.currentRowChanged.connect(self.show_group)
        self.detail = QScrollArea()
        self.detail.setWidgetResizable(True)
        self.detail_inner = QWidget()
        self.detail_lay = QVBoxLayout(self.detail_inner)
        self.detail_lay.setContentsMargins(20, 0, 0, 0)
        self.detail.setWidget(self.detail_inner)
        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.list)
        split.addWidget(self.detail)
        split.setStretchFactor(1, 1)
        split.setHandleWidth(1)
        self.split = split
        split.hide()
        lay = vbox(hbox(label("Duplicates", "title"), None, self.lookalikes, self.find_btn), 14,
                   hbox(self.status, self.bar, None, self.all_btn), 12, split,
                   spacing=0, margins=(36, 30, 36, 24))
        lay.setStretch(4, 1)
        self.setLayout(lay)
        state.folder_opened.connect(lambda *_: self._reset())

    def _reset(self):
        self.groups = []
        self.list.clear()
        self.split.hide()
        self.all_btn.hide()
        self.status.setText("")

    def find(self):
        if not self.state.root_id or self.job:
            return
        self.find_btn.setEnabled(False)
        self.bar.show()
        self.bar.setMaximum(0)
        self.status.setText("Comparing videos…")
        self.job = start(Job(dupes.find_duplicates, self.state.db, self.state.root_id,
                             lookalikes=self.lookalikes.isChecked()),
                         on_done=self._found, on_progress=self._progress, on_failed=self._failed)

    def _progress(self, a):
        phase, done, total, name = a
        self.status.setText(phase + ("…" if not total else f" · {done:,} of {total:,}"))
        self.bar.setMaximum(total or 0)
        self.bar.setValue(done)

    def _failed(self, msg):
        self.job = None
        self.bar.hide()
        self.find_btn.setEnabled(True)
        self.status.setText("Stopped." if msg == "cancelled" else msg)

    def _found(self, groups):
        self.job = None
        self.bar.hide()
        self.find_btn.setEnabled(True)
        self.find_btn.setText("Search again")
        self.groups = groups
        self.choice = {g.id: g.keep for g in groups}
        self._fill_list()

    def _fill_list(self):
        self.list.clear()
        if not self.groups:
            self.status.setText("No duplicates found.")
            self.split.hide()
            self.all_btn.hide()
            return
        total = sum(g.reclaim for g in self.groups)
        extra = sum(len(g.members) - 1 for g in self.groups)
        self.status.setText(f"{len(self.groups):,} sets · {extra:,} extra copies · {report.human_size(total)} to free")
        for g in self.groups:
            keep = next(m for m in g.members if m.path == self.choice[g.id])
            it = QListWidgetItem(f"{keep.rec['name']}\n{len(g.members)} copies · {report.human_size(g.reclaim)}")
            self.list.addItem(it)
        self.split.show()
        self.all_btn.show()
        self.list.setCurrentRow(0)

    def show_group(self, row):
        _clear(self.detail_lay)
        if row < 0 or row >= len(self.groups):
            return
        g = self.groups[row]
        keep_path = self.choice[g.id]
        kinds = {m.relation for m in g.members if m.path != g.keep}
        title = "Identical copies" if g.kind == "identical" else (
            "The same video in different files" if g.kind == "same video" else "Versions of the same video")
        self.detail_lay.addWidget(label(title, "heading"))
        self.detail_lay.addSpacing(8)
        row_w = QWidget()
        row_l = QHBoxLayout(row_w)
        row_l.setContentsMargins(0, 0, 0, 0)
        row_l.setSpacing(12)
        group = QButtonGroup(row_w)
        self._thumb_labels = {}
        for m in g.members:
            row_l.addWidget(self._member_card(g, m, m.path == keep_path, group))
        row_l.addStretch(1)
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        scroller.setWidget(row_w)
        scroller.setFixedHeight(row_w.sizeHint().height() + 22)
        scroller.setFrameShape(QScrollArea.NoFrame)
        scroller.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.detail_lay.addWidget(scroller)
        self.detail_lay.addSpacing(10)
        if keep_path == g.keep:
            self.detail_lay.addWidget(label("Why this one", "faint"))
            for r in g.reasons:
                self.detail_lay.addWidget(label(r, None, wrap=True))
        else:
            self.detail_lay.addWidget(label("You picked a different copy to keep than suggested.", "muted", wrap=True))
        self.detail_lay.addSpacing(14)
        n = len(g.members) - 1
        q = button(f"Move the other {n} to Quarantine" if n > 1 else "Move the other copy to Quarantine", "primary",
                   lambda: self.quarantine(g))
        notdup = button("These aren't duplicates", "quiet", lambda: self.not_duplicates(g))
        self.detail_lay.addLayout(hbox(q, notdup, None))
        self.detail_lay.addStretch(1)
        for m in g.members:
            start(Job(_thumb, m.path, m.rec.get("duration"), self.state.thumbs), on_done=self._thumb_ready)

    def _member_card(self, g, m, is_keep, group):
        r = m.rec
        c = Card(margins=(14, 14, 14, 14), spacing=4)
        c.setFixedWidth(236)
        c.setProperty("selected", "true" if is_keep else "false")
        th = label("")
        th.setFixedSize(208, 117)
        th.setAlignment(Qt.AlignCenter)
        self._thumb_labels[m.path] = th
        c.lay.addWidget(th)
        c.lay.addSpacing(4)
        c.lay.addLayout(hbox(label("Keep", "badge-keep") if is_keep else label(
            RELATION.get(m.relation, "Copy") if m.path != g.keep else "Suggested", "badge"), None))
        name = label(r["name"], "heading", wrap=True)
        c.lay.addWidget(name)
        c.lay.addWidget(label(os.path.dirname(r["rel_path"]) or "Top folder", "muted", wrap=True))
        w, h = r.get("width") or 0, r.get("height") or 0
        bits = [f"{w}×{h}" if w else "", (r.get("vcodec") or "").upper().replace("H264", "H.264"),
                f"{(r.get('vbitrate') or r.get('bitrate') or 0) / 1e6:.1f} Mb/s" if (r.get('vbitrate') or r.get('bitrate')) else "",
                report.human_size(r["size"]), report.human_duration(r.get("duration")),
                f"{r.get('audio_count') or 0} audio" + (f" · {r['sub_count']} subtitles" if r.get("sub_count") else ""),
                r.get("hdr") or ""]
        c.lay.addSpacing(4)
        for b in bits:
            if b:
                c.lay.addWidget(label(b))
        for n in m.notes:
            c.lay.addWidget(label(n, "muted", wrap=True))
        if r.get("status") == "damaged":
            c.lay.addWidget(label("Damaged", "alert"))
        c.lay.addStretch(1)
        pick = QRadioButton("Keep this one")
        pick.setChecked(is_keep)
        group.addButton(pick)
        pick.toggled.connect(lambda on, p=m.path: on and self._choose(g, p))
        c.lay.addWidget(pick)
        return c

    def _choose(self, g, path):
        if self.choice.get(g.id) == path:
            return
        self.choice[g.id] = path
        row = self.groups.index(g)
        self.show_group(row)

    def _thumb_ready(self, res):
        path, img = res
        lab = getattr(self, "_thumb_labels", {}).get(path)
        if not lab or not img:
            return
        pm = QPixmap(img)
        if pm.isNull():
            return
        try:
            lab.setPixmap(pm.scaled(208, 117, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        except RuntimeError:
            pass

    def quarantine(self, g):
        keep = self.choice[g.id]
        others = [m.path for m in g.members if m.path != keep]
        batch, notes = dupes.quarantine(self.state.db, self.state.root, others)
        if notes:
            info(self, "Some copies weren't moved", "\n".join(notes[:10]))
        self._drop(g)

    def quarantine_all(self):
        others = [m.path for g in self.groups for m in g.members if m.path != self.choice[g.id]]
        size = sum(m.rec["size"] for g in self.groups for m in g.members if m.path != self.choice[g.id])
        if not confirm(self, "Quarantine every extra copy?",
                       f"{len(others):,} files ({report.human_size(size)}) move to the Quarantine folder.",
                       "Move to Quarantine", detail="Nothing is deleted. You can put them back from Set aside or "
                       "History, or delete them for good from Set aside once you're sure."):
            return
        batch, notes = dupes.quarantine(self.state.db, self.state.root, others)
        if notes:
            info(self, "Some copies weren't moved", "\n".join(notes[:10]))
        self.groups = []
        self._fill_list()
        self.status.setText(f"{len(others) - len(notes):,} copies moved to Quarantine.")
        self.state.library_changed.emit()

    def not_duplicates(self, g):
        dupes.mark_not_duplicates(self.state.db, [m.path for m in g.members])
        self._drop(g, changed=False)

    def _drop(self, g, changed=True):
        row = self.groups.index(g)
        self.groups.remove(g)
        self._fill_list()
        if self.groups:
            self.list.setCurrentRow(min(row, len(self.groups) - 1))
        if changed:
            self.state.library_changed.emit()


def _thumb(path, duration, cache, progress=None, cancel=None):
    try:
        return path, dupes.thumbnail(path, duration, cache, 480)
    except Exception:
        return path, None


def _clear(layout):
    while layout.count():
        it = layout.takeAt(0)
        if it.widget():
            it.widget().deleteLater()
        elif it.layout():
            _clear(it.layout())
