"""Face detection (YuNet) + face embeddings (SFace), both via OpenCV's DNN module. Runs fully on this machine."""
import os
import threading

os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "threads;1")   # videos: one decoder thread (see process_video)

import cv2
import numpy as np

from . import config

_local = threading.local()


def _models():
    m = getattr(_local, "models", None)
    if m is None:
        det = cv2.FaceDetectorYN.create(str(config.DETECTOR_MODEL), "", (320, 320),
                                        config.DETECTION_SCORE, 0.3, 5000)
        rec = cv2.FaceRecognizerSF.create(str(config.RECOGNIZER_MODEL), "")
        m = _local.models = (det, rec)
    return m


def _sharpness(gray_crop):
    if gray_crop.size == 0:
        return 0.0
    return float(cv2.Laplacian(gray_crop, cv2.CV_64F).var())


def analyze(bgr: np.ndarray):
    """Return list of faces: dict(x,y,w,h relative, det_score, quality, embedding float32[128] L2-normalised)."""
    det, rec = _models()
    h, w = bgr.shape[:2]
    det.setInputSize((w, h))
    _, found = det.detect(bgr)
    faces = []
    if found is None:
        return faces
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    for f in found:
        fx, fy, fw, fh = f[:4]
        score = float(f[14])
        if min(fw, fh) < config.MIN_FACE_PX:
            continue
        aligned = rec.alignCrop(bgr, f)
        emb = rec.feature(aligned).flatten().astype(np.float32)
        n = np.linalg.norm(emb)
        if n == 0:
            continue
        emb /= n
        x0, y0 = max(int(fx), 0), max(int(fy), 0)
        sharp = _sharpness(gray[y0:int(fy + fh), x0:int(fx + fw)])
        # quality: blend of detector confidence, size and sharpness, 0..1
        size_q = min(1.0, min(fw, fh) / 120.0)
        sharp_q = min(1.0, sharp / 150.0)
        quality = round(0.4 * score + 0.3 * size_q + 0.3 * sharp_q, 3)
        faces.append({
            "x": float(max(0.0, fx / w)), "y": float(max(0.0, fy / h)),
            "w": float(min(fw / w, 1.0)), "h": float(min(fh / h, 1.0)),
            "det_score": round(score, 4), "quality": float(quality), "embedding": emb,
        })
    return faces


def to_blob(emb: np.ndarray) -> bytes:
    return emb.astype(np.float32).tobytes()


def from_blob(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype=np.float32)


def confidence(sim: float | None) -> int | None:
    """Map raw cosine similarity to a friendly 0-100 confidence score."""
    if sim is None:
        return None
    return int(round(100 * min(1.0, max(0.0, (sim - 0.30) / (0.80 - 0.30)))))
