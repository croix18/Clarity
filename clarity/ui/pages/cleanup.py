"""Clean up: pick which videos, pick a profile, preview, run, undo."""
from __future__ import annotations

import json
import os
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame,
                               QGridLayout, QHeaderView, QLabel, QProgressBar, QRadioButton, QScrollArea, QSpinBox,
                               QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ...core import journal, naming, report, sanitize
from ..widgets import Card, Collapsible, Job, button, confirm, hbox, info, label, restyle, start, vbox

PROFILE_ORDER = ["preservation", "clean", "private", "compatibility", "mp4", "space", "rename", "library"]
RENAME_DESC = "Tidies messy names and fixes wrong extensions. The files themselves aren't rewritten."
LIBRARY_DESC = "Names movies as Title (Year) and episodes as Show - S01E02. Nothing is looked up online."
NAMING = ("rename", "library")  # profiles that only rename or move


class ProfileCard(Card):
    def __init__(self, key, title, desc, on_pick):
        super().__init__(margins=(16, 14, 16, 14), spacing=4)
        self.key = key
        self.setCursor(Qt.PointingHandCursor)
        self.lay.addWidget(label(title, "heading"))
        d = label(desc, "muted", wrap=True)
        self.lay.addWidget(d)
        self.lay.addStretch(1)
        self.on_pick = on_pick
        self.setMinimumHeight(108)

    def mousePressEvent(self, e):
        self.on_pick(self.key)

    def set_selected(self, on):
        self.setProperty("selected", "true" if on else "false")
        restyle(self)


class CleanupPage(QWidget):
    def __init__(self, state):
        super().__init__()
        self.setObjectName("Page")
        self.state = state
        self.chosen: list[str] = []
        self.profile = "clean"
        self.opts = sanitize.profile("clean")
        self.out_dir = None
        self.job = None
        self.last_batch = None

        self.views = QStackedWidget()
        self.views.addWidget(self._setup_view())
        self.views.addWidget(self._run_view())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.views)
        state.library_changed.connect(self._update_counts)
        state.selection_for_cleanup.connect(self.preselect)
        self.pick_profile("clean")

    # ---- setup -----------------------------------------------------------------------------------
    def _setup_view(self):
        inner = QWidget()
        col = vbox(spacing=0, margins=(36, 30, 36, 30))
        col.addLayout(hbox(label("Clean up", "title"), None))
        col.addSpacing(20)

        col.addWidget(label("Videos", "faint"))
        col.addSpacing(6)
        self.scope = QButtonGroup(self)
        self.scope_all = QRadioButton()
        self.scope_problems = QRadioButton()
        self.scope_chosen = QRadioButton()
        for i, b in enumerate((self.scope_all, self.scope_problems, self.scope_chosen)):
            self.scope.addButton(b, i)
            col.addWidget(b)
            col.addSpacing(2)
        self.scope_all.setChecked(True)
        self.scope.idClicked.connect(lambda *_: self._update_counts())
        col.addSpacing(22)

        col.addWidget(label("How", "faint"))
        col.addSpacing(6)
        grid = QGridLayout()
        grid.setSpacing(12)
        self.cards = {}
        for i, key in enumerate(PROFILE_ORDER):
            if key == "rename":
                title, desc = "Fix names only", RENAME_DESC
            elif key == "library":
                title, desc = "Movies and shows", LIBRARY_DESC
            else:
                title, desc, _ = sanitize.PROFILES[key]
            c = ProfileCard(key, title, desc, self.pick_profile)
            self.cards[key] = c
            grid.addWidget(c, i // 3, i % 3)
        for i in range(3):
            grid.setColumnStretch(i, 1)
        col.addLayout(grid)
        col.addSpacing(12)
        self.arrange = QCheckBox("Sort into Movies and Shows folders")
        self.arrange.setChecked(bool(self.state.setting("library_arrange", True)))
        self.arrange.toggled.connect(self._arrange_changed)
        self.arrange.hide()
        col.addWidget(self.arrange)
        self.custom = Collapsible("Customize")
        self._build_options(self.custom.body_lay)
        col.addWidget(self.custom)
        col.addSpacing(22)

        self.where_label = label("Where", "faint")
        col.addWidget(self.where_label)
        col.addSpacing(6)
        self.dest = QButtonGroup(self)
        self.dest_inplace = QRadioButton("Replace the originals. Each original is set aside until you delete it.")
        self.dest_copy = QRadioButton("Save cleaned copies to another folder")
        self.dest.addButton(self.dest_inplace, 0)
        self.dest.addButton(self.dest_copy, 1)
        self.dest_inplace.setChecked(True)
        self.dest_folder = label("", "muted")
        self.dest_pick = button("Choose…", "quiet", self._pick_out)
        self.dest_copy.toggled.connect(lambda on: on and not self.out_dir and self._pick_out())
        col.addWidget(self.dest_inplace)
        col.addSpacing(2)
        col.addLayout(hbox(self.dest_copy, self.dest_folder, self.dest_pick, None))
        col.addSpacing(28)
        self.summary = label("", "muted", wrap=True)
        self.preview_btn = button("Preview", None, self.preview)
        self.go_btn = button("Start", "primary", self.run)
        self.go_btn.setMinimumWidth(120)
        col.addLayout(hbox(self.summary, None, self.preview_btn, self.go_btn))
        col.addSpacing(16)
        self.plan_table = QTableWidget(0, 2)
        self.plan_table.setHorizontalHeaderLabels(["File", "What will happen"])
        self.plan_table.verticalHeader().hide()
        self.plan_table.setShowGrid(False)
        self.plan_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.plan_table.setSelectionMode(QAbstractItemView.NoSelection)
        self.plan_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
        self.plan_table.horizontalHeader().setStretchLastSection(True)
        self.plan_table.setColumnWidth(0, 300)
        self.plan_table.setWordWrap(True)
        self.plan_table.setMinimumHeight(260)
        self.plan_table.hide()
        col.addWidget(self.plan_table)
        col.addStretch(1)
        inner.setLayout(col)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        return scroll

    def _build_options(self, lay):
        g = QGridLayout()
        g.setHorizontalSpacing(16)
        g.setVerticalSpacing(8)
        self.o_meta = _combo([("Keep everything", "keep"), ("Keep dates, location and titles; remove the rest", "clean"),
                              ("Remove everything", "strip")])
        self.o_dates = QCheckBox("Keep recording dates")
        self.o_loc = QCheckBox("Keep location")
        self.o_titles = QCheckBox("Keep titles and descriptions")
        self.o_chapters = QCheckBox("Keep chapters")
        self.o_container = _combo([("Same as now", "keep"), ("MP4", "mp4"), ("MKV", "mkv"),
                                   ("MP4 when possible, otherwise MKV", "best")])
        self.o_video = _combo([("Leave as is (no quality loss)", "copy"), ("Convert older codecs to H.264", "h264"),
                               ("Re-encode to HEVC to save space", "hevc")])
        self.o_quality = QSpinBox()
        self.o_quality.setRange(14, 32)
        self.o_quality.setButtonSymbols(QSpinBox.NoButtons)
        self.o_quality.setAlignment(Qt.AlignCenter)
        self.o_quality.setToolTip("Lower is better quality and bigger files. 18 looks the same as the original to most "
                                  "people; 24 is a good balance for HEVC.")
        self.o_audio = _combo([("Keep every audio track", "all"), ("Keep only the first track", "first")])
        self.o_acodec = _combo([("Leave as is", "copy"), ("Convert to AAC when needed", "aac"),
                                ("Convert to AAC only what the format can't hold", "fit")])
        self.o_subs = _combo([("Keep", "keep"), ("Remove", "drop")])
        self.o_extras = _combo([("Keep", "keep"), ("Remove", "drop")])
        self.o_rename = QCheckBox("Tidy file names")
        self.o_fast = QCheckBox("Move the index to the front so it starts instantly")
        self.o_repair = QCheckBox("Repair damaged files when possible")
        self.o_times = QCheckBox("Keep the original file dates")
        rows = [("Metadata", self.o_meta), ("", hbox(self.o_dates, self.o_loc, self.o_titles, self.o_chapters, None)),
                ("Container", self.o_container), ("Video", hbox(self.o_video, label("Quality", "muted"), self.o_quality, None)),
                ("Audio", hbox(self.o_audio, self.o_acodec, None)), ("Subtitles", self.o_subs),
                ("Cover art and data tracks", self.o_extras),
                ("", self.o_rename), ("", self.o_fast), ("", self.o_repair), ("", self.o_times)]
        for i, (name, w) in enumerate(rows):
            g.addWidget(label(name, "muted"), i, 0, Qt.AlignLeft | Qt.AlignVCenter)
            if isinstance(w, QWidget):
                g.addWidget(w, i, 1, Qt.AlignLeft)
            else:
                g.addLayout(w, i, 1)
        g.setColumnStretch(1, 1)
        lay.addLayout(g)
        for w in (self.o_meta, self.o_container, self.o_video, self.o_audio, self.o_acodec, self.o_subs, self.o_extras):
            w.currentIndexChanged.connect(self._read_options)
        for w in (self.o_dates, self.o_loc, self.o_titles, self.o_chapters, self.o_rename, self.o_fast, self.o_repair,
                  self.o_times):
            w.toggled.connect(self._read_options)
        self.o_quality.valueChanged.connect(self._read_options)

    def _show_options(self):
        o = self.opts
        self._loading = True
        _set(self.o_meta, o.metadata)
        self.o_dates.setChecked(o.keep_dates)
        self.o_loc.setChecked(o.keep_location)
        self.o_titles.setChecked(o.keep_titles)
        self.o_chapters.setChecked(o.keep_chapters)
        _set(self.o_container, o.container)
        _set(self.o_video, o.video)
        self.o_quality.setValue(o.quality)
        _set(self.o_audio, o.audio)
        _set(self.o_acodec, o.audio_codec)
        _set(self.o_subs, o.subtitles)
        _set(self.o_extras, o.extras)
        self.o_rename.setChecked(o.rename)
        self.o_fast.setChecked(o.faststart)
        self.o_repair.setChecked(o.repair)
        self.o_times.setChecked(o.keep_file_times)
        self._loading = False
        self._enable_options()

    def _enable_options(self):
        meta = self.o_meta.currentData()
        for w in (self.o_dates, self.o_loc, self.o_titles, self.o_chapters):
            w.setEnabled(meta != "keep")
        self.o_quality.setEnabled(self.o_video.currentData() != "copy")
        naming_only = self.profile in NAMING
        self.custom.setEnabled(not naming_only)
        self.custom.setVisible(not naming_only)
        for w in (self.where_label, self.dest_inplace, self.dest_copy, self.dest_folder, self.dest_pick):
            w.setVisible(not naming_only)
        self.arrange.setVisible(self.profile == "library")

    def _arrange_changed(self, on):
        self.state.set_setting("library_arrange", bool(on))
        self.plan_table.hide()

    def _read_options(self, *_):
        if getattr(self, "_loading", False):
            return
        self.opts = replace(self.opts, metadata=self.o_meta.currentData(), keep_dates=self.o_dates.isChecked(),
                            keep_location=self.o_loc.isChecked(), keep_titles=self.o_titles.isChecked(),
                            keep_chapters=self.o_chapters.isChecked(), container=self.o_container.currentData(),
                            video=self.o_video.currentData(), quality=self.o_quality.value(),
                            audio=self.o_audio.currentData(), audio_codec=self.o_acodec.currentData(),
                            subtitles=self.o_subs.currentData(), extras=self.o_extras.currentData(),
                            rename=self.o_rename.isChecked(), faststart=self.o_fast.isChecked(),
                            repair=self.o_repair.isChecked(), keep_file_times=self.o_times.isChecked())
        self._enable_options()
        self.plan_table.hide()
        self._update_counts()

    def pick_profile(self, key):
        self.profile = key
        for k, c in self.cards.items():
            c.set_selected(k == key)
        if key not in NAMING:
            self.opts = sanitize.profile(key)
            self._show_options()
        else:
            self._enable_options()
        self.plan_table.hide()
        self._update_counts()

    def preselect(self, paths, prof):
        self.chosen = list(paths)
        self.scope_chosen.setChecked(True)
        if prof:
            self.pick_profile(prof)
        self.views.setCurrentIndex(0)
        self._update_counts()

    def _pick_out(self):
        d = QFileDialog.getExistingDirectory(self, "Save cleaned copies to")
        if d:
            root = self.state.root or ""
            if os.path.normcase(os.path.abspath(d)).startswith(os.path.normcase(root) + os.sep) or \
                    os.path.normcase(os.path.abspath(d)) == os.path.normcase(root):
                info(self, "Choose another folder", "Pick a folder outside the one being cleaned, "
                     "so the copies aren't mixed in with the originals.")
                self.dest_inplace.setChecked(True)
                return
            self.out_dir = d
            self.dest_copy.setChecked(True)
        elif not self.out_dir:
            self.dest_inplace.setChecked(True)
        self.dest_folder.setText(self.out_dir or "")

    # ---- which files -----------------------------------------------------------------------------
    def _targets(self) -> list[str]:
        if not self.state.root_id:
            return []
        rows = [dict(r) for r in self.state.db.query(
            "SELECT path, status, issues FROM files WHERE root_id=? ORDER BY rel_path", (self.state.root_id,))]
        usable = [r for r in rows if r["status"] in ("ok", "damaged")]
        sid = self.scope.checkedId()
        if sid == 2:
            want = {os.path.normcase(p) for p in self.chosen}
            return [r["path"] for r in usable if os.path.normcase(r["path"]) in want]
        if sid == 1:
            return [r["path"] for r in usable if json.loads(r["issues"] or "[]")]
        return [r["path"] for r in usable]

    def _update_counts(self):
        if not self.state.root_id:
            return
        rows = [dict(r) for r in self.state.db.query(
            "SELECT path, status, issues FROM files WHERE root_id=?", (self.state.root_id,))]
        usable = [r for r in rows if r["status"] in ("ok", "damaged")]
        probs = [r for r in usable if json.loads(r["issues"] or "[]")]
        self.scope_all.setText(f"All videos ({len(usable):,})")
        self.scope_problems.setText(f"Videos with problems ({len(probs):,})")
        want = {os.path.normcase(p) for p in self.chosen}
        n_chosen = sum(1 for r in usable if os.path.normcase(r["path"]) in want)
        self.scope_chosen.setText(f"Chosen videos ({n_chosen:,})")
        self.scope_chosen.setVisible(bool(self.chosen))
        if not self.chosen and self.scope_chosen.isChecked():
            self.scope_all.setChecked(True)
        n = len(self._targets())
        lossless = self.profile in NAMING or self.opts.lossless()
        if lossless:
            how = "no quality loss"
        elif self.opts.video == "copy" and self.opts.audio_codec == "fit":
            how = "picture untouched"
        else:
            how = "re-encodes, so some quality changes"
        self.summary.setText(f"{n:,} videos · " + how)
        self.go_btn.setEnabled(n > 0)
        self.preview_btn.setEnabled(n > 0)

    # ---- preview ---------------------------------------------------------------------------------
    def preview(self):
        targets = self._targets()
        self.plan_table.show()
        self.plan_table.setRowCount(0)
        self.preview_btn.setEnabled(False)
        self.summary.setText("Working out what will happen…")
        start(Job(_plan_all, targets, self.profile, self.opts, self.state, self.arrange.isChecked()),
              on_done=self._show_plan,
              on_failed=lambda m: self._update_counts())

    def _show_plan(self, plans):
        self.plan_table.setRowCount(len(plans))
        changes = 0
        for i, (path, what, change) in enumerate(plans):
            self.plan_table.setItem(i, 0, QTableWidgetItem(os.path.relpath(path, self.state.root)))
            it = QTableWidgetItem(what)
            if not change:
                it.setForeground(self.palette().placeholderText())
            self.plan_table.setItem(i, 1, it)
            changes += change
        self.plan_table.resizeRowsToContents()
        self._update_counts()
        self.summary.setText(self.summary.text() + f" · {changes:,} will change")

    # ---- run -------------------------------------------------------------------------------------
    def _run_view(self):
        w = QWidget()
        self.run_title = label("", "title")
        self.run_bar = QProgressBar()
        self.run_detail = label("", "muted")
        self.run_cancel = button("Stop", None, self._cancel)
        self.result_box = QVBoxLayout()
        self.undo_btn = button("Undo this clean-up", None, self._undo)
        self.done_btn = button("Done", "primary", self._finish)
        self.after = QWidget()
        self.after.setLayout(hbox(self.undo_btn, None, self.done_btn))
        self.after.hide()
        lay = vbox(self.run_title, 18, self.run_bar, self.run_detail, hbox(None, self.run_cancel), 16,
                   self.result_box, 16, self.after, None, spacing=6, margins=(36, 30, 36, 30))
        w.setLayout(lay)
        w.setObjectName("Page")
        return w

    def run(self):
        targets = self._targets()
        if not targets:
            return
        out = self.out_dir if self.dest_copy.isChecked() and self.profile not in NAMING else None
        if self.dest_copy.isChecked() and not out and self.profile not in NAMING:
            self._pick_out()
            return
        if self.profile == "rename":
            title = "Fix names"
        elif self.profile == "library":
            title = "Name movies and shows"
        else:
            title = sanitize.PROFILES[self.profile][0] + ("" if self.profile == "mp4" else " clean-up")
        mild = self.opts.video == "copy" and self.opts.audio_codec == "fit"  # only sound that can't fit is converted
        if not self.opts.lossless() and not mild and self.profile not in NAMING and not out:
            if not confirm(self, "Re-encode videos?", f"{len(targets):,} videos will be re-encoded.",
                           "Start", detail="Re-encoding changes the picture slightly and takes a while. Each original "
                           "is set aside, not deleted, so you can undo."):
                return
        enc = self.state.setting("encoder", "auto")
        opts = replace(self.opts, encoder=enc)
        self.views.setCurrentIndex(1)
        self.run_title.setText(title)
        self.run_bar.setMaximum(len(targets) * 100)
        self.run_bar.setValue(0)
        self.run_detail.setText("Starting…")
        self.run_cancel.show()
        self.run_cancel.setEnabled(True)
        self.after.hide()
        _clear(self.result_box)
        if self.profile == "rename":
            self.job = start(Job(_rename_all, self.state, targets), on_done=self._done, on_failed=self._failed)
        elif self.profile == "library":
            self.job = start(Job(_library_all, self.state, targets, self.arrange.isChecked()), on_done=self._done,
                             on_failed=self._failed)
        else:
            self.job = start(Job(_clean, self.state, targets, opts, self.profile, out), on_done=self._done,
                             on_progress=self._progress, on_failed=self._failed)

    def _progress(self, a):
        n, total, name, frac = a
        self.run_bar.setValue(int(((n - 1) + frac) * 100))
        self.run_detail.setText(f"{n:,} of {total:,} · {name}")

    def _cancel(self):
        if self.job:
            self.job.cancel.set()
            self.run_cancel.setEnabled(False)
            self.run_detail.setText("Stopping after putting the current file back…")

    def _failed(self, msg):
        self.job = None
        self.run_cancel.hide()
        self.state.library_changed.emit()
        if msg == "cancelled":
            self.run_title.setText("Stopped")
            self.run_detail.setText("Files finished before you stopped are cleaned; the rest are untouched.")
            self.last_batch = self.state.db.one("SELECT id FROM batches ORDER BY id DESC LIMIT 1")["id"]
            self.undo_btn.setVisible(True)
        else:
            self.run_title.setText("Something went wrong")
            self.run_detail.setText(msg)
            self.undo_btn.setVisible(False)
        self.after.show()

    def _done(self, res):
        self.job = None
        batch, results = res
        self.last_batch = batch
        self.run_cancel.hide()
        self.run_bar.setValue(self.run_bar.maximum())
        by = {}
        for r in results:
            by.setdefault(r.outcome, []).append(r)
        cleaned = by.get("cleaned", [])
        saved = sum(r.saved for r in cleaned if r.saved > 0)
        bits = [f"{len(cleaned):,} done"]
        if saved > 1024 * 1024:
            bits.append(f"{report.human_size(saved)} saved")
        self.run_detail.setText(" · ".join(bits))
        self.run_title.setText(self.run_title.text())
        for outcome, title in (("failed", "Couldn't be cleaned"), ("not_worth_it", "Kept as they were"),
                               ("skipped", "Skipped")):
            items = by.get(outcome, [])
            if not items:
                continue
            sec = Collapsible(title, len(items), alert=outcome == "failed", open_=outcome == "failed")
            for r in items[:300]:
                sec.body_lay.addWidget(label(f"{os.path.basename(r.path)}: {r.message}", "muted", wrap=True))
            self.result_box.addWidget(sec)
        if not results:
            self.result_box.addWidget(label("Nothing needed changing.", "muted"))
        self.undo_btn.setVisible(bool(cleaned))
        self.after.show()
        self.state.library_changed.emit()

    def _undo(self):
        if not self.last_batch:
            return
        if not confirm(self, "Undo this clean-up?", "Every original goes back where it was.", "Undo",
                       detail="The cleaned versions are set aside rather than deleted."):
            return
        notes = journal.undo_batch(self.state.db, self.last_batch)
        self.state.library_changed.emit()
        if notes:
            info(self, "Undone, with exceptions", "Most files went back.", "\n".join(notes[:15]))
        self.undo_btn.setVisible(False)
        self.run_detail.setText("Undone. The originals are back.")

    def _finish(self):
        self.views.setCurrentIndex(0)
        self.plan_table.hide()
        self._update_counts()


# ---------------------------------------------------------------------------------------------------

def _plan_all(targets, profile, opts, state, arrange=True, progress=None, cancel=None):
    out = []
    statuses = {r["path"]: dict(r) for r in state.db.query(
        "SELECT path, status, real_format FROM files WHERE root_id=?", (state.root_id,))}
    for p in targets:
        if cancel.is_set():
            break
        r = statuses.get(p, {})
        if profile == "rename":
            new = sanitize.rename_plan(p, r.get("real_format"))
            out.append((p, f"Rename to “{new}”" if new else "Name is fine", bool(new)))
            continue
        if profile == "library":
            new, what = naming.plan(p, state.root, arrange)
            if new:
                what += f" · becomes “{os.path.relpath(new, state.root)}”"
                subs = naming.sidecars(p)
                if subs:
                    what += " · its subtitles move too" if len(subs) == 1 else f" · its {len(subs)} subtitle files move too"
            out.append((p, what, bool(new)))
            continue
        plan = sanitize.plan_file(p, opts, r.get("status"))
        if plan.skip:
            out.append((p, plan.skip, False))
        else:
            what = plan.summary or "Tidy the file"
            if plan.new_name and plan.new_name != os.path.basename(p):
                what += f" · becomes “{plan.new_name}”"
            out.append((p, what, True))
    return out


def _clean(state, targets, opts, profile, out_dir, progress=None, cancel=None):
    return sanitize.clean_files(state.db, state.root, targets, opts, profile, out_dir=out_dir,
                                progress=lambda *a: progress(*a), cancel=cancel)


def _rename_all(state, targets, progress=None, cancel=None):
    rows = {r["path"]: dict(r) for r in state.db.query(
        "SELECT path, real_format FROM files WHERE root_id=?", (state.root_id,))}
    items = []
    for p in targets:
        new = sanitize.rename_plan(p, rows.get(p, {}).get("real_format"))
        if new:
            items.append((p, new))
    return sanitize.rename_files(state.db, state.root, items)


def _library_all(state, targets, arrange=True, progress=None, cancel=None):
    return naming.organize(state.db, state.root, targets, arrange)


def _combo(items):
    c = QComboBox()
    for text, data in items:
        c.addItem(text, data)
    return c


def _set(combo, value):
    i = combo.findData(value)
    combo.setCurrentIndex(max(i, 0))


def _clear(layout):
    while layout.count():
        it = layout.takeAt(0)
        if it.widget():
            it.widget().deleteLater()
