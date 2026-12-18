"""#04 两人或多人静态图组：只提示连续、近身、快速的肢体交互，不能判定意图。"""

import itertools
import math

import numpy as np

from .pose_local import iou, middle, poses

TASK = 4


def _body(pose, h):
    box, prob, points = pose
    shoulder, hip = middle(points, 0), middle(points, 6)
    if shoulder is None or hip is None:
        return None
    size = (box[3] - box[1]) * h
    torso = np.linalg.norm(hip - shoulder)
    if size < 50 or torso < 0.11 * size:
        return None
    # 相对尺度：外框高对下蹲敏感，融合肩髋长；避免裁剪近景夸大动作。
    scale = float(max(size, torso * 2.7))
    return {
        "box": box,
        "score": float(prob),
        "points": points,
        "hip": hip,
        "shoulder": shoulder,
        "scale": scale,
    }


def _reach(actor, other, direction, scale):
    """朝对方肩或躯干的水平伸展；不把普通垂手或上举视为接近。"""
    pts = actor["points"]
    chest = 0.62 * other["shoulder"] + 0.38 * other["hip"]
    targets = [other["shoulder"], chest]
    targets.extend(p[:2] for p in other["points"][:2] if p[2] >= 0.32)
    best, near = 0.0, False
    for i in (0, 1):
        shoulder, elbow, wrist = pts[i], pts[i + 2], pts[i + 4]
        if min(shoulder[2], elbow[2], wrist[2]) < 0.32:
            continue
        long_axis = (wrist[0] - shoulder[0]) * direction / scale
        vertical = abs(wrist[1] - shoulder[1]) / scale
        if vertical > 0.25 or (elbow[0] - shoulder[0]) * direction < -0.025 * scale:
            continue
        gap = min(np.linalg.norm(wrist[:2] - anchor) for anchor in targets) / scale
        if long_axis > 0.185 and gap <= 0.255 and long_axis > vertical * 1.15:
            near = True
        best = max(best, float(long_axis))
    return best, near


def _pair(a, b):
    left, right = sorted([a, b], key=lambda v: v["hip"][0])
    scale = (a["scale"] + b["scale"]) / 2
    if min(a["scale"], b["scale"]) < 0.57 * max(a["scale"], b["scale"]):
        return None
    apart, offset = (right["hip"] - left["hip"]) / scale
    if not (0.11 < apart < 1.18 and abs(offset) < 0.45):
        return None
    pair = [left, right]
    reaches, close = zip(_reach(left, right, 1, scale), _reach(right, left, -1, scale))
    return {
        "boxes": [v["box"] for v in pair],
        "reach": [float(x) for x in reaches],
        "close": [bool(c) for c in close],
        "lean": [float((v["shoulder"][0] - v["hip"][0]) / scale) for v in pair],
    }


def _assess(current, last, t, dt):
    history = [hit for hit in last.get("events", []) if 0 < t - hit[0] <= 3.25]
    seen = False
    if last:
        # 要求接近与手臂快速伸展同时出现；持续搂抱、单次击掌或同向摆臂不连续计数。
        jump = [current["reach"][i] - last["reach"][i] for i in (0, 1)]
        for i in (0, 1):
            if not current["close"][i] or jump[i] < 0.095 or jump[i] / dt < 0.12:
                continue
            if history and t - history[-1][0] < 0.18:
                continue
            j = 1 - i
            away = (1 - 2 * i) * (current["lean"][j] - last["lean"][j])
            # 双方同步伸手且无明显躯干响应时，更可能是礼仪/舞蹈动作。
            if jump[j] > 0.07 and away < 0.075:
                continue
            seen = True
            history.append([t, i, bool(away > 0.038)])
            break
    last_notice = last.get("lastNotice", -1e6)
    change_side = len({v[1] for v in history}) >= 2
    reaction = any(v[2] for v in history)
    alarm = seen and len(history) >= 2 and (change_side or reaction) and t - last_notice > 3.25
    current.update(events=history, lastNotice=t if alarm else last_notice)
    return alarm, seen


def step(bgr, people, state, t, cfg):
    t = float(t)
    if not math.isfinite(t) or t < 0:
        raise ValueError("图片相对时间应为非负秒数。")
    h, w = bgr.shape[:2]
    allposes = poses(bgr, people)
    bodies = [x for x in (_body(p, h) for p in allposes) if x is not None]
    prev = state.get("interaction", {})
    dt = t - prev.get("time", t)
    camera = str(cfg.get("camera", ""))
    continuous = 0 < dt <= 1.6 and prev.get("size") == [w, h] and prev.get("camera") == camera
    old = list(prev.get("pairs", [])) if continuous else []
    tracks, highlight, alarm, pulses, recent = [], [], False, 0, 0
    for a, b in itertools.combinations(bodies, 2):
        pair = _pair(a, b)
        if not pair:
            continue
        # 同一机位、相邻框的最小交并比。每对区域只能续接一次；无身份或外观特征。
        overlap, index = max(
            (
                (min(iou(u, v) for u, v in zip(pair["boxes"], before["boxes"])), k)
                for k, before in enumerate(old)
            ),
            default=(0, -1),
        )
        last = old.pop(index) if overlap >= 0.19 else {}
        hit, pulse = _assess(pair, last, t, dt)
        pulses += int(pulse)
        recent = max(recent, len(pair["events"]))
        tracks.append(pair)
        if hit:
            alarm = True
            highlight.extend(pair["boxes"])
    state["interaction"] = {"time": t, "size": [w, h], "camera": camera, "pairs": tracks}
    if alarm:
        detail = "相邻区域出现连续快速伸臂与交替或躯干响应，请复核前后静态图，排除打闹和表演。"
    elif pulses:
        detail = "发现快速近身动作，暂未满足新的连续提示条件。"
    elif len(bodies) < 2:
        detail = "未检出两组可用身体姿态，证据不足。"
    elif not continuous:
        detail = "建立本图组姿态基线；单张图片不判断冲突。"
    else:
        detail = "未见新增的连续快速近身交互。"
    boxes = [
        {
            "box": box,
            "score": round(score, 4),
            "label": "快速交互 · 请复核" if box in highlight else "身体姿态",
        }
        for box, score, _ in allposes
    ]
    if len(people) > 10:
        detail += "仅分析检测分最高的 10 个框。"
    return {
        "alarm": bool(alarm),
        "detail": detail,
        "boxes": boxes,
        "pairs": len(tracks),
        "pulses": pulses,
        "recent": recent,
    }
