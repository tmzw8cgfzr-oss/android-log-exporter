#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""日志导出工具桌面端入口（原生 WebView 窗口）。"""

import threading
import webview

from preview_server import HOST, PORT, PreviewHandler, ThreadingHTTPServer


def main():
    try:
        server = ThreadingHTTPServer((HOST, PORT), PreviewHandler)
        actual_port = PORT
    except OSError:
        server = ThreadingHTTPServer((HOST, 0), PreviewHandler)
        actual_port = server.server_address[1]

    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    url = f"http://{HOST}:{actual_port}/preview.html"
    try:
        webview.create_window(
            "日志导出工具",
            url,
            width=960,
            height=640,
            resizable=False,
        )
        webview.start()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
