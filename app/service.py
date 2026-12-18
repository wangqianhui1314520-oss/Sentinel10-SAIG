"""Sentinel 10 · local image analysis and explicit human review."""

import base64
import hashlib
import io
import json
import threading
from collections import Counter
from datetime import datetime

from PIL import Image

from . import inference, sample_feed
from .localweb import CFG, db, picture, stamp

write_lock = threading.RLock()
NAMES = [
    "客流预警",
    "车辆穿行",
    "倒地观察",
    "近身交互",
    "异常聚集",
    "物品复核",
    "图片溯源",
    "遮面与包裹",
    "语义查图",
]
MODULES = {f"{i:02}": name for i, name in enumerate(NAMES, 1)}
STATUSES = ["待复核", "已确认", "误报", "已处置"]


def init():
    with db() as c:
        c.executescript("""
        create table if not exists events(id integer primary key, day text, ts text, kind text, camera text, title text, note text, status text, image blob, digest text unique, demo int);
        create table if not exists actions(id integer primary key, event_id int, ts text, operator text, status text, memo text);
        create index if not exists event_date on events(day,demo);
        create index if not exists action_id on actions(event_id);
        create table if not exists evidence(event_id integer primary key, result text not null);
        create table if not exists reports(day text,demo int,ts text,content text,primary key(day,demo));
        """)


def summarize(rows, day, demo):
    states = dict(Counter(r["status"] for r in rows))
    content = dict(
        total=len(rows),
        states={s: states.get(s, 0) for s in STATUSES},
        by_kind=dict(Counter(r["kind"] for r in rows)),
        by_camera=dict(Counter(r["camera"] for r in rows)),
        updated=stamp(),
        day=day,
        demo=demo,
    )
    return content


def report(c, day, demo):
    """Update the saved summary inside the same transaction as the human action."""
    rows = c.execute(
        "select status,kind,camera from events where day=? and demo=?", (day, demo)
    ).fetchall()
    content = summarize(rows, day, demo)
    c.execute(
        "insert or replace into reports values (?,?,?,?)",
        (day, demo, content["updated"], json.dumps(content, ensure_ascii=False)),
    )
    return content


def add(c, d, raw, demo=0, result=None, *, simulation=None):
    kind = d["module"]
    if kind not in MODULES:
        raise ValueError("来源题号无效")
    camera = d["camera"]
    if camera not in list("ABCD"):
        raise ValueError("请选择 A–D 模拟点位")
    title = str(d["title"]).strip()[:70]
    note = str(d["note"]).strip()[:500]
    if not title:
        raise ValueError("请填写提示标题")
    # Only the server may supply a simulation tuple or inference result.
    if simulation is not None:
        if demo != 1 or result is not None:
            raise ValueError("模拟提示必须单独进入演练队列")
        ts, digest = simulation
        day = ts[:10]
        origin = sample_feed.ORIGIN
    else:
        ts = stamp()
        day = ts[:10]
        origin = ("样例推理" if demo else "本机推理") if result else "人工登记"
        provenance = [result["config"], result["sequenceHash"]] if result else []
        digest = hashlib.sha256(
            raw + json.dumps([demo, kind, camera, title, note, day, provenance]).encode()
        ).hexdigest()
    existing = c.execute("select id from events where digest=?", (digest,)).fetchone()
    if existing:
        return {"id": existing[0], "duplicate": True, "day": day, "demo": demo}
    cursor = c.execute(
        "insert into events(day,ts,kind,camera,title,note,status,image,digest,demo) values(?,?,?,?,?,?,?,?,?,?)",
        (day, ts, kind, camera, title, note, STATUSES[0], raw, digest, demo),
    )
    event = cursor.lastrowid
    if result:
        c.execute(
            "insert into evidence values(?,?)",
            (event, json.dumps(result, ensure_ascii=False, allow_nan=False)),
        )
    c.execute(
        "insert into actions(event_id,ts,operator,status,memo) values(?,?,?,?,?)",
        (event, ts, origin, STATUSES[0], MODULES[kind] + " · 图片已附"),
    )
    if simulation is None:
        report(c, day, demo)
    return {"id": event, "duplicate": False, "day": day, "demo": demo}


def exercise():
    """Load once per day, atomically; reruns never overwrite a human decision."""
    with write_lock, db() as c:
        c.execute("BEGIN IMMEDIATE")
        ts = stamp()
        day = ts[:10]
        ids = {}
        created = 0
        # One timestamp; descending event ID puts #01 first in the inbox.
        for prompt in reversed(sample_feed.PROMPTS):
            digest = prompt.digest(day)
            previous = c.execute(
                "select id from events where digest=? and day=? and demo=1", (digest, day)
            ).fetchone()
            if previous:
                ids[prompt.kind] = previous["id"]
                continue
            data = dict(
                module=prompt.kind,
                camera=prompt.camera,
                title=prompt.title,
                note="合成图演练，非模型推理。" + prompt.hint,
            )
            saved = add(c, data, prompt.image(inference.DEMO), demo=1, simulation=(ts, digest))
            ids[prompt.kind] = saved["id"]
            created += int(not saved["duplicate"])
        if created:
            report(c, day, 1)
        return dict(day=day, demo=1, id=ids["01"], created=created, total=len(ids))


def action(c, d, ts=None):
    if not isinstance(d.get("operator"), str) or not isinstance(d.get("memo"), str):
        raise ValueError("请填写值班代号和复核依据")
    ident = int(d["id"])
    who = d["operator"].strip()
    memo = d["memo"].strip()
    status = d["status"]
    if not who or not memo:
        raise ValueError("请填写值班代号和复核依据")
    if len(who) > 30 or len(memo) > 320:
        raise ValueError("值班代号最多 30 字，复核依据最多 320 字")
    event = c.execute("select day,demo,status from events where id=?", (ident,)).fetchone()
    if not event:
        raise ValueError("记录不存在")
    old = event["status"]
    if d.get("expected") != old:
        raise ValueError("状态已更新，请刷新后再核对")
    if "revision" in d:
        count = c.execute("select count(*) from actions where event_id=?", (ident,)).fetchone()[0]
        if type(d["revision"]) is not int or d["revision"] != count:
            raise ValueError("复核记录已更新，请刷新后再核对")
    allowed = {
        "待复核": ["已确认", "误报"],
        "已确认": ["已处置", "误报", "待复核"],
        "误报": ["待复核"],
        "已处置": ["待复核"],
    }
    if status not in allowed[old]:
        raise ValueError("请按顺序复核，处置前需先确认")
    c.execute("update events set status=? where id=?", (status, ident))
    c.execute(
        "insert into actions(event_id,ts,operator,status,memo) values(?,?,?,?,?)",
        (ident, ts or stamp(), who, status, memo),
    )
    report(c, event["day"], event["demo"])
    return {"id": ident}


def dataset(day, demo):
    datetime.strptime(day, "%Y-%m-%d")
    if demo not in (0, 1):
        raise ValueError("数据源错误")
    # Use a consistent read snapshot. Viewing an empty day must not write to the DB.
    with db() as c:
        c.execute("BEGIN")
        out = [
            dict(x)
            for x in c.execute(
                "select id,day,ts,kind,camera,title,note,status,demo from events where day=? and demo=? order by ts desc,id desc",
                (day, demo),
            )
        ]
        events = {x["id"]: x for x in out}
        for x in out:
            x.update(history=[], inference=None)
        for row in c.execute(
            "select event_id,result from evidence join events on events.id=evidence.event_id where day=? and demo=?",
            (day, demo),
        ):
            events[row["event_id"]]["inference"] = json.loads(row["result"])
        for x in c.execute(
            "select a.* from actions a join events e on a.event_id=e.id where e.day=? and e.demo=? order by a.id",
            (day, demo),
        ):
            events[x["event_id"]]["history"].append(dict(x))
        # The first action is immutable and server-authored, including for legacy DBs.
        for row in out:
            if row["inference"] is not None:
                row["origin"] = "样例推理" if demo else "本机推理"
            elif demo and row["history"] and row["history"][0]["operator"] == sample_feed.ORIGIN:
                row["origin"] = sample_feed.ORIGIN
            else:
                row["origin"] = "人工登记"
        saved = c.execute(
            "select content from reports where day=? and demo=?", (day, demo)
        ).fetchone()
        return dict(rows=out, report=json.loads(saved[0]) if saved else summarize(out, day, demo))


def commit(d):
    result, raw = inference.evidence(d["id"], d["index"], complete=True)
    cfg = result["config"]
    source = "内置样例" if result["demo"] else "本机导入"
    label = "规则触发" if result["alarm"] else "观察记录"
    note = f"{source} · {label} · 第 {result['index'] + 1} 张。{result['detail']}"
    event = dict(module=cfg["module"], camera=cfg["camera"], title=result["title"], note=note)
    with write_lock, db() as c:
        c.execute("BEGIN IMMEDIATE")
        return add(c, event, raw, result["demo"], result)


def api(path, d):
    if d is None:
        if path == "/api/info":
            return dict(
                **CFG, modules=MODULES, day=stamp()[:10], full=False, samples=inference.SAMPLES
            )
        if path.startswith("/api/preview/"):
            sid, i = path.split("/")[-2:]
            return inference.evidence(sid, int(i))[1]
        if path.startswith("/api/thumb/"):
            with db() as c:
                row = c.execute(
                    "select image from events where id=?", (int(path.split("/")[-1]),)
                ).fetchone()
                if not row:
                    raise ValueError("无截图")
                with Image.open(io.BytesIO(row[0])) as source:
                    source.draft("RGB", (176, 120))
                    source.thumbnail((176, 120))
                    buf = io.BytesIO()
                    source.convert("RGB").save(buf, "JPEG", quality=78)
                    return buf.getvalue()
        if path.startswith("/api/photo/"):
            with db() as c:
                row = c.execute(
                    "select image from events where id=?", (int(path.split("/")[-1]),)
                ).fetchone()
                if not row:
                    raise ValueError("无截图")
                return row[0]
    elif path == "/api/exercise":
        if d != {}:
            raise ValueError("演练仅使用今天的内置模拟提示")
        return exercise()
    elif path == "/api/batch":
        return inference.begin(d)
    elif path.startswith("/api/frame/"):
        sid, i = path.split("/")[-2:]
        return inference.frame(sid, int(i), d)
    elif path == "/api/drop":
        return inference.drop(d["id"])
    elif path == "/api/commit":
        return commit(d)
    elif path == "/api/data":
        return dataset(str(d["day"]), int(d["demo"]))
    elif path == "/api/new":
        raw = picture(d["image"])
        digest = hashlib.sha256(base64.b64decode(d["image"].split(",", 1)[1])).hexdigest()
        with write_lock, db() as c:
            c.execute("BEGIN IMMEDIATE")
            return add(c, d, raw, int(digest in inference.BUILTIN))
    elif path == "/api/review":
        with write_lock, db() as c:
            c.execute("BEGIN IMMEDIATE")
            return action(c, d)
    raise ValueError("未知操作")
