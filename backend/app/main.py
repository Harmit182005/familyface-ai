"""FamilyFace AI – HTTP API."""
import io
import secrets
import shutil
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, URLSafeTimedSerializer

import atexit

from . import admin, config, db, drive, faces, images, persist, pipeline

db.init()
admin.bootstrap_from_env()     # no-disk hosts: the admin login comes back by itself after a restart
persist.started_empty()        # an empty database must look for a backup in Drive before it may save over it
drive.bootstrap_from_env()     # no-disk hosts: the Google Drive connection comes back by itself after a restart
if persist.restore_if_empty():  # ...and with it the whole library, before the first visitor arrives
    admin.bootstrap_from_env()
persist.start()                # background saver (database -> Google Drive)
atexit.register(persist.flush)  # a normal restart/deploy saves what is still unsaved
app = FastAPI(title="FamilyFace AI")

SESSION_COOKIE = "ff_session"
_secret = config.SECRET_KEY or admin.env_secret() or db.get_setting("secret_key")
if not _secret:
    _secret = secrets.token_urlsafe(32)
    db.set_setting("secret_key", _secret)
signer = URLSafeTimedSerializer(_secret, salt="session")


def _session_email(request: Request):
    tok = request.cookies.get(SESSION_COOKIE)
    if not tok:
        return None
    try:
        return signer.loads(tok, max_age=30 * 24 * 3600)
    except BadSignature:
        return None


def _is_admin(request: Request) -> bool:
    tok = request.cookies.get(admin.COOKIE)
    if not tok:
        return False
    try:
        return admin_signer.loads(tok, max_age=admin.MAX_AGE) == db.get_setting("admin_user")
    except BadSignature:
        return False


admin_signer = URLSafeTimedSerializer(_secret, salt="admin")


@app.middleware("http")
async def require_admin(request: Request, call_next):
    if admin.needs_admin(request.method, request.url.path) and not _is_admin(request):
        return JSONResponse({"detail": "Admin login required"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def autosave(request: Request, call_next):
    """Every successful change (naming a person, a scan result...) schedules a save of the database to Drive."""
    resp = await call_next(request)
    path = request.url.path
    if request.method not in ("GET", "HEAD", "OPTIONS") and path.startswith("/api/") and resp.status_code < 400 \
            and not path.startswith(("/api/backup", "/api/admin/", "/api/viewer/")):
        persist.mark_dirty()
    return resp


view_signer = URLSafeTimedSerializer(_secret, salt="family")


def _has_family_access(request: Request) -> bool:
    if not admin.view_required() or _is_admin(request):
        return True
    tok = request.cookies.get(admin.VIEW_COOKIE)
    if not tok:
        return False
    try:
        return view_signer.loads(tok, max_age=admin.VIEW_MAX_AGE) == admin.view_token()
    except BadSignature:
        return False


@app.middleware("http")
async def require_family_password(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and not path.startswith(admin.VIEW_OPEN_PREFIXES) and not _has_family_access(request):
        return JSONResponse({"detail": "family_password"}, status_code=401)
    return await call_next(request)


@app.middleware("http")
async def require_login(request: Request, call_next):
    path = request.url.path
    if config.ALLOWED_EMAILS and path.startswith("/api/") and not path.startswith("/api/auth/"):
        if (_session_email(request) or "").lower() not in config.ALLOWED_EMAILS:
            return JSONResponse({"detail": "Sign in with an allowed Google account"}, status_code=401)
    return await call_next(request)


def _ids(v):
    if not v:
        return []
    return [int(x) for x in (v if isinstance(v, list) else str(v).split(",")) if str(x).strip()]


def _rematch():
    if not pipeline.job.state["running"]:
        pipeline.recognize(recluster=False)
    # while a scan runs, it re-matches everything when it finishes


# ------------------------------------------------------------------ admin

@app.get("/api/admin/status")
def admin_status(request: Request):
    return {"admin": _is_admin(request), "configured": admin.configured()}


@app.post("/api/admin/login")
def admin_login(request: Request, body: dict = Body(...)):
    ip = request.client.host if request.client else "?"
    wait = admin.locked_out(ip)
    if wait:
        raise HTTPException(429, f"Too many wrong attempts. Try again in {wait // 60 + 1} minutes.")
    if not admin.check(body.get("username", ""), body.get("password", "")):
        admin.failed(ip)
        raise HTTPException(401, "Wrong ID or password")
    admin.cleared(ip)
    resp = JSONResponse({"admin": True})
    resp.set_cookie(admin.COOKIE, admin_signer.dumps(db.get_setting("admin_user")), httponly=True, samesite="strict",
                    max_age=admin.MAX_AGE, secure=config.PUBLIC_URL.startswith("https"))
    return resp


@app.get("/api/admin/google-token")
def admin_google_token(request: Request):
    """For hosts with no disk: the value of FAMILYFACE_GOOGLE_TOKEN that keeps Drive connected across restarts."""
    if not _is_admin(request):
        raise HTTPException(403, "Admin login required")
    return {"token": drive.env_token(), "from_env": bool(__import__("os").environ.get("FAMILYFACE_GOOGLE_TOKEN"))}


@app.post("/api/admin/family-password")
def set_family_password(body: dict = Body(...)):
    """Admin only (see admin.needs_admin): turn the family password on, change it (logs every visitor out) or off."""
    pw = body.get("password")
    if pw is not None and len(str(pw)) < 6:
        raise HTTPException(400, "Use at least 6 characters")
    admin.set_view_password(str(pw) if pw else None)
    persist.mark_dirty()
    return {"required": admin.view_required()}


@app.post("/api/admin/logout")
def admin_logout():
    resp = JSONResponse({"admin": False})
    resp.delete_cookie(admin.COOKIE)
    return resp


# ------------------------------------------------------------------ family password (viewers)

def _secure() -> bool:
    return config.PUBLIC_URL.startswith("https")


@app.get("/api/viewer/status")
def viewer_status(request: Request):
    return {"required": admin.view_required(), "ok": _has_family_access(request)}


@app.post("/api/viewer/login")
def viewer_login(request: Request, body: dict = Body(...)):
    ip = "family:" + (request.client.host if request.client else "?")
    wait = admin.locked_out(ip)
    if wait:
        raise HTTPException(429, f"Too many wrong attempts. Try again in {wait // 60 + 1} minutes.")
    if not admin.check_view(body.get("password", "")):
        admin.failed(ip)
        raise HTTPException(401, "Wrong family password")
    admin.cleared(ip)
    resp = JSONResponse({"ok": True})
    resp.set_cookie(admin.VIEW_COOKIE, view_signer.dumps(admin.view_token()), httponly=True, samesite="lax",
                    max_age=admin.VIEW_MAX_AGE, secure=_secure())
    return resp


@app.post("/api/viewer/logout")
def viewer_logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(admin.VIEW_COOKIE)
    return resp


# ------------------------------------------------------------------ auth

@app.get("/api/auth/status")
def auth_status(request: Request):
    return {"drive_configured": drive.configured(), "connected": bool(db.get_setting("google_token")),
            "user": drive.user(), "login_required": bool(config.ALLOWED_EMAILS),
            "authenticated": (not config.ALLOWED_EMAILS) or
                             (_session_email(request) or "").lower() in config.ALLOWED_EMAILS}


@app.get("/api/auth/login")
def auth_login():
    if not drive.configured():
        raise HTTPException(400, "Google is not set up yet: put client_secret.json in the backend folder (see README).")
    return RedirectResponse(drive.auth_url())


@app.get("/api/auth/callback")
def auth_callback(request: Request, state: str = "", error: str = ""):
    if error:
        return RedirectResponse(f"{config.FRONTEND_URL}/?auth_error={error}")
    try:
        user = drive.finish_auth(state, f"{config.OAUTH_REDIRECT_URI}?{request.url.query}")
    except Exception as e:
        return RedirectResponse(f"{config.FRONTEND_URL}/?auth_error={str(e)[:200]}")
    if config.ALLOWED_EMAILS and (user.get("email") or "").lower() not in config.ALLOWED_EMAILS:
        drive.disconnect()
        return RedirectResponse(f"{config.FRONTEND_URL}/?auth_error=This Google account is not allowed")
    restored = persist.restore_if_empty()   # fresh server + a backup in Drive = get the earlier work back
    if restored:
        admin.bootstrap_from_env()
    resp = RedirectResponse(f"{config.FRONTEND_URL}/" +
                            (f"?restored={restored['done']}&skipped={restored['skipped']}" if restored else ""))
    resp.set_cookie(SESSION_COOKIE, signer.dumps(user.get("email") or ""), httponly=True, samesite="lax",
                    max_age=30 * 24 * 3600, secure=config.PUBLIC_URL.startswith("https"))
    return resp


@app.post("/api/auth/logout")
def auth_logout():
    drive.disconnect()
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE)
    return resp


# ------------------------------------------------------------------ settings, scanning, jobs

@app.get("/api/settings")
def get_settings():
    return {"local_folder": db.get_setting("local_folder", ""),
            "drive_folder": db.get_setting("drive_folder", ""),
            "drive_folder_name": db.get_setting("drive_folder_name", ""),
            "drive_output_folder_id": db.get_setting("drive_output_folder_id"),
            "thresholds": {"auto": config.AUTO_ASSIGN_SIM, "suggest": config.SUGGEST_SIM}}


@app.post("/api/settings")
def save_settings(body: dict = Body(...)):
    if "local_folder" in body:
        f = (body["local_folder"] or "").strip()
        if f and not Path(f).expanduser().is_dir():
            raise HTTPException(400, f"Folder not found: {f}")
        db.set_setting("local_folder", str(Path(f).expanduser().resolve()) if f else None)
    if "drive_folder" in body:
        fid = drive.parse_folder_id(body["drive_folder"])
        name = None
        if db.get_setting("google_token"):
            try:
                name = drive.folder_name(fid)
            except Exception:
                raise HTTPException(400, "That Drive folder can't be opened with the connected account.")
        db.set_setting("drive_folder", fid)
        db.set_setting("drive_folder_name", name)
    return get_settings()


@app.post("/api/scan")
def start_scan(body: dict = Body(...)):
    source = body.get("source")
    if source == "local":
        loc = db.get_setting("local_folder")
        if not loc:
            raise HTTPException(400, "Choose a local folder first")
    elif source == "drive":
        if not db.get_setting("google_token"):
            raise HTTPException(400, "Connect Google Drive first")
        loc = db.get_setting("drive_folder") or "root"
    else:
        raise HTTPException(400, "source must be 'local' or 'drive'")
    try:
        pipeline.job.start("scan", pipeline.scan, source, loc, bool(body.get("full")))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return pipeline.job.snapshot()


@app.post("/api/recognize")
def run_recognize():
    return pipeline.recognize()


@app.post("/api/drive/sync")
def drive_sync():
    if not db.get_setting("google_token"):
        raise HTTPException(400, "Connect Google Drive first")

    def run():
        pipeline.job.update(phase="syncing")
        return drive.sync_people(lambda m: pipeline.job.update(message=m))
    try:
        pipeline.job.start("drive_sync", run)
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    return pipeline.job.snapshot()


@app.get("/api/backup/status")
def backup_status():
    return persist.status()


@app.post("/api/backup/save")
def backup_save():
    ok = persist.save_now()
    return {**persist.status(), "ok": ok}


@app.post("/api/backup/restore")
def backup_restore():
    r = persist.restore_if_empty()
    if r:
        admin.bootstrap_from_env()
    return {**persist.status(), "restored_counts": r}


@app.get("/api/jobs/current")
def current_job():
    return pipeline.job.snapshot()


@app.post("/api/jobs/cancel")
def cancel_job():
    pipeline.job.cancel()
    return pipeline.job.snapshot()


@app.get("/api/stats")
def stats():
    s = db.q1("""SELECT (SELECT COUNT(*) FROM photos) photos,
                        (SELECT COUNT(*) FROM photos WHERE {v}) analysed,
                        (SELECT COUNT(*) FROM photos WHERE {v} AND mime LIKE 'video/%') videos,
                        (SELECT COUNT(*) FROM photos WHERE status='pending') pending,
                        (SELECT COUNT(*) FROM photos WHERE status='error') errors,
                        (SELECT COUNT(*) FROM photos WHERE {v} AND face_count=0) no_faces,
                        (SELECT COUNT(*) FROM faces) faces,
                        (SELECT COUNT(*) FROM faces WHERE status IN ('auto','confirmed')) identified,
                        (SELECT COUNT(*) FROM faces WHERE status='suggested') suggested,
                        (SELECT COUNT(*) FROM faces WHERE status='unknown') unknown,
                        (SELECT COUNT(*) FROM faces WHERE status='ignored') ignored,
                        (SELECT COUNT(DISTINCT cluster_id) FROM faces WHERE status='unknown' AND cluster_id IS NOT NULL) clusters,
                        (SELECT COUNT(*) FROM persons) people""".replace("{v}", db.VISIBLE))
    return s


# ------------------------------------------------------------------ photos

def _photo_people(photo_ids):
    if not photo_ids:
        return {}
    marks = ",".join("?" * len(photo_ids))
    out = {}
    for r in db.q(f"""SELECT f.photo_id, p.id, p.name FROM faces f JOIN persons p ON p.id=f.person_id
                      WHERE f.photo_id IN ({marks}) AND f.status IN ('auto','confirmed') ORDER BY f.x""", photo_ids):
        out.setdefault(r["photo_id"], []).append({"id": r["id"], "name": r["name"]})
    return out


def _photo_filter(person: str = "", mode: str = "any", q: str = "", filter: str = ""):
    """WHERE clause shared by the photo list and the ZIP download, so a download contains exactly what is shown."""
    # a photo shown once stays shown, also while it is being re-analysed or if a re-analysis failed
    where, args = [db.VISIBLE.replace("status", "ph.status").replace("analysed_at", "ph.analysed_at")], []
    pids = _ids(person)
    if pids:
        marks = ",".join("?" * len(pids))
        if mode == "all":
            where.append(f"""ph.id IN (SELECT photo_id FROM faces WHERE person_id IN ({marks})
                              AND status IN ('auto','confirmed') GROUP BY photo_id HAVING COUNT(DISTINCT person_id)=?)""")
            args += pids + [len(pids)]
        elif mode == "only":
            where.append(f"""ph.id IN (SELECT photo_id FROM faces WHERE person_id IN ({marks})
                              AND status IN ('auto','confirmed') GROUP BY photo_id HAVING COUNT(DISTINCT person_id)=?)""")
            where.append(f"""ph.id NOT IN (SELECT photo_id FROM faces WHERE status!='ignored'
                              AND (person_id IS NULL OR person_id NOT IN ({marks}) OR status NOT IN ('auto','confirmed')))""")
            args += pids + [len(pids)] + pids
        else:
            where.append(f"ph.id IN (SELECT photo_id FROM faces WHERE person_id IN ({marks}) AND status IN ('auto','confirmed'))")
            args += pids
    if q:
        where.append("""(ph.name LIKE ? OR ph.folder LIKE ? OR ph.id IN (SELECT f.photo_id FROM faces f JOIN persons p
                         ON p.id=f.person_id WHERE p.name LIKE ? AND f.status IN ('auto','confirmed')))""")
        args += [f"%{q}%"] * 3
    if filter == "no_faces":
        where.append("ph.face_count=0")
    elif filter == "needs_review":
        where.append("ph.id IN (SELECT photo_id FROM faces WHERE status IN ('suggested','unknown'))")
    elif filter == "videos":
        where.append("ph.mime LIKE 'video/%'")
    elif filter == "photos":
        where.append("(ph.mime IS NULL OR ph.mime NOT LIKE 'video/%')")
    elif filter == "group":
        where.append("(SELECT COUNT(*) FROM faces WHERE photo_id=ph.id AND status!='ignored')>=3")
    return " AND ".join(where), args


@app.get("/api/photos")
def list_photos(person: str = "", mode: str = "any", q: str = "", filter: str = "", sort: str = "date",
                offset: int = 0, limit: int = 120):
    w, args = _photo_filter(person, mode, q, filter)
    order = {"date": "COALESCE(ph.taken_at, ph.added_at) DESC, ph.id DESC", "date_asc": "COALESCE(ph.taken_at, ph.added_at), ph.id",
             "name": "ph.name COLLATE NOCASE", "faces": "ph.face_count DESC, ph.id"}.get(sort, "ph.id")
    total = db.q1(f"SELECT COUNT(*) n FROM photos ph WHERE {w}", args)["n"]
    rows = db.q(f"""SELECT ph.id, ph.name, ph.folder, ph.source, ph.mime, ph.width, ph.height, ph.taken_at, ph.face_count, ph.analysed_at v
                    FROM photos ph WHERE {w} ORDER BY {order} LIMIT ? OFFSET ?""", args + [limit, offset])
    people = _photo_people([r["id"] for r in rows])
    for r in rows:
        r["people"] = people.get(r["id"], [])
    return {"total": total, "items": rows}


def _face_out(f):
    f = {k: v for k, v in f.items() if k != "embedding"}
    f["confidence"] = faces.confidence(f.get("similarity"))
    return f


@app.get("/api/photos/{pid}")
def get_photo(pid: int):
    p = db.q1("SELECT * FROM photos WHERE id=?", (pid,))
    if not p:
        raise HTTPException(404)
    fs = db.q("""SELECT f.*, p.name person_name FROM faces f LEFT JOIN persons p ON p.id=f.person_id
                 WHERE f.photo_id=? ORDER BY f.x""", (pid,))
    p["faces"] = [_face_out(f) for f in fs]
    if p["source"] == "drive":
        p["drive_url"] = f"https://drive.google.com/file/d/{p['source_id']}/view"
    p.pop("source_id", None) if p["source"] == "local" else None
    return p


def _cached(pid, kind):
    path = images.cache_path(pid, kind)
    if not path.exists() and not pipeline.rebuild_cache(pid):  # after a restart the cache is empty: rebuild it from the source
        raise HTTPException(404)
    # no-cache = the browser must re-check (cheap 304) so a replaced photo never shows its old picture
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})


@app.get("/api/photos/{pid}/thumb")
def photo_thumb(pid: int):
    return _cached(pid, "thumb")


@app.get("/api/photos/{pid}/preview")
def photo_preview(pid: int):
    return _cached(pid, "preview")


@app.get("/api/photos/{pid}/original")
def photo_original(pid: int, request: Request = None, download: bool = False):
    p = db.q1("SELECT * FROM photos WHERE id=?", (pid,))
    if not p:
        raise HTTPException(404)
    headers = {"Content-Disposition": _disposition("attachment" if download else "inline", p["name"])}
    if p["source"] == "local":
        if not Path(p["source_id"]).exists():
            raise HTTPException(404, "Original file is no longer there")
        return FileResponse(p["source_id"], headers=headers)
    rng = request.headers.get("range") if request else None
    try:
        r = drive.open_media(p["source_id"], rng)
    except Exception:
        raise HTTPException(404, "The original file can't be opened in Google Drive (moved, deleted or no access)")
    headers["Accept-Ranges"] = "bytes"
    for h in ("Content-Length", "Content-Range"):
        if r.headers.get(h):
            headers[h] = r.headers[h]

    def body():
        try:
            yield from r.iter_content(1 << 20)
        finally:
            r.close()
    return StreamingResponse(body(), status_code=r.status_code if r.status_code == 206 else 200,
                             media_type=p.get("mime") or "image/jpeg", headers=headers)


def _disposition(kind: str, filename: str) -> str:
    from urllib.parse import quote
    ascii_name = filename.encode("ascii", "replace").decode().replace('"', "'")
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


class _ZipStream:
    """File-like sink for zipfile that hands the written bytes to a generator in chunks."""
    def __init__(self):
        self.buf = []

    def write(self, b):
        self.buf.append(bytes(b))
        return len(b)

    def flush(self):
        pass

    def take(self):
        data, self.buf = b"".join(self.buf), []
        return data


@app.get("/api/download/zip")
def download_zip(ids: str = "", person: str = "", mode: str = "any", q: str = "", filter: str = "", name: str = ""):
    """Original files as one ZIP, streamed while it is built (no temp file, works for the whole library).
    Either ids=1,2,3 or the same filters as /api/photos."""
    import zipfile
    if ids:
        sel = _ids(ids)
        marks = ",".join("?" * len(sel))
        rows = db.q(f"SELECT id, source, source_id, name, folder FROM photos WHERE {db.VISIBLE} AND id IN ({marks})", sel)
    else:
        w, args = _photo_filter(person, mode, q, filter)
        rows = db.q(f"SELECT id, source, source_id, name, folder FROM photos ph WHERE {w} ORDER BY COALESCE(ph.taken_at, ph.added_at), ph.id", args)
    if not rows:
        raise HTTPException(404, "No photos to download")
    if len(rows) == 1:  # a single photo needs no zip
        return photo_original(rows[0]["id"], None, download=True)

    def generate():
        out = _ZipStream()
        used = set()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
            for r in rows:
                arc = f"{r['folder']}/{r['name']}" if r["folder"] else r["name"]
                base, dot, ext = arc.rpartition(".")
                n = 1
                while arc.lower() in used:  # same file name in two places
                    n += 1
                    arc = f"{base} ({n}).{ext}" if dot else f"{arc} ({n})"
                used.add(arc.lower())
                try:
                    if r["source"] == "local":
                        f = open(r["source_id"], "rb")
                        parts = iter(lambda: f.read(1 << 20), b"")
                    else:
                        f = None
                        parts = drive.stream(r["source_id"])
                    first = next(parts, b"")
                except Exception:
                    continue  # file vanished or can't be read: skip it, the rest of the ZIP still works
                try:
                    with zf.open(arc, "w", force_zip64=True) as dst:
                        dst.write(first)
                        for chunk in parts:
                            dst.write(chunk)
                            if len(out.buf) > 8:
                                yield out.take()
                finally:
                    if f:
                        f.close()
                yield out.take()
        yield out.take()

    zip_name = f"{(name or 'FamilyFace photos').strip()[:80]}.zip"
    return StreamingResponse(generate(), media_type="application/zip",
                             headers={"Content-Disposition": _disposition("attachment", zip_name)})


@app.get("/api/faces/{fid}/crop")
def face_crop(fid: int, request: Request):
    f = db.q1("SELECT id, photo_id, x, y, w, h FROM faces WHERE id=?", (fid,))
    if not f:
        raise HTTPException(404)
    data = images.face_crop(f["photo_id"], f["id"], (f["x"], f["y"], f["w"], f["h"]))
    if data is None and pipeline.rebuild_cache(f["photo_id"]):
        data = images.face_crop(f["photo_id"], f["id"], (f["x"], f["y"], f["w"], f["h"]))
    if data is None:
        raise HTTPException(404)
    import hashlib
    etag = '"%s"' % hashlib.md5(data).hexdigest()
    headers = {"Cache-Control": "private, no-cache", "ETag": etag}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    return Response(data, media_type="image/jpeg", headers=headers)


# ------------------------------------------------------------------ people

PERSON_SQL = """SELECT p.*,
    (SELECT COUNT(DISTINCT photo_id) FROM faces WHERE person_id=p.id AND status IN ('auto','confirmed')) photo_count,
    (SELECT COUNT(*) FROM faces WHERE person_id=p.id AND status='confirmed') confirmed_count,
    (SELECT COUNT(*) FROM faces WHERE person_id=p.id AND status='suggested') suggested_count,
    COALESCE(p.cover_face_id, (SELECT id FROM faces WHERE person_id=p.id AND status IN ('confirmed','auto')
                               ORDER BY status='confirmed' DESC, quality DESC LIMIT 1)) cover
    FROM persons p"""


@app.get("/api/people")
def list_people():
    return db.q(PERSON_SQL + " ORDER BY p.name COLLATE NOCASE")


def _person(pid):
    p = db.q1(PERSON_SQL + " WHERE p.id=?", (pid,))
    if not p:
        raise HTTPException(404, "Person not found")
    return p


def _create_person(name, relation=None):
    name = (name or "").strip()
    if not name:
        raise HTTPException(400, "Name is required")
    if db.q1("SELECT id FROM persons WHERE name=? COLLATE NOCASE", (name,)):
        raise HTTPException(409, f"'{name}' already exists")
    with db.tx() as c:
        return c.execute("INSERT INTO persons(name, relation) VALUES(?,?)", (name, relation)).lastrowid


@app.post("/api/people")
def create_person(body: dict = Body(...)):
    pid = _create_person(body.get("name"), body.get("relation"))
    if body.get("face_ids"):
        _assign(_ids(body["face_ids"]), pid)
    return _person(pid)


@app.get("/api/people/{pid}")
def get_person(pid: int):
    return _person(pid)


@app.patch("/api/people/{pid}")
def update_person(pid: int, body: dict = Body(...)):
    _person(pid)
    with db.tx() as c:
        if "name" in body:
            name = (body["name"] or "").strip()
            if not name:
                raise HTTPException(400, "Name is required")
            other = db.q1("SELECT id FROM persons WHERE name=? COLLATE NOCASE AND id!=?", (name, pid))
            if other:
                raise HTTPException(409, f"'{name}' already exists – use Merge instead")
            c.execute("UPDATE persons SET name=? WHERE id=?", (name, pid))
        if "relation" in body:
            c.execute("UPDATE persons SET relation=? WHERE id=?", (body["relation"], pid))
        if "cover_face_id" in body:
            c.execute("UPDATE persons SET cover_face_id=? WHERE id=?", (body["cover_face_id"], pid))
    return _person(pid)


@app.delete("/api/people/{pid}")
def delete_person(pid: int):
    p = _person(pid)
    drive.delete_person_folder(p.get("drive_folder_id"))
    with db.tx() as c:
        c.execute("UPDATE faces SET person_id=NULL, status='unknown', similarity=NULL WHERE person_id=?", (pid,))
        c.execute("DELETE FROM persons WHERE id=?", (pid,))
    _rematch()
    return {"ok": True}


@app.post("/api/people/{pid}/merge")
def merge_person(pid: int, body: dict = Body(...)):
    into = int(body["into"])
    src, dst = _person(pid), _person(into)
    if pid == into:
        raise HTTPException(400, "Pick a different person")
    drive.delete_person_folder(src.get("drive_folder_id"))
    with db.tx() as c:
        c.execute("UPDATE faces SET person_id=? WHERE person_id=?", (into, pid))
        c.execute("DELETE FROM face_rejections WHERE person_id=?", (pid,))
        c.execute("DELETE FROM persons WHERE id=?", (pid,))
    _rematch()
    return _person(dst["id"])


@app.get("/api/people/{pid}/faces")
def person_faces(pid: int, status: str = "confirmed,auto", limit: int = 300):
    sts = [s for s in status.split(",") if s]
    marks = ",".join("?" * len(sts))
    rows = db.q(f"""SELECT id, photo_id, status, similarity, quality FROM faces WHERE person_id=? AND status IN ({marks})
                    ORDER BY status='confirmed' DESC, quality DESC LIMIT ?""", [pid] + sts + [limit])
    return [_face_out(r) for r in rows]


# ------------------------------------------------------------------ review: suggestions & clusters

@app.get("/api/review/suggestions")
def suggestions(person: int | None = None, limit: int = 200):
    args = []
    extra = ""
    if person:
        extra, args = " AND f.person_id=?", [person]
    rows = db.q(f"""SELECT f.id, f.photo_id, f.similarity, f.quality, f.person_id, p.name person_name
                    FROM faces f JOIN persons p ON p.id=f.person_id WHERE f.status='suggested'{extra}
                    ORDER BY f.similarity DESC LIMIT ?""", args + [limit])
    return [_face_out(r) for r in rows]


@app.get("/api/clusters")
def clusters(limit: int = 60):
    rows = db.q("""SELECT cluster_id id, COUNT(*) size, COUNT(DISTINCT photo_id) photos FROM faces
                   WHERE status='unknown' AND cluster_id IS NOT NULL GROUP BY cluster_id ORDER BY size DESC LIMIT ?""",
                (limit,))
    for r in rows:
        r["faces"] = [x["id"] for x in db.q("""SELECT id FROM faces WHERE cluster_id=? AND status='unknown'
                                                 ORDER BY quality DESC LIMIT 8""", (r["id"],))]
    singles = db.q1("SELECT COUNT(*) n FROM faces WHERE status='unknown' AND cluster_id IS NULL")["n"]
    return {"clusters": rows, "unclustered": singles}


@app.get("/api/clusters/{cid}")
def cluster_detail(cid: int):
    rows = db.q("""SELECT id, photo_id, quality FROM faces WHERE cluster_id=? AND status='unknown'
                   ORDER BY quality DESC""", (cid,))
    if not rows:
        raise HTTPException(404, "Cluster not found (it may have been named already)")
    return {"id": cid, "faces": rows}


@app.get("/api/review/unclustered")
def unclustered(limit: int = 200, offset: int = 0):
    return db.q("""SELECT id, photo_id, quality FROM faces WHERE status='unknown' AND cluster_id IS NULL
                   ORDER BY quality DESC LIMIT ? OFFSET ?""", (limit, offset))


# ------------------------------------------------------------------ face actions (human verification)

def _assign(face_ids, person_id):
    if not face_ids:
        return
    marks = ",".join("?" * len(face_ids))
    with db.tx() as c:
        c.execute(f"UPDATE faces SET person_id=?, status='confirmed', similarity=NULL, cluster_id=NULL WHERE id IN ({marks})",
                  [person_id] + face_ids)
        c.execute(f"DELETE FROM face_rejections WHERE person_id=? AND face_id IN ({marks})", [person_id] + face_ids)


def _resolve_person(body):
    if body.get("person_id"):
        return _person(int(body["person_id"]))["id"]
    if body.get("new_name"):
        existing = db.q1("SELECT id FROM persons WHERE name=? COLLATE NOCASE", (body["new_name"].strip(),))
        return existing["id"] if existing else _create_person(body["new_name"], body.get("relation"))
    raise HTTPException(400, "person_id or new_name is required")


@app.post("/api/faces/assign")
def assign_faces(body: dict = Body(...)):
    pid = _resolve_person(body)
    _assign(_ids(body.get("face_ids")), pid)
    _rematch()
    return {"ok": True, "person": _person(pid)}


@app.post("/api/clusters/{cid}/assign")
def assign_cluster(cid: int, body: dict = Body(...)):
    exclude = set(_ids(body.get("exclude_face_ids")))
    ids = [r["id"] for r in db.q("SELECT id FROM faces WHERE cluster_id=? AND status='unknown'", (cid,))
           if r["id"] not in exclude]
    if not ids:
        raise HTTPException(404, "Cluster not found")
    pid = _resolve_person(body)
    _assign(ids, pid)
    if exclude:
        marks = ",".join("?" * len(exclude))
        with db.tx() as c:
            c.execute(f"UPDATE faces SET cluster_id=NULL WHERE id IN ({marks})", list(exclude))
    _rematch()
    return {"ok": True, "assigned": len(ids), "person": _person(pid)}


@app.post("/api/clusters/{cid}/ignore")
def ignore_cluster(cid: int):
    with db.tx() as c:
        c.execute("UPDATE faces SET status='ignored', person_id=NULL, cluster_id=NULL WHERE cluster_id=? AND status='unknown'", (cid,))
    return {"ok": True}


@app.post("/api/faces/confirm")
def confirm_faces(body: dict = Body(...)):
    ids = _ids(body.get("face_ids"))
    marks = ",".join("?" * len(ids))
    with db.tx() as c:
        c.execute(f"UPDATE faces SET status='confirmed' WHERE id IN ({marks}) AND person_id IS NOT NULL", ids)
    _rematch()
    return {"ok": True}


@app.post("/api/faces/reject")
def reject_faces(body: dict = Body(...)):
    """'This is not <person>': remember it so the face is never matched to them again."""
    ids = _ids(body.get("face_ids"))
    with db.tx() as c:
        for fid in ids:
            r = c.execute("SELECT person_id FROM faces WHERE id=?", (fid,)).fetchone()
            if r and r["person_id"]:
                c.execute("INSERT OR IGNORE INTO face_rejections(face_id, person_id) VALUES(?,?)", (fid, r["person_id"]))
            c.execute("UPDATE faces SET person_id=NULL, status='unknown', similarity=NULL WHERE id=?", (fid,))
    _rematch()
    return {"ok": True}


@app.post("/api/faces/ignore")
def ignore_faces(body: dict = Body(...)):
    ids = _ids(body.get("face_ids"))
    marks = ",".join("?" * len(ids))
    with db.tx() as c:
        c.execute(f"UPDATE faces SET status='ignored', person_id=NULL, cluster_id=NULL, similarity=NULL WHERE id IN ({marks})", ids)
    return {"ok": True}


@app.post("/api/faces/restore")
def restore_faces(body: dict = Body(...)):
    ids = _ids(body.get("face_ids"))
    marks = ",".join("?" * len(ids))
    with db.tx() as c:
        c.execute(f"UPDATE faces SET status='unknown' WHERE id IN ({marks}) AND status='ignored'", ids)
    _rematch()
    return {"ok": True}


# ------------------------------------------------------------------ privacy

@app.delete("/api/data/faces")
def wipe_face_data():
    """Forget every face, embedding and person, but keep the photo index (photos will be re-analysed)."""
    if pipeline.job.state["running"]:
        raise HTTPException(409, "Wait for the running job to finish")
    with db.tx() as c:
        for t in ("face_rejections", "drive_links", "faces", "persons"):
            c.execute(f"DELETE FROM {t}")
        c.execute("UPDATE photos SET status='pending', face_count=0")
    shutil.rmtree(config.CACHE_DIR / "faces", ignore_errors=True)
    return {"ok": True}


@app.delete("/api/data/all")
def wipe_everything():
    if pipeline.job.state["running"]:
        raise HTTPException(409, "Wait for the running job to finish")
    with db.tx() as c:
        for t in ("face_rejections", "drive_links", "faces", "persons", "photos"):
            c.execute(f"DELETE FROM {t}")
    shutil.rmtree(config.CACHE_DIR, ignore_errors=True)
    config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return {"ok": True}


# ------------------------------------------------------------------ frontend (production build)

if config.FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=config.FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        f = config.FRONTEND_DIST / path
        if path and f.is_file() and config.FRONTEND_DIST in f.resolve().parents:
            return FileResponse(f)
        if path.startswith(("api/", "_vercel/")) or "." in path.rsplit("/", 1)[-1]:
            raise HTTPException(404)   # a missing file (e.g. Vercel's analytics script when not on Vercel), not a page
        return FileResponse(config.FRONTEND_DIST / "index.html", headers={"Cache-Control": "no-cache"})
