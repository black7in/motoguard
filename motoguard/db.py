"""Base de datos de expedientes (SQLite: portátil para la feria)."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS intersections (
  id TEXT PRIMARY KEY, name TEXT, lat REAL, lon REAL, description TEXT
);
CREATE TABLE IF NOT EXISTS videos (
  id TEXT PRIMARY KEY, intersection_id TEXT, name TEXT, source TEXT,
  fps REAL, frames INTEGER, width INTEGER, height INTEGER,
  recorded_at TEXT, processed_at TEXT, n_motos INTEGER DEFAULT 0, n_vehicles INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS cases (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  video_id TEXT, intersection_id TEXT, track_id INTEGER,
  rule_id TEXT, rule_name TEXT, kind TEXT, article TEXT,
  frame INTEGER, t REAL, occurred_at TEXT, explanation TEXT, confidence REAL,
  bbox TEXT, event TEXT,
  plate TEXT, plate_conf REAL, description TEXT,
  vlm_verdict TEXT,
  evidence TEXT, hashes TEXT,
  status TEXT DEFAULT 'pendiente', reviewer_note TEXT, reviewed_at TEXT,
  created_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS users (
  username TEXT PRIMARY KEY, pw_hash TEXT NOT NULL,
  created_at TEXT DEFAULT (datetime('now','localtime'))
);
"""


@contextmanager
def conn():
    c = sqlite3.connect(config.DB_FILE)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init():
    with conn() as c:
        c.executescript(SCHEMA)


JSON_COLS = ("bbox", "event", "evidence", "hashes")


def row(r: sqlite3.Row) -> dict:
    d = dict(r)
    for k in JSON_COLS:
        if k in d and d[k]:
            d[k] = json.loads(d[k])
    return d


def insert_case(case: dict) -> int:
    cols = [k for k in case]
    vals = [json.dumps(case[k], ensure_ascii=False) if k in JSON_COLS else case[k] for k in cols]
    with conn() as c:
        cur = c.execute(f"INSERT INTO cases ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)
        return cur.lastrowid


init()
