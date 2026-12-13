"""Files: every video in the folder, with what's inside each one."""
from __future__ import annotations

import json
import os
import subprocess
import sys

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHeaderView, QLineEdit, QScrollArea, QSplitter,
                               QStyledItemDelegate,
                               QTableView, QVBoxLayout, QWidget)

from ...core import dupes, media, report
from ..widgets import Job, button, hbox, label, rule, start, vbox

COLS = ["Name", "Folder", "Format", "Resolution", "Length", "Size", ""]


class FileModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.rows: list[dict] = []
        self.colors = {}

    def load(self, rows):
        self.beginResetModel()
        self.rows = rows
        for r in rows:
            r["_issues"] = json.loads(r.get("issues") or "[]")
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(COLS)

    def headerData(self, section, orient, role=Qt.DisplayRole):
        if orient == Qt.Horizontal and role == Qt.DisplayRole:
            return COLS[section]
        return None

    def data(self, idx, role=Qt.DisplayRole):
        r = self.rows[idx.row()]
        c = idx.column()
        if role == Qt.DisplayRole:
            if c == 0:
                return r["name"]
            if c == 1:
                d = os.path.dirname(r["rel_path"])
                return d or "—"
            if c == 2:
                return media.FORMAT_LABEL.get(r.get("real_format") or "", (r.get("real_format") or "—").upper())
            if c == 3:
                if r.get("width"):
                    w, h = r["width"], r["height"]
                    if (r.get("rotation") or 0) in (90, 270):
                        w, h = h, w
                    return f"{w}×{h}"
                return "—"
            if c == 4:
                return report.human_duration(r.get("duration"))
            if c == 5:
                return report.human_size(r.get("size"))
            if c == 6:
                iss = r["_issues"]
                if not iss:
                    return ""
                first = report.ISSUES.get(iss[0], (iss[0],))[0]
                return first + (f" +{len(iss) - 1}" if len(iss) > 1 else "")
        if role == Qt.UserRole:  # sort keys
            return [r["name"].lower(), r["rel_path"].lower(), r.get("real_format") or "",
                    (r.get("width") or 0) * (r.get("height") or 0), r.get("duration") or 0, r.get("size") or 0,
                    len(r["_issues"])][c]
        if role == Qt.ForegroundRole and c == 6 and r["_issues"]:
            sev = min(report.ISSUES.get(i, ("", "", 2))[2] for i in r["_issues"])
            if sev == 0:
                return QColor(self.colors.get("alert", "#E4664B"))
            return QColor(self.colors.get("muted", "#5D6577"))
        if role == Qt.ForegroundRole and c in (1, 2, 3, 4, 5):
            return QColor(self.colors.get("muted", "#5D6577"))
        if role == Qt.TextAlignmentRole and c in (4, 5):
            return int(Qt.AlignRight | Qt.AlignVCenter)
        return None


class Filter(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.text = ""
        self.issue = ""
        self.setSortRole(Qt.UserRole)

    def filterAcceptsRow(self, row, parent):
        r = self.sourceModel().rows[row]
        if self.issue == "_any" and not r["_issues"]:
            return False
        if self.issue and self.issue != "_any" and self.issue not in r["_issues"]:
            return False
        if self.text and self.text not in r["rel_path"].lower():
            return False
        return True


class _ElideRight(QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.textElideMode = Qt.ElideRight


class FilesPage(QWidget):
    def __init__(self, state):
        super().__init__()
        self.setObjectName("Page")
        self.state = state
        self.model = FileModel()
        self.proxy = Filter()
        self.proxy.setSourceModel(self.model)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(280)
        self.search.textChanged.connect(self._filter)
        self.issue = QComboBox()
        self.issue.currentIndexChanged.connect(self._filter)
        self.count = label("", "muted")
        self.clean_btn = button("Clean up selected", None, self._clean_selected)
        self.clean_btn.setEnabled(False)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(1, Qt.AscendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Fixed)
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.viewport().installEventFilter(self)
        hh.setMinimumSectionSize(48)
        hh.setStretchLastSection(False)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setTextElideMode(Qt.ElideMiddle)
        self._elide_right = _ElideRight(self.table)
        for col in (1, 6):
            self.table.setItemDelegateForColumn(col, self._elide_right)
        hh.setHighlightSections(False)
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.selectionModel().selectionChanged.connect(self._selected)
        self.details = Details(state)
        split = QSplitter(Qt.Horizontal)
        split.addWidget(self.table)
        split.addWidget(self.details)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([900, 290])
        split.setHandleWidth(1)
        lay = vbox(hbox(label("Files", "title"), None), 14,
                   hbox(self.search, self.issue, self.count, None, self.clean_btn), 10, split,
                   spacing=0, margins=(36, 30, 36, 24))
        lay.setStretch(4, 1)
        self.setLayout(lay)
        state.library_changed.connect(self.refresh)
        state.theme_changed.connect(self._recolor)
        state.filter_files.connect(self.set_issue)
        self._recolor()

    # Column widths follow the text so nothing but long names and long issue lists get shortened.
    _SAMPLES = (None, "Old Camcorder", "Windows Media", "3840×2160", "1:23:45", "999.9 MB",
                "Slow to start streaming +2")

    def eventFilter(self, obj, event):
        if obj is self.table.viewport() and event.type() == QEvent.Resize:
            self._fit_columns()
        return super().eventFilter(obj, event)

    def _fit_columns(self):
        fm = self.table.fontMetrics()
        hh = self.table.horizontalHeader()
        pad = 22
        widths = [0] + [fm.horizontalAdvance(t) + pad for t in self._SAMPLES[1:]]
        avail = self.table.viewport().width()
        # Keep at least 220 px for names; the issue column gives way first, then the folder.
        spare = avail - sum(widths) - 220
        if spare < 0:
            cut = min(-spare, widths[6] - 110)
            widths[6] -= cut
            spare += cut
        if spare < 0:
            widths[1] -= min(-spare, widths[1] - 80)
        for col in range(1, 7):
            hh.resizeSection(col, widths[col])

    def _recolor(self):
        from PySide6.QtWidgets import QApplication
        self.model.colors = QApplication.instance().property("clarity_colors") or {}
        self.model.layoutChanged.emit()

    def refresh(self):
        if not self.state.root_id:
            return
        rows = [dict(r) for r in self.state.db.query(
            "SELECT * FROM files WHERE root_id=? ORDER BY rel_path", (self.state.root_id,))]
        keep = self.issue.currentData()
        self.model.load(rows)
        self.issue.blockSignals(True)
        self.issue.clear()
        self.issue.addItem("All files", "")
        self.issue.addItem("With problems", "_any")
        counts = {}
        for r in rows:
            for i in r["_issues"]:
                counts[i] = counts.get(i, 0) + 1
        for code in report.ISSUE_ORDER:
            if counts.get(code):
                self.issue.addItem(f"{report.ISSUES[code][0]} ({counts[code]})", code)
        idx = self.issue.findData(keep)
        self.issue.setCurrentIndex(max(idx, 0))
        self.issue.blockSignals(False)
        self._filter()
        self.details.show_file(None)

    def set_issue(self, code):
        if self.model.rows == [] and self.state.root_id:
            self.refresh()
        idx = self.issue.findData(code)
        self.search.clear()
        self.issue.setCurrentIndex(max(idx, 0))

    def _filter(self):
        if hasattr(self.proxy, "beginFilterChange"):
            self.proxy.beginFilterChange()
        self.proxy.text = self.search.text().strip().lower()
        self.proxy.issue = self.issue.currentData() or ""
        if hasattr(self.proxy, "endFilterChange"):
            self.proxy.endFilterChange()
        else:
            self.proxy.invalidateFilter()
        n = self.proxy.rowCount()
        self.count.setText(f"{n:,} of {len(self.model.rows):,}" if n != len(self.model.rows) else f"{n:,}")

    def _selected_rows(self):
        return [self.model.rows[self.proxy.mapToSource(i).row()] for i in self.table.selectionModel().selectedRows()]

    def _selected(self):
        sel = self._selected_rows()
        self.clean_btn.setEnabled(bool(sel))
        self.clean_btn.setText(f"Clean up {len(sel)} selected" if len(sel) > 1 else "Clean up selected")
        self.details.show_file(sel[0] if len(sel) == 1 else None, len(sel))

    def _clean_selected(self):
        self.state.selection_for_cleanup.emit([r["path"] for r in self._selected_rows()], "")
        self.state.go.emit("clean")


class Details(QScrollArea):
    def __init__(self, state):
        super().__init__()
        self.state = state
        self.setWidgetResizable(True)
        self.setMinimumWidth(290)
        self.inner = QWidget()
        self.lay = QVBoxLayout(self.inner)
        self.lay.setContentsMargins(20, 4, 8, 8)
        self.lay.setSpacing(6)
        self.setWidget(self.inner)
        self.current = None
        self.show_file(None)

    def _clear(self):
        while self.lay.count():
            it = self.lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
            elif it.layout():
                _clear_layout(it.layout())

    def _section(self, title, rows):
        rows = [(k, v) for k, v in rows if v not in (None, "", "—")]
        if not rows:
            return
        self.lay.addSpacing(10)
        self.lay.addWidget(label(title, "faint"))
        for k, v in rows:
            val = label(str(v), None, wrap=True, selectable=True)
            key = label(k, "muted")
            key.setFixedWidth(110)
            key.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            self.lay.addLayout(hbox(key, val, spacing=10))

    def show_file(self, r, n=0):
        self._clear()
        self.current = r
        if not r:
            msg = f"{n:,} files selected" if n > 1 else "Select a file to see what's inside it."
            self.lay.addWidget(label(msg, "muted"))
            self.lay.addStretch(1)
            return
        self.thumb = label("")
        self.thumb.setFixedHeight(0)
        self.lay.addWidget(self.thumb)
        self.lay.addWidget(label(r["name"], "heading", wrap=True, selectable=True))
        self.lay.addLayout(hbox(button("Show in folder", "quiet", lambda: _reveal(r["path"])), None))
        iss = json.loads(r.get("issues") or "[]")
        if iss:
            self.lay.addSpacing(6)
            for code in iss:
                t, why, sev, todo = report.ISSUES.get(code, (code, "", 2, ""))
                self.lay.addWidget(label(t, "alert" if sev == 0 else "heading"))
                extra = ""
                if code in ("unreadable", "damaged") and r.get("errors"):
                    extra = " " + media.explain_error(r["errors"])
                self.lay.addWidget(label((why + extra).strip(), "muted", wrap=True))
        if r["status"] == "not_video":
            self._section("File", [("Size", report.human_size(r["size"])), ("Looks like", r.get("errors") or "")])
            self.lay.addStretch(1)
            return
        rot = r.get("rotation") or 0
        self._section("Picture", [
            ("Resolution", f"{r['width']}×{r['height']}" if r.get("width") else None),
            ("Turned", f"{rot}° when played" if rot else None),
            ("Codec", (r.get("vcodec") or "").upper().replace("H264", "H.264").replace("HEVC", "HEVC (H.265)")
             + (f" · {r['bit_depth']}-bit" if r.get("bit_depth") and r["bit_depth"] > 8 else "")),
            ("HDR", r.get("hdr")),
            ("Frame rate", f"{r['fps']:.3g} fps" if r.get("fps") else None),
            ("Bit rate", f"{(r.get('vbitrate') or r.get('bitrate') or 0) / 1e6:.1f} Mb/s" if (r.get("vbitrate") or r.get("bitrate")) else None),
        ])
        streams = json.loads(r.get("streams") or "[]")
        audio = [s for s in streams if s.get("kind") == "audio"]
        subs = [s for s in streams if s.get("kind") == "subtitle"]
        self._section("Sound", [(f"Track {i + 1}", _audio(s)) for i, s in enumerate(audio)] or [("", "None")])
        if subs:
            self._section("Subtitles", [(f"Track {i + 1}", " · ".join(x for x in (s.get("codec", "").upper(),
                                        s.get("lang") or "", s.get("title") or "") if x)) for i, s in enumerate(subs)])
        ext = os.path.splitext(r["name"])[1].lower().lstrip(".")
        real = media.FORMAT_LABEL.get(r.get("real_format") or "", r.get("real_format") or "")
        self._section("File", [
            ("Format", real + ("" if media.ext_matches("." + ext, r.get("real_format") or "") else f" (named .{ext})")),
            ("Size", report.human_size(r["size"])),
            ("Length", report.human_duration(r.get("duration"))),
            ("Recorded", (r.get("creation_time") or "").replace("T", " ")[:16]),
            ("Folder", os.path.dirname(r["rel_path"]) or "—"),
        ])
        ident = json.loads(r.get("ident") or "{}")
        names = {"gps": "Location", "device": "Device", "people": "Owner", "text": "Text", "dates": "Dates"}
        rows, seen = [], set()
        for k in ("gps", "device", "people", "text", "dates"):
            for item in ident.get(k) or []:
                text = item if isinstance(item, str) else " = ".join(map(str, item))
                tag, _, value = text.partition(" = ")
                tag = tag.split(":")[-1].split(".")[-1].replace("-eng", "")
                key = (k, tag.lower(), value)
                if key in seen or sum(1 for x in seen if x[0] == k) >= 5:
                    continue
                seen.add(key)
                rows.append((names[k], f"{tag}: {value}" if value else tag))
        self._section("Stored inside", rows)
        self.lay.addStretch(1)
        if r.get("width") and r.get("duration"):
            start(Job(_thumb, r["path"], r.get("duration"), self.state.thumbs), on_done=self._thumb_ready)

    def _thumb_ready(self, res):
        path, img = res
        if not self.current or self.current["path"] != path or not img:
            return
        pm = QPixmap(img)
        if pm.isNull():
            return
        w = min(self.viewport().width() - 30, 420)
        pm = pm.scaledToWidth(w, Qt.SmoothTransformation)
        try:
            self.thumb.setPixmap(pm)
            self.thumb.setFixedHeight(pm.height() + 8)
        except RuntimeError:
            pass


def _thumb(path, duration, cache, progress=None, cancel=None):
    try:
        return path, dupes.thumbnail(path, duration, cache, 480)
    except Exception:
        return path, None


def _audio(s):
    ch = s.get("channels")
    layout = s.get("layout") or {1: "mono", 2: "stereo", 6: "5.1", 8: "7.1"}.get(ch, f"{ch} channels" if ch else "")
    return " · ".join(x for x in ((s.get("codec") or "").upper(), layout, s.get("lang") or "", s.get("title") or "") if x)


def _reveal(path):
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)])


def _clear_layout(layout):
    while layout.count():
        it = layout.takeAt(0)
        if it.widget():
            it.widget().deleteLater()
        elif it.layout():
            _clear_layout(it.layout())
