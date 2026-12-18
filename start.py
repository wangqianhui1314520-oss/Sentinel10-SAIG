"""Entry point for the single-layout, offline Sentinel review workbench."""

import http.client
import json
import sys
import threading
import webbrowser

from app import inference, service
from app.localweb import CFG, PORT, URL, serve


def existing_workbench():
    """Do not open an unrelated process that happens to own the port."""
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=2)
    try:
        conn.request("GET", "/api/info")
        response = conn.getresponse()
        data = json.loads(response.read(65536))
        return response.status == 200 and all(
            data[k] == CFG[k] for k in ("id", "edition", "version")
        )
    except (OSError, ValueError, http.client.HTTPException, KeyError, TypeError):
        return False
    finally:
        conn.close()


def main():
    if "--edition" in sys.argv:
        print("edition=10 layout=studio guide=on ai=01-06 desk=on")
        return
    service.init()
    threading.Thread(target=inference.cleanup, daemon=True).start()
    try:
        serve(service.api)
    except OSError as error:
        if (
            error.errno in (10048, 10013, 98)
            and existing_workbench()
            and "--no-browser" not in sys.argv
        ):
            webbrowser.open(URL)
            return
        raise SystemExit(f"本机服务启动失败，请检查端口 {PORT} 是否被占用。{error}") from error


if __name__ == "__main__":
    main()
