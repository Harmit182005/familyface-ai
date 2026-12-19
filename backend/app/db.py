"""SQLite storage. One connection per thread, WAL mode so the scanner and the API can work side by side."""
import sqlite3
import threading
from contextlib import contextmanager

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos (
    id          INTEGER PRIMARY KEY,
    source      TEXT NOT NULL,              -- 'local' | 'drive'
    source_id   TEXT NOT NULL,              -- absolute path or Drive file id
    name        TEXT NOT NULL,
    folder      TEXT,
    mime        TEXT,
    width       INTEGER,
    height      INTEGER,
    taken_at    TEXT,
    added_at    TEXT DEFAULT (datetime('now')),
    status      TEXT NOT NULL DEFAULT 'pending',   -- pending | done | error
    error       TEXT,
    face_count  INTEGER DEFAULT 0,
    UNIQUE(source, source_id)
);
CREATE TABLE IF NOT EXISTS persons (
    id              INTEGER PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE COLLATE NOCASE,
    cover_face_id   INTEGER,
    relation        TEXT,
    drive_folder_id TEXT,
    created_at      TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS faces (
    id          INTEGER PRIMARY KEY,
    photo_id    INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    x REAL, y REAL, w REAL, h REAL,        -- relative to the (orientation-corrected) photo, 0..1
    det_score   REAL,
    quality     REAL,
    embedding   BLOB NOT NULL,
    person_id   INTEGER REFERENCES persons(id) ON DELETE SET NULL,
    cluster_id  INTEGER,
    similarity  REAL,                       -- similarity to person_id (or suggestion)
    status      TEXT NOT NULL DEFAULT 'unknown'
    -- unknown   : no person yet (may belong to a cluster)
    -- suggested : person_id is a guess that needs human verification
    -- auto      : assigned automatically with high confidence
    -- confirmed : verified / assigned by a human
    -- ignored   : not a family member / not a face
);
CREATE INDEX IF NOT EXISTS idx_faces_photo ON faces(photo_id);
CREATE INDEX IF NOT EXISTS idx_faces_person ON faces(person_id);
CREATE INDEX IF NOT EXISTS idx_faces_cluster ON faces(cluster_id);
CREATE TABLE IF NOT EXISTS face_rejections (
    face_id   INTEGER NOT NULL REFERENCES faces(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
    PRIMARY KEY(face_id, person_id)
);
CREATE TABLE IF NOT EXISTS drive_links (
    person_id   INTEGER NOT NULL REFERENCES persons(id) ON DELETE CASCADE,
    photo_id    INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    shortcut_id TEXT NOT NULL,
    PRIMARY KEY(person_id, photo_id)
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

# photos that can be shown: analysed now, or analysed earlier and waiting for (or failed) a re-analysis
VISIBLE = "(status='done' OR analysed_at IS NOT NULL)"

_local = threading.local()
write_lock = threading.RLock()


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        c = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        _local.conn = c
    return c


def init():
    with write_lock:
        conn().executescript(SCHEMA)
        cols = {r[1] for r in conn().execute("PRAGMA table_info(photos)")}
        if "analysed_at" not in cols:   # when the photo was last analysed; used to bust browser caches
            conn().execute("ALTER TABLE photos ADD COLUMN analysed_at TEXT")
        if "file_sig" not in cols:      # size + modified time of the file, to notice replaced files
            conn().execute("ALTER TABLE photos ADD COLUMN file_sig TEXT")
        if "crash_count" not in cols:   # how often the server died (out of memory) while analysing this file
            conn().execute("ALTER TABLE photos ADD COLUMN crash_count INTEGER NOT NULL DEFAULT 0")
        conn().commit()


@contextmanager
def tx():
    """Serialized write transaction."""
    with write_lock:
        c = conn()
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise


def q(sql, args=()):
    return [dict(r) for r in conn().execute(sql, args).fetchall()]


def q1(sql, args=()):
    r = conn().execute(sql, args).fetchone()
    return dict(r) if r else None


def get_setting(key, default=None):
    r = q1("SELECT value FROM settings WHERE key=?", (key,))
    return r["value"] if r else default


def set_setting(key, value):
    with tx() as c:
        if value is None:
            c.execute("DELETE FROM settings WHERE key=?", (key,))
        else:
            c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      (key, str(value)))
