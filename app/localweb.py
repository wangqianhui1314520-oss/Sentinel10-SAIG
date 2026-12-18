import base64
import io
import json
import os
import re
import sqlite3
import sys
import threading
import webbrowser
from contextlib import contextmanager
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from PIL import Image, ImageOps

BASE = Path(__file__).resolve().parents[1]
CFG = json.loads((BASE / "edition.json").read_text("utf-8"))
ID = CFG["id"]
PORT = int(os.getenv("SENTINEL_TEST_PORT", 19130))
URL = f"http://127.0.0.1:{PORT}"
DATA = Path(os.getenv("SENTINEL_TEST_DATA", BASE / "local"))
DATA.mkdir(exist_ok=True, parents=True)


@contextmanager
def db():
    cx = sqlite3.connect(DATA / "events.db", timeout=8)
    cx.row_factory = sqlite3.Row
    try:
        with cx:
            yield cx
    finally:
        cx.close()


def stamp():
    return datetime.now().isoformat(timespec="seconds")


def picture(data):
    if not isinstance(data, str) or not data.startswith(
        ("data:image/jpeg;base64,", "data:image/png;base64,", "data:image/webp;base64,")
    ):
        raise ValueError("请提供静态截图")
    raw = base64.b64decode(data.split(",", 1)[1], validate=True)
    with Image.open(io.BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as im:
        if im.width * im.height > 16000000 or getattr(im, "n_frames", 1) > 1:
            raise ValueError("截图尺寸或帧数异常")
        ImageOps.exif_transpose(im, in_place=True)
        im.thumbnail((1440, 1080))
        b = io.BytesIO()
        im.convert("RGB").save(b, "JPEG", quality=88)
        return b.getvalue()


def serve(api):
    class Local(BaseHTTPRequestHandler):
        def finish_resp(
            self, body, mime="application/json; charset=utf-8", status=200, cache="no-store"
        ):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf8")
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; frame-src 'none'; frame-ancestors 'self'; object-src 'none'; base-uri 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def route(self, post):
            if self.headers.get("Host") != URL[7:] or self.headers.get("Origin", URL) != URL:
                return self.finish_resp({"error": "仅限本机同源访问"}, status=403)
            path = unquote(urlsplit(self.path).path)
            try:
                if path.startswith("/api/"):
                    raw = None
                    if post:
                        if self.headers.get("X-Sentinel") != "1":
                            raise ValueError("需要本地应用请求")
                        n = int(self.headers.get("Content-Length", 0))
                        if n <= 0 or n > 20 * 1024**2:
                            raise ValueError("单次请求上限 20 MB")
                        raw = self.rfile.read(n)
                        if not path.startswith("/api/frame/"):
                            raw = json.loads(raw)
                            if not isinstance(raw, dict):
                                raise ValueError("数据格式错误")
                    result = api(path, raw)
                    if isinstance(result, bytes):
                        mime = (
                            "image/png" if result.startswith(b"\x89PNG\r\n\x1a\n") else "image/jpeg"
                        )
                        return self.finish_resp(result, mime)
                    return self.finish_resp(result)
                if not post and re.fullmatch(r"/(?:[a-zA-Z0-9_.-]+|demo/[a-zA-Z0-9_.-]+)?", path):
                    file = (
                        (BASE / path[1:])
                        if path.startswith("/demo/")
                        else BASE / "web" / (path[1:] or "index.html")
                    )
                    kind = {
                        ".html": "text/html; charset=utf-8",
                        ".js": "text/javascript; charset=utf-8",
                        ".css": "text/css; charset=utf-8",
                        ".jpg": "image/jpeg",
                        ".jpeg": "image/jpeg",
                        ".png": "image/png",
                        ".woff2": "font/woff2",
                        ".svg": "image/svg+xml",
                    }.get(file.suffix.lower())
                    if kind and file.is_file():
                        # Never cache user submissions, previews, reports, or source code.
                        cache = (
                            "private, max-age=3600"
                            if path.startswith("/demo/") or path.endswith(".woff2")
                            else "no-store"
                        )
                        return self.finish_resp(file.read_bytes(), kind, cache=cache)
                self.finish_resp({"error": "未找到"}, status=404)
            except (ConnectionError, BrokenPipeError):
                pass
            except (KeyError, TypeError, ValueError, IndexError, OverflowError) as e:
                self.finish_resp({"error": str(e)[:170] or "输入内容有误"}, status=400)
            except Exception:
                import traceback

                traceback.print_exc()
                self.finish_resp(
                    {"error": "处理未完成，请核对图片、模型文件与本地控制台。"}, status=500
                )

        def do_GET(self):
            self.route(False)

        def do_POST(self):
            self.route(True)

        def log_message(self, *a):
            pass

    class WorkbenchServer(ThreadingHTTPServer):
        # Absorb short bursts (e.g. a full strip of image thumbnails).
        request_queue_size = 48

    http = WorkbenchServer(("127.0.0.1", PORT), Local)
    print("Sentinel", ID, URL, flush=True)
    if "--no-browser" not in sys.argv:
        threading.Timer(0.6, lambda: webbrowser.open(URL)).start()
    try:
        http.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        http.server_close()
