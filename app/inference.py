"""Short-lived local batches; review uses server-computed results only."""

import json
import threading
import time
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from secrets import token_hex

DEMO = Path(__file__).resolve().parents[1] / "demo"
SAMPLES = {
    "01": ["1.jpg"],
    **{
        m: sorted(p.name for p in DEMO.glob(m + "-*") if p.suffix in (".jpg", ".png"))
        for m in ("02", "03", "04", "05", "06")
    },
}
BUILTIN = {
    sha256(p.read_bytes()).hexdigest() for p in DEMO.iterdir() if p.suffix in (".jpg", ".png")
}
_lock = threading.RLock()
_batches = {}
TTL = 15 * 60
MAX_FRAMES = 24


def _prune():
    for sid, batch in list(_batches.items()):
        if time.monotonic() - batch["seen"] > TTL:
            del _batches[sid]


def cleanup():
    while True:
        time.sleep(30)
        with _lock:
            _prune()


def _lookup(sid):
    _prune()
    if not isinstance(sid, str) or sid not in _batches:
        raise ValueError("分析已过期，请重新运行")
    batch = _batches[sid]
    batch["seen"] = time.monotonic()
    return batch


def drop(sid):
    with _lock:
        _batches.pop(sid, None)
    return {"released": True}


def begin(d):
    m, camera = d.get("module"), d.get("camera")
    if m not in SAMPLES or camera not in ("A", "B", "C", "D"):
        raise ValueError("请选择有效任务和点位")

    def number(key, default, low, high, integer=False):
        v = d.get(key, default)
        if type(v) not in (float, int) or not low <= v <= high:
            raise ValueError("参数超出范围：" + key)
        if integer and not float(v).is_integer():
            raise ValueError("请使用整数：" + key)
        return int(v) if integer else float(v)

    sample, precise = d.get("sample", False), d.get("precise", False)
    if type(sample) is not bool or type(precise) is not bool:
        raise ValueError("样图或精检设置有误")
    total = number("total", 1, 1, MAX_FRAMES, True)
    if sample and total != len(SAMPLES[m]):
        raise ValueError("样例数量不一致，请重新加载")
    cfg = dict(
        module=m,
        camera=camera,
        total=total,
        precise=precise,
        interval=number("interval", 1, 0.1, {"03": 5, "04": 1.6, "05": 40}.get(m, 600)),
        limit=number("limit", 10, 1, 999, True),
        dwell=number("dwell", 10, 0.5, 600),
        confidence=number("confidence", 0.3, 0.05, 0.95),
    )
    with _lock:
        _prune()
        if len(_batches) >= 5:
            oldest = min(_batches, key=lambda k: _batches[k]["seen"])
            del _batches[oldest]
        sid = token_hex(16)
        _batches[sid] = dict(
            cfg=cfg,
            sample=sample,
            frames=[],
            state={},
            seen=time.monotonic(),
            stamp=datetime.now().isoformat(timespec="seconds"),
            chain="",
        )
    return {"id": sid}


def frame(sid, index, raw):
    # Serialize CPU execution: never advance state on a corrupt / out-of-order frame.
    with _lock:
        batch = _lookup(sid)
        frames, cfg = batch["frames"], batch["cfg"]
        if index != len(frames) or index >= cfg["total"]:
            raise ValueError("图组顺序有误，请重新分析")
        m = cfg["module"]
        if batch["sample"]:
            raw = (DEMO / SAMPLES[m][index]).read_bytes()
        if not raw:
            raise ValueError("请选择静态图片")
        start = time.perf_counter()
        try:
            import cv2

            from . import analysis, vision
        except (ImportError, OSError) as exc:
            raise ValueError("推理环境不完整，请恢复随附的 runtime 目录") from exc
        try:
            im = vision._decode(raw)
        except Exception as exc:
            raise ValueError(
                "图片无效，请选单帧 JPG、PNG 或 WebP，单边 ≤8192、总像素 ≤2400 万"
            ) from exc
        h, w = im.shape[:2]
        sequence = m in ("03", "04", "05")
        if sequence and frames and (w, h) != batch["shape"]:
            raise ValueError("连续观察需使用同机位、尺寸相同的图片")
        digest = sha256(raw).hexdigest()
        if sequence and digest in {item[0]["sha256"] for item in frames}:
            raise ValueError("连续观察发现完全重复的图片，请去重后重试")
        state = deepcopy(batch["state"]) if sequence else {}
        t = round(index * cfg["interval"], 4) if sequence else 0
        try:
            result = analysis.step(m, im, state, t, dict(cfg, stamp=batch["stamp"]))
        except (OSError, RuntimeError) as exc:
            raise ValueError("推理失败，请检查模型文件与权重校验值，不计作零检出") from exc
        demo = batch["sample"] or digest in BUILTIN or (sequence and batch.get("has_sample", False))
        chain = sha256((batch["chain"] + digest).encode()).hexdigest() if sequence else digest
        result.update(
            index=index,
            width=w,
            height=h,
            t=t,
            demo=int(demo),
            sha256=digest,
            sequenceHash=chain,
            config=cfg,
            ms=round((time.perf_counter() - start) * 1000),
            analyzed=datetime.now().isoformat(timespec="seconds"),
        )
        if max(w, h) > 1600:
            scale = 1600 / max(w, h)
            im = cv2.resize(
                im,
                (max(1, round(w * scale)), max(1, round(h * scale))),
                interpolation=cv2.INTER_AREA,
            )
        ok, encoded = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if not ok:
            raise ValueError("截图生成失败")
        result = json.loads(json.dumps(result, default=lambda v: v.item(), allow_nan=False))
        frames.append((result, encoded.tobytes()))
        batch.update(shape=(w, h), state=state, chain=chain, has_sample=demo, seen=time.monotonic())
        return result


def evidence(sid, index, complete=False):
    with _lock:
        batch = _lookup(sid)
        if type(index) is not int or not 0 <= index < len(batch["frames"]):
            raise ValueError("请先分析所选图片")
        if complete and len(batch["frames"]) != batch["cfg"]["total"]:
            raise ValueError("请等待整组分析完成后再送审")
        return batch["frames"][index]
