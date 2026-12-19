"""Keeps the database safe on hosts whose disk is wiped on every restart (e.g. Render's free plan).

The whole SQLite database (photos, faces, names, settings) is copied to one small file in the
"FamilyFace AI" folder of the connected Google Drive:

* while a scan runs, and after every edit, a background thread saves it (at most once per SAVE_GAP seconds, 15 by default);
* when the server restarts with an empty database and Google Drive is connected again, the file is restored,
  so a scan carries on with the photos that are still pending instead of starting from the first one.

* the files being analysed right now are also written on that Drive file (right before each one starts). If the server
  dies while analysing them, they are counted on the next restore; a file that killed the server MAX_CRASHES times
  is skipped (marked as an error), so one huge photo or video can't crash every resumed scan again.

Previews and thumbnails are not saved (they are big); they are rebuilt from Drive when someone looks at them.
"""
import gzip
import io
import os
import sqlite3
import tempfile
import threading
import time
import traceback

from . import config, db, drive

BACKUP_NAME = "familyface-backup.db.gz"
SAVE_GAP = int(os.environ.get("FAMILYFACE_BACKUP_GAP", "15"))   # seconds between saves, edits are batched
# what this running server already uses wins over the saved copy: the fresh Google sign-in, and the key that signs login cookies
KEEP_SETTINGS = ("google_token", "google_user", "secret_key")
MAX_CRASHES = 2   # a file the server died on this many times is skipped
CRASH_ERROR = "Skipped: the server ran out of memory on this file {n} times. Run a full re-scan to try it again."

_dirty = threading.Event()
_save_lock = threading.Lock()
_state = {"last_saved": None, "last_error": None, "restore_failed": False, "restored": None,
          # False while this server started with an empty database and has not yet checked Drive for a backup:
          # saving then could replace the real backup with a nearly empty database, so saves wait for the check
          "checked": True}
_file_id = None                     # the backup file in Drive, once known
_inflight = set()                   # ids of the photos being analysed right now
_inflight_lock = threading.Lock()   # one metadata write at a time, so the newest list always wins


def enabled() -> bool:
    return bool(db.get_setting("google_token"))


def mark_dirty():
    """Something changed: the background thread will save soon. Cheap, safe to call from anywhere."""
    _dirty.set()


def _counts():
    return db.q1("SELECT (SELECT COUNT(*) FROM photos) photos, (SELECT COUNT(*) FROM photos WHERE status='done') done, "
                 "(SELECT COUNT(*) FROM persons) people")


def status():
    return {"enabled": enabled(), **_state, "in_progress": sorted(_inflight)}


# ---------------------------------------------------------------- Drive file

def _folder_id() -> str:
    root = drive._ensure_folder(config.DRIVE_ROOT_FOLDER_NAME, "root", db.get_setting("drive_output_folder_id"))
    db.set_setting("drive_output_folder_id", root)
    return root


def _find(svc, folder: str):
    res = svc.files().list(q=f"name='{BACKUP_NAME}' and '{folder}' in parents and trashed=false",
                           fields="files(id,modifiedTime,appProperties)", orderBy="modifiedTime desc").execute()
    return (res.get("files") or [None])[0]


# ---------------------------------------------------------------- save

def _snapshot() -> bytes:
    """A consistent copy of the live database (safe while the scanner is writing), gzipped."""
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        dst = sqlite3.connect(tmp)
        try:
            db.conn().backup(dst)
        finally:
            dst.close()
        with open(tmp, "rb") as f:
            return gzip.compress(f.read(), compresslevel=6)
    finally:
        os.unlink(tmp)


def started_empty():
    """Called once at start-up: a server that starts with an empty database must look for a backup before saving."""
    c = _counts()
    _state["checked"] = bool(c["photos"] or c["people"])


def save_now() -> bool:
    """Upload the database to Drive. Never raises: a failed save must not stop a scan."""
    global _file_id
    if not enabled() or _state["restore_failed"]:
        return False
    if not _state["checked"]:
        restore_if_empty()          # look for a backup first; never overwrite one we have not seen
        if not _state["checked"]:
            return False
    c = _counts()
    if not c["photos"] and not c["people"]:
        return False  # never replace a backup with an empty database
    if not _save_lock.acquire(blocking=False):
        _dirty.set()  # a save is already running; run again afterwards so the newest changes are included
        return False
    try:
        from googleapiclient.http import MediaIoBaseUpload
        svc = drive._service()
        folder = _folder_id()
        media = MediaIoBaseUpload(io.BytesIO(_snapshot()), mimetype="application/gzip", resumable=True)
        props = {"photos": str(c["photos"]), "done": str(c["done"]), "people": str(c["people"])}
        old = _find(svc, folder)
        if old and _shrinks(old.get("appProperties") or {}, c):
            # the new copy holds fewer photos or people than the saved one: keep the old one too, so nothing is lost
            stamp = time.strftime("%Y-%m-%d %H%M")
            svc.files().copy(fileId=old["id"], body={"name": f"familyface-backup (before {stamp}).db.gz",
                                                     "parents": [folder]}).execute(num_retries=3)
        if old:
            svc.files().update(fileId=old["id"], media_body=media, body={"appProperties": props}).execute(num_retries=3)
            _file_id = old["id"]
        else:
            _file_id = svc.files().create(body={"name": BACKUP_NAME, "parents": [folder], "appProperties": props},
                                          media_body=media, fields="id").execute(num_retries=3)["id"]
        _state.update(last_saved=time.time(), last_error=None)
        return True
    except Exception as e:
        traceback.print_exc()
        _state["last_error"] = str(e)[:300]
        return False
    finally:
        _save_lock.release()


def _shrinks(props: dict, now: dict) -> bool:
    try:
        return int(props.get("photos", 0)) > now["photos"] or int(props.get("people", 0)) > now["people"]
    except ValueError:
        return False


def _loop():
    while True:
        _dirty.wait()
        time.sleep(SAVE_GAP)   # many changes in a row become one upload
        _dirty.clear()
        save_now()


def start():
    threading.Thread(target=_loop, daemon=True, name="db-backup").start()


def flush():
    """Called when the server is asked to stop (a normal restart or deploy): save what is still unsaved."""
    if _dirty.is_set():
        _dirty.clear()
        save_now()
    with _inflight_lock:
        _inflight.clear()
    _write_inflight("")   # a normal stop is not a crash: the files being analysed are not to blame


# ---------------------------------------------------------------- crash tracking

def _write_inflight(value: str):
    """Store the list of files being analysed on the backup file in Drive (a quick metadata-only change)."""
    if not _file_id or not enabled() or _state["restore_failed"]:
        return
    try:
        drive._service().files().update(fileId=_file_id, body={"appProperties": {"inflight": value}}).execute(num_retries=2)
    except Exception as e:
        _state["last_error"] = "Could not note the file in progress: " + str(e)[:200]


def photo_started(photo_id: int):
    """Call right before analysing a file. Written to Drive before the heavy work, so it survives an out-of-memory kill."""
    with _inflight_lock:
        _inflight.add(photo_id)
        _write_inflight(",".join(map(str, sorted(_inflight))))


def photo_finished(photo_id: int):
    """No Drive write here: the next photo_started (or save) brings the list up to date."""
    with _inflight_lock:
        _inflight.discard(photo_id)


def _count_crashes(ids) -> int:
    """The server died while these files were being analysed: count it, and skip those that did it MAX_CRASHES times."""
    ids = [int(i) for i in ids]
    if not ids:
        return 0
    marks = ",".join("?" * len(ids))
    with db.tx() as c:
        c.execute(f"UPDATE photos SET crash_count=crash_count+1 WHERE status!='done' AND id IN ({marks})", ids)
        c.execute("UPDATE photos SET status='error', error=REPLACE(?, '{n}', crash_count) "
                  f"WHERE status!='done' AND crash_count>=? AND id IN ({marks})", [CRASH_ERROR, MAX_CRASHES, *ids])
        # a photo that was analysed before keeps its earlier result and stays visible
        c.execute(f"UPDATE photos SET status='done' WHERE status='error' AND analysed_at IS NOT NULL AND id IN ({marks})", ids)
    return db.q1(f"SELECT COUNT(*) n FROM photos WHERE status='error' AND crash_count>=? AND id IN ({marks})",
                 [MAX_CRASHES, *ids])["n"]


# ---------------------------------------------------------------- restore

def restore_if_empty() -> dict | None:
    """After a restart the database is empty. If Drive holds a backup, load it. Returns what was restored."""
    global _file_id
    c = _counts()
    if not enabled():
        return None
    if (c["photos"] or c["people"]) and _state["checked"]:
        _state["restore_failed"] = False
        return None
    try:
        svc = drive._service()
        found = _find(svc, _folder_id())
        if not found:
            _state.update(restore_failed=False, checked=True)   # nothing to protect yet
            return None
        if c["photos"] or c["people"]:
            # something was added before the backup could be checked: the backup is the real library, so it wins
            print(f"[backup] replacing {c['photos']} photos / {c['people']} people made before the restore", flush=True)
        from googleapiclient.http import MediaIoBaseDownload
        buf = io.BytesIO()
        dl = MediaIoBaseDownload(buf, svc.files().get_media(fileId=found["id"]), chunksize=8 * 1024 * 1024)
        done = False
        while not done:
            _, done = dl.next_chunk(num_retries=3)
        fd, tmp = tempfile.mkstemp(suffix=".db")
        with os.fdopen(fd, "wb") as f:
            f.write(gzip.decompress(buf.getvalue()))
        try:
            keep = {k: db.get_setting(k) for k in KEEP_SETTINGS}
            src = sqlite3.connect(tmp)
            try:
                if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RuntimeError("The backup file in Drive is damaged")
                with db.write_lock:
                    src.backup(db.conn())
            finally:
                src.close()
        finally:
            os.unlink(tmp)
        db.init()                       # bring an older backup up to the current schema
        for k, v in keep.items():
            if v:
                db.set_setting(k, v)
        _file_id = found["id"]
        _state.update(restore_failed=False, restored=time.time(), last_error=None, checked=True)
        inflight = (found.get("appProperties") or {}).get("inflight", "")
        skipped = _count_crashes(x for x in inflight.split(",") if x.strip().isdigit())
        if inflight:
            _write_inflight("")   # counted once; a second restore must not count the same crash again
            save_now()            # keep the new crash counts even if the server dies again within a minute
        c = _counts()
        return {"photos": c["photos"], "done": c["done"], "people": c["people"], "skipped": skipped}
    except Exception as e:
        traceback.print_exc()
        _state.update(restore_failed=True, last_error="Restore failed: " + str(e)[:250])
        return None
