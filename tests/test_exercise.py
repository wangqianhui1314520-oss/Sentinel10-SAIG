"""Local regression checks; all writes use a throwaway SQLite database."""

import base64
import os
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def rejected(call, *args):
    try:
        call(*args)
    except ValueError:
        return
    raise AssertionError("Invalid action accepted")


def run(directory):
    from app import inference, localweb, sample_feed
    from app import service as start

    assert localweb.DATA.resolve() == Path(directory).resolve()
    start.init()
    # Freeze the test date so midnight cannot split concurrent retries.
    with patch.object(start, "stamp", return_value="2026-12-18T12:00:00"):

        def queue(demo=1):
            return start.api("/api/data", dict(day="2026-12-18", demo=demo))

        def exercise(_=None):
            return start.api("/api/exercise", {})

        rejected(start.api, "/api/exercise", {"demo": 0})
        rejected(start.api, "/api/exercise", None)
        assert not queue()["rows"] and not queue(0)["rows"]

        # Do not leave eight partial records when a bundled image is missing.
        original = sample_feed.Prompt.image

        def broken(prompt, folder):
            if prompt.kind == "01":
                raise ValueError("fixture missing")
            return original(prompt, folder)

        with patch.object(sample_feed.Prompt, "image", broken):
            rejected(exercise)
        assert not queue()["rows"] and queue()["report"]["total"] == 0

        with ThreadPoolExecutor(max_workers=8) as workers:
            results = list(workers.map(exercise, range(16)))
        assert all(r["demo"] == 1 and r["total"] == 9 for r in results)
        assert sum(r["created"] for r in results) == 9
        assert len({r["id"] for r in results}) == 1

        snapshot = queue()
        rows = snapshot["rows"]
        assert [r["kind"] for r in rows] == [f"{n:02}" for n in range(1, 10)]
        assert rows[0]["id"] == results[0]["id"]
        assert snapshot["report"]["by_camera"] == dict(A=2, B=2, C=2, D=3)
        assert snapshot["report"]["states"]["待复核"] == 9
        for row, prompt in zip(rows, sample_feed.PROMPTS):
            assert row["demo"] == 1 and row["origin"] == "模拟提示"
            assert row["camera"] == prompt.camera and row["inference"] is None
            assert len(row["history"]) == 1 and row["status"] == "待复核"
            image = start.api("/api/photo/" + str(row["id"]), None)
            assert image == (inference.DEMO / prompt.filename).read_bytes()
        print(
            "PASS: atomic loading, 16 concurrent retries, nine simulated sources and linked images"
        )

        def review(i, old, new, revision, memo="核对合成截图"):
            return start.api(
                "/api/review",
                dict(
                    id=rows[i]["id"],
                    expected=old,
                    status=new,
                    revision=revision,
                    operator="QA",
                    memo=memo,
                ),
            )

        rejected(review, 0, "待复核", "已处置", 1)
        rejected(review, 0, "待复核", "已确认", 1, None)
        review(0, "待复核", "已确认", 1)
        review(0, "已确认", "已处置", 2)
        review(1, "待复核", "误报", 1)
        review(1, "误报", "待复核", 2)
        rejected(review, 1, "待复核", "已确认", 1)
        review(1, "待复核", "误报", 3)
        reviewed = queue()
        assert reviewed["report"]["states"] == {"待复核": 7, "已确认": 0, "已处置": 1, "误报": 1}
        start.init()
        assert exercise()["created"] == 0 and queue() == reviewed
        assert len(reviewed["rows"][0]["history"]) == 3
        assert len(reviewed["rows"][1]["history"]) == 4

        # User-supplied origin cannot turn manual intake into inference or a simulation.
        data = base64.b64encode((inference.DEMO / "1.jpg").read_bytes()).decode()
        manual = start.api(
            "/api/new",
            dict(
                module="01",
                camera="A",
                title="手动核对",
                note="",
                origin="模拟提示",
                demo=0,
                image="data:image/jpeg;base64," + data,
            ),
        )
        assert manual["demo"] == 1 and queue()["rows"][0]["origin"] == "人工登记"
        assert exercise()["created"] == 0 and queue()["report"]["total"] == 10
        assert queue(0)["report"]["total"] == 0
        print(
            "PASS: human-only transitions, stale revision rejection, report persistence and queue isolation"
        )

    with patch.object(start, "stamp", return_value="2026-12-19T00:00:00"):
        assert exercise()["created"] == 9
        assert queue()["report"]["total"] == 10
        assert queue()["rows"][1:] == reviewed["rows"]
    print("PASS: next day gets a fresh exercise; previous audit trail is unchanged")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O to enable checks")
    with tempfile.TemporaryDirectory(prefix="sentinel-exercise-") as directory:
        os.environ["SENTINEL_TEST_DATA"] = directory
        run(directory)
