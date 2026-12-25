"""One SQLite file. A connection per operation keeps threads simple."""
import sqlite3
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos (
  id INTEGER PRIMARY KEY,
  camera TEXT NOT NULL,
  taken_at TEXT NOT NULL,
  path TEXT NOT NULL UNIQUE,
  width INTEGER, height INTEGER,
  brightness REAL,
  color TEXT,
  flag TEXT,
  hidden INTEGER NOT NULL DEFAULT 0,
  missing INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS photos_time ON photos (camera, taken_at);
CREATE TABLE IF NOT EXISTS videos (
  id INTEGER PRIMARY KEY,
  camera TEXT NOT NULL,
  created_at TEXT NOT NULL,
  recipe TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued',
  progress REAL NOT NULL DEFAULT 0,
  frames INTEGER, seconds REAL, size INTEGER,
  error TEXT
);
"""


class Database:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
            if "color" not in [r["name"] for r in c.execute("PRAGMA table_info(photos)")]:
                c.execute("ALTER TABLE photos ADD COLUMN color TEXT")

    @contextmanager
    def connect(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    def all(self, sql, args=()):
        with self.connect() as c:
            return [dict(r) for r in c.execute(sql, args)]

    def one(self, sql, args=()):
        with self.connect() as c:
            row = c.execute(sql, args).fetchone()
            return dict(row) if row else None

    def run(self, sql, args=()):
        with self.connect() as c:
            return c.execute(sql, args).lastrowid


def photo_filter(camera, start=None, end=None, from_hour=0, to_hour=24, include_hidden=False):
    """WHERE clause shared by the gallery, the preview and the export, so they always agree."""
    where, args = ["camera = ?", "missing = 0"], [camera]
    if start:
        where.append("taken_at >= ?")
        args.append(f"{start}T00:00:00")
    if end:
        where.append("taken_at <= ?")
        args.append(f"{end}T23:59:59")
    where.append("CAST(substr(taken_at, 12, 2) AS INTEGER) BETWEEN ? AND ?")
    args += [from_hour, to_hour - 1]
    if not include_hidden:
        where.append("hidden = 0")
    return " AND ".join(where), args
