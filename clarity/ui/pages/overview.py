"""Overview: the health of the chosen folder at a glance, with problems tucked under one heading."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QGridLayout, QScrollArea, QVBoxLayout, QWidget

from ...core import report
from ..widgets import Card, Collapsible, button, hbox, label, rule, vbox

SUGGESTED = {"gps": "private", "identifying": "private", "compat": "compatibility", "large": "space",
             "slow_start": "preservation", "damaged": "preservation", "mislabeled": "rename", "name": "rename"}
ACTION = {"private": "Clean up privately", "compatibility": "Convert", "space": "Shrink", "preservation": "Fix",
          "rename": "Fix names"}


class OverviewPage(QWidget):
    def __init__(self, state, rescan):
        super().__init__()
        self.setObjectName("Page")
        self.state, self.rescan = state, rescan
        self.health = None
        self.title = label("", "title")
        head = hbox(self.title, None, button("Save report", "quiet", self.save_report),
                    button("Scan again", None, lambda: self.rescan()))
        self.stats = QGridLayout()
        self.stats.setHorizontalSpacing(14)
        self.attention_holder = QVBoxLayout()
        self.details_holder = QVBoxLayout()
        inner = QWidget()
        inner.setLayout(vbox(head, 18, self.stats, 26, self.attention_holder, 10, self.details_holder, None,
                             spacing=0, margins=(36, 30, 36, 30)))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(scroll)
        state.library_changed.connect(self.refresh)
        state.theme_changed.connect(self.refresh)

    def shown(self):
        pass

    def _clear(self, layout):
        while layout.count():
            it = layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
            elif it.layout():
                self._clear(it.layout())

    def refresh(self):
        if not self.state.root_id:
            return
        h = self.health = report.build(self.state.db, self.state.root_id)
        self.title.setText(os.path.basename(h.root) or h.root)
        self._clear(self.stats)
        for i, (value, what) in enumerate([(f"{h.videos:,}", "videos"), (report.human_size(h.total_size), "in all"),
                                           (_hours(h.total_duration), "of footage")]):
            c = Card(margins=(20, 16, 20, 16), spacing=2)
            c.lay.addWidget(label(value, "stat"))
            c.lay.addWidget(label(what, "statlabel"))
            self.stats.addWidget(c, 0, i)
        self._clear(self.attention_holder)
        self._clear(self.details_holder)

        affected = set()
        for code, files in h.issues.items():
            affected.update(f["path"] for f in files)
        alert = any(report.ISSUES[c][2] == 0 for c in h.issues)
        if not h.issues:
            self.attention_holder.addWidget(label("Nothing needs attention.", "muted"))
        else:
            sec = Collapsible("Needs attention", len(affected), alert=alert)
            for code in report.ISSUE_ORDER:
                files = h.issues.get(code)
                if files:
                    sec.body_lay.addWidget(self._issue_row(code, files))
            self.attention_holder.addWidget(sec)

        lib = Collapsible("Formats and sizes")
        grid = QGridLayout()
        grid.setHorizontalSpacing(28)
        for col, (name, rows) in enumerate([("Format", h.by_format), ("Video codec", h.by_codec),
                                            ("Resolution", h.by_resolution)]):
            grid.addWidget(label(name, "faint"), 0, col)
            box = vbox(spacing=4)
            for k, n, size in rows:
                box.addLayout(hbox(label(k), None, label(f"{n:,}", "muted"), 10,
                                   _fixed(label(report.human_size(size), "muted"), 70)))
            box.addStretch(1)
            grid.addLayout(box, 1, col, Qt.AlignTop)
        lib.body_lay.addLayout(grid)
        self.details_holder.addWidget(lib)

    def _issue_row(self, code, files):
        title, why, severity, todo = report.ISSUES[code]
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 8, 0, 8)
        lay.setSpacing(2)
        t = label(title, "alert" if severity == 0 else "heading")
        count = label(f"{len(files):,}", "badge-alert" if severity == 0 else "badge")
        show = button("Show", "quiet", lambda: (self.state.filter_files.emit(code), self.state.go.emit("files")))
        row = [t, count, None, show]
        prof = SUGGESTED.get(code)
        if prof:
            row.append(button(ACTION[prof], None, lambda: self._act(code, prof)))
        lay.addLayout(hbox(*row))
        extra = ""
        if code == "large" and self.health.potential_savings:
            extra = f" About {report.human_size(self.health.potential_savings)} could be saved."
        lay.addWidget(label(why + extra + " " + todo, "muted", wrap=True))
        return w

    def _act(self, code, prof):
        paths = [f["path"] for f in self.health.issues.get(code, [])]
        self.state.selection_for_cleanup.emit(paths, prof)
        self.state.go.emit("clean")

    def save_report(self):
        if not self.health:
            return
        name = (os.path.basename(self.health.root) or "Library") + " report.html"
        path, _ = QFileDialog.getSaveFileName(self, "Save report", os.path.join(os.path.expanduser("~"), name),
                                              "Web page (*.html)")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(report.to_html(self.health))


def _hours(seconds):
    if not seconds:
        return "0 min"
    h = seconds / 3600
    if h >= 10:
        return f"{h:,.0f} hours"
    if h >= 1:
        return f"{h:.1f} hours"
    return f"{seconds / 60:.0f} min"


def _fixed(w, width):
    w.setFixedWidth(width)
    w.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
    return w
