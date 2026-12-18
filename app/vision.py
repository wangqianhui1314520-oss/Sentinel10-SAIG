"""T01：单张静态图片 → EXIF 校正后的像素框；不读设备，不落盘。

子进程调用：runtime/python.exe -I -B -X utf8 vision.py
标准输入为一张原始图片，标准输出为单条 UTF-8 JSON。退出码 0/2/3：
成功、图片不合规、检测服务不可用。--status 不读取输入。
"""

from __future__ import annotations

import io
import json
import sys
import threading
import time
import warnings

import cv2
import numpy as np
from PIL import Image, ImageOps, WebPImagePlugin

from . import detector

MAX_BYTES = 20 * 1024 * 1024
MAX_SIDE = 8192
MAX_PIXELS = 24_000_000
FORMATS = ("JPEG", "PNG", "WEBP")
_lock = threading.Lock()
_STATIC = "仅支持单张静态 JPEG、PNG 或 WebP 图片，不接受动画、多帧图片或视频。"
_BROKEN = "图片损坏或数据不完整，请重新导出后再试。"
_LIMIT = "图片单边不得超过 8192 像素，总像素不得超过 2400 万。"


class _InvalidImage(ValueError):
    """Only explicitly user-facing errors cross the decoder boundary."""


def _size(width: int, height: int) -> None:
    if min(width, height) <= 0:
        raise _InvalidImage(_BROKEN)
    if max(width, height) > MAX_SIDE or width * height > MAX_PIXELS:
        raise _InvalidImage(_LIMIT)


def _header(raw: bytes) -> str:
    if raw.startswith(b"\xff\xd8\xff"):
        if not raw.endswith(b"\xff\xd9"):
            raise _InvalidImage(_BROKEN)
        if b"\xff\xd9\xff\xd8\xff" in raw:
            raise _InvalidImage(_STATIC)
        return "JPEG"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        if not raw.endswith(b"\x00\x00\x00\x00IEND\xaeB`\x82"):
            raise _InvalidImage(_BROKEN)
        # Walk chunks, not compressed image bytes. Reject a one-frame APNG too.
        pos = 8
        while pos + 12 <= len(raw):
            tag = raw[pos + 4 : pos + 8]
            if tag in (b"acTL", b"fcTL", b"fdAT"):
                raise _InvalidImage(_STATIC)
            pos += 12 + int.from_bytes(raw[pos : pos + 4], "big")
            if tag == b"IEND":
                if pos != len(raw):
                    raise _InvalidImage(_BROKEN)
                return "PNG"
        raise _InvalidImage(_BROKEN)
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        if int.from_bytes(raw[4:8], "little") + 8 != len(raw):
            raise _InvalidImage(_BROKEN)
        if raw[12:16] == b"VP8X" and len(raw) > 20 and raw[20] & 2:
            raise _InvalidImage(_STATIC)
        # With the bundled Pillow version WebP can allocate its canvas at open().
        dimensions = WebPImagePlugin._get_size(raw[:30])
        if not dimensions:
            raise _InvalidImage(_BROKEN)
        _size(*dimensions)
        return "WEBP"
    raise _InvalidImage(_STATIC)


def _decode(raw: bytes) -> np.ndarray:
    kind = _header(raw)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            if kind == "PNG":
                with Image.open(io.BytesIO(raw), formats=("PNG",)) as probe:
                    _size(*probe.size)
                    probe.verify()  # CRC checks include ancillary chunks.
            with Image.open(io.BytesIO(raw), formats=(kind,)) as image:
                _size(*image.size)
                if (
                    image.format != kind
                    or image.info.get("mp") is not None
                    or getattr(image, "n_frames", 1) != 1
                    or getattr(image, "is_animated", False)
                ):
                    raise _InvalidImage(_STATIC)
                image.load()
                ImageOps.exif_transpose(image, in_place=True)
                if image.has_transparency_data:
                    rgba = image.convert("RGBA")
                    rgb = Image.new("RGB", rgba.size, (24, 32, 40))
                    rgb.paste(rgba, mask=rgba.getchannel("A"))
                else:
                    rgb = image.convert("RGB")
                return cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR)
    except _InvalidImage:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise _InvalidImage(_LIMIT) from None
    except Exception:
        raise _InvalidImage(_BROKEN) from None


def status() -> dict:
    return {
        "ready": detector.ready(),
        "model": detector.MODEL_NAME,
        "formats": list(FORMATS),
        "max_bytes": MAX_BYTES,
        "max_side": MAX_SIDE,
        "max_pixels": MAX_PIXELS,
    }


def analyze(raw: bytes) -> dict:
    if not isinstance(raw, bytes) or not raw:
        raise ValueError("请先上传一张静态图片。")
    if len(raw) > MAX_BYTES:
        raise ValueError("单张图片不得超过 20 MB。")
    with _lock:
        start = time.perf_counter()
        bgr = _decode(raw)
        height, width = bgr.shape[:2]
        predictions = detector.detect(bgr, precise=True)
        boxes = [
            [
                round(x1 * width, 2),
                round(y1 * height, 2),
                round(x2 * width, 2),
                round(y2 * height, 2),
                round(score, 5),
            ]
            for x1, y1, x2, y2, score in predictions
        ]
        return {
            "width": width,
            "height": height,
            "boxes": boxes,
            "ms": round((time.perf_counter() - start) * 1000, 2),
        }


def _main() -> int:
    exit_code = 0
    try:
        if sys.argv[1:] == ["--status"]:
            result = status()
            if not result["ready"]:
                exit_code = 3
        else:
            result = analyze(sys.stdin.buffer.read(MAX_BYTES + 1))
    except ValueError as exc:
        result = {"error": str(exc)}
        exit_code = 2
    except Exception:
        result = {"error": "本地检测未完成，请核对模型文件和运行环境。"}
        exit_code = 3
    line = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    sys.stdout.buffer.write((line + "\n").encode("utf-8"))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(_main())
