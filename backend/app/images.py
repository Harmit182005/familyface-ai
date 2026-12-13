"""Image decoding, orientation fixing, EXIF dates and the local preview/thumbnail cache."""
import io
from datetime import datetime

import cv2
import numpy as np
from PIL import Image, ImageOps

from . import config

try:  # optional HEIC support (iPhone photos)
    import pillow_heif  # type: ignore
    pillow_heif.register_heif_opener()
except Exception:
    pass

Image.MAX_IMAGE_PIXELS = 50_000_000  # bigger images are skipped instead of crashing the small server


def cache_path(photo_id: int, kind: str):
    sub = config.CACHE_DIR / kind / f"{photo_id // 1000:03d}"
    sub.mkdir(parents=True, exist_ok=True)
    return sub / f"{photo_id}.jpg"


def _taken_at(img: Image.Image):
    try:
        exif = img.getexif()
        raw = exif.get_ifd(0x8769).get(36867) or exif.get(306)  # DateTimeOriginal / DateTime
        if raw:
            return datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S").isoformat()
    except Exception:
        pass
    return None


def load(data: bytes):
    """Decode photo bytes. Returns (PIL RGB image oriented upright, original (w,h), taken_at)."""
    img = Image.open(io.BytesIO(data))
    taken = _taken_at(img)
    if img.format == "JPEG":
        img.draft("RGB", (config.DETECT_MAX_SIDE, config.DETECT_MAX_SIDE))  # fast JPEG downscale on decode
    img = ImageOps.exif_transpose(img)
    full = img.size
    img = img.convert("RGB")
    img.thumbnail((config.DETECT_MAX_SIDE, config.DETECT_MAX_SIDE), Image.LANCZOS)
    return img, full, taken


def to_bgr(img: Image.Image) -> np.ndarray:
    return cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)


def write_cache(photo_id: int, img: Image.Image):
    p = img.copy()
    p.thumbnail((config.PREVIEW_MAX_SIDE, config.PREVIEW_MAX_SIDE), Image.LANCZOS)
    p.save(cache_path(photo_id, "preview"), "JPEG", quality=86)
    t = img.copy()
    t.thumbnail((config.THUMB_MAX_SIDE, config.THUMB_MAX_SIDE), Image.LANCZOS)
    t.save(cache_path(photo_id, "thumb"), "JPEG", quality=82)


def face_crop(photo_id: int, face_id: int, box) -> bytes | None:
    out = cache_path(face_id, "faces")
    if out.exists():
        return out.read_bytes()
    src = cache_path(photo_id, "preview")
    if not src.exists():
        return None
    return save_face_crop(Image.open(src), face_id, box)


def save_face_crop(img: Image.Image, face_id: int, box) -> bytes:
    """Cut a square face thumbnail out of img (box is relative 0..1) and cache it."""
    out = cache_path(face_id, "faces")
    W, H = img.size
    x, y, w, h = box
    cx, cy, side = (x + w / 2) * W, (y + h / 2) * H, max(w * W, h * H) * 1.6
    crop = img.crop((int(cx - side / 2), int(cy - side / 2), int(cx + side / 2), int(cy + side / 2)))
    crop = crop.resize((200, 200), Image.LANCZOS)
    crop.save(out, "JPEG", quality=85)
    return out.read_bytes()
