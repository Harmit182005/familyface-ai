"""Central configuration. Everything can be overridden with environment variables."""
import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("FAMILYFACE_DATA_DIR", BACKEND_DIR / "data"))
CACHE_DIR = DATA_DIR / "cache"
DB_PATH = DATA_DIR / "familyface.db"
MODELS_DIR = Path(os.environ.get("FAMILYFACE_MODELS_DIR", BACKEND_DIR / "models"))
FRONTEND_DIST = BACKEND_DIR.parent / "frontend" / "dist"

DETECTOR_MODEL = MODELS_DIR / "face_detection_yunet_2023mar.onnx"
RECOGNIZER_MODEL = MODELS_DIR / "face_recognition_sface_2021dec.onnx"

# Google OAuth / Drive
CLIENT_SECRETS_FILE = Path(os.environ.get("GOOGLE_CLIENT_SECRETS", BACKEND_DIR / "client_secret.json"))
PUBLIC_URL = os.environ.get("FAMILYFACE_PUBLIC_URL", "http://localhost:8000").rstrip("/")
FRONTEND_URL = os.environ.get("FAMILYFACE_FRONTEND_URL", PUBLIC_URL).rstrip("/")
OAUTH_REDIRECT_URI = f"{PUBLIC_URL}/api/auth/callback"
GOOGLE_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    # Full Drive scope is needed to read existing photos AND create person folders/shortcuts next to them.
    "https://www.googleapis.com/auth/drive",
]
DRIVE_ROOT_FOLDER_NAME = os.environ.get("FAMILYFACE_DRIVE_FOLDER", "FamilyFace AI")

# Optional access control: comma-separated Google emails allowed to use the app.
# Empty = no login required (fine when the server only listens on localhost).
ALLOWED_EMAILS = {e.strip().lower() for e in os.environ.get("FAMILYFACE_ALLOWED_EMAILS", "").split(",") if e.strip()}
SECRET_KEY = os.environ.get("FAMILYFACE_SECRET_KEY", "")

# Image processing
DETECT_MAX_SIDE = 1280      # photos are downscaled to this before detection
PREVIEW_MAX_SIDE = 1600     # cached preview used by the UI and for face crops
THUMB_MAX_SIDE = 420
MIN_FACE_PX = 36            # faces smaller than this (in the detection image) are skipped
DETECTION_SCORE = 0.82
WORKERS = int(os.environ.get("FAMILYFACE_WORKERS", "4"))
# above this process size (MB) photos are analysed one at a time until memory is back down (0 = off)
MEMORY_SOFT_MB = int(os.environ.get("FAMILYFACE_MEMORY_SOFT_MB", "330"))

# Recognition thresholds (cosine similarity of SFace embeddings)
AUTO_ASSIGN_SIM = 0.60      # >= : assigned automatically
SUGGEST_SIM = 0.47          # >= : suggested, needs human verification
KEEP_AUTO_SIM = 0.40        # >= : a face matched automatically earlier stays matched (photos don't vanish by themselves)
CLUSTER_SIM = 0.42          # average-linkage threshold when grouping unknown faces
MIN_CLUSTER_SIZE = 2

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".3gp", ".webm"}
VIDEO_SAMPLE_POINTS = (0.10, 0.35, 0.60, 0.85)   # where in each video frames are taken to look for faces

for d in (DATA_DIR, CACHE_DIR):
    d.mkdir(parents=True, exist_ok=True)
