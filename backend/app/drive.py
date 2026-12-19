"""Google OAuth + Google Drive: listing photos, downloading them, and building per-person folders of shortcuts.

Per-person folders hold Drive *shortcuts* to the original file, so a group photo appears in every
member's folder without the image ever being copied.
"""
import io
import json
import os
import re
import secrets
import threading
import time

from . import config, db

FOLDER_MIME = "application/vnd.google-apps.folder"
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"

if config.PUBLIC_URL.startswith("http://localhost") or config.PUBLIC_URL.startswith("http://127.0.0.1"):
    os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")  # OAuth over plain http is fine on localhost
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

_pending: dict[str, dict] = {}   # oauth state -> {verifier, ts}
_local = threading.local()


def configured() -> bool:
    return config.CLIENT_SECRETS_FILE.exists()


def _flow(state=None):
    from google_auth_oauthlib.flow import Flow
    return Flow.from_client_secrets_file(str(config.CLIENT_SECRETS_FILE), scopes=config.GOOGLE_SCOPES,
                                         redirect_uri=config.OAUTH_REDIRECT_URI, state=state)


def auth_url() -> str:
    flow = _flow()
    verifier = secrets.token_urlsafe(64)
    flow.code_verifier = verifier
    url, state = flow.authorization_url(access_type="offline", prompt="consent", include_granted_scopes="true")
    now = time.time()
    for k in [k for k, v in _pending.items() if now - v["ts"] > 900]:
        _pending.pop(k, None)
    _pending[state] = {"verifier": verifier, "ts": now}
    return url


def finish_auth(state: str, authorization_response: str) -> dict:
    p = _pending.pop(state, None)
    if not p:
        raise ValueError("Unknown or expired sign-in attempt, please try again.")
    flow = _flow(state)
    flow.code_verifier = p["verifier"]
    flow.fetch_token(authorization_response=authorization_response)
    creds = flow.credentials
    db.set_setting("google_token", creds.to_json())
    _local.__dict__.clear()
    info = _service("oauth2", "v2").userinfo().get().execute()
    user = {"email": info.get("email"), "name": info.get("name"), "picture": info.get("picture")}
    db.set_setting("google_user", json.dumps(user))
    return user


def bootstrap_from_env():
    """On hosts with no disk (Render's free plan) the Google sign-in is lost with the database at every restart.
    If FAMILYFACE_GOOGLE_TOKEN holds the token (shown to the admin on the Admin page), it is put back, so the server
    can restore the library from the Drive backup by itself, without anyone signing in again."""
    raw = os.environ.get("FAMILYFACE_GOOGLE_TOKEN", "").strip()
    if not raw or db.get_setting("google_token"):
        return
    try:
        tok = json.loads(raw)
        if not tok.get("refresh_token"):
            raise ValueError("it has no refresh_token")
    except Exception as e:
        print(f"[drive] FAMILYFACE_GOOGLE_TOKEN is not usable ({e}); sign in to Google from the Admin page", flush=True)
        return
    db.set_setting("google_token", json.dumps(tok))
    _local.__dict__.clear()
    try:
        info = _service("oauth2", "v2").userinfo().get().execute()
        db.set_setting("google_user", json.dumps({"email": info.get("email"), "name": info.get("name"),
                                                  "picture": info.get("picture")}))
    except Exception as e:
        print(f"[drive] the Google token from FAMILYFACE_GOOGLE_TOKEN does not work ({e})", flush=True)
        db.set_setting("google_token", None)
        _local.__dict__.clear()


def env_token() -> str | None:
    """The value to put in FAMILYFACE_GOOGLE_TOKEN: only what is needed to get new access (no short-lived token)."""
    raw = db.get_setting("google_token")
    if not raw:
        return None
    t = json.loads(raw)
    keep = ("refresh_token", "client_id", "client_secret", "token_uri", "scopes")
    return json.dumps({k: t[k] for k in keep if t.get(k)}, separators=(",", ":"))


def credentials():
    raw = db.get_setting("google_token")
    if not raw:
        return None
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    creds = Credentials.from_authorized_user_info(json.loads(raw), config.GOOGLE_SCOPES)
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
        db.set_setting("google_token", creds.to_json())
    return creds


def user():
    raw = db.get_setting("google_user")
    return json.loads(raw) if raw else None


def disconnect():
    raw = db.get_setting("google_token")
    if raw:
        try:
            import requests
            tok = json.loads(raw).get("refresh_token") or json.loads(raw).get("token")
            requests.post("https://oauth2.googleapis.com/revoke", params={"token": tok}, timeout=10)
        except Exception:
            pass
    db.set_setting("google_token", None)
    db.set_setting("google_user", None)
    _local.__dict__.clear()


def _service(name="drive", version="v3"):
    """googleapiclient objects are not thread-safe: keep one per thread."""
    key = f"svc_{name}"
    svc = getattr(_local, key, None)
    if svc is None:
        from googleapiclient.discovery import build
        creds = credentials()
        if not creds:
            raise RuntimeError("Google Drive is not connected")
        svc = build(name, version, credentials=creds, cache_discovery=False)
        setattr(_local, key, svc)
    return svc


def parse_folder_id(text: str | None) -> str:
    if not text:
        return "root"
    m = re.search(r"folders/([A-Za-z0-9_-]+)", text) or re.search(r"[?&]id=([A-Za-z0-9_-]+)", text)
    return m.group(1) if m else text.strip()


def folder_name(folder_id: str) -> str:
    if folder_id == "root":
        return "My Drive"
    return _service().files().get(fileId=folder_id, fields="name", supportsAllDrives=True).execute()["name"]


def list_images(folder_id: str, recursive=True):
    """Yield image file dicts from a Drive folder (and its subfolders)."""
    svc = _service()
    stack, seen = [(folder_id, "")], set()
    skip = set(filter(None, [db.get_setting("drive_output_folder_id")]))
    while stack:
        fid, path = stack.pop()
        if fid in seen or fid in skip:
            continue
        seen.add(fid)
        token = None
        while True:
            res = svc.files().list(
                q=f"'{fid}' in parents and trashed=false and (mimeType contains 'image/' or mimeType contains 'video/' or mimeType='{FOLDER_MIME}')",
                fields="nextPageToken, files(id,name,mimeType,size,imageMediaMetadata(time,width,height))",
                pageSize=1000, pageToken=token, supportsAllDrives=True, includeItemsFromAllDrives=True,
            ).execute()
            for f in res.get("files", []):
                if f["mimeType"] == FOLDER_MIME:
                    if recursive:
                        stack.append((f["id"], f"{path}/{f['name']}" if path else f["name"]))
                else:
                    f["folder"] = path
                    yield f
            token = res.get("nextPageToken")
            if not token:
                break


def _size(file_id: str) -> int:
    try:
        r = _service().files().get(fileId=file_id, fields="size", supportsAllDrives=True).execute()
        return int(r.get("size") or 0)
    except Exception:
        return 0


def _check_size(file_id: str, max_bytes: int):
    size = _size(file_id)
    if size > max_bytes:
        raise ValueError(f"File too large ({size // (1024 * 1024)} MB), skipped to protect server memory")


def download(file_id: str, max_bytes: int = 40 * 1024 * 1024) -> bytes:
    from googleapiclient.http import MediaIoBaseDownload
    _check_size(file_id, max_bytes)
    req = _service().files().get_media(fileId=file_id, supportsAllDrives=True)
    buf = io.BytesIO()
    dl = MediaIoBaseDownload(buf, req, chunksize=8 * 1024 * 1024)
    done = False
    while not done:
        _, done = dl.next_chunk(num_retries=3)
    return buf.getvalue()


def stream(file_id: str, chunk: int = 4 * 1024 * 1024):
    """Yield a Drive file piece by piece (for viewing and downloads): any size, little memory."""
    from googleapiclient.http import MediaIoBaseDownload
    req = _service().files().get_media(fileId=file_id, supportsAllDrives=True)
    buf = io.BytesIO()
    dl = MediaIoBaseDownload(buf, req, chunksize=chunk)
    done = False
    while not done:
        _, done = dl.next_chunk(num_retries=3)
        yield buf.getvalue()
        buf.seek(0)
        buf.truncate()


def open_media(file_id: str, range_header: str | None = None):
    """Open a Drive file for streaming to the browser, passing on a Range request (needed to seek in videos and to
    play them at all on iPhone). Returns the open `requests` response; the caller streams and closes it."""
    from google.auth.transport.requests import AuthorizedSession
    headers = {"Range": range_header} if range_header else {}
    r = AuthorizedSession(credentials()).get(
        f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media&supportsAllDrives=true",
        headers=headers, stream=True, timeout=60)
    if r.status_code >= 400:
        r.close()
        raise FileNotFoundError(f"Drive answered {r.status_code}")
    return r


def download_to(file_id: str, fh, max_bytes: int = 400 * 1024 * 1024):
    """Stream a Drive file straight into an open file (used for videos), so it never sits in memory."""
    from googleapiclient.http import MediaIoBaseDownload
    _check_size(file_id, max_bytes)
    req = _service().files().get_media(fileId=file_id, supportsAllDrives=True)
    dl = MediaIoBaseDownload(fh, req, chunksize=8 * 1024 * 1024)
    done = False
    while not done:
        _, done = dl.next_chunk(num_retries=3)


def video_preview(file_id: str, max_side: int):
    """Drive's own preview picture of a video (one frame), so the video itself is never downloaded or decoded.
    Returns (PIL RGB image, video width, video height)."""
    from google.auth.transport.requests import AuthorizedSession
    from PIL import Image
    meta = _service().files().get(fileId=file_id, fields="thumbnailLink,videoMediaMetadata(width,height)",
                                  supportsAllDrives=True).execute()
    link = meta.get("thumbnailLink")
    if not link:
        raise ValueError("Google Drive has no preview picture for this video yet, skipped (try again later)")
    link = re.sub(r"=s\d+(-[a-z0-9-]+)?$", f"=s{max_side}", link)   # ask for a bigger picture than the default 220 px
    r = AuthorizedSession(credentials()).get(link, timeout=60)
    r.raise_for_status()
    img = Image.open(io.BytesIO(r.content)).convert("RGB")
    img.thumbnail((max_side, max_side))
    vm = meta.get("videoMediaMetadata") or {}
    return img, int(vm.get("width") or img.width), int(vm.get("height") or img.height)


# ---------- organising: one folder per person, filled with shortcuts ----------

def _ensure_folder(name: str, parent: str, known_id: str | None = None) -> str:
    svc = _service()
    if known_id:
        try:
            f = svc.files().get(fileId=known_id, fields="id,trashed,name").execute()
            if not f.get("trashed"):
                if f["name"] != name:
                    svc.files().update(fileId=known_id, body={"name": name}).execute()
                return known_id
        except Exception:
            pass
    safe = name.replace("\\", "\\\\").replace("'", "\\'")
    res = svc.files().list(q=f"name='{safe}' and '{parent}' in parents and mimeType='{FOLDER_MIME}' and trashed=false",
                           fields="files(id)").execute().get("files", [])
    if res:
        return res[0]["id"]
    return svc.files().create(body={"name": name, "mimeType": FOLDER_MIME, "parents": [parent]}, fields="id").execute()["id"]


def sync_people(progress=lambda msg: None) -> dict:
    """Make Drive match the app: '<FamilyFace AI>/<Person>/' folders with a shortcut per photo of that person."""
    from googleapiclient.errors import HttpError
    svc = _service()
    root = _ensure_folder(config.DRIVE_ROOT_FOLDER_NAME, "root", db.get_setting("drive_output_folder_id"))
    db.set_setting("drive_output_folder_id", root)
    created = removed = 0
    people = db.q("SELECT * FROM persons ORDER BY name")
    for p in people:
        progress(f"Syncing {p['name']}")
        folder = _ensure_folder(p["name"], root, p["drive_folder_id"])
        if folder != p["drive_folder_id"]:
            with db.tx() as c:
                c.execute("UPDATE persons SET drive_folder_id=? WHERE id=?", (folder, p["id"]))
            with db.tx() as c:  # folder was recreated: old shortcuts are gone
                c.execute("DELETE FROM drive_links WHERE person_id=?", (p["id"],))
        want = {r["id"]: r for r in db.q(
            """SELECT DISTINCT ph.id, ph.source_id, ph.name FROM photos ph JOIN faces f ON f.photo_id=ph.id
               WHERE ph.source='drive' AND f.person_id=? AND f.status IN ('auto','confirmed')""", (p["id"],))}
        have = {r["photo_id"]: r["shortcut_id"] for r in db.q("SELECT * FROM drive_links WHERE person_id=?", (p["id"],))}
        for photo_id in set(have) - set(want):
            try:
                svc.files().delete(fileId=have[photo_id]).execute()
            except HttpError:
                pass
            with db.tx() as c:
                c.execute("DELETE FROM drive_links WHERE person_id=? AND photo_id=?", (p["id"], photo_id))
            removed += 1
        for photo_id in set(want) - set(have):
            ph = want[photo_id]
            sc = svc.files().create(body={
                "name": ph["name"], "mimeType": SHORTCUT_MIME, "parents": [folder],
                "shortcutDetails": {"targetId": ph["source_id"]},
            }, fields="id").execute()
            with db.tx() as c:
                c.execute("INSERT OR REPLACE INTO drive_links(person_id,photo_id,shortcut_id) VALUES(?,?,?)",
                          (p["id"], photo_id, sc["id"]))
            created += 1
    return {"created": created, "removed": removed, "people": len(people), "folder_id": root,
            "folder_url": f"https://drive.google.com/drive/folders/{root}"}


def delete_person_folder(folder_id: str | None):
    if not folder_id or not credentials():
        return
    try:
        _service().files().update(fileId=folder_id, body={"trashed": True}).execute()
    except Exception:
        pass
