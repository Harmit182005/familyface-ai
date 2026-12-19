"""Scanning photos, matching faces to known people, and grouping unknown faces into clusters."""
import mimetypes
import os
import tempfile
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import numpy as np

from . import analyser, config, db, drive, faces, images, persist

recognize_lock = threading.Lock()


class Job:
    def __init__(self):
        self.lock = threading.Lock()
        self.state = {"running": False, "kind": None, "phase": "idle", "done": 0, "total": 0,
                      "message": "", "errors": 0, "started_at": None, "finished_at": None, "result": None}
        self._cancel = False

    def snapshot(self):
        with self.lock:
            s = dict(self.state)
        if s["running"] and s["started_at"] and s["done"] and s["total"]:
            el = time.time() - s["started_at"]
            s["eta_seconds"] = int(el / s["done"] * (s["total"] - s["done"]))
        return s

    def update(self, **kw):
        with self.lock:
            self.state.update(kw)

    def start(self, kind, fn, *args):
        with self.lock:
            if self.state["running"]:
                raise RuntimeError("Another job is already running")
            self._cancel = False
            self.state.update(running=True, kind=kind, phase="starting", done=0, total=0, message="",
                              errors=0, started_at=time.time(), finished_at=None, result=None)

        def run():
            try:
                res = fn(*args)
                self.update(result=res, phase="finished", message="Done")
            except Exception as e:  # surface the error in the UI
                traceback.print_exc()
                self.update(phase="failed", message=str(e))
            finally:
                self.update(running=False, finished_at=time.time())

        threading.Thread(target=run, daemon=True).start()

    def cancel(self):
        self._cancel = True

    @property
    def cancelled(self):
        return self._cancel


job = Job()


# ---------------------------------------------------------------- indexing

def _index_local(folder: str):
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"Folder not found: {root}")
    rows = []
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in files:
            ext = Path(fn).suffix.lower()
            if fn.startswith(".") or ext not in config.IMAGE_EXTENSIONS | config.VIDEO_EXTENSIONS:
                continue
            p = Path(dirpath) / fn
            rel = str(Path(dirpath).relative_to(root))
            mime = mimetypes.guess_type(fn)[0] or ("video/mp4" if ext in config.VIDEO_EXTENSIONS else None)
            rows.append(("local", str(p), fn, "" if rel == "." else rel, mime, None))
    return rows


def _index_drive(folder_id: str):
    rows = []
    for f in drive.list_images(folder_id):
        t = (f.get("imageMediaMetadata") or {}).get("time")
        try:
            t = datetime.strptime(t, "%Y:%m:%d %H:%M:%S").isoformat() if t else None
        except ValueError:
            t = None
        rows.append(("drive", f["id"], f["name"], f.get("folder", ""), f.get("mimeType"), t))
        if len(rows) % 200 == 0:
            job.update(message=f"Found {len(rows)} photos in Drive…")
    return rows


def _trim_memory():
    """Hand freed memory back to the OS so the small free server doesn't creep up to its limit."""
    import ctypes
    import gc
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:
        pass


# ---------------------------------------------------------------- memory guard

def _rss_mb() -> float:
    try:
        with open("/proc/self/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1048576
    except Exception:
        return 0.0


def _memory_limit_mb():
    """The server's memory limit in MB: from FAMILYFACE_MEMORY_MB, else the container limit, else 512 on Render."""
    if os.environ.get("FAMILYFACE_MEMORY_MB", "").isdigit():
        return int(os.environ["FAMILYFACE_MEMORY_MB"])
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            v = Path(path).read_text().strip()
            if v.isdigit() and int(v) < 1 << 40:
                return int(v) / 1048576
        except OSError:
            pass
    if os.environ.get("RENDER"):   # Render sets this; its free plan has 512 MB but doesn't always show it to the app
        return 512
    return None


def worker_count() -> int:
    """Each worker loads its own copy of the face models (~200 MB), so servers under 1 GB (Render's free 512 MB)
    analyse one photo at a time, whatever FAMILYFACE_WORKERS says. Two at a time runs out of memory there."""
    lim = _memory_limit_mb()
    return 1 if lim and lim < 1024 else max(1, config.WORKERS)


_tight = threading.Lock()                 # while memory is tight only one photo at a time may start
_one_video = threading.Semaphore(1)       # videos are the heaviest: never two at once


def _guarded(photo):
    """Analyse one file, noting it in Drive first: if the server dies on it, the next restore knows which file it was."""
    # logged before the work starts, so after a crash the log's last "starting" line names the file that caused it
    print(f"[scan] starting {photo['name']} ({'video' if is_video(photo) else 'photo'}), memory {_rss_mb():.0f} MB",
          flush=True)
    persist.photo_started(photo["id"])
    try:
        return _analyse(photo)
    finally:
        persist.photo_finished(photo["id"])


_helper = None   # an analyser.Analyser while a scan runs on a small server (analysis in a separate process)


def _analyse(photo):
    if _helper:
        return _helper.analyse(photo, is_video(photo))
    soft = config.MEMORY_SOFT_MB
    if is_video(photo):
        with _one_video:
            if _rss_mb() > soft:
                _trim_memory()
            return process_photo(photo)
    if soft and _rss_mb() > soft:
        with _tight:
            _trim_memory()
            return process_photo(photo)
    return process_photo(photo)


_rebuild_gate = threading.Semaphore(1)   # rebuilding previews loads whole photos: one at a time, next to a scan


def rebuild_cache(photo_id: int) -> bool:
    """After a restart the preview/thumbnail cache is empty. Re-create it for one photo from its source file."""
    p = db.q1(f"SELECT * FROM photos WHERE id=? AND {db.VISIBLE}", (photo_id,))
    if not p:
        return False
    with _rebuild_gate:
        if images.cache_path(photo_id, "preview").exists():
            return True   # another request just made it
        try:
            if is_video(p):
                img = _video_cover(p)
            else:
                img, _, _ = images.load(_fetch(p))
            images.write_cache(photo_id, img)
            for f in db.q("SELECT id, x, y, w, h FROM faces WHERE photo_id=?", (photo_id,)):
                images.save_face_crop(img, f["id"], (f["x"], f["y"], f["w"], f["h"]))
        except Exception as e:
            print(f"[cache] could not rebuild the preview of {p['name']}: {e}", flush=True)
            return False
    return True


def _video_cover(p):
    """A still picture for a video's thumbnail: Drive's own preview picture, or the middle frame of a local file."""
    if p["source"] != "local":
        return drive.video_preview(p["source_id"], config.PREVIEW_MAX_SIDE)[0]
    import cv2
    from PIL import Image
    cap = cv2.VideoCapture(p["source_id"], cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 1])
    try:
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
        cap.set(cv2.CAP_PROP_POS_FRAMES, n // 2)
        ok, bgr = cap.read()
        if not ok:
            raise ValueError("no frame could be read")
        img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        img.thumbnail((config.PREVIEW_MAX_SIDE, config.PREVIEW_MAX_SIDE))
        return img
    finally:
        cap.release()


def _fetch(photo) -> bytes:
    if photo["source"] == "local":
        return Path(photo["source_id"]).read_bytes()
    return drive.download(photo["source_id"])


def _iou(a, b):
    x1, y1 = max(a["x"], b["x"]), max(a["y"], b["y"])
    x2, y2 = min(a["x"] + a["w"], b["x"] + b["w"]), min(a["y"] + a["h"], b["y"] + b["h"])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = a["w"] * a["h"] + b["w"] * b["h"] - inter
    return inter / union if union > 0 else 0.0


def is_video(photo) -> bool:
    return (photo.get("mime") or "").startswith("video/") or \
        Path(photo["name"]).suffix.lower() in config.VIDEO_EXTENSIONS


def _video_taken_at(name: str):
    """Phone videos are usually named like 20261211_105256.mp4 or VID_20261211_105256.mp4."""
    import re
    m = re.search(r"(20\d{2})(\d{2})(\d{2})[_-](\d{2})(\d{2})(\d{2})", name)
    if not m:
        return None
    try:
        return datetime(*map(int, m.groups())).isoformat()
    except ValueError:
        return None


def _small_server() -> bool:
    lim = _memory_limit_mb()
    return bool(lim and lim < 1024)


def _read_video_frames(photo):
    """Download the video and read a few frames from it. Returns ([(PIL image, faces)], width, height)."""
    import cv2
    from PIL import Image
    tmp = None
    path = photo["source_id"]
    try:
        if photo["source"] != "local":
            tmp = tempfile.NamedTemporaryFile(suffix=Path(photo["name"]).suffix, delete=False)
            try:
                drive.download_to(photo["source_id"], tmp)  # streamed to disk, never held in memory
            finally:
                tmp.close()
            path = tmp.name
        # one decoder thread: by default FFmpeg starts one per CPU core it sees (16+ on Render's hosts), each holding
        # full-size 4K frames -- measured ~600 MB for one 4K video vs ~140 MB with a single thread
        cap = cv2.VideoCapture(path, cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 1])
        if not cap.isOpened():
            raise ValueError("Video can't be read")
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
        frames = []  # (PIL image, faces)
        for pos in config.VIDEO_SAMPLE_POINTS:
            cap.set(cv2.CAP_PROP_POS_FRAMES, min(n - 1, int(n * pos)))
            ok, bgr = cap.read()
            if not ok:
                continue
            big = max(bgr.shape[:2])
            if big > config.DETECT_MAX_SIDE:  # shrink a (possibly 4K) frame right away to save memory
                k = config.DETECT_MAX_SIDE / big
                bgr = cv2.resize(bgr, (int(bgr.shape[1] * k), int(bgr.shape[0] * k)), interpolation=cv2.INTER_AREA)
            img = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            del bgr
            img.thumbnail((config.DETECT_MAX_SIDE, config.DETECT_MAX_SIDE), Image.LANCZOS)
            frames.append((img, faces.analyze(images.to_bgr(img))))
        W, H = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if frames and frames[0][0].width < frames[0][0].height and W > H:
            W, H = H, W  # rotated phone video
        cap.release()
    finally:
        if tmp:
            os.unlink(tmp.name)
    return frames, W, H


def process_video(photo):
    """Look for faces in a few frames of the video; each person is kept once per video."""
    if photo["source"] != "local" and _small_server():
        # a phone video (4K, HEVC) needs more memory to download and decode than a 512 MB server has, and going over
        # the limit restarts the whole server. There, Drive's own preview picture of the video is analysed instead.
        img, W, H = drive.video_preview(photo["source_id"], config.DETECT_MAX_SIDE)
        if img.width < img.height and W > H:
            W, H = H, W  # rotated phone video
        frames = [(img, faces.analyze(images.to_bgr(img)))]
    else:
        frames, W, H = _read_video_frames(photo)
    if not frames:
        raise ValueError("No frames could be read from the video")
    # thumbnail = the sampled frame with the most faces (middle one on a tie)
    cover = max(range(len(frames)), key=lambda i: (len(frames[i][1]), -abs(i - len(frames) // 2)))
    images.write_cache(photo["id"], frames[cover][0])
    # the same person shows up in several frames: keep their best-quality face only
    found = sorted(((f, fi) for fi, (_, fs) in enumerate(frames) for f in fs), key=lambda t: -t[0]["quality"])
    kept = []
    for f, fi in found:
        if all(float(f["embedding"] @ k["embedding"]) < 0.5 for k, _ in kept):
            kept.append((f, fi))
    # names given earlier to this video's faces are carried over to the most similar new face
    old = db.q("SELECT id, embedding, person_id, status FROM faces WHERE photo_id=? AND status IN ('confirmed','auto','ignored')",
               (photo["id"],))
    with db.tx() as c:
        c.execute("DELETE FROM faces WHERE photo_id=?", (photo["id"],))
        new_ids = []
        for f, fi in kept:
            fid = c.execute("INSERT INTO faces(photo_id,x,y,w,h,det_score,quality,embedding) VALUES(?,?,?,?,?,?,?,?)",
                            (photo["id"], f["x"], f["y"], f["w"], f["h"], f["det_score"], f["quality"],
                             faces.to_blob(f["embedding"]))).lastrowid
            new_ids.append(fid)
            if old:
                sims = [(float(f["embedding"] @ faces.from_blob(o["embedding"])), o) for o in old]
                s, o = max(sims, key=lambda t: t[0])
                if s >= 0.6:
                    c.execute("UPDATE faces SET person_id=?, status=? WHERE id=?", (o["person_id"], o["status"], fid))
                    old.remove(o)
        c.execute("""UPDATE photos SET status='done', error=NULL, width=?, height=?, face_count=?, analysed_at=datetime('now'),
                     taken_at=COALESCE(taken_at, ?) WHERE id=?""",
                  (W, H, len(kept), _video_taken_at(photo["name"]), photo["id"]))
    for fid, (f, fi) in zip(new_ids, kept):
        images.save_face_crop(frames[fi][0], fid, (f["x"], f["y"], f["w"], f["h"]))
    return len(kept)


def process_photo(photo):
    if is_video(photo):
        return process_video(photo)
    data = _fetch(photo)
    img, (W, H), taken = images.load(data)
    images.write_cache(photo["id"], img)
    found = faces.analyze(images.to_bgr(img))
    # decisions a human already made on this photo (names, ignored faces, "not X") are carried over to the
    # newly detected faces that sit in the same place, so re-analysing never loses work
    old = db.q("SELECT id, x, y, w, h, person_id, status FROM faces WHERE photo_id=? AND status IN ('confirmed','auto','ignored')",
               (photo["id"],))
    rej = {}
    for r in db.q("SELECT fr.face_id, fr.person_id FROM face_rejections fr JOIN faces f ON f.id=fr.face_id WHERE f.photo_id=?",
                  (photo["id"],)):
        rej.setdefault(r["face_id"], []).append(r["person_id"])
    covers = {r["cover_face_id"]: r["id"] for r in db.q("SELECT id, cover_face_id FROM persons WHERE cover_face_id IS NOT NULL")}
    old_all = db.q("SELECT id, x, y, w, h FROM faces WHERE photo_id=?", (photo["id"],))
    with db.tx() as c:
        c.execute("DELETE FROM faces WHERE photo_id=?", (photo["id"],))
        taken_old = set()
        for f in found:
            fid = c.execute("INSERT INTO faces(photo_id,x,y,w,h,det_score,quality,embedding) VALUES(?,?,?,?,?,?,?,?)",
                            (photo["id"], f["x"], f["y"], f["w"], f["h"], f["det_score"], f["quality"],
                             faces.to_blob(f["embedding"]))).lastrowid
            best = max(((_iou(f, o), o) for o in old_all if o["id"] not in taken_old), key=lambda t: t[0], default=(0, None))
            if best[0] < 0.4:
                continue
            o = best[1]
            taken_old.add(o["id"])
            decided = next((d for d in old if d["id"] == o["id"]), None)
            if decided:
                c.execute("UPDATE faces SET person_id=?, status=? WHERE id=?", (decided["person_id"], decided["status"], fid))
            for pid in rej.get(o["id"], []):
                c.execute("INSERT OR IGNORE INTO face_rejections(face_id, person_id) VALUES(?,?)", (fid, pid))
            if o["id"] in covers:
                c.execute("UPDATE persons SET cover_face_id=? WHERE id=?", (fid, covers[o["id"]]))
        c.execute("""UPDATE photos SET status='done', error=NULL, width=?, height=?, face_count=?, analysed_at=datetime('now'),
                     taken_at=COALESCE(taken_at, ?) WHERE id=?""", (W, H, len(found), taken, photo["id"]))
    for f in db.q("SELECT id, x, y, w, h FROM faces WHERE photo_id=?", (photo["id"],)):
        images.cache_path(f["id"], "faces").unlink(missing_ok=True)  # face ids can be reused after a re-scan
        images.face_crop(photo["id"], f["id"], (f["x"], f["y"], f["w"], f["h"]))
    return len(found)


def _file_info(path: str):
    """(taken_at, width, height) read from the image header only (fast)."""
    from PIL import Image
    try:
        with Image.open(path) as im:
            taken = images._taken_at(im)
            w, h = im.size
            if (im.getexif().get(0x0112) or 1) in (5, 6, 7, 8):  # rotated by EXIF
                w, h = h, w
            return taken, w, h
    except Exception:
        return None, None, None


def _sync_local(rows, location: str):
    """Keep the index in step with the folder on disk.

    * A photo that was moved / copied to the scanned folder (or re-saved, e.g. '.JPG' -> '.jpg' or a smaller
      export) is re-linked to its new file instead of being added twice, so its faces and names are kept.
      It counts as the same photo when the file name matches (ignoring case) and the capture time matches.
    * Photos inside the scanned folder whose file no longer exists are removed from the index.
    Returns (relinked, removed).
    """
    root = str(Path(location).expanduser().resolve())
    known = {r["source_id"] for r in db.q("SELECT source_id FROM photos WHERE source='local'")}
    new_files = [r for r in rows if r[1] not in known]
    on_disk = {r[1] for r in rows}
    # photos that could have moved here: not part of this folder's current files
    candidates = {}
    for p in db.q("SELECT id, source_id, name, taken_at, width, height FROM photos WHERE source='local'"):
        if p["source_id"] not in on_disk:
            candidates.setdefault(p["name"].lower(), []).append(p)
    relinked = 0
    for r in new_files:
        cands = candidates.get(r[2].lower())
        if not cands:
            continue
        taken, w, h = _file_info(r[1])
        for p in cands:
            same_time = taken and p["taken_at"] and taken[:19] == p["taken_at"][:19]
            same_shape = not taken and not p["taken_at"] and p["width"] and w and \
                abs(p["width"] / p["height"] - w / h) < 0.01
            if same_time or same_shape:
                with db.tx() as c:
                    c.execute("UPDATE photos SET source_id=?, name=?, folder=?, width=?, height=? WHERE id=?",
                              (r[1], r[2], r[3], w, h, p["id"]))
                cands.remove(p)
                relinked += 1
                break
    # files deleted from the scanned folder
    gone = [p["id"] for p in db.q("SELECT id, source_id FROM photos WHERE source='local'")
            if (p["source_id"] + "/").startswith(root + "/") and p["source_id"] not in on_disk]
    if gone:
        with db.tx() as c:
            c.executemany("DELETE FROM photos WHERE id=?", [(i,) for i in gone])
    return relinked, len(gone)


def _sig(path: str):
    try:
        st = os.stat(path)
        return f"{st.st_size}-{int(st.st_mtime)}"
    except OSError:
        return None


def _mark_replaced(rows):
    """A file whose size or modified time changed since we last saw it was replaced/edited: analyse it again."""
    known = {r["source_id"]: r for r in db.q("SELECT id, source_id, file_sig FROM photos WHERE source='local'")}
    stale, sigs = [], []
    for r in rows:
        p = known.get(r[1])
        sig = _sig(r[1])
        if not p or sig is None:
            continue
        if p["file_sig"] and p["file_sig"] != sig:
            stale.append((p["id"],))
        if p["file_sig"] != sig:
            sigs.append((sig, p["id"]))
    with db.tx() as c:
        c.executemany("UPDATE photos SET file_sig=? WHERE id=?", sigs)
        c.executemany("UPDATE photos SET status='pending' WHERE id=?", stale)
    return len(stale)


def scan(source: str, location: str, full: bool = False):
    job.update(phase="indexing", message="Looking for photos…")
    rows = _index_local(location) if source == "local" else _index_drive(location)
    relinked = removed = 0
    if source == "local":
        relinked, removed = _sync_local(rows, location)
    with db.tx() as c:
        c.executemany("""INSERT INTO photos(source,source_id,name,folder,mime,taken_at) VALUES(?,?,?,?,?,?)
                         ON CONFLICT(source,source_id) DO NOTHING""", rows)
    replaced = 0
    if source == "local":
        replaced = _mark_replaced(rows)
    if full:  # re-read every photo in this folder from scratch (names are carried over, see process_photo)
        ids = [(r[1],) for r in rows]
        with db.tx() as c:
            c.executemany("UPDATE photos SET status='pending', crash_count=0 WHERE source='%s' AND source_id=?" % source, ids)
    # files the server already died on twice are left out (see persist.py); a full re-scan gives them another try
    pending = db.q("SELECT * FROM photos WHERE status IN ('pending','error') AND source=? AND crash_count<? ORDER BY id",
                   (source, persist.MAX_CRASHES))
    job.update(phase="detecting", total=len(pending), done=0,
               message=f"{len(rows)} photos found, {len(pending)} new to analyse")
    global _helper
    limit = _memory_limit_mb()
    workers = worker_count()
    _helper = analyser.Analyser() if analyser.use_helper(limit) else None
    if _helper:
        workers = 1
    print(f"[scan] {len(pending)} to analyse, {workers} at a time{' in a helper process' if _helper else ''}, "
          f"memory {_rss_mb():.0f} MB of {f'{limit:.0f} MB' if limit else 'unknown limit'}", flush=True)
    try:
        n_faces, errors = _run(pending, workers, limit)
    finally:
        if _helper:
            _helper.stop()
            _helper = None
    job.update(phase="recognizing", message="Matching and grouping faces…")
    stats = recognize()
    return {"photos_found": len(rows), "analysed": len(pending), "faces_found": n_faces, "errors": errors,
            "relinked": relinked, "removed": removed, "replaced": replaced, **stats}


def _run(pending, workers, limit):
    errors = 0
    n_faces = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_guarded, p): p for p in pending}
        for i, fut in enumerate(as_completed(futs), 1):
            p = futs[fut]
            try:
                n_faces += fut.result()
            except Exception as e:
                errors += 1
                # a file that needed more memory than the helper may have would only fail again: skip it like a crash
                crashes = persist.MAX_CRASHES if isinstance(e, analyser.HelperDied) else 0
                with db.tx() as c:
                    # a photo that was analysed before keeps its earlier result (and stays visible): only the error is noted
                    c.execute("UPDATE photos SET status=CASE WHEN analysed_at IS NOT NULL THEN 'done' ELSE 'error' END, "
                              "error=?, crash_count=MAX(crash_count, ?) WHERE id=?", (str(e)[:500], crashes, p["id"]))
            job.update(done=i, errors=errors, message=f"Analysed {p['name']}")
            persist.mark_dirty()   # progress is saved to Drive in the background, so a crash loses little
            _trim_memory()
            rss = _rss_mb() + (_helper.rss if _helper and _helper.proc else 0)
            print(f"[scan] {i}/{len(pending)} {p['name']}: memory {rss:.0f} MB"
                  + (f" (helper {_helper.rss:.0f} MB)" if _helper and _helper.proc else ""), flush=True)
            if limit and rss > limit - 90:
                persist.save_now()   # close to the limit: save right now, in case the next photo is the last one
            if job.cancelled:
                for f in futs:
                    f.cancel()
                break
    return n_faces, errors


# ---------------------------------------------------------------- recognition

def _person_scores(emb_q: np.ndarray, protos: dict[int, np.ndarray]):
    """Score every face against every person. Returns (person_ids, scores[n_faces, n_people])."""
    pids = list(protos)
    out = np.full((len(emb_q), len(pids)), -1.0, dtype=np.float32)
    for j, pid in enumerate(pids):
        P = protos[pid]
        sims = emb_q @ P.T                                 # (n, m)
        k = min(3, P.shape[0])
        topk = np.sort(sims, axis=1)[:, -k:].mean(axis=1)  # robust to age / angle variation
        cen = P.mean(axis=0)
        cen /= np.linalg.norm(cen) or 1
        out[:, j] = 0.5 * topk + 0.5 * (emb_q @ cen)
    return pids, out


def recognize(recluster=True):
    """Re-evaluate every face that a human hasn't decided on yet.

    recluster=False keeps the existing groups of unknown faces (fast path used after each manual correction)."""
    with recognize_lock:
        rows = db.q("SELECT id, photo_id, embedding, person_id, status, similarity, cluster_id FROM faces WHERE status!='ignored'")
        if not rows:
            return {"auto": 0, "suggested": 0, "unknown": 0, "clusters": 0}
        ids = np.array([r["id"] for r in rows])
        E = np.stack([faces.from_blob(r["embedding"]) for r in rows])
        status = [r["status"] for r in rows]
        person = [r["person_id"] for r in rows]
        sim = [r["similarity"] for r in rows]
        photo = [r["photo_id"] for r in rows]

        protos = {}
        for i, r in enumerate(rows):
            if r["status"] == "confirmed" and r["person_id"]:
                protos.setdefault(r["person_id"], []).append(i)
        protos = {pid: E[idx] for pid, idx in protos.items()}
        rejected = {}
        for r in db.q("SELECT face_id, person_id FROM face_rejections"):
            rejected.setdefault(r["face_id"], set()).add(r["person_id"])

        open_idx = [i for i, s in enumerate(status) if s != "confirmed"]
        if protos and open_idx:
            pids, S = _person_scores(E[open_idx], protos)
            for row, i in enumerate(open_idx):
                sc = S[row].copy()
                for j, pid in enumerate(pids):
                    if pid in rejected.get(int(ids[i]), ()):
                        sc[j] = -1
                order = np.argsort(-sc)
                best = float(sc[order[0]])
                second = float(sc[order[1]]) if len(order) > 1 else -1
                # a face already recognised as someone stays theirs (so their photos never vanish by themselves),
                # unless another person is now clearly the better match. A human "not X" removes it (rejections).
                cur = person[i] if status[i] == "auto" and person[i] in pids else None
                # (only while it still looks plausible: far below the "suggest" level it was a mistake after all)
                if cur is not None and sc[pids.index(cur)] >= config.KEEP_AUTO_SIM:
                    cur_sc = float(sc[pids.index(cur)])
                    if not (pids[order[0]] != cur and best >= config.AUTO_ASSIGN_SIM and best - cur_sc >= 0.08):
                        status[i], sim[i] = "auto", cur_sc
                        continue
                if best >= config.AUTO_ASSIGN_SIM and best - second >= 0.04:
                    status[i], person[i], sim[i] = "auto", pids[order[0]], best
                elif best >= config.SUGGEST_SIM:
                    status[i], person[i], sim[i] = "suggested", pids[order[0]], best
                else:
                    status[i], person[i], sim[i] = "unknown", None, None
        else:
            for i in open_idx:
                status[i], person[i], sim[i] = "unknown", None, None

        # a person appears at most once per photo: keep the strongest face
        rank = {"confirmed": 3, "auto": 2, "suggested": 1}
        best_in_photo = {}
        for i in range(len(rows)):
            if person[i] is None:
                continue
            key = (photo[i], person[i])
            j = best_in_photo.get(key)
            if j is None:
                best_in_photo[key] = i
                continue
            a, b = (i, j) if (rank[status[i]], sim[i] or 1) > (rank[status[j]], sim[j] or 1) else (j, i)
            best_in_photo[key] = a
            if status[b] != "confirmed":
                status[b], person[b], sim[b] = "unknown", None, None

        # group the still-unknown faces so they can be named in one go
        unk = [i for i in range(len(rows)) if status[i] == "unknown"]
        if not recluster:
            cluster = [rows[i]["cluster_id"] if status[i] == "unknown" else None for i in range(len(rows))]
            n_clusters = len({c for c in cluster if c is not None})
        else:
            cluster = [None] * len(rows)
            n_clusters = 0
        if recluster and len(unk) >= 2:
            from scipy.cluster.hierarchy import fcluster, linkage
            from scipy.spatial.distance import pdist
            labels = fcluster(linkage(pdist(E[unk], "cosine"), "average"), 1 - config.CLUSTER_SIM, "distance")
            groups = {}
            for i, lab in zip(unk, labels):
                groups.setdefault(lab, []).append(i)
            for members in groups.values():
                if len(members) >= config.MIN_CLUSTER_SIZE:
                    cid = int(min(ids[m] for m in members))  # stable id across runs
                    n_clusters += 1
                    for m in members:
                        cluster[m] = cid

        with db.tx() as c:
            c.executemany("UPDATE faces SET status=?, person_id=?, similarity=?, cluster_id=? WHERE id=?",
                          [(status[i], person[i], sim[i], cluster[i], int(ids[i])) for i in range(len(rows))])
            c.execute("UPDATE faces SET cluster_id=NULL WHERE status='ignored'")
        return {"auto": status.count("auto"), "suggested": status.count("suggested"),
                "unknown": status.count("unknown"), "clusters": n_clusters}
