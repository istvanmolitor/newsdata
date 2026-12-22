"""Arcfelismerés a cikkek képein (OpenCV YuNet detektor).

A modellt az első használatkor letölti a data/models mappába.
"""

import logging
import threading
import urllib.request
from dataclasses import dataclass

import cv2
import numpy as np

from .config import FACE_MIN_SIZE, FACE_SCORE_THRESHOLD, IMAGE_TIMEOUT, MAX_IMAGE_BYTES, MODELS_DIR, USER_AGENT

log = logging.getLogger(__name__)

MODEL_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
)
MODEL_FILE = MODELS_DIR / "face_detection_yunet_2023mar.onnx"

DETECT_MAX_SIDE = 1280  # a nagyobb képeket a detektáláshoz erre kicsinyítjük
CROP_MARGIN = 0.25  # a kivágott arckép ennyivel (az arc méretének arányában) nagyobb a befoglaló téglalapnál
JPEG_QUALITY = 90

_lock = threading.Lock()
_detector: cv2.FaceDetectorYN | None = None


class FaceError(Exception):
    """A kép nem tölthető le vagy nem dekódolható."""


@dataclass
class Face:
    x: int
    y: int
    width: int
    height: int
    score: float
    jpeg: bytes  # a kivágott arckép


def ensure_model() -> str:
    if not MODEL_FILE.exists():
        MODEL_FILE.parent.mkdir(parents=True, exist_ok=True)
        log.info("Arcfelismerő modell letöltése: %s", MODEL_URL)
        tmp = MODEL_FILE.with_suffix(".part")
        request = urllib.request.Request(MODEL_URL, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=60) as response:
            tmp.write_bytes(response.read())
        tmp.rename(MODEL_FILE)
    return str(MODEL_FILE)


def _get_detector() -> cv2.FaceDetectorYN:
    global _detector
    if _detector is None:
        _detector = cv2.FaceDetectorYN.create(ensure_model(), "", (320, 320), FACE_SCORE_THRESHOLD, 0.3, 5000)
    return _detector


def fetch_image(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "image/*"})
    try:
        with urllib.request.urlopen(request, timeout=IMAGE_TIMEOUT) as response:
            data = response.read(MAX_IMAGE_BYTES + 1)
    except Exception as exc:
        raise FaceError(f"A kép nem tölthető le: {exc}") from exc
    if len(data) > MAX_IMAGE_BYTES:
        raise FaceError("A kép túl nagy")
    return data


def decode_image(data: bytes) -> np.ndarray:
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise FaceError("A kép nem dekódolható (ismeretlen formátum)")
    return image


def detect_faces(image: np.ndarray) -> list[Face]:
    """Az arcok a képen, a magabiztosabb elöl."""
    height, width = image.shape[:2]
    scale = min(1.0, DETECT_MAX_SIDE / max(height, width))
    small = cv2.resize(image, (round(width * scale), round(height * scale))) if scale < 1 else image

    with _lock:  # a detektor nem szálbiztos (bemeneti méret állapot)
        detector = _get_detector()
        detector.setInputSize((small.shape[1], small.shape[0]))
        _, found = detector.detect(small)

    faces = []
    for row in found if found is not None else []:
        x, y, w, h = (float(v) / scale for v in row[:4])
        if min(w, h) < FACE_MIN_SIZE:
            continue
        x0, y0 = max(0, round(x)), max(0, round(y))
        x1, y1 = min(width, round(x + w)), min(height, round(y + h))
        if x1 <= x0 or y1 <= y0:
            continue
        mx, my = w * CROP_MARGIN, h * CROP_MARGIN
        crop = image[
            max(0, round(y - my)) : min(height, round(y + h + my)),
            max(0, round(x - mx)) : min(width, round(x + w + mx)),
        ]
        ok, jpeg = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
        if not ok:
            continue
        faces.append(Face(x0, y0, x1 - x0, y1 - y0, float(row[14]), jpeg.tobytes()))
    faces.sort(key=lambda f: f.score, reverse=True)
    return faces


def detect_faces_in_url(url: str) -> list[Face]:
    return detect_faces(decode_image(fetch_image(url)))
