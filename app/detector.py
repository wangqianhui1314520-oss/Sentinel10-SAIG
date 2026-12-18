"""本机 YOLOX-S 检测：按需解码 COCO 类别，全图和分块共享一次去重。"""

import hashlib
import math
import os
import threading
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

MODEL_NAME = "YOLOX-S · COCO · ONNX CPU"
_WEIGHTS = Path(__file__).resolve().parents[1] / "models" / "yolox_s.onnx"
_SHA256 = "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063"
_SIZE = 640
_CONFIDENCE = 0.30
_NMS_IOU = 0.48
_session = None
_lock = threading.Lock()


def _model():
    global _session
    with _lock:
        if _session is None:
            ort.disable_telemetry_events()
            content = _WEIGHTS.read_bytes()
            if hashlib.sha256(content).hexdigest() != _SHA256:
                raise RuntimeError("YOLOX-S 模型校验失败，请恢复原始模型文件。")
            options = ort.SessionOptions()
            options.intra_op_num_threads = min(os.cpu_count() or 1, 4)
            options.inter_op_num_threads = 1
            options.add_session_config_entry("session.intra_op.allow_spinning", "0")
            _session = ort.InferenceSession(
                content, sess_options=options, providers=["CPUExecutionProvider"]
            )
        return _session


def ready() -> bool:
    """检查本地文件并初始化一次；推理失败时由 detect 抛错，不当作零人。"""
    try:
        _model()
        return True
    except Exception:
        return False


def _anchors():
    # YOLOX-S 的三个输出层按 8、16、32 像素步长依次展平。
    layers = []
    for stride in (8, 16, 32):
        side = _SIZE // stride
        y, x = np.indices((side, side), dtype=np.float32)
        layers.append(np.stack((x, y, np.full_like(x, stride)), axis=-1).reshape(-1, 3))
    return np.vstack(layers)


_GRID = _anchors()


def _windows(length, count):
    """约 20% 重叠，首尾始终覆盖图像的两个边缘。"""
    if count == 1:
        return [(0, length)]
    size = math.ceil(length / (1 + 0.8 * (count - 1)))
    starts = np.linspace(0, length - size, count, dtype=int)
    return [(int(x), int(x) + size) for x in starts]


def _views(width, height, precise):
    """始终保留全图；大图按宽高比分配至多 6 个额外分块，不截掉右下区域。"""
    yield 0, 0, width, height
    long, short = max(width, height), min(width, height)
    if not precise or long <= 800:
        return
    major = 3 if long > 1440 and long >= 1.35 * short else 2
    minor = 2 if short > 800 or short > 0.67 * long else 1
    nx, ny = (major, minor) if width >= height else (minor, major)
    for top, bottom in _windows(height, ny):
        for left, right in _windows(width, nx):
            yield left, top, right, bottom


def _proposals(model, image, view, ids, confidence):
    """一次前向计算；同一候选仅保留分数最高的目标类别。"""
    left, top, right, bottom = view
    width, height = right - left, bottom - top
    scale = _SIZE / max(width, height)
    w, h = max(1, int(width * scale)), max(1, int(height * scale))
    # 官方导出的模型使用 BGR 0..255 和右、下填充，而非居中填充或 RGB / 255。
    padded = np.full((_SIZE, _SIZE, 3), 114, dtype=np.uint8)
    cv2.resize(image[top:bottom, left:right], (w, h), dst=padded[:h, :w])
    tensor = np.ascontiguousarray(padded.transpose(2, 0, 1)[None], dtype=np.float32)
    pred = model.run(None, {"images": tensor})[0][0]
    # 先按 objectness 过滤，减少低分锚点的多类别计算。
    possible = pred[:, 4] >= confidence
    probs = pred[possible, 5:][:, ids]
    best = probs.argmax(axis=1)
    scores = pred[possible, 4] * probs[np.arange(len(best)), best]
    selected = scores >= confidence
    if not selected.any():
        return
    classes = np.asarray(ids)[best[selected]]
    rows, grid = pred[possible][selected], _GRID[possible][selected]
    step = grid[:, 2:] * np.array([width / w, height / h], dtype=np.float32)
    centers = (rows[:, :2] + grid[:, :2]) * step
    radii = np.exp(rows[:, 2:4]) * step / 2
    boxes = np.column_stack((centers - radii, centers + radii, scores[selected]))
    # 内部切片边缘的半身框容易重复计数，交给相邻切片和整图判断。
    margin = 4 / scale
    x1, y1, x2, y2 = boxes[:, :4].T
    valid = ((left == 0) | (x1 > margin)) & ((top == 0) | (y1 > margin))
    valid &= (right == image.shape[1]) | (x2 < width - margin)
    valid &= (bottom == image.shape[0]) | (y2 < height - margin)
    boxes[:, :4] += (left, top, left, top)
    for k in ids:
        mask = valid & (classes == k)
        if mask.any():
            yield k, boxes[mask]


def _merge(boxes, width, height):
    if len(boxes) == 0:
        return []
    bounds = np.array([width, height, width, height], dtype=np.float32)
    np.clip(boxes[:, :4], 0, bounds, out=boxes[:, :4])
    wh = boxes[:, 2:4] - boxes[:, :2]
    valid = (wh > 1).all(axis=1) & np.isfinite(boxes).all(axis=1)
    if not valid.any():
        return []
    boxes = boxes[valid]
    xywh = np.column_stack((boxes[:, :2], wh[valid]))
    indices = cv2.dnn.NMSBoxes(xywh.tolist(), boxes[:, 4].tolist(), 0.0, _NMS_IOU)
    kept = boxes[np.asarray(indices, dtype=int).ravel()]
    kept[:, :4] /= bounds
    return kept.tolist()


def detect_classes(img, ids, precise=False, confidence=_CONFIDENCE):
    """返回按置信度降序的 (COCO 类别, [左, 上, 右, 下, 分数])。"""
    if img is None or img.size == 0:
        raise ValueError("没有可分析的图片")
    if img.ndim != 3 or img.shape[2] != 3 or img.dtype != np.uint8:
        raise ValueError("需要三通道 BGR uint8 图像")
    if not 0.05 <= confidence <= 0.95:
        raise ValueError("检测阈值应为 0.05 至 0.95")
    ids = tuple(ids)
    model = _model()
    height, width = img.shape[:2]
    groups = {k: [] for k in ids}
    for view in _views(width, height, precise):
        for k, boxes in _proposals(model, img, view, ids, confidence):
            groups[k].append(boxes)
    result = [
        (k, b)
        for k, chunks in groups.items()
        if chunks
        for b in _merge(np.vstack(chunks), width, height)
    ]
    return sorted(result, key=lambda pair: -pair[1][4])


def detect(img, precise=False, confidence=_CONFIDENCE) -> list[list[float]]:
    """兼容单类行人检测，归一化边界和分数均为 0..1。"""
    return [b for _, b in detect_classes(img, [0], precise, confidence)]
