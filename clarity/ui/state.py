"""What every page shares: the database, the chosen folder and app-wide signals."""
from __future__ import annotations

import os

from PySide6.QtCore import QObject, Signal

from ..core.db import Database, data_dir


class State(QObject):
    library_changed = Signal()       # files on disk or in the database changed
    folder_opened = Signal(str)
    theme_changed = Signal()
    selection_for_cleanup = Signal(list, str)   # paths, suggested profile
    filter_files = Signal(str)                  # issue code
    go = Signal(str)                 # navigate to a page by key

    def __init__(self):
        super().__init__()
        self.db = Database()
        self.root: str | None = None
        self.root_id: int | None = None

    def open(self, root: str):
        self.root = os.path.normpath(os.path.abspath(root))
        self.root_id = self.db.root_id(self.root)
        recent = [r for r in (self.db.get_setting("recent", []) or []) if os.path.normcase(r) != os.path.normcase(self.root)]
        self.db.set_setting("recent", [self.root] + recent[:7])
        self.folder_opened.emit(self.root)

    def setting(self, key, default=None):
        return self.db.get_setting(key, default)

    def set_setting(self, key, value):
        self.db.set_setting(key, value)

    @property
    def thumbs(self) -> str:
        return os.path.join(data_dir(), "thumbnails")
