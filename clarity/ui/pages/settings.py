"""Settings: appearance, encoder, scan depth, and where things live."""
from __future__ import annotations

import os
import subprocess

from PySide6.QtWidgets import QApplication, QButtonGroup, QCheckBox, QComboBox, QRadioButton, QWidget

from ...core.db import data_dir
from ...core.tools import hardware_encoders, run, tool_status
from ..widgets import Job, button, hbox, label, start, vbox

ENCODERS = [("Automatic", "auto"), ("Intel Quick Sync", "qsv"), ("NVIDIA", "nvenc"), ("AMD", "amf"),
            ("Processor only", "cpu")]


class SettingsPage(QWidget):
    def __init__(self, state):
        super().__init__()
        self.setObjectName("Page")
        self.state = state
        self.theme = QButtonGroup(self)
        row = []
        for i, (text, key) in enumerate((("Match Windows", "system"), ("Light", "light"), ("Dark", "dark"))):
            b = QRadioButton(text)
            b.setProperty("key", key)
            self.theme.addButton(b, i)
            row.append(b)
            b.setChecked(state.setting("theme", "system") == key)
        self.theme.buttonClicked.connect(self._theme)
        self.encoder = QComboBox()
        for text, key in ENCODERS:
            self.encoder.addItem(text, key)
        self.encoder.setCurrentIndex(max(0, self.encoder.findData(state.setting("encoder", "auto"))))
        self.encoder.currentIndexChanged.connect(lambda: state.set_setting("encoder", self.encoder.currentData()))
        self.hw = label("", "muted")
        self.deep = QCheckBox("Decode every video completely when scanning (slow, finds hidden damage)")
        self.deep.setChecked(bool(state.setting("deep_check", False)))
        self.deep.toggled.connect(lambda on: state.set_setting("deep_check", on))
        self.tools = label("", "muted", wrap=True, selectable=True)
        lay = vbox(label("Settings", "title"), 22,
                   label("Appearance", "faint"), hbox(*row, None, spacing=18), 24,
                   label("Video encoder for re-encoding", "faint"), hbox(self.encoder, self.hw, None, spacing=12), 24,
                   label("Scanning", "faint"), self.deep, 24,
                   label("About", "faint"), self.tools,
                   hbox(button("Open data folder", "quiet", self._open_data), None), None,
                   spacing=6, margins=(36, 30, 36, 30))
        self.setLayout(lay)
        self._probed = False

    def shown(self):
        if self._probed:
            return
        self._probed = True
        self.hw.setText("Checking this PC…")
        start(Job(_probe), on_done=self._probe_done, on_failed=lambda m: self.hw.setText(""))

    def _probe_done(self, res):
        hw, versions = res
        found = [n for n, k in (("Intel Quick Sync", "qsv"), ("NVIDIA", "nvenc"), ("AMD", "amf")) if hw.get(k)]
        self.hw.setText(("Available here: " + ", ".join(found)) if found else "No hardware encoder found; the processor is used.")
        self.tools.setText(f"Clarity 1.0 · {versions}\nData: {data_dir()}")

    def _theme(self, b):
        self.state.set_setting("theme", b.property("key"))
        getattr(self.state, "reapply_theme", lambda: None)()

    def _open_data(self):
        p = str(data_dir())
        if os.name == "nt":
            os.startfile(p)
        else:
            subprocess.Popen(["xdg-open", p])


def _probe(progress=None, cancel=None):
    hw = hardware_encoders()
    st = tool_status()
    parts = []
    try:
        out = run([st["ffmpeg"], "-version"], timeout=10).stdout.decode(errors="replace").split()
        parts.append("FFmpeg " + out[2].split("-")[0])
    except Exception:
        pass
    try:
        out = run([st["exiftool"], "-ver"], timeout=20).stdout.decode(errors="replace").strip()
        parts.append("ExifTool " + out)
    except Exception:
        pass
    return hw, " · ".join(parts)
