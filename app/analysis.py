"""Single-frame detector and ordered-sequence rules for the offline review desk."""

import math

import numpy as np

from . import detector, fall, interaction
from .pose_local import iou

TRAFFIC_ROI = [[0.13, 0.22], [0.88, 0.22], [0.88, 0.98], [0.13, 0.98]]
CROWD_ROI = [[0.06, 0.65], [0.94, 0.65], [0.94, 0.98], [0.06, 0.98]]
VEHICLES = {0: "行人", 1: "自行车", 2: "汽车", 3: "摩托车", 5: "公交车", 7: "卡车"}
OBJECTS = {
    43: "刀状物候选",
    25: "雨伞",
    34: "球棒",
    42: "餐叉",
    44: "勺子",
    76: "剪刀",
    30: "滑雪板",
}


def _foot(box):
    return ((box[0] + box[2]) / 2, box[3])


def _inside(box, rect):
    x, y = _foot(box)
    return rect[0][0] <= x <= rect[2][0] and rect[0][1] <= y <= rect[2][1]


def _item(box, label, hot=False):
    return dict(box=box[:4], score=round(box[4], 4), label=label, hot=bool(hot))


def _count(people, limit):
    count = len(people)
    alarm = count >= limit
    status = "达到" if alarm else "未达"
    return dict(
        title=f"画面检出 {count} 人 · {status}阈值",
        detail=f"整图按行人框计数，{status} {limit} 人的提示阈值。遮挡和远处小目标可能造成漏计。",
        alarm=alarm,
        boxes=[_item(b, "行人", alarm) for b in people],
        metrics={"检出人数": count, "人数阈值": limit},
    )


def _traffic(detections):
    boxes, vehicles = [], []
    occupied = bikes = 0
    # Detections are sorted by confidence. Suppress conflicting vehicle classes.
    for kind, box in detections:
        if kind == 0:
            boxes.append(_item(box, VEHICLES[kind]))
            continue
        if any(iou(box, prev) > 0.53 for prev in vehicles):
            continue
        vehicles.append(box)
        inside = _inside(box, TRAFFIC_ROI)
        bikes += int(kind == 1)
        occupied += int(inside)
        boxes.append(_item(box, VEHICLES[kind] + (" · 区内" if inside else ""), inside))
    return dict(
        title=f"检出车辆 {len(vehicles)} 辆 · 区内 {occupied} 辆",
        detail="车框底边中点落入标示区域即提示。仅统计当前图片，不据此判断驶入或速度。",
        roi=TRAFFIC_ROI,
        alarm=occupied > 0,
        boxes=boxes,
        metrics={
            "区内车辆": occupied,
            "自行车": bikes,
            "机动车类": len(vehicles) - bikes,
            "行人": len(boxes) - len(vehicles),
        },
    )


def _pose(project, im, people, state, t, cfg):
    if project == "03":
        result = fall.step(im, people, state, t, cfg)
        for b in result["boxes"]:
            b["hot"] = b["duration"] >= result["dwell"]
        result["title"] = (
            "持续平卧 · 请复核"
            if result["alarm"]
            else "平卧观察 · 时长未达标"
            if result["candidates"]
            else "未见持续平卧"
        )
        result["metrics"] = {
            "检出人数": len(people),
            "平卧候选": result["candidates"],
            "最长秒数": result["duration"],
            "阈值秒数": result["dwell"],
        }
    else:
        result = interaction.step(im, people, state, t, cfg)
        for b in result["boxes"]:
            b["hot"] = result["alarm"] and b["label"].startswith("快速交互")
        result["title"] = "连续近身动作 · 请复核" if result["alarm"] else "未触发连续交互提示"
        result["metrics"] = {
            "姿态数": len(result["boxes"]),
            "近身组数": result["pairs"],
            "本次动作": result["pulses"],
            "近期动作": result["recent"],
        }
    result["model"] = "YOLOX-S + RTMPose-t"
    return result


def _gather(people, state, t, dwell):
    # #05 defaults: a 40-second window and local groups in normalized coordinates.
    points = [_foot(b) for b in people if _inside(b, CROWD_ROI)]
    n = len(points)
    history = [(ts, count) for ts, count in state.get("series", []) if 0 < t - ts <= 40]
    growth = n - min([count for _, count in history] + [n])
    arr = np.asarray(points, np.float32)
    size, center = max(
        ((int(np.count_nonzero(np.sum((arr - p) ** 2, axis=1) <= 0.36**2)), p) for p in points),
        key=lambda x: x[0],
        default=(0, None),
    )
    start = state.get("start")
    if size < 3:
        start = None
    elif start is None or not history or math.dist(state["center"], center) > 0.54:
        start = t
    elapsed = round(t - start, 4) if start is not None else 0
    state.update(start=start, center=center, series=history + [(t, n)])
    why = "、".join(
        msg for msg, hit in [("人数突增", growth >= 2), ("持续围聚", elapsed >= dwell)] if hit
    )
    boxes = [
        _item(
            b,
            "区内行人" if _inside(b, CROWD_ROI) else "区外行人",
            bool(why) and _inside(b, CROWD_ROI),
        )
        for b in people
    ]
    return dict(
        title=f"区内 {n} 人 · " + (why or "未触发聚集提示"),
        detail=f"近 40 秒较最低值增加 {growth} 人，增长阈值 2 人；"
        f"局部至少 3 人持续 {elapsed:g} / {dwell:g} 秒。仅按采样图片估计。",
        alarm=bool(why),
        boxes=boxes,
        roi=CROWD_ROI,
        metrics={"区内人数": n, "窗口增长": growth, "最密一组": size, "持续秒数": elapsed},
    )


def _objects(detections):
    boxes = []
    for kind, box in detections:
        if kind == 43:
            if max(box[2] - box[0], box[3] - box[1]) < 0.06:
                continue
            if any(other != 43 and b[4] > box[4] and iou(b, box) > 0.3 for other, b in detections):
                continue
        boxes.append(_item(box, OBJECTS[kind], kind == 43))
    scores = [b["score"] for b in boxes if b["hot"]]
    return dict(
        title=f"刀状物候选 {len(scores)} 件",
        detail=(
            "请放大核对形状与上下文。通用刀类包含餐具，不判断物品性质。"
            if scores
            else "未检出符合阈值及尺寸要求的刀状物。遮挡、角度或尺寸过小可能造成漏检。"
        ),
        boxes=boxes,
        alarm=bool(scores),
        metrics={
            "候选数": len(scores),
            "参照物": len(boxes) - len(scores),
            "候选最高分": f"{max(scores):.0%}" if scores else "—",
        },
    )


def step(project, im, s, t, c):
    """Run one project. Only #03–05 consume the supplied batch-local state."""
    precise, confidence = c["precise"], c["confidence"]
    if project == "02":
        result = _traffic(detector.detect_classes(im, VEHICLES, precise, confidence))
    elif project == "06":
        result = _objects(detector.detect_classes(im, OBJECTS, precise, confidence))
    elif project in ("01", "03", "04", "05"):
        people = detector.detect(im, precise, confidence)
        if project == "01":
            result = _count(people, c["limit"])
        elif project == "05":
            result = _gather(people, s, t, c["dwell"])
        else:
            result = _pose(project, im, people, s, t, c)
    else:
        raise ValueError("未接入该分析任务")
    result.setdefault("model", "YOLOX-S")
    return result
