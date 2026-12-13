"""History (every job, with undo) and Set aside (originals in Holding, copies in Quarantine)."""
from __future__ import annotations

import datetime as dt
import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ...core import journal, report
from ...core.scan import HOLDING_DIR, QUARANTINE_DIR
from ..widgets import Job, button, confirm, hbox, info, label, start, vbox


def _when(ts):
    d = dt.datetime.fromtimestamp(ts)
    today = dt.date.today()
    t = d.strftime("%I:%M %p").lstrip("0")
    if d.date() == today:
        return f"Today, {t}"
    if d.date() == today - dt.timedelta(days=1):
        return f"Yesterday, {t}"
    return d.strftime("%b %d, %Y").replace(" 0", " ") + f", {t}"


def _table(headers, widths):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide()
    t.setShowGrid(False)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.verticalHeader().setDefaultSectionSize(34)
    for i, w in enumerate(widths):
        t.setColumnWidth(i, w)
    t.horizontalHeader().setStretchLastSection(True)
    t.horizontalHeader().setHighlightSections(False)
    return t


class HistoryPage(QWidget):
    def __init__(self, state):
        super().__init__()
        self.setObjectName("Page")
        self.state = state
        self.table = _table(["When", "What", "Result"], [190, 300, 200])
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.itemSelectionChanged.connect(self._sel)
        self.undo_btn = button("Undo", None, self.undo)
        self.undo_btn.setEnabled(False)
        self.empty = label("Nothing has been changed yet.", "muted")
        lay = vbox(hbox(label("History", "title"), None, self.undo_btn), 14, self.empty, self.table,
                   spacing=0, margins=(36, 30, 36, 24))
        lay.setStretch(3, 1)
        self.setLayout(lay)
        state.library_changed.connect(self.refresh)
        self.batches = []

    def shown(self):
        self.refresh()

    def refresh(self):
        if not self.state.root_id:
            return
        self.batches = journal.history(self.state.db, self.state.root_id)
        self.table.setRowCount(len(self.batches))
        for i, b in enumerate(self.batches):
            res = []
            if b.done:
                res.append(f"{b.done:,} done")
            if b.failed:
                res.append(f"{b.failed:,} not done")
            if b.skipped:
                res.append(f"{b.skipped:,} skipped")
            if b.undone_at:
                res = ["Undone"]
            for c, text in enumerate((_when(b.created_at), b.label, " · ".join(res) or "—")):
                it = QTableWidgetItem(text)
                if b.undone_at:
                    it.setForeground(self.palette().placeholderText())
                self.table.setItem(i, c, it)
        self.empty.setVisible(not self.batches)
        self.table.setVisible(bool(self.batches))
        self._sel()

    def _sel(self):
        rows = self.table.selectionModel().selectedRows()
        b = self.batches[rows[0].row()] if rows else None
        self.undo_btn.setEnabled(bool(b and b.undoable))

    def undo(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        b = self.batches[rows[0].row()]
        if not confirm(self, "Undo this?", f"{b.label}, {_when(b.created_at).lower()}.", "Undo",
                       detail="Files go back to how they were before. Anything this job replaced is set aside, "
                       "not deleted."):
            return
        notes = journal.undo_batch(self.state.db, b.id)
        self.state.library_changed.emit()
        if notes:
            info(self, "Undone, with exceptions", "Most of it was put back.", "\n".join(notes[:15]))


class AsidePage(QWidget):
    """Files Clarity moved out of the way. The only place anything can be deleted for good."""

    def __init__(self, state):
        super().__init__()
        self.setObjectName("Page")
        self.state = state
        self.items: list[journal.HeldItem] = []
        self.table = _table(["File", "Why", "Came from", "Size"], [280, 220, 300, 90])
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.itemSelectionChanged.connect(self._sel)
        self.total = label("", "muted")
        self.restore_btn = button("Put back", None, self.restore)
        self.delete_btn = button("Delete for good…", None, self.purge)
        self.select_all = button("Select all", "quiet", lambda: self.table.selectAll())
        self.empty = label("Nothing is set aside.", "muted")
        lay = vbox(hbox(label("Set aside", "title"), None), 14,
                   hbox(self.total, None, self.select_all, self.restore_btn, self.delete_btn), 10,
                   self.empty, self.table, spacing=0, margins=(36, 30, 36, 24))
        lay.setStretch(5, 1)
        self.setLayout(lay)
        state.library_changed.connect(self.refresh)

    def shown(self):
        self.refresh()

    def refresh(self):
        if not self.state.root:
            return
        self.items = journal.held_items(self.state.db, self.state.root)
        self.items.sort(key=lambda i: (i.area, i.path))
        self.table.setRowCount(len(self.items))
        for r, it in enumerate(self.items):
            where = os.path.relpath(os.path.dirname(it.original_path), self.state.root) if it.original_path else ""
            why = it.reason or ("Duplicate" if it.area == "quarantine" else "Set aside")
            vals = (os.path.basename(it.path), why, "" if where == "." else where, report.human_size(it.size))
            for c, v in enumerate(vals):
                cell = QTableWidgetItem(v)
                if c == 3:
                    cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(r, c, cell)
        size = sum(i.size for i in self.items)
        self.total.setText(f"{len(self.items):,} files · {report.human_size(size)}" if self.items else "")
        self.empty.setVisible(not self.items)
        self.table.setVisible(bool(self.items))
        self.select_all.setVisible(bool(self.items))
        self._sel()

    def _selected(self):
        return [self.items[i.row()] for i in self.table.selectionModel().selectedRows()]

    def _sel(self):
        n = len(self._selected())
        self.restore_btn.setEnabled(bool(n))
        self.delete_btn.setEnabled(bool(n))

    def restore(self):
        items = self._selected()
        notes = journal.restore_items(self.state.db, self.state.root, items)
        self.state.library_changed.emit()
        if notes:
            info(self, "Some files weren't put back", "\n".join(notes[:12]))

    def purge(self):
        items = self._selected()
        if not items:
            return
        size = sum(i.size for i in items)
        originals = sum(1 for i in items if i.area == "holding")
        detail = "This can't be undone. They won't go to the Recycle Bin."
        if originals:
            detail = (f"{originals:,} of them are originals kept after a clean-up. " + detail)
        if not confirm(self, "Delete for good?", f"Permanently delete {len(items):,} files ({report.human_size(size)})?",
                       "Delete for good", danger=True, detail=detail):
            return
        n, freed, notes = journal.purge_items(self.state.db, self.state.root, items, confirmed=True)
        self.state.library_changed.emit()
        if notes:
            info(self, f"Deleted {n:,} files", "Some files weren't deleted.", "\n".join(notes[:12]))
