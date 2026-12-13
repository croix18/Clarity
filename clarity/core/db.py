"""The library database (SQLite). One database holds every library Clarity has scanned."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS roots (
    id INTEGER PRIMARY KEY,
    path TEXT UNIQUE NOT NULL,
    added_at REAL NOT NULL,
    last_scan_at REAL
);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    root_id INTEGER NOT NULL REFERENCES roots(id) ON DELETE CASCADE,
    path TEXT UNIQUE NOT NULL,
    rel_path TEXT NOT NULL,
    name TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    ctime REAL,
    scanned_at REAL,
    status TEXT NOT NULL,            -- ok | damaged | unreadable | not_video
    ext TEXT,
    real_format TEXT,                -- what the bytes actually are: mp4, mkv, avi, ...
    mislabeled INTEGER DEFAULT 0,
    format_long TEXT,
    duration REAL,
    bitrate INTEGER,
    width INTEGER, height INTEGER,
    fps REAL,
    vcodec TEXT, vprofile TEXT, pix_fmt TEXT, bit_depth INTEGER,
    hdr TEXT,                        -- '', 'HDR10', 'HLG', 'Dolby Vision'
    rotation INTEGER DEFAULT 0,
    vbitrate INTEGER,
    audio_count INTEGER DEFAULT 0,
    sub_count INTEGER DEFAULT 0,
    data_count INTEGER DEFAULT 0,
    attach_count INTEGER DEFAULT 0,
    acodecs TEXT, alangs TEXT, achannels TEXT,
    creation_time TEXT,
    has_gps INTEGER DEFAULT 0,
    gps TEXT,
    ident TEXT,                      -- json: {"gps": [...], "device": [...], "people": [...], "text": [...], "dates": [...]}
    tags TEXT,                       -- json: every metadata tag found, grouped
    streams TEXT,                    -- json: compact per-stream summary
    faststart INTEGER,               -- MP4/MOV: 1 if the index is at the front
    errors TEXT,
    issues TEXT,                     -- json list of issue codes
    quick_hash TEXT,
    full_hash TEXT,
    fingerprint BLOB,
    fp_version INTEGER,
    upscale_ssim REAL
);
CREATE INDEX IF NOT EXISTS files_root ON files(root_id);
CREATE INDEX IF NOT EXISTS files_size ON files(size);

CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY,
    root_id INTEGER,
    kind TEXT NOT NULL,              -- clean | rename | quarantine | restore | purge
    label TEXT,
    created_at REAL NOT NULL,
    finished_at REAL,
    undone_at REAL
);

CREATE TABLE IF NOT EXISTS operations (
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES batches(id),
    kind TEXT NOT NULL,              -- rewrite | copy_out | rename | quarantine | purge
    state TEXT NOT NULL,             -- planned | writing | verified | original_held | done | failed | rolled_back | undone | skipped
    src_path TEXT NOT NULL,
    tmp_path TEXT,
    final_path TEXT,
    held_path TEXT,
    src_size INTEGER, src_mtime_ns INTEGER,
    out_size INTEGER,
    detail TEXT,
    error TEXT,
    created_at REAL NOT NULL,
    finished_at REAL,
    undone_at REAL
);
CREATE INDEX IF NOT EXISTS ops_batch ON operations(batch_id);
CREATE INDEX IF NOT EXISTS ops_state ON operations(state);

CREATE TABLE IF NOT EXISTS not_duplicates (
    a TEXT NOT NULL, b TEXT NOT NULL, PRIMARY KEY (a, b)
);
"""


def data_dir() -> Path:
    env = os.environ.get("CLARITY_HOME")
    if env:
        p = Path(env)
    elif os.name == "nt":
        p = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Clarity"
    else:
        p = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "Clarity"
    p.mkdir(parents=True, exist_ok=True)
    return p


class Database:
    """A thin, thread-safe wrapper. Each thread gets its own connection."""

    def __init__(self, path: Path | str | None = None):
        self.path = str(path or (data_dir() / "clarity.db"))
        self._local = threading.local()
        with self.connect() as c:
            c.executescript(SCHEMA)
            c.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema', ?)", (str(SCHEMA_VERSION),))

    def connect(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA foreign_keys=ON")
            self._local.conn = conn
        return conn

    def execute(self, sql: str, params=()):
        return self.connect().execute(sql, params)

    def query(self, sql: str, params=()) -> list[sqlite3.Row]:
        return self.connect().execute(sql, params).fetchall()

    def one(self, sql: str, params=()):
        return self.connect().execute(sql, params).fetchone()

    def transaction(self):
        return _Tx(self.connect())

    # ---- roots ---------------------------------------------------------
    def root_id(self, path: str, create: bool = True) -> int | None:
        path = os.path.normpath(os.path.abspath(path))
        row = self.one("SELECT id FROM roots WHERE path=?", (path,))
        if row:
            return row["id"]
        if not create:
            return None
        cur = self.execute("INSERT INTO roots(path, added_at) VALUES (?, ?)", (path, time.time()))
        return cur.lastrowid

    def root_path(self, root_id: int) -> str:
        return self.one("SELECT path FROM roots WHERE id=?", (root_id,))["path"]

    def recent_roots(self) -> list[str]:
        return [r["path"] for r in self.query("SELECT path FROM roots ORDER BY COALESCE(last_scan_at, added_at) DESC")]

    # ---- settings ------------------------------------------------------
    def get_setting(self, key: str, default=None):
        row = self.one("SELECT value FROM meta WHERE key=?", ("setting:" + key,))
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return default

    def set_setting(self, key: str, value) -> None:
        self.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", ("setting:" + key, json.dumps(value)))


class _Tx:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, et, ev, tb):
        if et is None:
            self.conn.execute("COMMIT")
        else:
            self.conn.execute("ROLLBACK")
        return False
