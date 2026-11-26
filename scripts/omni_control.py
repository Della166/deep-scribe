"""Optional OmniParser v3 border refinement for a previously verified OCR label."""
from __future__ import annotations

import hashlib
import logging
import math
import os
import runpy
from functools import lru_cache
from pathlib import Path

LOG = logging.getLogger(__name__)
MODEL_SHA = "11c6cbb77f22569fab22d86c76407a83ec81ab89dbfe28279854822d6e3fb00c"
MODULE_SHA = "e02cf42b355711abedcf14e09e59489c939ba8f352b98376c11567ce7ea3fea8"
CONFIG = Path.home() / ".config/video-notes/omniparser-v3.txt"


def verified_file(path, digest):
    checksum = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            checksum.update(block)
    if checksum.hexdigest() != digest:
        raise ValueError(f"unexpected SHA-256 for {path.name}")
    return path


@lru_cache(maxsize=1)
def detector():
    try:
        root = os.environ.get("VIDEO_NOTES_OMNIPARSER_DIR")
        if root is None and CONFIG.is_file():
            root = CONFIG.read_text(encoding="utf-8-sig").strip()
        if not root:
            return None
        folder = Path(root)
        weights = verified_file(folder / "model.pt", MODEL_SHA)
        module = verified_file(folder / "yolov9.py", MODULE_SHA)
        cls = runpy.run_path(str(module))["YOLOv9Detector"]
        return cls(model_path=weights, device="cpu")
    except Exception as exc:
        LOG.warning("OmniParser unavailable; using verified label bounds: %s", exc)
        return None


def select_control(label, candidates, rows):
    """Require one tight enclosing proposal. Reject a second label inside that control."""
    x0, y0, x1, y1 = label
    w, h = x1 - x0, y1 - y0
    neighbors = []
    for points, _text, confidence in rows:
        if float(confidence) < .65:
            continue
        xs, ys = zip(*points)
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        if not (x0 <= cx <= x1 and y0 <= cy <= y1):
            neighbors.append((cx, cy))
    matches = []
    for (left, top, right, bottom), confidence in candidates:
        if confidence < .2 or not (left <= x0 and top <= y0 and x1 <= right and y1 <= bottom):
            continue
        if right - left > 2.8*w or bottom - top > 1.9*h:
            continue
        if any(left <= x <= right and top <= y <= bottom for x, y in neighbors):
            continue
        matches.append((math.floor(left), math.floor(top), math.ceil(right), math.ceil(bottom)))
    return matches[0] if len(matches) == 1 else label


def refine_control_box(image, label, rows):
    """Use the overlapping quadrant containing the label center; preserve the OCR fallback."""
    model = detector()
    if model is None:
        return label
    width, height = image.size
    x0, y0, x1, y1 = label
    left, right = (0, int(.55*width)) if x0+x1 < width else (int(.45*width), width)
    top, bottom = (0, int(.55*height)) if y0+y1 < height else (int(.45*height), height)
    try:
        tile = image.crop((left, top, right, bottom))
        result = model.predict(tile, imgsz=960, conf=.08, iou=.5, max_det=600)[0].boxes
        proposals = [((a+left, b+top, c+left, d+top), score)
                     for (a, b, c, d), score in zip(result.xyxy.tolist(), result.conf.tolist())]
        return select_control(label, proposals, rows)
    except Exception as exc:
        LOG.warning("OmniParser inference failed; using verified label bounds: %s", exc)
        return label
