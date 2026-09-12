#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地网页预览与 adb 导出服务。

仅监听 127.0.0.1，供 preview.html 调用；不对外网开放。
"""

import json
import os
import shlex
import subprocess
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parent
PREVIEW_FILE = ROOT / "preview.html"
HOST = "127.0.0.1"
PORT = 4173


def run_adb(args, timeout=180):
    try:
        result = subprocess.run(
            ["adb", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return result.returncode, result.stdout.strip(), result.stderr.strip()
    except FileNotFoundError:
        return 127, "", "未找到 adb，请先安装 Android Platform Tools"
    except subprocess.TimeoutExpired:
        return 124, "", "adb 命令超时"
    except OSError as error:
        return 1, "", str(error)


def device_status():
    adb_code, _, _ = run_adb(["version"], timeout=10)
    if adb_code != 0:
        return {"adb_available": False, "device_connected": False}

    code, stdout, _ = run_adb(["devices"], timeout=10)
    connected = code == 0 and any(
        line.strip().endswith("\tdevice")
        for line in stdout.splitlines()[1:]
    )
    return {"adb_available": True, "device_connected": connected}


def add_event(events, message, level=""):
    events.append({"message": message, "level": level})


def export_logs(payload):
    status = device_status()
    if not status["adb_available"]:
        return {"error": "未找到 adb", "events": []}, 400
    if not status["device_connected"]:
        return {"error": "设备未连接", "events": []}, 400

    save_path = os.path.expanduser(str(payload.get("save_path", "")).strip())
    logs = payload.get("logs")
    if not save_path:
        return {"error": "本地保存路径未设置", "events": []}, 400
    if not isinstance(logs, list) or not logs:
        return {"error": "请至少选择一种日志类型", "events": []}, 400

    checked_logs = []
    for item in logs:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label", "")).strip()
        device_path = str(item.get("devicePath", "")).strip()
        pull_type = str(item.get("pullType", "tar"))
        if label and device_path:
            checked_logs.append((label, device_path, pull_type))
    if not checked_logs:
        return {"error": "选中的日志缺少设备路径", "events": []}, 400

    try:
        Path(save_path).mkdir(parents=True, exist_ok=True)
    except OSError as error:
        return {"error": f"无法创建本地保存目录: {error}", "events": []}, 400

    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    export_dir = Path(save_path) / f"log_{timestamp}"
    export_dir.mkdir(parents=True, exist_ok=True)
    events = []
    tar_files = []
    success_count = 0
    total = len(checked_logs)
    add_event(events, f"导出目录: {export_dir}")

    for index, (label, device_path, pull_type) in enumerate(checked_logs, 1):
        add_event(events, f"[{index}/{total}] 正在导出 {label}…")
        name = device_path.rstrip("/").rsplit("/", 1)[-1] or "logs"

        if pull_type == "directory":
            dest = export_dir / f"{name}_{timestamp}"
            command = ["adb", "pull", device_path, str(dest)]
            add_event(events, f"  执行: {' '.join(shlex.quote(part) for part in command)}")
            code, stdout, stderr = run_adb(["pull", device_path, str(dest)])
            if code == 0:
                add_event(events, f"  ✓ {label} -> {dest}", "ok")
                success_count += 1
            else:
                detail = stderr or stdout or "adb pull 失败"
                add_event(events, f"  ✗ {label} 失败: {detail}", "warn")
            continue

        tar_name = f"{name}_{timestamp}.tar"
        device_tar = f"/sdcard/{tar_name}"
        local_tar = export_dir / tar_name
        shell_command = (
            f"cd {shlex.quote(device_path)} && "
            f"tar czf {shlex.quote(device_tar)} . 2>/dev/null"
        )
        add_event(events, f"  压缩: {shell_command}")
        code, stdout, stderr = run_adb(["shell", shell_command])
        if code != 0:
            detail = stderr or stdout or "压缩命令失败"
            add_event(events, f"  ✗ 压缩失败: {detail}", "warn")
            continue

        code, stdout, stderr = run_adb(["shell", "ls", "-l", device_tar], timeout=20)
        if code != 0:
            detail = stderr or stdout or f"{device_tar} 未生成"
            add_event(events, f"  ✗ 压缩失败: {detail}", "warn")
            continue
        add_event(events, f"  ✓ 压缩完成: {stdout}", "ok")

        add_event(events, f"  拉取: adb pull {device_tar} {local_tar}")
        code, stdout, stderr = run_adb(["pull", device_tar, str(local_tar)])
        if code == 0:
            add_event(events, f"  ✓ {label} -> {local_tar}", "ok")
            tar_files.append(device_tar)
            success_count += 1
        else:
            detail = stderr or stdout or "adb pull 失败"
            add_event(events, f"  ✗ 拉取失败: {detail}", "warn")

    add_event(events, f"总进度: {success_count}/{total} 个日志类型成功", "ok" if success_count == total else "warn")
    if success_count:
        add_event(events, "导出完成", "ok")
    else:
        add_event(events, "没有成功导出的日志", "warn")

    return {
        "events": events,
        "ok": success_count,
        "total": total,
        "export_dir": str(export_dir),
        "tar_files": tar_files,
    }, 200 if success_count else 400


class PreviewHandler(BaseHTTPRequestHandler):
    def _send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/status":
            payload = device_status()
            payload["default_save_path"] = os.path.expanduser("~/Desktop")
            self._send_json(payload)
            return

        if self.path in ("/", "/preview.html"):
            body = PREVIEW_FILE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return

        self.send_error(404)

    def do_POST(self):
        if self.path != "/api/export":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            result, status = export_logs(payload)
            self._send_json(result, status)
        except (ValueError, json.JSONDecodeError) as error:
            self._send_json({"error": f"请求格式错误: {error}", "events": []}, 400)
        except Exception as error:
            self._send_json({"error": f"导出服务异常: {error}", "events": []}, 500)

    def log_message(self, format_string, *args):
        return


if __name__ == "__main__":
    server = ThreadingHTTPServer((HOST, PORT), PreviewHandler)
    print(f"本地预览: http://{HOST}:{PORT}/preview.html")
    print("按 Ctrl+C 停止服务")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
