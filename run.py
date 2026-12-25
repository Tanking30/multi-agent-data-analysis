"""Start one local workbench. The desktop launcher opens its page once ready."""

import argparse
import json
import sys
import threading
import time
import webbrowser
from urllib.request import ProxyHandler, build_opener

import uvicorn

from studio.storage import ROOT

URL = "http://127.0.0.1:8765/"
STOP = ROOT / ".runtime" / "stop-request"


def running():
    try:
        opener = build_opener(ProxyHandler({}))
        with opener.open(URL + "api/status", timeout=2) as response:
            return json.load(response).get("app") == "analysis-workbench"
    except (OSError, ValueError, AttributeError):
        return False


def control(server, open_page):
    while not server.started:
        time.sleep(0.1)
    print("工作台已启动　" + URL, flush=True)
    if open_page:
        webbrowser.open(URL)
    while not server.should_exit:
        if STOP.exists():
            STOP.unlink(missing_ok=True)
            server.should_exit = True
            return
        time.sleep(0.4)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if args.stop:
        if running():
            STOP.touch()
            for _ in range(60):
                time.sleep(0.25)
                if not running():
                    print("工作台已关闭。")
                    return
            sys.exit("关闭尚未完成。请查看启动窗口。")
        print("本机工作台未运行。")
        return
    if running():
        print("工作台已在运行　" + URL)
        if not args.no_browser:
            webbrowser.open(URL)
        return
    if not (ROOT / "web" / "dist" / "index.html").is_file():
        sys.exit("请先执行 npm.cmd --prefix web run build。")
    STOP.parent.mkdir(exist_ok=True)
    STOP.unlink(missing_ok=True)
    config = uvicorn.Config(
        "studio.api:create_app", factory=True, host="127.0.0.1", port=8765, access_log=False
    )
    server = uvicorn.Server(config)
    threading.Thread(target=control, args=(server, not args.no_browser), daemon=True).start()
    print("正在启动本机工作台。可按 Ctrl+C 或双击 stop.cmd 关闭。", flush=True)
    server.run()


if __name__ == "__main__":
    main()
