"""Which way up a frame lies, from an ONNX model that tells how many quarter turns a picture is turned (used by Scan.upright in app/scans/openscan.py)."""

from __future__ import annotations

import threading
import time

import numpy as np
from PIL import Image

from app.scans import dust

MODEL = dust.MODEL.parent / "orientation_model_v2_0.9882.onnx"
SIDE, CROP = 416, 384  # the picture is made 416 x 416 (aspect ignored) and its middle 384 x 384 is what the model sees
MEAN, STD = np.array([0.485, 0.456, 0.406], np.float32), np.array([0.229, 0.224, 0.225], np.float32)
SURE = 0.90  # the mean probability of the answer over the four turns of the picture that is asked for

_session = None
_used = 0.0  # when it was last asked (time.monotonic)
RESTS = 60  # seconds without a question after which the model is let go
_lock = threading.Lock()


def available() -> bool:
    """Whether the model file is there and onnxruntime can be imported."""
    if not MODEL.exists():
        return False
    try:
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True


def prepare(picture: np.ndarray) -> np.ndarray:
    """A picture (H, W, 3) uint8 RGB -> the model's input, float32 (3, 384, 384)."""
    small = np.asarray(Image.fromarray(picture).convert("RGB").resize((SIDE, SIDE), Image.BILINEAR), dtype=np.float32) / 255.0
    off = (SIDE - CROP) // 2
    small = small[off : off + CROP, off : off + CROP]
    return np.ascontiguousarray(((small - MEAN) / STD).transpose(2, 0, 1))


def run(batch: np.ndarray) -> np.ndarray:
    """The logits of the model for a batch (N, 3, 384, 384): (N, 4). One session for the process."""
    global _session, _used
    with _lock:
        _used = time.monotonic()
        if _session is None:
            import onnxruntime
            _session = onnxruntime.InferenceSession(str(MODEL), providers=["CPUExecutionProvider"])
        session = _session
    return session.run(None, {"input": batch})[0]


def let_go(short: bool = False) -> bool:
    """The model out of memory when nothing has asked it for RESTS seconds; whether it was. The next question loads it again (0.2 s)."""
    global _session
    with _lock:
        if _session is None or time.monotonic() - _used < RESTS:
            return False
        _session = None
        return True


def turn(picture: np.ndarray, score=None) -> tuple[int | None, float]:
    """(degrees clockwise to add to the turn of the picture to put it upright, how sure), from the picture (H, W, 3)
    uint8 RGB as it lies. The picture is asked about turned by 0, 1, 2 and 3 quarter turns, in one batch, and each
    answer is turned back to the picture as it lies; the degrees are given only when all four agree and their mean
    probability is at least SURE, else None. `score(batch) -> logits` is the model by default."""
    score = score or run
    batch = np.stack([prepare(np.rot90(picture, r)) for r in range(4)])
    logits = np.asarray(score(batch), dtype=np.float64)
    p = np.exp(logits - logits.max(axis=1, keepdims=True))
    p /= p.sum(axis=1, keepdims=True)
    # class c of the picture turned r more is c - r of the picture as it lies (k quarter turns counter-clockwise)
    back = np.stack([np.roll(p[r], -r) for r in range(4)])
    k = int(back.mean(axis=0).argmax())
    confidence = float(back[:, k].mean())
    agree = all(int(row.argmax()) == k for row in back)
    return ((90 * k) % 360 if agree and confidence >= SURE else None), confidence
