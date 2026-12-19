# FamilyFace AI

FamilyFace AI sorts family photos by the people in them. It finds every face in your Google Drive photos (or in a folder on your computer) and groups faces that look alike. You name each group once, and the app then recognises that person in the rest of the library. It can also build one Google Drive folder per family member. Those folders hold **shortcuts** to the original photos, not copies, so a group photo shows up in everyone's folder but is stored only once.

## Features

| | |
|---|---|
| **Google Drive** | Sign in with Google, pick a folder (subfolders are included) and scan it. Nothing has to be downloaded or uploaded by hand. |
| **Face detection and recognition** | YuNet (detection) and SFace (recognition) run through OpenCV, on your computer. Group photos with many faces, different angles, lighting and ages are all handled. |
| **Automatic grouping** | Faces that aren't named yet are clustered, so you can name dozens of photos with one name. |
| **Confidence and review** | Every match has a confidence score. Confident matches are assigned automatically. Uncertain ones wait in **Review → Check matches** until you confirm or reject them. A rejected match is never suggested again. |
| **Dashboard** | See all photos and each member's gallery. Filter by one or more people: *any of them*, *all of them together*, or *only them*. Search by name or file name, show only group photos, photos still needing review, or photos without faces. |
| **Corrections** | Click any face in a photo to confirm it, rename it, move it to another person or ignore it. You can also rename, merge or remove people and choose each person's profile photo. |
| **Drive folders** | **Update person folders in Drive** creates `FamilyFace AI/<Name>/` with a shortcut to each of that person's photos, and keeps those folders in sync with your corrections. |
| **Privacy** | Face data (the numeric "embeddings") stays in a local SQLite database. It is never sent to Google or anyone else. One button deletes all face data. |

## Quick start

Requirements: Python 3.11 or newer, Node 18 or newer.

```bash
./start.sh
```

Then open http://localhost:8000.

The first run creates the Python environment, downloads the two face models (about 39 MB, from the official OpenCV Zoo) and builds the web app.

To try it without Google, go to **Dashboard → Folder on this computer**, enter a folder path and click **Scan folder**.

## Connecting Google Drive (one-time setup)

Google requires every app that reads Drive to have its own OAuth client:

1. Go to https://console.cloud.google.com/ and create a project, for example "FamilyFace".
2. Under **APIs & Services → Library**, enable the **Google Drive API**.
3. Under **APIs & Services → OAuth consent screen**:
   - Choose **External**, then fill in the app name and your email.
   - Add the scopes `.../auth/drive`, `userinfo.email` and `userinfo.profile`.
   - Under **Test users**, add the Google account(s) that hold the family photos.
4. Under **APIs & Services → Credentials**, create an **OAuth client ID**:
   - Application type: **Web application**.
   - Authorised redirect URI: `http://localhost:8000/api/auth/callback`
5. Download the JSON file, save it as `backend/client_secret.json`, then restart.
6. On the dashboard click **Connect Google Drive**, paste the link of the folder with the photos and click **Scan Drive photos**.

The app asks for the full `drive` scope. It needs this to read photos it did not create and to put shortcuts next to them. While the app stays in "Testing" mode with you as a test user, Google does not require app verification.

## How to use it

1. **Scan.** About 0.5 s per photo, so roughly 10–15 minutes for 1,200 photos. Only new photos are analysed when you scan again.
2. **Review → Unnamed groups.** Type a name under each group. Click **Check all** to leave out wrong faces first. Click **Not family / ignore** for strangers, such as guests in the background.
3. **Review → Check matches.** Confirm or reject faces the app wasn't sure about. Each confirmation teaches it more about that person.
4. **Review → Other unknown faces.** These are faces that appear only once. Select some and name them, or ignore them.
5. **Family members.** Each person's gallery. The **Faces** tab lets you remove wrong matches; **Needs check** lists the uncertain ones.
6. **Dashboard → Update person folders in Drive.** Builds or refreshes the Drive folders.

## Admin access

Anyone who opens the website can browse photos, videos and family members. The **Admin** page needs the admin ID and password. It holds scanning, Google Drive, privacy and face review, plus every edit (naming, merging, removing). The server refuses these actions to anyone not logged in as admin, even if they call it directly.

To set or change the admin ID and password:

```bash
cd backend && .venv/bin/python set_admin.py
```

The password is stored only as a salted PBKDF2 hash in the local database. After 5 wrong attempts, logins from that address are paused for 10 minutes. An admin session lasts 12 hours.

## Videos

Videos (`.mp4`, `.mov`, `.m4v`, …) are included. Faces are taken from 4 frames of each video, and each person is kept once per video. Videos play in the viewer.

## Configuration

These are environment variables:

| Variable | Default | |
|---|---|---|
| `FAMILYFACE_ALLOWED_EMAILS` | *(empty)* | Comma-separated Google accounts allowed to use the app. When set, everyone must sign in first. Use this whenever the server is reachable by others. |
| `FAMILYFACE_PUBLIC_URL` | `http://localhost:8000` | Public address of the backend. The OAuth redirect is `<this>/api/auth/callback`. |
| `FAMILYFACE_FRONTEND_URL` | same as above | Where to return after sign-in. Set it to `http://localhost:5173` when using the Vite dev server. |
| `FAMILYFACE_DATA_DIR` | `backend/data` | Database and image cache. |
| `FAMILYFACE_WORKERS` | `4` | Photos analysed in parallel. |
| `FAMILYFACE_DRIVE_FOLDER` | `FamilyFace AI` | Name of the Drive folder that holds the person folders. |
| `GOOGLE_CLIENT_SECRETS` | `backend/client_secret.json` | Path to the OAuth client file. |

Recognition thresholds are in `backend/app/config.py`. Cosine similarity of at least `AUTO_ASSIGN_SIM` (0.60) is assigned automatically. At least `SUGGEST_SIM` (0.47) is sent for review. `CLUSTER_SIM` (0.42) controls how tight the unnamed groups are. Raise `CLUSTER_SIM` if groups mix different people; lower it if one person is split into many groups.

## Development

```bash
# backend (API on :8000)
cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000
# frontend with hot reload (:5173, forwards /api to :8000; set API_TARGET to change)
cd frontend && npm run dev
```

## Architecture

```
frontend/  React + Vite single-page app (dashboard, photos, people, review, photo viewer)
backend/app/
  main.py      FastAPI routes (auth, scan jobs, photos, people, review actions, privacy)
  pipeline.py  background scan job: index → detect + embed (thread pool) → match → cluster
  faces.py     YuNet face detection + SFace 128-d embeddings + quality score
  images.py    decoding, EXIF orientation/date, preview/thumbnail/face-crop cache
  drive.py     Google OAuth (PKCE), Drive listing/download, person folders made of shortcuts
  db.py        SQLite schema (photos, faces, persons, face_rejections, drive_links, settings)
```

**How matching works.** Each face is turned into a 128-number embedding. A face's score for a person is the average of two things: its similarity to that person's 3 closest verified faces (this copes with age and angle changes) and its similarity to the person's average face. A person can appear at most once in a photo. Faces that match nobody are grouped with average-linkage hierarchical clustering.

## Put it online 24/7 (free)
See **[deploy/ORACLE-CLOUD-GUIDE.md](deploy/ORACLE-CLOUD-GUIDE.md)**: a free Oracle Cloud server, your own HTTPS address,
and a family password so only relatives can see the photos (`python set_admin.py --family`).
# familyface-ai
# familyface-ai
# familyface-ai
# familyface-ai
# familyface-ai
# familyface-ai
# familyface-ai

## Hosts that wipe the disk on restart (Render free plan)

The database is backed up to `FamilyFace AI/familyface-backup.db.gz` in Google Drive. To have the server restore it
by itself after a restart (so visitors never see an empty library), sign in to Google once, open **Admin → Stay
connected after restarts**, copy the value and add it to your host as the environment variable
`FAMILYFACE_GOOGLE_TOKEN`. Keep it secret: it gives access to your Drive. If you press *Disconnect*, copy the new value
after signing in again. When a save would hold fewer photos or people than the backup, the older backup is kept as a
dated copy in the same folder.
