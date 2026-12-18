"""#03 仅依据同一机位、有序静态图的身体姿态与持续时间生成复核线索。"""

import math

from .pose_local import iou, middle, poses

TASK = 3


def _classify(points, width, height):
    shoulder, hip, knee, ankle = (middle(points, i) for i in (0, 6, 8, 10))
    if shoulder is None or hip is None or max(width, height) < 40:
        return False, "姿态证据不足", None
    dx, dy = hip - shoulder
    # 坐、蹲时躯干常直立；弯腰系鞋带则往往是下肢折叠，不能只看外框。
    angle = round(math.degrees(math.atan2(abs(dy), abs(dx))), 1)
    if math.hypot(dx, dy) < max(width, height) * 0.105:
        return False, "躯干投影过短", None
    folded = knee is not None and knee[1] + height * 0.065 < hip[1]
    if angle > 38 or width < height * 1.08:
        return False, "屈膝或坐蹲" if folded else "未见平卧体态", angle
    if ankle is None and knee is None:
        return False, "下肢证据不足", angle
    end = ankle if ankle is not None else knee
    coherent = (end[0] - hip[0]) * dx > 0
    span = abs(end[0] - shoulder[0]) / width
    # 肩到腿有足够跨度，且髋以下没有大幅垂向支撑。
    if not coherent or span < (0.46 if ankle is not None else 0.34):
        return False, "身体折叠或下肢回收", angle
    if abs(end[1] - hip[1]) > width * 0.33 or (folded and width < 1.7 * height):
        return False, "屈膝或坐蹲", angle
    return True, "疑似倒地体态", angle


def step(bgr, people, state, t, cfg):
    t, dwell = float(t), float(cfg.get("dwell", 10))
    if not (math.isfinite(t) and t >= 0 and math.isfinite(dwell) and dwell > 0):
        raise ValueError("请提供非负的图片相对时间和正数持续阈值。")
    h, w = bgr.shape[:2]
    found = poses(bgr, people)
    prev = state.get("fall", {})
    gap = t - prev.get("time", t)
    # 大间断、逆序、切机位、分辨率改变均不能外推“持续倒地”。
    camera = str(cfg.get("camera", ""))
    continuous = (
        0 < gap <= 5
        and prev.get("camera") == camera
        and prev.get("size") == [w, h]
        and prev.get("dwell") == dwell
    )
    old = list(prev.get("tracks", [])) if continuous else []
    tracks, boxes, durations = [], [], []
    for box, prob, points in found:
        width, height = (box[2] - box[0]) * w, (box[3] - box[1]) * h
        candidate, label, angle = _classify(points, width, height)
        elapsed = 0.0
        if candidate:
            # 只延续同一空间位置且上一张也符合条件的临时区域；不用任何身份特征。
            overlap, idx = max(
                ((iou(box, v["box"]), k) for k, v in enumerate(old)), default=(0, -1)
            )
            last = old.pop(idx) if overlap >= 0.34 else {}
            since = last.get("since", t)
            elapsed = t - since
            durations.append(elapsed)
            tracks.append({"box": box, "since": since})
            label = ("持续平卧 · 请复核" if elapsed >= dwell else "平卧观察") + f" {elapsed:g}s"
        boxes.append(
            {
                "box": box,
                "score": round(prob, 4),
                "label": label,
                "torsoDegrees": angle,
                "duration": round(elapsed, 3),
            }
        )
    state["fall"] = {"time": t, "size": [w, h], "dwell": dwell, "camera": camera, "tracks": tracks}
    longest = max(durations, default=0)
    alarm = longest >= dwell
    if durations:
        detail = f"疑似倒地体态持续 {longest:g} / {dwell:g} 秒。"
        detail += "已达阈值，请人工核实现场情况。" if alarm else "等待后续静态图片核实。"
    elif boxes:
        detail = "未见持续平卧；站立、坐蹲或证据不足不计时。"
    else:
        detail = "未检出可用身体姿态，不计时。"
    if prev.get("tracks") and not continuous:
        detail = "图组时间或机位不连续，计时重置。" + detail
    if len(people) > 10:
        detail += "仅分析检测分最高的 10 个框。"
    return {
        "alarm": bool(alarm),
        "detail": detail,
        "boxes": boxes,
        "duration": round(longest, 3),
        "dwell": dwell,
        "candidates": len(tracks),
    }
