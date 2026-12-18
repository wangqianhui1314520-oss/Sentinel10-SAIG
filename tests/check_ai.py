r"""Offline integration test: .\runtime\python.exe -I -B -X utf8 tests/check_ai.py

Only the bundled examples and a generated blank PNG are used. The test owns
its loopback server, temporary port and database; it never calls a running desk.
"""

import base64
import http.client
import json
import math
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"


def blank_png():
    def chunk(name, data):
        return (
            struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
        )

    header = struct.pack(">IIBBBBB", 640, 480, 8, 2, 0, 0, 0)
    pixels = (b"\0" + b"\xff" * (640 * 3)) * 480
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )


class Desk:
    def __init__(self, port):
        self.port = port

    def api(self, path, body=None, *, reject=False, optional=False, token=True):
        """Reject means a client error is required, optional also permits a 2xx."""
        headers = {"X-Sentinel": "1"} if token else {}
        if isinstance(body, dict):
            headers["Content-Type"] = "application/json"
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, bytes):
            headers["Content-Type"] = "application/octet-stream"
        conn = http.client.HTTPConnection(HOST, self.port, timeout=60)
        try:
            conn.request("GET" if body is None else "POST", "/api/" + path, body, headers)
            reply = conn.getresponse()
            data = reply.read()
        finally:
            conn.close()
        if (reject or optional) and 400 <= reply.status < 500:
            return None
        if reject or not 200 <= reply.status < 300:
            raise AssertionError(
                f"{path}: HTTP {reply.status}: {data[:300].decode('utf-8', 'replace')}"
            )
        if path.startswith("photo/"):
            return data
        result = json.loads(data)
        assert not result.get("error"), (path, result)
        return result

    def queue(self, demo, count):
        response = self.api("data", dict(day=self.day, demo=demo))
        rows, report = response["rows"], response["report"]
        assert report["total"] == len(rows) == count, (demo, report)
        assert all(r["demo"] == demo and r["day"] == self.day for r in rows)
        return rows

    def batch(self, key, sample=True, **opts):
        settings = dict(
            module=key,
            camera="A",
            sample=sample,
            total=len(self.samples[key]) if sample else 1,
            interval={"03": 2, "04": 0.5, "05": 10}.get(key, 1),
            precise=False,
            confidence={"02": 0.32, "06": 0.40}.get(key, 0.30),
            limit=10,
            dwell=20 if key == "05" else 10,
        )
        settings.update(opts)
        return self.api("batch", settings)["id"]

    def frame(self, ident, index, image=b"1"):
        frame = self.api(f"frame/{ident}/{index}", image)
        assert frame["title"] and frame["detail"] and frame["model"], frame
        assert isinstance(frame["metrics"], dict) and isinstance(frame["alarm"], bool)
        assert math.isfinite(frame["ms"]) and frame["ms"] >= 0
        assert isinstance(frame["boxes"], list)
        for box in frame["boxes"]:
            left, top, right, bottom = box["box"]
            assert 0 <= left < right <= 1 and 0 <= top < bottom <= 1, box
            assert box["label"] and 0 <= box["score"] <= 1 and isinstance(box["hot"], bool), box
        return frame

    def check_samples(self):
        missing = []
        for key in ("01", "02", "03", "04", "05", "06"):
            files = self.samples[key]
            assert files and all((ROOT / "demo" / name).is_file() for name in files), files
            ident = self.batch(key)
            if key == "03":
                self.api(f"frame/{ident}/1", b"1", reject=True)
                self.api("commit", dict(id=ident, index=0), reject=True)
            results = [self.frame(ident, i) for i in range(len(files))]
            alarms = [i for i, frame in enumerate(results, 1) if frame["alarm"]]
            counts = [len(frame["boxes"]) for frame in results]
            print(f"{key}: {results[0]['model']} boxes={counts} alarm_frames={alarms}", flush=True)
            if key == "01":
                assert counts == [6], counts
                assert not alarms
                self.check_commit(ident, results[0])
            if key == "03":
                assert alarms == [9] and results[-1]["duration"] == 10
            if key == "04":
                assert alarms == [7]
            if key == "05":
                assert [r["metrics"]["区内人数"] for r in results] == [1, 2, 3, 4, 3, 4, 4, 5]
            if key in ("03", "04", "05") and (not alarms or alarms[0] == 1):
                missing.append((key, alarms, [r["detail"] for r in results]))
            self.api("drop", dict(id=ident))
            self.api(f"frame/{ident}/0", b"1", reject=True)
            self.api("commit", dict(id=ident, index=0), reject=True)
        assert not missing, f"Expected delayed alarm(s): {missing}"
        self.queue(0, 0)
        self.queue(1, 1)

    def check_commit(self, ident, frame):
        self.api("commit", dict(id=ident, index=1), reject=True)
        forged = dict(id=ident, index=0, demo=0, title="FORGED", inference={"boxes": []})
        saved = self.api("commit", forged, optional=True)
        if saved is None:
            saved = self.api("commit", dict(id=ident, index=0))
        assert saved["demo"] == 1 and saved["day"] == self.day and not saved["duplicate"], saved
        (row,) = self.queue(1, 1)
        assert row["id"] == saved["id"] and row["kind"] == "01" and row["title"] != "FORGED"
        assert row["inference"]["boxes"] == frame["boxes"] and row["status"] == "待复核"
        photo = self.api(f"photo/{row['id']}")
        assert photo.startswith(b"\xff\xd8") and len(photo) > 1000
        self.queue(0, 0)

    def check_review(self):
        (row,) = self.queue(1, 1)
        ident = self.batch("01")
        self.frame(ident, 0)
        again = self.api("commit", dict(id=ident, index=0))
        assert again["duplicate"] and again["id"] == row["id"], again
        self.api("drop", dict(id=ident))

        def update(old, new, memo="回归测试", reject=False):
            self.api(
                "review",
                dict(id=row["id"], operator="QA", expected=old, status=new, memo=memo),
                reject=reject,
            )

        update("待复核", "已处置", reject=True)
        update("待复核", "误报")
        update("待复核", "已确认", reject=True)
        update("误报", "待复核", memo="", reject=True)
        update("误报", "待复核", memo="重新核对样图")
        update("待复核", "已确认")
        update("已确认", "已处置")
        (final,) = self.queue(1, 1)
        assert [h["status"] for h in final["history"]] == [
            "待复核",
            "误报",
            "待复核",
            "已确认",
            "已处置",
        ]
        assert final["status"] == "已处置" and final["inference"] == row["inference"]
        print("PASS: sample isolation, evidence, deduplication and review history")

    def check_upload(self):
        image = blank_png()
        bad = self.batch("01", sample=False)
        self.api(f"frame/{bad}/0", b"NOT AN IMAGE", reject=True)
        self.api("commit", dict(id=bad, index=0), reject=True)
        self.api("drop", dict(id=bad))
        ident = self.batch("01", sample=False)
        frame = self.frame(ident, 0, image)
        assert not frame["boxes"] and not frame["alarm"], frame
        saved = self.api("commit", dict(id=ident, index=0))
        assert saved["demo"] == 0 and not saved["duplicate"] and saved["day"] == self.day
        self.api("drop", dict(id=ident))
        (real,) = self.queue(0, 1)
        assert real["id"] == saved["id"] and real["inference"]["boxes"] == []
        manual = dict(
            module="01",
            camera="B",
            title="人工登记",
            note="合成空图",
            image="data:image/png;base64," + base64.b64encode(image).decode(),
        )
        new = self.api("new", dict(manual, inference={"model": "FORGED"}), optional=True)
        if new is None:
            new = self.api("new", manual)
        rows = self.queue(0, 2)
        assert next(r for r in rows if r["id"] == new["id"])["inference"] is None
        self.queue(1, 1)
        print("PASS: invalid image, blank PNG inference and manual entry isolation")

    def check_limits(self):
        self.api("batch", dict(module="07", camera="A"), reject=True)
        self.api("batch", dict(module="04", camera="A", interval=2), reject=True)
        self.api("batch", dict(module="01", camera="A", total=25), reject=True)
        image = (ROOT / "demo" / "1.jpg").read_bytes()
        ident = self.batch("01", sample=False, precise=True, limit=5)
        frame = self.frame(ident, 0, image)
        assert frame["demo"] == 1 and frame["alarm"] and len(frame["boxes"]) == 6
        self.api("drop", dict(id=ident))
        ident = self.batch("01", confidence=0.95)
        high = self.frame(ident, 0)
        assert len(high["boxes"]) < 6 and not high["alarm"]
        self.api("drop", dict(id=ident))
        ident = self.batch("05", sample=False, total=2)
        self.frame(ident, 0, image)
        self.api(f"frame/{ident}/1", image, reject=True)
        self.api(f"frame/{ident}/1", blank_png(), reject=True)
        self.api("commit", dict(id=ident, index=0), reject=True)
        self.api("drop", dict(id=ident))
        print(
            "PASS: sample hashes, tiling, threshold changes, invalid settings and incomplete batches"
        )

    def run(self, info):
        self.day, self.samples = info["day"], info["samples"]
        self.queue(0, 0)
        self.queue(1, 0)
        self.api("data", dict(day=self.day, demo=0), reject=True, token=False)
        self.api("commit", dict(id="unknown", index=0), reject=True)
        print("PASS: empty initial queues and invalid requests")
        self.check_samples()
        self.check_limits()
        self.check_review()
        self.check_upload()


def main():
    if not __debug__:
        raise SystemExit("Run without -O: assertions must be enabled.")
    with tempfile.TemporaryDirectory(prefix="sentinel-check-") as data:
        with socket.socket() as sock:
            sock.bind((HOST, 0))
            port = sock.getsockname()[1]
        desk = Desk(port)
        env = dict(os.environ, SENTINEL_TEST_DATA=data, SENTINEL_TEST_PORT=str(port))
        child = subprocess.Popen(
            [sys.executable, "-I", "-B", "-X", "utf8", "start.py", "--no-browser"],
            cwd=ROOT,
            env=env,
        )
        try:
            deadline = time.monotonic() + 60
            while child.poll() is None:
                try:
                    info = desk.api("info")
                    break
                except ConnectionRefusedError:
                    if time.monotonic() > deadline:
                        raise TimeoutError("Temporary server did not start")
                    time.sleep(0.1)
            else:
                raise RuntimeError(f"Server exited with status {child.returncode}")
            if not (Path(data) / "events.db").is_file() or child.poll() is not None:
                raise RuntimeError("Temporary database/server not found")
            desk.run(info)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
    print("PASS: all checks completed; temporary server and data removed")


if __name__ == "__main__":
    main()
