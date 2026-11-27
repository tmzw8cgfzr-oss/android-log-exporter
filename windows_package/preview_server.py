#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地网页预览与 adb 导出服务。

仅监听 127.0.0.1，供 preview.html 调用；不对外网开放。
"""

import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
import tempfile
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs


ROOT = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
PREVIEW_FILE = ROOT / "preview.html"
ASSETS_DIR = ROOT / "assets"
HOST = "127.0.0.1"
PORT = 4173
APP_VERSION = 3


def default_config_path():
    """配置文件保存在操作系统对应的用户数据目录。"""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return Path(base) / "RoadLogTool" / "config.json"
    if sys.platform == "darwin":
        return (Path.home() / "Library" / "Application Support"
                / "RoadLogTool" / "config.json")
    return Path.home() / ".config" / "RoadLogTool" / "config.json"


CONFIG_PATH = default_config_path()


def normalize_log_entry(lt):
    if not isinstance(lt, dict):
        return None
    return {
        "key": str(lt.get("key") or f"custom_{datetime.now().timestamp()}"),
        "label": str(lt.get("label") or "未命名日志"),
        "device_path": str(lt.get("device_path") or lt.get("devicePath") or ""),
        "pull_type": lt.get("pull_type") if lt.get("pull_type") in ("directory", "tar") else "tar",
        "enabled": bool(lt.get("enabled", False)),
        "remark": str(lt.get("remark") or ""),
    }


def validate_config(cfg):
    """校验并规范化配置；不合法返回 None。"""
    if not isinstance(cfg, dict):
        return None
    raw = cfg.get("projects")
    if not isinstance(raw, dict) or not raw:
        return None
    projects = {}
    for name, value in raw.items():
        if not isinstance(name, str) or not name:
            return None
        types = value.get("types") if isinstance(value, dict) else value
        if not isinstance(types, list):
            return None
        entries = [e for e in (normalize_log_entry(t) for t in types) if e]
        projects[name] = {"types": entries}
    current = cfg.get("current_project")
    if not isinstance(current, str) or current not in projects:
        current = next(iter(projects))
    return {
        "app_version": APP_VERSION,
        "projects": projects,
        "current_project": current,
        "save_path": str(cfg.get("save_path") or ""),
        "interval": str(cfg.get("interval") or "30"),
        "compress_export": bool(cfg.get("compress_export", True)),
        "cleanup_tar": bool(cfg.get("cleanup_tar", True)),
    }


def backup_config():
    try:
        if CONFIG_PATH.exists():
            bak = CONFIG_PATH.with_suffix(".json.bak")
            bak.write_bytes(CONFIG_PATH.read_bytes())
    except OSError:
        pass


def load_config():
    for path in (CONFIG_PATH, CONFIG_PATH.with_suffix(".json.bak")):
        try:
            cfg = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        valid = validate_config(cfg)
        if valid is not None:
            return valid, str(path)
    # 全部失败 → 保留损坏文件并返回默认
    if CONFIG_PATH.exists():
        try:
            corrupt = CONFIG_PATH.with_suffix(".json.corrupt")
            corrupt.write_bytes(CONFIG_PATH.read_bytes())
        except OSError:
            pass
    return None, None


def save_config_payload(cfg):
    valid = validate_config(cfg)
    if valid is None:
        return False, "配置格式校验未通过"
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    backup_config()
    fd, tmp = tempfile.mkstemp(dir=str(CONFIG_PATH.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(valid, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_PATH)
        return True, ""
    except OSError as error:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False, str(error)


DEFAULT_PROJECT = {
    "types": [
        {"key": "navilog", "label": "导航日志 (navilog)",
         "device_path": "/data/vendor_de/navi/automap/navilog",
         "pull_type": "directory", "enabled": True, "remark": ""},
        {"key": "locationservice", "label": "定位日志 (locationservice)",
         "device_path": "/mnt/vendor/logdata/qnx/logdata/log/app/locationservice",
         "pull_type": "tar", "enabled": False, "remark": ""},
        {"key": "logdata", "label": "系统日志 (logdata)",
         "device_path": "/mnt/vendor/logdata",
         "pull_type": "tar", "enabled": False, "remark": ""},
        {"key": "log_config", "label": "log_config 日志",
         "device_path": "/data/user/0/com.zone.service.locationservice/files/loc_config",
         "pull_type": "tar", "enabled": False, "remark": ""},
    ],
}


def _resolve_adb():
    found = shutil.which("adb")
    if found:
        return found
    candidates = []
    if sys.platform == "darwin":
        candidates = [
            "/opt/homebrew/bin/adb",
            "/usr/local/bin/adb",
            str(Path.home() / "Library" / "Android" / "sdk" / "platform-tools" / "adb"),
        ]
    elif os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA") or ""
        if local_app:
            candidates.append(str(Path(local_app) / "Android" / "Sdk" / "platform-tools" / "adb.exe"))
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return "adb"


def _adb_subprocess_kwargs():
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def run_adb(args, timeout=180):
    try:
        result = subprocess.run(
            [_resolve_adb(), *args],
            cwd=str(Path.home()) if getattr(sys, "frozen", False) else ROOT,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **_adb_subprocess_kwargs(),
        )
        return result.returncode, (result.stdout or "").strip(), (result.stderr or "").strip()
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
        selected_items = item.get("selectedItems")
        if not isinstance(selected_items, list):
            selected_items = []
        if label and device_path:
            checked_logs.append((label, device_path, pull_type, selected_items))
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

    compress_opt = payload.get("compress")
    use_global_compress = isinstance(compress_opt, bool)
    cleanup_tar = bool(payload.get("cleanup_tar", True))

    for index, (label, device_path, pull_type, selected_items) in enumerate(checked_logs, 1):
        name = device_path.rstrip("/").rsplit("/", 1)[-1] or "logs"
        want_compress = compress_opt if use_global_compress else (pull_type != "directory")
        step_verb = "正在压缩导出" if want_compress else "正在导出"
        add_event(events, f"[{index}/{total}] {step_verb} {label}…")

        if selected_items:
            roots, root_errors = validate_roots([device_path])
            if not roots:
                add_event(events, f"  ✗ {label} 根路径无效: {'; '.join(root_errors)}", "warn")
                continue
            clean_root = roots[0]
            sel_files, sel_dirs, skipped = validate_items(selected_items, [clean_root])
            targets = [(d, "dir") for d in sel_dirs] + [(f, "file") for f in sel_files]
            if not targets:
                add_event(events, f"  ✗ {label} 没有合法的精细导出对象", "warn")
                continue
            for sk in skipped:
                add_event(events, f"  跳过 {sk['path']}: {sk['reason']}", "warn")

            if want_compress:
                rels = [_pp.relpath(dev_path, clean_root) for dev_path, _typ in targets]
                tar_name = f"{name}_{timestamp}.tar"
                device_tar = f"/sdcard/{tar_name}"
                local_tar = export_dir / tar_name
                rel_args = " ".join(_q(r) for r in rels)
                shell_command = (
                    f"cd {_q(clean_root)} && "
                    f"tar czf {_q(device_tar)} {rel_args} 2>/dev/null"
                )
                add_event(events, f"  压缩精细导出 ({len(rels)} 项): tar czf {tar_name}")
                code, stdout, stderr = run_adb(["shell", shell_command], timeout=300)
                if code != 0:
                    detail = stderr or stdout or "压缩命令失败"
                    add_event(events, f"  ✗ 压缩失败: {detail}", "warn")
                    continue
                add_event(events, f"  拉取: adb pull {device_tar} {local_tar}")
                code, stdout, stderr = run_adb(["pull", device_tar, str(local_tar)], timeout=300)
                if code == 0:
                    add_event(events, f"  ✓ {label} -> {local_tar}", "ok")
                    if cleanup_tar:
                        run_adb(["shell", f"rm -f {_q(device_tar)}"], timeout=20)
                        add_event(events, f"  ✓ 已清理设备临时压缩包: {device_tar}", "info")
                    else:
                        tar_files.append(device_tar)
                    success_count += 1
                else:
                    detail = stderr or stdout or "adb pull 失败"
                    add_event(events, f"  ✗ 拉取失败: {detail}", "warn")
                continue

            base_dest = export_dir / f"{name}_{timestamp}"
            base_dest.mkdir(parents=True, exist_ok=True)
            add_event(events, f"  精细化导出 {len(targets)} 项 -> {base_dest}")
            ok_items = 0
            for dev_path, _typ in targets:
                rel = _pp.relpath(dev_path, clean_root)
                local_target = base_dest if rel == "." else (base_dest / rel)
                local_target.parent.mkdir(parents=True, exist_ok=True)
                code, stdout, stderr = run_adb(["pull", dev_path, str(local_target)], timeout=300)
                if code == 0:
                    ok_items += 1
                    add_event(events, f"  ✓ {rel}", "ok")
                else:
                    detail = stderr or stdout or "adb pull 失败"
                    add_event(events, f"  ✗ {rel} 失败: {detail}", "warn")
            if ok_items > 0:
                success_count += 1
                add_event(events, f"  ✓ {label} 精细导出 {ok_items}/{len(targets)} 项 -> {base_dest}", "ok")
            else:
                add_event(events, f"  ✗ {label} 精细导出全部失败", "warn")
            continue

        if not want_compress:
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
            if cleanup_tar:
                run_adb(["shell", f"rm -f {_q(device_tar)}"], timeout=20)
                add_event(events, f"  ✓ 已清理设备临时压缩包: {device_tar}", "info")
            else:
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


def export_selected_items(payload):
    """精细化导出：仅导出用户勾选的文件/目录，保留相对于日志根目录的原始层级结构。"""
    status = device_status()
    if not status["adb_available"]:
        return {"error": "未找到 adb", "events": []}, 400
    if not status["device_connected"]:
        return {"error": "设备未连接", "events": []}, 400

    save_path = os.path.expanduser(str(payload.get("save_path", "")).strip())
    if not save_path:
        return {"error": "本地保存路径未设置", "events": []}, 400

    label = str(payload.get("label") or "日志").strip()
    raw_root = str(payload.get("root") or "").strip()
    roots, root_errors = validate_roots([raw_root])
    if not roots:
        return {"error": "无效的日志根路径: " + "; ".join(root_errors), "events": []}, 400
    clean_root = roots[0]

    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        return {"error": "请先勾选要导出的文件或目录", "events": []}, 400

    files, dirs, skipped = validate_items(raw_items, [clean_root])
    targets = [(d, "dir") for d in dirs] + [(f, "file") for f in files]
    if not targets:
        return {"error": "没有合法的导出对象", "events": [], "skipped": skipped}, 400

    try:
        Path(save_path).mkdir(parents=True, exist_ok=True)
    except OSError as error:
        return {"error": f"无法创建本地保存目录: {error}", "events": []}, 400

    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    export_dir = Path(save_path) / f"log_{timestamp}"
    root_name = clean_root.rstrip("/").rsplit("/", 1)[-1] or "logs"
    base_dest = export_dir / f"{root_name}_{timestamp}"
    base_dest.mkdir(parents=True, exist_ok=True)

    events = []
    add_event(events, f"精细化导出 {label} -> {base_dest}")
    for sk in skipped:
        add_event(events, f"  跳过 {sk['path']}: {sk['reason']}", "warn")

    ok_items = 0
    failed_items = []
    total = len(targets)

    for idx, (dev_path, typ) in enumerate(targets, 1):
        rel = _pp.relpath(dev_path, clean_root)
        local_target = base_dest if rel == "." else (base_dest / rel)
        local_target.parent.mkdir(parents=True, exist_ok=True)
        add_event(events, f"[{idx}/{total}] 拉取 {rel}…")
        code, stdout, stderr = run_adb(["pull", dev_path, str(local_target)], timeout=300)
        if code == 0:
            ok_items += 1
            add_event(events, f"  ✓ {rel}", "ok")
        else:
            detail = stderr or stdout or "adb pull 失败"
            failed_items.append({"path": dev_path, "reason": detail})
            add_event(events, f"  ✗ {rel} 失败: {detail}", "warn")

    exported_files = 0
    exported_bytes = 0
    for dirpath, _dirnames, filenames in os.walk(base_dest):
        for fn in filenames:
            exported_files += 1
            try:
                exported_bytes += os.path.getsize(os.path.join(dirpath, fn))
            except OSError:
                pass

    summary_level = "ok" if ok_items == total else ("warn" if ok_items > 0 else "error")
    add_event(
        events,
        f"精细化导出完成: 成功 {ok_items}/{total} 项，"
        f"实得 {exported_files} 个文件 ({exported_bytes} B)"
        + (f"，失败 {len(failed_items)} 项" if failed_items else ""),
        summary_level,
    )
    return {
        "events": events,
        "ok": ok_items,
        "total": total,
        "failed": failed_items,
        "skipped": skipped,
        "exported_files": exported_files,
        "exported_bytes": exported_bytes,
        "export_dir": str(base_dest),
    }, 200 if ok_items else 400


EXPORT_JOBS = {}
EXPORT_LOCK = threading.Lock()


def pick_native_directory(initial=""):
    """打开系统原生目录选择窗口（macOS / Windows / Linux）。"""
    init_dir = os.path.expanduser(str(initial or "").strip())
    try:
        if sys.platform == "darwin":
            if init_dir and os.path.isdir(init_dir):
                script = (
                    f'set d to POSIX file "{init_dir.replace(chr(34), chr(92) + chr(34))}"\n'
                    'POSIX path of (choose folder with prompt "选择本地保存目录" default location d)'
                )
            else:
                script = 'POSIX path of (choose folder with prompt "选择本地保存目录")'
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=120)
            if res.returncode == 0:
                chosen = (res.stdout or "").strip().rstrip("/") or "/"
                return {"ok": True, "path": chosen}
            if "User canceled" in (res.stderr or "") or "-128" in (res.stderr or ""):
                return {"ok": False, "cancelled": True}
            return {"ok": False, "error": (res.stderr or "无法打开目录选择窗口").strip()}
        if os.name == "nt":
            ps = (
                "Add-Type -AssemblyName System.Windows.Forms;"
                "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
                "$d.Description = '选择本地保存目录';"
            )
            if init_dir and os.path.isdir(init_dir):
                ps += f"$d.SelectedPath = '{init_dir.replace(chr(39), chr(39)*2)}';"
            ps += "if ($d.ShowDialog() -eq 'OK') { $d.SelectedPath }"
            res = subprocess.run(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                capture_output=True,
                text=True,
                timeout=120,
                **_adb_subprocess_kwargs(),
            )
            chosen = (res.stdout or "").strip()
            if res.returncode == 0 and chosen:
                return {"ok": True, "path": chosen}
            if res.returncode == 0:
                return {"ok": False, "cancelled": True}
            return {"ok": False, "error": (res.stderr or "无法打开目录选择窗口").strip()}
        res = subprocess.run(["zenity", "--file-selection", "--directory", "--title=选择本地保存目录"],
                             capture_output=True, text=True, timeout=120)
        if res.returncode == 0 and (res.stdout or "").strip():
            return {"ok": True, "path": res.stdout.strip()}
        if res.returncode == 1:
            return {"ok": False, "cancelled": True}
        return {"ok": False, "error": (res.stderr or "无法打开目录选择窗口").strip()}
    except Exception as error:
        return {"ok": False, "error": str(error)}


def _fmt_bytes(n):
    if n >= 1073741824:
        return f"{n / 1073741824:.1f} GB"
    if n >= 1048576:
        return f"{n / 1048576:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n} B"


def _job_add_event(job, message, level="", replace_key="", progress=None):
    ev = {"message": message, "level": level}
    if replace_key:
        ev["replace_key"] = replace_key
    if progress is not None:
        ev["progress"] = progress
    with EXPORT_LOCK:
        job["events"].append(ev)


def _get_device_raw_bytes(device_path, hint_bytes=0):
    if isinstance(hint_bytes, (int, float)) and hint_bytes > 0:
        return int(hint_bytes)
    code, out, _ = run_adb(["shell", f"du -sk {_q(device_path)} 2>/dev/null"], timeout=5)
    if code == 0 and out:
        first = out.strip().split()[0] if out.strip().split() else ""
        if first.isdigit():
            return int(first) * 1024
    return 0


def _run_adb_cancellable(job, args, timeout=300, on_tick=None, tick_interval=2.0):
    if job["cancelled"].is_set():
        return 130, "", "已取消导出"
    try:
        proc = subprocess.Popen(
            [_resolve_adb(), *args],
            cwd=str(Path.home()) if getattr(sys, "frozen", False) else ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            **_adb_subprocess_kwargs(),
        )
    except FileNotFoundError:
        return 127, "", "未找到 adb，请先安装 Android Platform Tools"
    except OSError as error:
        return 1, "", str(error)

    with EXPORT_LOCK:
        job["proc"] = proc

    t_start = time.time()
    deadline = t_start + timeout
    last_tick = t_start
    try:
        while proc.poll() is None:
            if job["cancelled"].is_set():
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                return 130, "", "已取消导出"
            now = time.time()
            if now > deadline:
                try:
                    proc.kill()
                except Exception:
                    pass
                return 124, "", "adb 命令超时"
            if on_tick and (now - last_tick >= tick_interval):
                last_tick = now
                try:
                    on_tick(now - t_start)
                except Exception:
                    pass
            time.sleep(0.15)
        out, err = proc.communicate()
        return proc.returncode, (out or "").strip(), (err or "").strip()
    finally:
        with EXPORT_LOCK:
            if job.get("proc") is proc:
                job["proc"] = None


def _compress_and_pull_tar(job, label, device_tar, local_tar, shell_command, index, cleanup_tar, tar_files, raw_bytes=0):
    """Run tar compression on device and adb pull with 1s live progress bars."""
    def _tar_tick(elapsed, dt=device_tar, idx=index, lbl=label, rb=raw_bytes):
        c_s, out_s, _ = run_adb(["shell", f"stat -c %s {_q(dt)} 2>/dev/null"], timeout=5)
        tar_b = int(out_s.strip()) if (c_s == 0 and out_s.strip().isdigit()) else 0
        if rb > 0:
            est_target = max(1, int(rb * 0.35))
            pct = min(95.0, max(2.0, tar_b * 100.0 / est_target)) if tar_b > 0 else 2.0
            msg = f"  压缩进度 ({lbl}): 已压缩 {_fmt_bytes(tar_b)}（原始 {_fmt_bytes(rb)}）, 耗时 {int(elapsed)}s"
        else:
            pct = min(95.0, max(5.0, elapsed * 3.0))
            msg = f"  压缩进度 ({lbl}): 已压缩 {_fmt_bytes(tar_b)}, 耗时 {int(elapsed)}s"
        _job_add_event(
            job, msg, "info", replace_key=f"tar_{idx}",
            progress={"pct": round(pct, 1), "estimated": True, "done": False},
        )

    init_raw = f"（原始 {_fmt_bytes(raw_bytes)}）" if raw_bytes > 0 else ""
    _job_add_event(
        job, f"  压缩进度 ({label}): 已压缩 0 B{init_raw}, 耗时 0s",
        "info", replace_key=f"tar_{index}",
        progress={"pct": 2.0, "estimated": True, "done": False},
    )
    code, stdout, stderr = _run_adb_cancellable(
        job, ["shell", shell_command], timeout=600, on_tick=_tar_tick, tick_interval=1.0)
    if job["cancelled"].is_set():
        run_adb(["shell", f"rm -f {_q(device_tar)}"], timeout=15)
        return False

    c_ls, ls_out, _ = _run_adb_cancellable(
        job, ["shell", f"stat -c %s {_q(device_tar)} 2>/dev/null"], timeout=20)
    if c_ls != 0 or not ls_out.strip().isdigit() or int(ls_out.strip()) == 0:
        _job_add_event(job, f"  ✗ 压缩失败: {stderr or stdout or f'{device_tar} 未生成'}", "warn")
        return False

    tar_total_bytes = int(ls_out.strip())
    if code != 0:
        _job_add_event(job, "  ⚠ 部分子目录无权限已跳过，继续拉取已生成压缩包", "warn")
    raw_note = f"（原始 {_fmt_bytes(raw_bytes)}）" if raw_bytes > 0 else ""
    _job_add_event(
        job, f"  ✓ 压缩完成 ({label}): 已压缩 {_fmt_bytes(tar_total_bytes)}{raw_note}",
        "ok", replace_key=f"tar_{index}",
        progress={"pct": 100.0, "estimated": False, "done": True},
    )

    def _pull_tar_tick(elapsed, lt_path=local_tar, tot=tar_total_bytes, idx=index, lbl=label):
        try:
            cur = os.path.getsize(lt_path)
        except OSError:
            cur = 0
        rem = max(0, tot - cur)
        pct = min(100.0, cur * 100.0 / tot) if tot > 0 else 0.0
        _job_add_event(
            job, f"  拉取进度 ({lbl}): 已拉取 {_fmt_bytes(cur)} / {_fmt_bytes(tot)}, 剩余 {_fmt_bytes(rem)}, 耗时 {int(elapsed)}s",
            "info", replace_key=f"pull_{idx}",
            progress={"pct": round(pct, 1), "estimated": False, "done": False},
        )

    _job_add_event(
        job, f"  拉取进度 ({label}): 已拉取 0 B / {_fmt_bytes(tar_total_bytes)}, 剩余 {_fmt_bytes(tar_total_bytes)}, 耗时 0s",
        "info", replace_key=f"pull_{index}",
        progress={"pct": 0.0, "estimated": False, "done": False},
    )
    code, stdout, stderr = _run_adb_cancellable(
        job, ["pull", device_tar, str(local_tar)], timeout=600, on_tick=_pull_tar_tick, tick_interval=1.0)
    if job["cancelled"].is_set():
        if cleanup_tar:
            run_adb(["shell", f"rm -f {_q(device_tar)}"], timeout=15)
        return False
    if code == 0:
        _job_add_event(
            job, f"  ✓ {label} -> {local_tar} ({_fmt_bytes(tar_total_bytes)})",
            "ok", replace_key=f"pull_{index}",
            progress={"pct": 100.0, "estimated": False, "done": True},
        )
        if cleanup_tar:
            run_adb(["shell", f"rm -f {_q(device_tar)}"], timeout=20)
            _job_add_event(job, f"  ✓ 已清理设备临时压缩包: {device_tar}", "info")
        else:
            tar_files.append(device_tar)
        return True
    _job_add_event(job, f"  ✗ 拉取失败: {stderr or stdout or 'adb pull 失败'}", "warn")
    return False


def _run_export_worker(job, payload):
    try:
        save_path = os.path.expanduser(str(payload.get("save_path", "")).strip())
        logs = payload.get("logs") or []
        checked_logs = []
        for item in logs:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label", "")).strip()
            device_path = str(item.get("devicePath", "")).strip()
            pull_type = str(item.get("pullType", "tar"))
            selected_items = item.get("selectedItems")
            if not isinstance(selected_items, list):
                selected_items = []
            if label and device_path:
                hint_bytes = int(item.get("totalBytes") or 0)
                checked_logs.append((label, device_path, pull_type, selected_items, hint_bytes))

        Path(save_path).mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
        export_dir = Path(save_path) / f"log_{timestamp}"
        export_dir.mkdir(parents=True, exist_ok=True)

        compress_opt = payload.get("compress")
        use_global_compress = isinstance(compress_opt, bool)
        cleanup_tar = bool(payload.get("cleanup_tar", True))
        total = len(checked_logs)
        success_count = 0
        tar_files = []

        with EXPORT_LOCK:
            job["total"] = total
            job["export_dir"] = str(export_dir)
        _job_add_event(job, f"导出目录: {export_dir}")

        for index, (label, device_path, pull_type, selected_items, hint_bytes) in enumerate(checked_logs, 1):
            if job["cancelled"].is_set():
                break
            name = device_path.rstrip("/").rsplit("/", 1)[-1] or "logs"
            want_compress = compress_opt if use_global_compress else (pull_type != "directory")
            step_verb = "正在压缩导出" if want_compress else "正在导出"
            _job_add_event(job, f"[{index}/{total}] {step_verb} {label}…")
            raw_bytes = _get_device_raw_bytes(device_path, hint_bytes)

            if selected_items:
                roots, root_errors = validate_roots([device_path])
                if not roots:
                    _job_add_event(job, f"  ✗ {label} 根路径无效: {'; '.join(root_errors)}", "warn")
                    continue
                clean_root = roots[0]
                sel_files, sel_dirs, skipped = validate_items(selected_items, [clean_root])
                targets = [(d, "dir") for d in sel_dirs] + [(f, "file") for f in sel_files]
                if not targets:
                    _job_add_event(job, f"  ✗ {label} 没有合法的精细导出对象", "warn")
                    continue
                for sk in skipped:
                    _job_add_event(job, f"  跳过 {sk['path']}: {sk['reason']}", "warn")

                if want_compress:
                    rels = [_pp.relpath(dev_path, clean_root) for dev_path, _typ in targets]
                    tar_name = f"{name}_{timestamp}.tar"
                    device_tar = f"/sdcard/{tar_name}"
                    local_tar = export_dir / tar_name
                    rel_args = " ".join(_q(r) for r in rels)
                    shell_command = (
                        f"cd {_q(clean_root)} && "
                        f"tar czf {_q(device_tar)} {rel_args} 2>/dev/null"
                    )
                    if _compress_and_pull_tar(job, label, device_tar, local_tar, shell_command, index, cleanup_tar, tar_files, raw_bytes=raw_bytes):
                        success_count += 1
                    if job["cancelled"].is_set():
                        break
                    continue

                base_dest = export_dir / f"{name}_{timestamp}"
                base_dest.mkdir(parents=True, exist_ok=True)
                _job_add_event(job, f"  正在精细拉取 {len(targets)} 项 → {base_dest}…")
                ok_items = 0
                for t_idx, (dev_path, _typ) in enumerate(targets, 1):
                    if job["cancelled"].is_set():
                        break
                    rel = _pp.relpath(dev_path, clean_root)
                    local_target = base_dest if rel == "." else (base_dest / rel)
                    local_target.parent.mkdir(parents=True, exist_ok=True)
                    _job_add_event(job, f"  [{t_idx}/{len(targets)}] 拉取 {rel}…")
                    code, stdout, stderr = _run_adb_cancellable(job, ["pull", dev_path, str(local_target)], timeout=300)
                    if job["cancelled"].is_set():
                        break
                    if code == 0:
                        ok_items += 1
                        _job_add_event(job, f"  ✓ {rel}", "ok")
                    else:
                        _job_add_event(job, f"  ✗ {rel} 失败: {stderr or stdout or 'adb pull 失败'}", "warn")
                if job["cancelled"].is_set():
                    break
                if ok_items > 0:
                    success_count += 1
                    _job_add_event(job, f"  ✓ {label} 精细导出 {ok_items}/{len(targets)} 项 -> {base_dest}", "ok")
                else:
                    _job_add_event(job, f"  ✗ {label} 精细导出全部失败", "warn")
                continue

            if not want_compress:
                dest = export_dir / f"{name}_{timestamp}"
                def _pull_dir_tick(elapsed, d=dest, idx=index, lbl=label, rb=raw_bytes):
                    fc, fb = 0, 0
                    for dp, _dn, fns in os.walk(d):
                        for fn in fns:
                            fc += 1
                            try:
                                fb += os.path.getsize(os.path.join(dp, fn))
                            except OSError:
                                pass
                    if rb > 0:
                        rem = max(0, rb - fb)
                        pct = min(99.0, fb * 100.0 / rb)
                        msg = f"  导出进度 ({lbl}): 已导出 {fc} 个文件, {_fmt_bytes(fb)} / {_fmt_bytes(rb)}, 剩余 {_fmt_bytes(rem)}, 耗时 {int(elapsed)}s"
                        prog = {"pct": round(pct, 1), "estimated": False, "done": False}
                    else:
                        msg = f"  导出进度 ({lbl}): 已导出 {fc} 个文件, {_fmt_bytes(fb)}, 耗时 {int(elapsed)}s"
                        prog = {"pct": min(95.0, max(5.0, elapsed * 3.0)), "estimated": True, "done": False}
                    _job_add_event(job, msg, "info", replace_key=f"pull_{idx}", progress=prog)
                _job_add_event(
                    job, f"  导出进度 ({label}): 准备导出…",
                    "info", replace_key=f"pull_{index}",
                    progress={"pct": 0.0, "estimated": raw_bytes <= 0, "done": False},
                )
                code, stdout, stderr = _run_adb_cancellable(
                    job, ["pull", device_path, str(dest)], timeout=600, on_tick=_pull_dir_tick, tick_interval=1.0)
                if job["cancelled"].is_set():
                    break
                if code == 0:
                    _job_add_event(
                        job, f"  ✓ {label} -> {dest}",
                        "ok", replace_key=f"pull_{index}",
                        progress={"pct": 100.0, "estimated": False, "done": True},
                    )
                    success_count += 1
                else:
                    _job_add_event(job, f"  ✗ {label} 失败: {stderr or stdout or 'adb pull 失败'}", "warn")
                continue

            tar_name = f"{name}_{timestamp}.tar"
            device_tar = f"/sdcard/{tar_name}"
            local_tar = export_dir / tar_name
            shell_command = (
                f"cd {shlex.quote(device_path)} && "
                f"tar czf {shlex.quote(device_tar)} . 2>/dev/null"
            )
            if _compress_and_pull_tar(job, label, device_tar, local_tar, shell_command, index, cleanup_tar, tar_files, raw_bytes=raw_bytes):
                success_count += 1

        if job["cancelled"].is_set():
            if success_count == 0:
                try:
                    export_dir.rmdir()
                except OSError:
                    pass
            _job_add_event(job, f"导出已取消（已完成 {success_count}/{total} 项）", "warn")
            with EXPORT_LOCK:
                job["ok"] = success_count
                job["tar_files"] = tar_files
                job["status"] = "cancelled"
            return

        _job_add_event(job, f"总进度: {success_count}/{total} 个日志类型成功",
                       "ok" if success_count == total else "warn")
        if success_count:
            _job_add_event(job, "导出完成", "ok")
            with EXPORT_LOCK:
                job["ok"] = success_count
                job["tar_files"] = tar_files
                job["status"] = "done"
        else:
            try:
                export_dir.rmdir()
            except OSError:
                pass
            _job_add_event(job, "没有成功导出的日志", "warn")
            with EXPORT_LOCK:
                job["ok"] = 0
                job["tar_files"] = tar_files
                job["error"] = "没有成功导出的日志"
                job["status"] = "error"
    except Exception as error:
        _job_add_event(job, f"导出异常: {error}", "error")
        with EXPORT_LOCK:
            job["error"] = str(error)
            job["status"] = "error"


def start_export_job(payload):
    status = device_status()
    if not status["adb_available"]:
        return {"error": "未找到 adb"}, 400
    if not status["device_connected"]:
        return {"error": "设备未连接"}, 400
    save_path = os.path.expanduser(str(payload.get("save_path", "")).strip())
    logs = payload.get("logs")
    if not save_path:
        return {"error": "本地保存路径未设置"}, 400
    if not isinstance(logs, list) or not logs:
        return {"error": "请至少选择一种日志类型"}, 400
    try:
        Path(save_path).mkdir(parents=True, exist_ok=True)
    except OSError as error:
        return {"error": f"无法创建本地保存目录: {error}"}, 400

    job_id = f"exp_{int(time.time() * 1000)}"
    job = {
        "id": job_id,
        "status": "running",
        "events": [],
        "cancelled": threading.Event(),
        "proc": None,
        "ok": 0,
        "total": len(logs),
        "export_dir": "",
        "tar_files": [],
        "error": "",
    }
    with EXPORT_LOCK:
        EXPORT_JOBS[job_id] = job
    t = threading.Thread(target=_run_export_worker, args=(job, payload), daemon=True)
    t.start()
    return {"ok": True, "job_id": job_id}, 200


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
        path_only = self.path.split("?", 1)[0]
        if path_only == "/api/export_progress":
            qs = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
            job_id = (qs.get("job_id") or [""])[0]
            try:
                offset = int((qs.get("offset") or ["0"])[0])
            except ValueError:
                offset = 0
            with EXPORT_LOCK:
                job = EXPORT_JOBS.get(job_id)
                if not job:
                    self._send_json({"error": "导出任务不存在"}, 404)
                    return
                ev_slice = job["events"][offset:]
                payload = {
                    "job_id": job_id,
                    "status": job["status"],
                    "events": ev_slice,
                    "next_offset": offset + len(ev_slice),
                    "ok": job["ok"],
                    "total": job["total"],
                    "export_dir": job["export_dir"],
                    "tar_files": job["tar_files"],
                    "error": job["error"],
                }
            self._send_json(payload)
            return

        if path_only == "/api/status":
            payload = device_status()
            payload["default_save_path"] = os.path.expanduser("~/Desktop")
            self._send_json(payload)
            return

        if path_only == "/api/config":
            cfg, source = load_config()
            if cfg is None:
                cfg = {
                    "app_version": APP_VERSION,
                    "projects": {"默认项目": DEFAULT_PROJECT},
                    "current_project": "默认项目",
                    "save_path": os.path.expanduser("~/Desktop"),
                    "interval": "30",
                    "compress_export": True,
                }
            cfg["config_file"] = str(CONFIG_PATH)
            cfg["migrated_from"] = source
            self._send_json(cfg)
            return

        if path_only == "/api/config_download":
            cfg, _source = load_config()
            if cfg is None:
                self.send_error(404)
                return
            body = json.dumps(cfg, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Disposition",
                             'attachment; filename="roadlog_config.json"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path_only in ("/", "/preview.html"):
            body = PREVIEW_FILE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return

        if path_only in ("/assets/app-icon-64.png", "/assets/app-icon.png", "/assets/app-icon.ico", "/favicon.ico"):
            asset_name = "app-icon-64.png" if path_only == "/favicon.ico" else path_only.rsplit("/", 1)[-1]
            asset_file = ASSETS_DIR / asset_name
            if asset_file.is_file():
                body = asset_file.read_bytes()
                ctype = "image/x-icon" if asset_name.endswith(".ico") else "image/png"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "public, max-age=3600")
                self.end_headers()
                self.wfile.write(body)
                return

        self.send_error(404)

    def do_POST(self):
        path_only = self.path.split("?", 1)[0]
        if path_only == "/api/config":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, json.JSONDecodeError) as error:
                self._send_json({"ok": False, "error": f"请求格式错误: {error}"}, 400)
                return
            ok, error = save_config_payload(payload)
            self._send_json({"ok": ok, "error": error}, 200 if ok else 400)
            return

        if path_only == "/api/check_path":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, json.JSONDecodeError) as error:
                self._send_json({"ok": False, "error": str(error)}, 400)
                return
            device_path = str(payload.get("path", "")).strip()
            if not device_path:
                self._send_json({"ok": False, "error": "路径为空"}, 400)
                return
            status = device_status()
            if not status["adb_available"]:
                self._send_json({"ok": False, "error": "adb 未找到"}, 400)
                return
            if not status["device_connected"]:
                self._send_json({"ok": False, "error": "设备未连接"}, 400)
                return
            code, stdout, stderr = run_adb(["shell", f"ls -d {device_path}"], timeout=15)
            ok = code == 0 and "No such" not in stdout
            self._send_json({"ok": ok, "detail": (stderr or stdout or "").strip()})
            return

        if path_only == "/api/scan":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, json.JSONDecodeError) as error:
                self._send_json({"ok": False, "error": str(error)}, 400)
                return
            device_path = str(payload.get("path", "")).strip()
            recursive = bool(payload.get("recursive", True))
            if not device_path:
                self._send_json({"ok": False, "error": "路径为空"}, 400)
                return
            status = device_status()
            if not status["adb_available"]:
                self._send_json({"ok": False, "error": "adb 未找到"}, 400)
                return
            if not status["device_connected"]:
                self._send_json({"ok": False, "error": "设备未连接"}, 400)
                return
            try:
                self._send_json(scan_path(device_path, recursive))
            except Exception as error:
                self._send_json({"ok": False, "exists": False,
                                "error": f"扫描异常: {error}"}, 500)
            return

        if path_only == "/api/delete_logs":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, json.JSONDecodeError) as error:
                self._send_json({"ok": False, "error": str(error)}, 400)
                return
            status = device_status()
            if not status["adb_available"] or not status["device_connected"]:
                self._send_json({"ok": False, "error": "设备未连接或 adb 不可用"}, 400)
                return
            self._send_json(execute_delete(payload))
            return

        if path_only == "/api/open_dir":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, json.JSONDecodeError) as error:
                self._send_json({"ok": False, "error": str(error)}, 400)
                return
            dir_path = os.path.expanduser(str(payload.get("path", "")).strip())
            if not dir_path or not os.path.isdir(dir_path):
                self._send_json({"ok": False, "error": "目录不存在"}, 400)
                return
            try:
                if os.name == "nt":
                    os.startfile(dir_path)  # noqa: S606
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", dir_path])
                else:
                    subprocess.Popen(["xdg-open", dir_path])
                self._send_json({"ok": True})
            except OSError as error:
                self._send_json({"ok": False, "error": str(error)}, 500)
            return

        if path_only == "/api/pick_dir":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            except (ValueError, json.JSONDecodeError):
                payload = {}
            res = pick_native_directory(payload.get("initial", ""))
            self._send_json(res, 200 if (res.get("ok") or res.get("cancelled")) else 500)
            return

        if path_only == "/api/export_start":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                res, status = start_export_job(payload)
                self._send_json(res, status)
            except (ValueError, json.JSONDecodeError) as error:
                self._send_json({"error": f"请求格式错误: {error}"}, 400)
            return

        if path_only == "/api/export_cancel":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, json.JSONDecodeError):
                payload = {}
            job_id = str(payload.get("job_id") or "")
            with EXPORT_LOCK:
                job = EXPORT_JOBS.get(job_id)
                if not job:
                    self._send_json({"ok": False, "error": "任务不存在"}, 404)
                    return
                job["cancelled"].set()
                proc = job.get("proc")
            if proc is not None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            self._send_json({"ok": True})
            return

        if path_only == "/api/cleanup_tars":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, json.JSONDecodeError) as error:
                self._send_json({"ok": False, "error": str(error)}, 400)
                return
            raw_files = payload.get("tar_files") or []
            clean = [
                str(p).strip() for p in raw_files
                if isinstance(p, str) and str(p).strip().startswith("/sdcard/") and str(p).strip().endswith(".tar")
            ]
            if not clean:
                self._send_json({"ok": True, "deleted": 0})
                return
            code, out, err = run_adb(["shell", "rm -f " + " ".join(_q(x) for x in clean)], timeout=30)
            self._send_json({"ok": code == 0, "deleted": len(clean) if code == 0 else 0, "error": err or out},
                            200 if code == 0 else 500)
            return

        if path_only == "/api/export_items":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                result, status = export_selected_items(payload)
                self._send_json(result, status)
            except (ValueError, json.JSONDecodeError) as error:
                self._send_json({"error": f"请求格式错误: {error}", "events": []}, 400)
            except Exception as error:
                self._send_json({"error": f"精细化导出异常: {error}", "events": []}, 500)
            return

        if path_only != "/api/export":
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


# ═══════════════════════════════════════
#  递归检测与安全删除
# ═══════════════════════════════════════

import re as _re
import posixpath as _pp
from datetime import datetime as _dt, timezone as _tz

DANGEROUS_PATHS = {"/", "/system", "/data", "/vendor", "/odm", "/product",
                   "/data/data", "/sdcard", "/storage", "/dev", "/cache"}
WRITE_SUSPECT_SECONDS = 180
SAFE_TRUNCATE_EXTS = {".log", ".txt", ".text"}

def _q(path):
    return shlex.quote(path)

def _parse_ls_lR(output, root):
    """解析 adb shell ls -lR 输出，返回树与统计。单次 ADB 调用。"""
    root = root.rstrip("/") or "/"
    dirs = {}          # dirPath -> {name,type,size,mtime,perm,link}
    order = []         # 目录顺序
    errors = []
    now = time.time()
    current = None
    for raw in output.splitlines():
        line = raw.rstrip("\n")
        if not line.strip():
            continue
        if line.startswith("__DEV_NOW__"):
            try:
                now = _dt.strptime(line[len("__DEV_NOW__"):].strip(), "%Y-%m-%d %H:%M:%S").timestamp()
            except Exception:
                pass
            continue
        if line.endswith(":") and not line.startswith("total"):
            header = line[:-1].strip()
            # ls 可能输出引号路径
            header = header.strip("\"'").replace("\\ ", " ").rstrip("/") or "/"
            if header not in dirs:
                dirs[header] = []
                order.append(header)
            current = header
            continue
        if line.startswith("total"):
            continue
        if line.startswith("ls:"):
            errors.append(line)
            continue
        tokens = line.split()
        if len(tokens) < 6 or not (tokens[0][0] in "dl-cb"):
            errors.append(line)
            continue
        perm = tokens[0]
        try:
            size = int(tokens[4])
        except ValueError:
            size = 0
        name = " ".join(tokens[7:]) if len(tokens) >= 8 else tokens[-1]
        if " -> " in name:
            name = name.split(" -> ")[0]
            is_link = True
        else:
            is_link = perm.startswith("l")
        if name in (".", ".."):
            continue
        if current is None:
            current = root
            if current not in dirs:
                dirs[current] = []
                order.append(current)
        # mtime: toybox 格式 YYYY-MM-DD HH:MM（设备本地时间，过滤 1970-01-01 等无效时间戳）
        mtime = None
        try:
            mtime = _dt.strptime(tokens[5] + " " + tokens[6], "%Y-%m-%d %H:%M").timestamp()
        except Exception:
            try:
                yr = str(datetime.now().year)
                mtime = _dt.strptime(yr + " " + tokens[5] + " " + tokens[6],
                                     "%Y %b %d %H:%M").timestamp()
            except Exception:
                mtime = None
        if mtime is not None and mtime < 86400 * 365:
            mtime = None
        entry = {
            "name": name,
            "type": "dir" if perm.startswith("d") else ("link" if is_link else "file"),
            "size": 0 if perm.startswith("d") else size,
            "perm": perm,
            "mtime": mtime,
            "recent": bool(mtime and (-60 <= (now - mtime) < WRITE_SUSPECT_SECONDS)),
        }
        dirs[current].append(entry)
    # 统计
    total_files = total_dirs = total_bytes = 0
    writing = []
    perm_issues = 0
    for dpath, entries in dirs.items():
        for e in entries:
            if e["type"] == "dir":
                total_dirs += 1
            else:
                total_files += 1
                total_bytes += e["size"]
            if e["perm"][1:4].count("-") >= 2:
                perm_issues += 1
            if e.get("recent") and e["type"] == "file":
                writing.append(dpath + "/" + e["name"])
    root_exists = len(order) > 0 or root in dirs
    return {
        "ok": True,
        "exists": root_exists,
        "dirs": dirs,
        "order": order,
        "totals": {"files": total_files, "dirs": total_dirs, "bytes": total_bytes},
        "writing": writing,
        "perm_issues": perm_issues,
        "errors": errors[:20],
        "complete": len(errors) == 0,
        "elapsed_ms": int((time.time() - _T0[0]) * 1000),
    }

_T0 = [0.0]

def scan_path(path, recursive=True):
    _T0[0] = time.time()
    path = path.strip()
    if recursive:
        code, stdout, stderr = run_adb(
            ["shell", f"date '+__DEV_NOW__%Y-%m-%d %H:%M:%S' && ls -laR {_q(path)} 2>/dev/null"], timeout=180)
    else:
        code, stdout, stderr = run_adb(
            ["shell", f"ls -ld {_q(path)} && ls -l {_q(path)} 2>/dev/null"], timeout=30)
        # 浅层: 转成与递归解析兼容的输出
        stdout = path + ":\n" + stdout
    if code != 0 and not stdout.strip():
        return {"ok": False, "exists": False,
                "error": stderr or "路径不存在或设备不可访问"}
    result = _parse_ls_lR(stdout, path)
    if not recursive:
        result["totals"]["dirs"] = sum(
            1 for e in result["dirs"].get(path, []) if e["type"] == "dir")
        fl = result["dirs"].get(path, [])
        result["totals"]["files"] = sum(1 for e in fl if e["type"] != "dir")
        result["totals"]["bytes"] = sum(e["size"] for e in fl if e["type"] != "dir")
    # 树形结构（供前端渲染，预计算目录递归大小与写入状态汇总）
    def build(dpath):
        children = []
        for e in result["dirs"].get(dpath, []):
            full = (dpath.rstrip("/") or "") + "/" + e["name"]
            perm_issue = e["perm"][1:4].count("-") >= 2
            if e["type"] == "dir":
                sub_scanned = full in result["dirs"]
                sub = build(full) if sub_scanned else []
                dir_size = sum((c["size"] or 0) for c in sub) if sub_scanned else None
                w_cnt = sum(c.get("writing_count", 0) for c in sub)
                node = {
                    "name": e["name"],
                    "type": "dir",
                    "size": dir_size,
                    "mtime": e["mtime"],
                    "recent": w_cnt > 0,
                    "writing_count": w_cnt,
                    "perm_issue": perm_issue or (not sub_scanned) or any(c.get("perm_issue") for c in sub),
                    "path": full,
                    "children": sub,
                }
            else:
                is_writing = bool(e["recent"]) and e["type"] == "file"
                node = {
                    "name": e["name"],
                    "type": e["type"],
                    "size": e["size"],
                    "mtime": e["mtime"],
                    "recent": is_writing,
                    "writing_count": 1 if is_writing else 0,
                    "perm_issue": perm_issue,
                    "path": full,
                }
            children.append(node)
        return children
    result["tree"] = build(path.rstrip("/") or "/")
    result["path"] = path
    result["elapsed_ms"] = int((time.time() - _T0[0]) * 1000)
    return result


def validate_roots(roots):
    """校验日志根路径安全性，返回 (clean_roots, errors)。"""
    import posixpath
    errors = []
    clean = []
    seen = set()
    for r in roots:
        rp = posixpath.normpath(str(r).strip())
        if not rp.startswith("/"):
            errors.append(f"非绝对路径: {r}")
            continue
        if rp in DANGEROUS_PATHS:
            errors.append(f"危险路径被拒绝: {rp}")
            continue
        if rp.count("/") < 2:
            errors.append(f"路径层级过浅被拒绝: {rp}")
            continue
        if rp in seen:
            continue
        seen.add(rp)
        clean.append(rp)
    # 去掉被父级覆盖的子路径（父子去重）
    tops = []
    for rp in sorted(clean, key=lambda x: x.count("/")):
        if any(rp == t or rp.startswith(t + "/") for t in tops):
            continue
        tops.append(rp)
    return tops, errors


def validate_items(items, roots):
    """校验待删除条目都在 roots 范围内；父子去重。返回 (files, dirs, skipped)。"""
    files, dirs, skipped = [], [], []
    allp = []
    for it in items:
        ip = _pp.normpath(str(it.get("path", "")).strip())
        typ = it.get("type", "file")
        if not ip.startswith("/"):
            skipped.append({"path": ip, "reason": "非绝对路径"}); continue
        if ip in DANGEROUS_PATHS:
            skipped.append({"path": ip, "reason": "危险路径"}); continue
        if not any(ip == r or ip.startswith(r + "/") for r in roots):
            skipped.append({"path": ip, "reason": "超出日志配置范围"}); continue
        allp.append({"path": ip, "type": typ})
    # 父子去重：若父目录也在删除集合中，则子项跳过
    for it in sorted(allp, key=lambda x: x["path"].count("/")):
        if any(o["path"] != it["path"] and it["path"].startswith(o["path"] + "/")
               for o in allp):
            skipped.append({"path": it["path"], "reason": "父目录已在删除范围内"})
            continue
        (dirs if it["type"] == "dir" else files).append(it["path"])
    return files, dirs, skipped


PROTECTED_EXTS = {".conf", ".cfg", ".ini", ".db", ".sqlite", ".json", ".xml", ".prop", ".so", ".apk"}
PROTECTED_NAMES = {"lost+found", "loc_config"}


def _is_protected_name(name):
    if name in PROTECTED_NAMES:
        return True
    ext = os.path.splitext(name)[1].lower()
    return ext in PROTECTED_EXTS


def execute_delete(payload):
    mode = payload.get("mode", "selected")   # history | clear | selected
    roots, root_errors = validate_roots(payload.get("roots", []))
    if not roots:
        return {"ok": False, "error": "没有有效的日志根路径: " + "; ".join(root_errors),
                "events": []}
    items = payload.get("items", [])
    events = []
    truncated, trunc_skipped = [], []
    files, dirs, skipped = [], [], []
    cleanup_dirs = []  # 仅在 selected 模式下按深度倒序尝试 rmdir 的空目录

    if mode == "selected":
        raw_files, raw_dirs, skipped = validate_items(items, roots)
        # 始终保护配置的日志根目录本身
        filtered_dirs = []
        for d in raw_dirs:
            if d in roots:
                skipped.append({"path": d, "reason": "默认保留配置的日志根目录"})
            else:
                filtered_dirs.append(d)
        raw_dirs = filtered_dirs
        if not raw_files and not raw_dirs:
            return {"ok": False, "error": "没有可安全删除的对象", "events": events,
                    "skipped": skipped}

        # 逐项校验内部文件：保护符号链接、正在写入、时间未知、配置文件
        scans_by_root = {}
        for r in roots:
            scans_by_root[r] = scan_path(r, recursive=True)

        entry_map = {}
        for r, sc in scans_by_root.items():
            if not sc.get("ok"):
                continue
            for dpath, entries in sc.get("dirs", {}).items():
                for e in entries:
                    entry_map[dpath.rstrip("/") + "/" + e["name"]] = e

        def _check_and_add_file(fpath):
            e = entry_map.get(fpath)
            if e is None:
                skipped.append({"path": fpath, "reason": "未在最新扫描结果中确认，跳过删除"})
                return
            if e.get("type") == "link":
                skipped.append({"path": fpath, "reason": "符号链接，默认保护"})
                return
            if e.get("recent"):
                skipped.append({"path": fpath, "reason": "疑似正在写入，默认保护"})
                return
            if _is_protected_name(e.get("name", "")):
                skipped.append({"path": fpath, "reason": "配置文件或关键文件，默认保护"})
                return
            files.append(fpath)

        for fp in raw_files:
            _check_and_add_file(fp)

        for dp in raw_dirs:
            de = entry_map.get(dp)
            if de and de.get("type") == "link":
                skipped.append({"path": dp, "reason": "符号链接目录，默认保护"})
                continue
            if os.path.basename(dp) in PROTECTED_NAMES:
                skipped.append({"path": dp, "reason": "关键业务或配置目录，默认保护"})
                continue
            # 收集该目录及其所有已扫描子目录下的文件，逐一校验（仅删文件，保留文件夹）
            for r, sc in scans_by_root.items():
                if not sc.get("ok"):
                    continue
                for dpath, entries in sc.get("dirs", {}).items():
                    if dpath == dp or dpath.startswith(dp + "/"):
                        if dpath != dp and os.path.basename(dpath) in PROTECTED_NAMES:
                            skipped.append({"path": dpath, "reason": "关键业务或配置目录，默认保护"})
                            continue
                        for e in entries:
                            full = dpath.rstrip("/") + "/" + e["name"]
                            if e.get("type") != "dir":
                                _check_and_add_file(full)

        # 去重（只删除文件，保留全部目录结构）
        files = list(dict.fromkeys(files))
        trunc_skipped = skipped
        if not files:
            return {"ok": False, "error": "所选内容均受安全策略保护或无文件可删，未执行删除",
                    "events": events, "skipped": skipped}

    # df 前置（释放空间校验）
    code, df_before, _ = run_adb(["shell", f"df -B1 {_q(roots[0])}"], timeout=20)

    if mode == "history":
        # 删除已停止写入的历史文件，保留目录结构；跳过疑似正在写入的文件
        add_log_paths = []
        for r in roots:
            scan = scan_path(r, recursive=True)
            if not scan.get("exists"):
                events.append({"message": f"路径不存在，跳过: {r}", "level": "warn"})
                continue
            for dpath, entries in scan["dirs"].items():
                for e in entries:
                    if e["type"] != "file":
                        continue
                    full = dpath + "/" + e["name"]
                    if e.get("recent"):
                        ext = os.path.splitext(e["name"])[1].lower()
                        if ext in SAFE_TRUNCATE_EXTS:
                            truncated.append(full)
                        else:
                            trunc_skipped.append({"path": full,
                                "reason": "疑似正在写入且格式未知，跳过截断"})
                        continue
                    add_log_paths.append(full)
        files, skipped_files = [], []
        seen = set()
        for fp in add_log_paths:
            if fp in seen: continue
            seen.add(fp)
            files.append(fp)
        del add_log_paths
        events.append({"message": f"待删除历史文件 {len(files)} 个，"
                       f"跳过疑似写入 {len(trunc_skipped)} 个，待截断 {len(truncated)} 个",
                       "level": "info"})
    elif mode == "clear":
        for r in roots:
            scan = scan_path(r, recursive=False)
            entries = scan.get("dirs", {}).get(r, [])
            for e in entries:
                full = r.rstrip("/") + "/" + e["name"]
                (dirs if e["type"] == "dir" else files).append(full)
        events.append({"message": f"清空目录内容模式: {len(roots)} 个根目录", "level": "info"})
    else:
        events.append({"message": f"指定清理模式（保留目录）: 待删文件 {len(files)} 个, "
                       f"保护跳过 {len(skipped)} 项",
                       "level": "info"})

    if not files and not dirs and not cleanup_dirs and not truncated:
        return {"ok": False, "error": "没有可删除的对象", "events": events,
                "skipped": trunc_skipped}

    # 批量执行（单条 adb shell 内拼接，减少往返）
    ok_n = fail_n = 0
    def batch_run(cmdline, label):
        nonlocal ok_n, fail_n
        c, o, e = run_adb(["shell", cmdline], timeout=120)
        if c == 0:
            ok_n += 1
        else:
            fail_n += 1
            events.append({"message": f"{label} 部分失败: {e or o}", "level": "warn"})
    CHUNK = 40
    for i in range(0, len(files), CHUNK):
        batch_run("rm -f " + " ".join(_q(x) for x in files[i:i + CHUNK]), "删除文件")
    for i in range(0, len(dirs), CHUNK):
        batch_run("rm -rf " + " ".join(_q(x) for x in dirs[i:i + CHUNK]), "删除目录")
    for i in range(0, len(cleanup_dirs), CHUNK):
        # 仅移除变空的目录，保留含受保护文件的目录
        run_adb(["shell", "rmdir " + " ".join(_q(x) for x in cleanup_dirs[i:i + CHUNK]) + " 2>/dev/null; true"], timeout=60)
    for i in range(0, len(truncated), CHUNK):
        batch_run("truncate -s 0 " + " ".join(_q(x) for x in truncated[i:i + CHUNK]),
                  "截断写入中文件")

    # 截断后的文件仍保留，计为跳过-已处理
    trunc_kept = [{"path": x, "reason": "正在写入，已原地清空内容"} for x in truncated]

    # df 后置与删除后验证
    code, df_after, _ = run_adb(["shell", f"df -B1 {_q(roots[0])}"], timeout=20)
    freed = None
    try:
        def df_total(line_text):
            for ln in line_text.splitlines():
                if ln.startswith("/"):
                    return int(ln.split()[3])   # available
            return None
        b, a = df_total(df_before), df_total(df_after)
        if b is not None and a is not None:
            freed = a - b
    except Exception:
        pass

    verify = []
    for r in roots[:8]:
        scan = scan_path(r, recursive=False)
        exists = bool(scan.get("dirs", {}).get(r) is not None or
                      scan.get("exists"))
        verify.append({"path": r, "exists": exists})

    events.append({"message": f"删除完成: 文件 {len(files)} 个, 目录 {len(dirs)} 个, "
                   f"截断 {len(truncated)} 个" + (f", 释放约 {freed/1048576:.1f} MB"
                   if freed is not None else ""), "level": "ok"})
    return {
        "ok": True,
        "events": events,
        "summary": {"files": len(files), "dirs": len(dirs),
                    "truncated": len(truncated), "freed_bytes": freed},
        "verify": verify,
        "skipped": trunc_skipped,
        "trunc_kept": trunc_kept,
        "root_errors": root_errors,
    }


if __name__ == "__main__":
    is_app = getattr(sys, "frozen", False) or ("--open" in sys.argv)
    try:
        server = ThreadingHTTPServer((HOST, PORT), PreviewHandler)
        actual_port = PORT
    except OSError:
        if not is_app:
            raise
        server = ThreadingHTTPServer((HOST, 0), PreviewHandler)
        actual_port = server.server_address[1]
    url = f"http://{HOST}:{actual_port}/preview.html"
    if sys.stdout:
        print(f"本地预览: {url}")
        print("按 Ctrl+C 停止服务")
    if is_app:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
