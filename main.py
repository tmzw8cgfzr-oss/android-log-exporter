#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Android 日志导出工具 — Android Log Exporter
"""


import json
import os
import queue
import subprocess
import threading
from datetime import datetime
from tkinter import *
from tkinter import filedialog, messagebox
import pty
import time

CONFIG_PATH = os.path.expanduser("~/.road_testing_tool_config.json")

if os.name == "nt":
    _SI = subprocess.STARTUPINFO()
    _SI.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    _SI.wShowWindow = subprocess.SW_HIDE
else:
    _SI = None


def _run_adb(args, **kw):
    return subprocess.run(args, startupinfo=_SI, **kw)


DEFAULT_KEYS = {"example_log_a", "example_log_b", "example_log_c", "example_log_d"}

DEFAULT_LOG_TYPES = [
    {"key": "example_log_a",     "label": "示例日志 A",
     "device_path": "/example/device/logs/log_a",
     "pull_type": "directory"},
    {"key": "example_log_b",     "label": "示例日志 B",
     "device_path": "/example/device/logs/log_b",
     "pull_type": "tar"},
    {"key": "example_log_c",     "label": "示例日志 C",
     "device_path": "/example/device/logs/log_c",
     "pull_type": "tar"},
    {"key": "example_log_d",     "label": "示例日志 D",
     "device_path": "/example/device/logs/log_d",
     "pull_type": "tar"},
]
DEFAULT_LABELS = {item["key"]: item["label"] for item in DEFAULT_LOG_TYPES}

_custom_seq = 0


def _new_custom_key():
    global _custom_seq
    _custom_seq += 1
    return f"custom_{_custom_seq}"


def _copy_defaults(paths=True):
    """返回 4 个默认日志类型的副本。"""
    return [
        {
            "key": d["key"],
            "label": d["label"],
            "device_path": d["device_path"] if paths else "",
            "pull_type": d["pull_type"],
            "enabled": False,
        }
        for d in DEFAULT_LOG_TYPES
    ]


def _copy_new_project_defaults():
    """新项目只提供两个示例日志类型，设备路径留空。"""
    keys = {"example_log_a", "example_log_c"}
    return [
        {
            "key": d["key"],
            "label": d["label"],
            "device_path": "",
            "pull_type": d["pull_type"],
            "enabled": False,
        }
        for d in DEFAULT_LOG_TYPES
        if d["key"] in keys
    ]


def _pty_write(fd, text):
    """向 pty fd 写入文本。"""
    try:
        os.write(fd, text.encode())
    except OSError:
        pass


def _pty_read_all(fd, timeout=0.1):
    """非阻塞读取 pty fd 剩余数据。"""
    import select
    ready, _, _ = select.select([fd], [], [], timeout)
    if ready:
        try:
            return os.read(fd, 4096).decode(errors="replace")
        except OSError:
            return ""
    return ""


def _pty_expect(fd, keywords, timeout=5):
    """读取 pty 输出直到出现任一 keyword 或超时。"""
    import select
    deadline = time.time() + timeout
    buf = ""
    while time.time() < deadline:
        chunk = _pty_read_all(fd, timeout=min(0.5, deadline - time.time()))
        if not chunk:
            if time.time() >= deadline - 0.1:
                break
            continue
        buf += chunk
        for kw in keywords:
            if kw in buf:
                return True
        time.sleep(0.1)
    return False


class SectionFrame(Frame):
    def __init__(self, parent, title="", **kw):
        super().__init__(parent, **kw)
        Label(self, text=title, anchor="w",
              font=("", 10, "bold")).pack(fill="x", padx=5, pady=(5, 0))
        self.body = Frame(self, bd=1, relief="solid", padx=5, pady=5)
        self.body.pack(fill="both", expand=True, padx=5, pady=(2, 5))


class OptionMenuFix(Menubutton):
    """简化版下拉框，避免 OptionMenu 的 trace 回调问题。"""

    def __init__(self, master, variable, values, command=None, **kw):
        super().__init__(master, textvariable=variable, indicatoron=True,
                         **kw)
        self._var = variable
        self._command = command
        self._menu = Menu(self, tearoff=0)
        self["menu"] = self._menu
        self._values = []
        if values:
            for v in values:
                self.add(v)

    def add(self, value):
        self._values.append(value)
        self._menu.add_command(
            label=value,
            command=lambda v=value: self._select(v),
        )

    def remove(self, value):
        if value in self._values:
            idx = self._values.index(value)
            self._menu.delete(idx)
            self._values.remove(value)

    def clear(self):
        self._menu.delete(0, "end")
        self._values.clear()

    def _select(self, value):
        if self._command:
            self._command(value)
        else:
            self._var.set(value)


class RoadLogTool:
    def __init__(self, root: Tk):
        self.root = root
        self.root.title("Android 日志导出工具")
        self.root.geometry("860x680")
        self.root.minsize(700, 550)

        self._msg_queue: queue.Queue = queue.Queue()
        self._export_in_progress = False
        self._schedule_active = False
        self._schedule_timer: None = None
        self._adb_available = False
        self._device_connected = False

        # 数据模型
        # self._projects: { name: [ {key, label, device_path, pull_type, enabled?}, ... ] }
        self._projects = {}
        self._current_project = StringVar(value="")

        # UI 变量（仅指向当前项目）
        self._log_vars = {}
        self._log_path_vars = {}
        self._clear_vars = {}
        self._delete_vars = {}
        self._log_type_rows = []
        self._selection_mode = ""
        self._clear_logs_btn = None
        self._delete_log_btn = None
        self._undo_delete_btn = None
        self._pending_delete = None
        self._delete_undo_after = None
        self._clear_confirm_btn = None
        self._delete_confirm_btn = None

        self._save_path = StringVar()
        self._interval_var = StringVar(value="30")

        self._build_ui()
        self._load_config()
        self._check_environment()
        self._process_queue()

    # ═══════════════════════════════════════════════════════
    #  UI
    # ═══════════════════════════════════════════════════════

    def _build_ui(self):
        # ── 设备状态 ──
        sf = SectionFrame(self.root, title="设备状态")
        sf.pack(fill="x", padx=10, pady=(10, 0))
        self._adb_label = Label(sf.body, text="adb: 检测中…", width=20, anchor="w")
        self._adb_label.pack(side="left", padx=5)
        self._dev_label = Label(sf.body, text="设备: 检测中…", width=20, anchor="w")
        self._dev_label.pack(side="left", padx=5)
        Button(sf.body, text="刷新",
               command=self._refresh_device_status).pack(side="right", padx=2)
        Button(sf.body, text="重置", fg="red",
               command=self._reset_config).pack(side="right", padx=2)

        # ── 日志类型选择 ──
        self._log_section = SectionFrame(self.root, title="日志类型选择")
        self._log_section.pack(fill="x", padx=10, pady=5)

        # 项目行
        proj_row = Frame(self._log_section.body)
        proj_row.pack(fill="x", padx=3, pady=(0, 3))
        Label(proj_row, text="当前项目:").pack(side="left", padx=(0, 5))
        self._project_combo = OptionMenuFix(
            proj_row, self._current_project, [],
            command=self._on_project_switch,
            width=18, relief="sunken", bd=1,
        )
        self._project_combo.pack(side="left", padx=(0, 5))
        Button(proj_row, text="添加项目",
               command=self._add_project).pack(side="left", padx=2)
        Button(proj_row, text="重命名",
               command=self._rename_project).pack(side="left", padx=2)
        clear_actions = Frame(proj_row, width=122, height=32)
        clear_actions.pack(side="left", padx=2)
        clear_actions.pack_propagate(False)
        self._clear_logs_btn = Button(
            clear_actions, text="清空目录日志", command=self._clear_logs,
            state="normal")
        self._clear_logs_btn.pack(side="left", fill="both", expand=True, padx=(0, 2))
        self._clear_confirm_btn = Button(
            clear_actions, text="清空", command=self._confirm_clear_logs,
            disabledforeground="#888888")

        # 日志类型容器（动态重建）
        types_area = Frame(self._log_section.body)
        types_area.pack(fill="x", padx=3)
        self._log_type_container = Frame(types_area)
        self._log_type_container.pack(fill="x", expand=True)

        type_buttons = Frame(self._log_section.body)
        type_buttons.pack(anchor="w", padx=3, pady=(5, 0))
        Button(type_buttons, text="+ 添加日志类型",
               command=self._add_log_type).pack(side="left", padx=(0, 8))
        delete_actions = Frame(type_buttons, width=122, height=32)
        delete_actions.pack(side="left")
        delete_actions.pack_propagate(False)
        self._delete_log_btn = Button(
            delete_actions, text="删除日志类型", command=self._delete_log_types,
            state="normal")
        self._delete_log_btn.pack(side="left", fill="both", expand=True, padx=(0, 2))
        self._delete_confirm_btn = Button(
            delete_actions, text="删除", command=self._confirm_delete_log_types,
            disabledforeground="#888888")
        self._undo_delete_btn = Button(
            type_buttons, text="撤销删除 (5s)", command=self._undo_last_delete)

        # ── 本地保存路径 ──
        pf = SectionFrame(self.root, title="本地保存路径")
        pf.pack(fill="x", padx=10, pady=5)
        pr = Frame(pf.body)
        pr.pack(fill="x", padx=5, pady=2)
        Entry(pr, textvariable=self._save_path).pack(
            side="left", fill="x", expand=True, padx=(0, 5))
        Button(pr, text="浏览…", command=self._browse_path).pack(side="right")

        # ── 定时 + 操作 ──
        af = SectionFrame(self.root, title="定时导出设置")
        af.pack(fill="x", padx=10, pady=5)
        ar = Frame(af.body)
        ar.pack(fill="x", padx=5, pady=2)
        Label(ar, text="导出间隔:").pack(side="left", padx=(0, 5))
        self._interval_spin = Spinbox(
            ar, from_=5, to=120, increment=5,
            textvariable=self._interval_var, width=6)
        self._interval_spin.pack(side="left", padx=(0, 5))
        Label(ar, text="分钟").pack(side="left", padx=(0, 15))
        self._schedule_btn = Button(ar, text="开始定时",
                                    command=self._toggle_schedule)
        self._schedule_btn.pack(side="left", padx=5)
        self._export_btn = Button(
            ar, text="立即导出", command=self._manual_export,
            bg="#4CAF50", fg="white", padx=10)
        self._export_btn.pack(side="left", padx=5)

        # ── 运行日志 ──
        of = SectionFrame(self.root, title="运行日志")
        of.pack(fill="both", expand=True, padx=10, pady=(5, 10))
        tf = Frame(of.body)
        tf.pack(fill="both", expand=True)
        self._log_text = Text(tf, state="disabled", wrap="word",
                              font=("Consolas", 10))
        self._log_text.pack(side="left", fill="both", expand=True)
        sc = Scrollbar(tf, command=self._log_text.yview)
        sc.pack(side="right", fill="y")
        self._log_text.config(yscrollcommand=sc.set)

    # ═══════════════════════════════════════════════════════
    #  项目管理
    # ═══════════════════════════════════════════════════════

    def _sync_ui_to_projects(self):
        """把界面上路径和勾选状态写回 self._projects（切换/导出前调用）。"""
        proj = self._current_project.get()
        if proj not in self._projects:
            return
        types = self._projects[proj]
        for lt in types:
            k = lt["key"]
            if k in self._log_path_vars:
                lt["device_path"] = self._log_path_vars[k].get()
            if k in self._log_vars:
                lt["enabled"] = self._log_vars[k].get()

    def _render_log_types(self):
        """清空并重新绘制当前项目的日志类型列表。"""
        for w in self._log_type_rows:
            w.destroy()
        self._log_type_rows.clear()
        self._log_vars.clear()
        self._log_path_vars.clear()
        self._clear_vars.clear()
        self._delete_vars.clear()

        proj = self._current_project.get()
        types = self._projects.get(proj, [])
        for lt in types:
            row = Frame(self._log_type_container)
            row.pack(fill="x", padx=2, pady=1)

            var = BooleanVar(value=lt.get("enabled", False))
            self._log_vars[lt["key"]] = var
            cb = Checkbutton(row, text=lt["label"], variable=var)
            cb.pack(side="left", padx=(0, 5))

            pv = StringVar(value=lt.get("device_path", ""))
            self._log_path_vars[lt["key"]] = pv
            Entry(row, textvariable=pv).pack(side="left", fill="x", expand=True)

            if self._selection_mode == "delete":
                delete_var = BooleanVar(value=False)
                self._delete_vars[lt["key"]] = delete_var
                Checkbutton(
                    row, text="", variable=delete_var,
                    command=self._update_action_buttons,
                ).pack(side="right", padx=(4, 0))
            elif self._selection_mode == "clear":
                clear_var = BooleanVar(value=False)
                self._clear_vars[lt["key"]] = clear_var
                Checkbutton(
                    row, text="", variable=clear_var,
                    command=self._update_action_buttons,
                ).pack(side="right", padx=(4, 0))

            self._log_type_rows.append(row)

        self._update_action_buttons()

    def _update_action_buttons(self):
        """按当前操作模式和行尾选择框更新按钮状态。"""
        clear_selected = any(var.get() for var in self._clear_vars.values())
        delete_selected = any(var.get() for var in self._delete_vars.values())
        if self._clear_logs_btn is not None:
            self._clear_logs_btn.config(
                text="取消" if self._selection_mode == "clear" else "清空目录日志",
                state="normal")
        if self._clear_confirm_btn is not None:
            self._clear_confirm_btn.config(
                state="normal" if clear_selected else "disabled")
            if self._selection_mode == "clear":
                if not self._clear_confirm_btn.winfo_ismapped():
                    self._clear_confirm_btn.pack(
                        side="left", fill="both", expand=True, padx=(2, 0))
            else:
                self._clear_confirm_btn.pack_forget()
        if self._delete_log_btn is not None:
            self._delete_log_btn.config(
                text="取消" if self._selection_mode == "delete" else "删除日志类型",
                state="normal")
        if self._delete_confirm_btn is not None:
            self._delete_confirm_btn.config(
                state="normal" if delete_selected else "disabled")
            if self._selection_mode == "delete":
                if not self._delete_confirm_btn.winfo_ismapped():
                    self._delete_confirm_btn.pack(
                        side="left", fill="both", expand=True, padx=(2, 0))
            else:
                self._delete_confirm_btn.pack_forget()

    def _refresh_project_menu(self):
        self._project_combo.clear()
        for p in self._projects:
            self._project_combo.add(p)

    def _on_project_switch(self, value):
        """切换项目：同步旧项目路径 → 切换变量 → 渲染新项目 → 保存配置。"""
        self._sync_ui_to_projects()
        self._current_project.set(value)
        self._selection_mode = ""
        self._render_log_types()
        self._save_config()

    def _add_project(self):
        dlg = ProjectDialog(self.root, title="添加项目")
        if not dlg.result:
            return
        name = dlg.result.strip()
        if not name:
            return
        if name in self._projects:
            messagebox.showwarning("重复", f"项目「{name}」已存在")
            return

        # 新项目：只创建两个示例日志类型，路径为空
        self._projects[name] = _copy_new_project_defaults()
        self._selection_mode = ""
        self._refresh_project_menu()
        self._current_project.set(name)
        self._render_log_types()
        self._save_config()

    def _rename_project(self):
        old = self._current_project.get()
        if not old:
            messagebox.showinfo("提示", "请先选择项目")
            return
        dlg = ProjectDialog(self.root, title="重命名项目", initial=old)
        if not dlg.result:
            return
        name = dlg.result.strip()
        if not name or name == old:
            return
        if name in self._projects:
            messagebox.showwarning("重复", f"项目「{name}」已存在")
            return

        self._projects[name] = self._projects.pop(old)
        self._selection_mode = ""
        self._refresh_project_menu()
        self._current_project.set(name)
        self._render_log_types()
        self._save_config()

    # ═══════════════════════════════════════════════════════
    #  日志类型管理
    # ═══════════════════════════════════════════════════════

    def _add_log_type(self):
        dlg = LogTypeDialog(self.root)
        if dlg.result is None:
            return
        name, path = dlg.result
        proj = self._current_project.get()
        if not proj or proj not in self._projects:
            return
        key = _new_custom_key()
        self._projects[proj].append({
            "key": key, "label": name, "device_path": path,
            "pull_type": "tar", "enabled": False,
        })
        self._selection_mode = ""
        self._render_log_types()
        self._save_config()

    def _delete_log_types(self):
        """进入或退出删除日志类型选择模式。"""
        if self._selection_mode == "delete":
            self._selection_mode = ""
            self._render_log_types()
            self._append_log("已取消删除日志类型选择")
            return
        self._selection_mode = "delete"
        self._render_log_types()
        self._append_log("已进入删除日志类型选择模式")

    def _confirm_delete_log_types(self):
        """删除删除模式下勾选的日志类型。"""
        proj = self._current_project.get()
        types = self._projects.get(proj, [])
        selected = {
            key for key, var in self._delete_vars.items() if var.get()
        }
        if not selected:
            return
        deleted = [
            {"type": lt, "index": index}
            for index, lt in enumerate(types)
            if lt["key"] in selected
        ]
        labels = "、".join(
            lt["label"] for lt in types if lt["key"] in selected
        )
        self._projects[proj] = [
            lt for lt in self._projects[proj] if lt["key"] not in selected
        ]
        self._selection_mode = ""
        self._render_log_types()
        self._save_config()
        self._append_log(f"已删除 {len(selected)} 个日志类型: {labels}")
        self._show_delete_undo(proj, deleted, labels)

    def _show_delete_undo(self, project, deleted, labels):
        self._cancel_delete_undo()
        self._pending_delete = {
            "project": project,
            "deleted": deleted,
        }
        self._undo_delete_btn.config(
            text="撤销删除 (5s)",
            state="normal",
        )
        self._undo_delete_btn.pack(side="left", padx=(8, 0))
        self._delete_undo_after = self.root.after(
            1000, lambda: self._tick_delete_undo(4))

    def _tick_delete_undo(self, remaining):
        if self._pending_delete is None:
            return
        if remaining <= 0:
            self._cancel_delete_undo()
            return
        self._undo_delete_btn.config(text=f"撤销删除 ({remaining}s)")
        self._delete_undo_after = self.root.after(
            1000, lambda: self._tick_delete_undo(remaining - 1))

    def _cancel_delete_undo(self):
        if self._delete_undo_after is not None:
            try:
                self.root.after_cancel(self._delete_undo_after)
            except TclError:
                pass
            self._delete_undo_after = None
        self._pending_delete = None
        if self._undo_delete_btn is not None:
            self._undo_delete_btn.pack_forget()

    def _undo_last_delete(self):
        pending = self._pending_delete
        if pending is None:
            return
        self._cancel_delete_undo()
        project = self._projects.get(pending["project"])
        if project is None:
            return
        existing_keys = {lt["key"] for lt in project}
        for item in sorted(pending["deleted"], key=lambda value: value["index"]):
            lt = item["type"]
            if lt["key"] in existing_keys:
                continue
            project.insert(min(item["index"], len(project)), lt)
            existing_keys.add(lt["key"])
        if pending["project"] == self._current_project.get():
            self._selection_mode = ""
            self._render_log_types()
        self._save_config()
        self._append_log(
            "已撤销删除: " + "、".join(
                item["type"]["label"] for item in pending["deleted"]
            )
        )

    def _clear_logs(self):
        """进入或退出清空目录日志选择模式。

        设备目录下的内容属于批量删除范围，按项目安全规则不自动执行删除命令；
        这里记录明确选择并提示用户在设备侧清理。
        """
        if self._selection_mode == "clear":
            self._selection_mode = ""
            self._render_log_types()
            self._append_log("已取消清空目录日志选择")
            return
        self._selection_mode = "clear"
        self._render_log_types()
        self._append_log("已进入清空目录日志选择模式")

    def _confirm_clear_logs(self):
        """处理清空模式下勾选的日志类型。"""
        proj = self._current_project.get()
        types = self._projects.get(proj, [])
        selected = {
            key for key, var in self._clear_vars.items() if var.get()
        }
        if not selected:
            return
        selected_types = [lt for lt in types if lt["key"] in selected]
        missing_paths = [lt["label"] for lt in selected_types
                         if not lt.get("device_path", "").strip()]
        if missing_paths:
            messagebox.showwarning(
                "设备路径未设置",
                "请先填写以下日志的设备路径：\n" + "\n".join(missing_paths),
            )
            return
        if not self._adb_available:
            messagebox.showerror("adb 未找到", "请先安装 adb 并加入 PATH")
            return
        if not self._device_connected:
            messagebox.showerror("设备未连接", "请先连接 Android 设备")
            return
        selected = selected_types
        labels = "、".join(lt["label"] for lt in selected)
        self._append_log("已选择清空目录日志: " + labels)
        self._append_log(
            "设备目录批量清空未自动执行，请在设备侧手动清理: "
            + "、".join(lt["device_path"] for lt in selected)
        )
        self._selection_mode = ""
        self._render_log_types()

    def _del_log_type(self, key):
        proj = self._current_project.get()
        if not proj or proj not in self._projects:
            return
        self._projects[proj] = [
            lt for lt in self._projects[proj] if lt["key"] != key
        ]
        self._render_log_types()
        self._save_config()

    # ═══════════════════════════════════════════════════════
    #  日志
    # ═══════════════════════════════════════════════════════

    def _enqueue_log(self, msg):
        self._msg_queue.put(("log", msg))

    def _append_log(self, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        self._log_text.config(state="normal")
        self._log_text.insert("end", f"[{ts}] {msg}\n")
        self._log_text.see("end")
        self._log_text.config(state="disabled")
        self.root.update_idletasks()

    def _process_queue(self):
        try:
            while True:
                typ, data = self._msg_queue.get_nowait()
                if typ == "log":
                    self._append_log(data)
                elif typ == "export_finished":
                    self._export_in_progress = False
                    self._export_btn.config(state="normal")
                    self._append_log("导出完成")
                    if data.get("tar_files"):
                        self._ask_cleanup(data["tar_files"])
                elif typ == "export_error":
                    self._export_in_progress = False
                    self._export_btn.config(state="normal")
                    self._append_log(f"导出失败: {data}")
        except queue.Empty:
            pass
        self.root.after(100, self._process_queue)

    # ═══════════════════════════════════════════════════════
    #  设备
    # ═══════════════════════════════════════════════════════

    def _check_environment(self):
        try:
            r = _run_adb(["adb", "version"],
                         capture_output=True, text=True, timeout=5)
            self._adb_available = r.returncode == 0
        except (FileNotFoundError, subprocess.TimeoutExpired):
            self._adb_available = False
        self._device_connected = (
            self._check_device() if self._adb_available else False
        )
        self._refresh_status_labels()

    def _check_device(self):
        try:
            r = _run_adb(["adb", "devices"],
                         capture_output=True, text=True, timeout=5)
            for line in r.stdout.strip().split("\n")[1:]:
                if line.strip().endswith("device"):
                    return True
            return False
        except Exception:
            return False

    def _refresh_status_labels(self):
        def c(ok):
            return "green" if ok else "red"
        self._adb_label.config(
            text=f"adb: {'✓ 可用' if self._adb_available else '✗ 未找到'}",
            fg=c(self._adb_available))
        self._dev_label.config(
            text=f"设备: {'✓ 已连接' if self._device_connected else '✗ 未连接'}",
            fg=c(self._device_connected))

    def _refresh_device_status(self):
        self._check_environment()
        if self._schedule_active and not self._device_connected:
            self._stop_schedule(reason="设备已断开")
        self._append_log("设备状态已刷新")

    def _reset_config(self):
        """删除配置文件，重置为初始状态。"""
        if not messagebox.askyesno("确认重置", "确定要重置所有配置吗？\n项目数据和路径设置将被清除。"):
            return
        if os.path.exists(CONFIG_PATH):
            try:
                os.remove(CONFIG_PATH)
            except Exception as e:
                self._append_log(f"删除配置文件失败: {e}")
                return
        self._projects = {"Example Project": _copy_defaults(paths=True)}
        self._refresh_project_menu()
        self._current_project.set("Example Project")
        self._selection_mode = ""
        self._cancel_delete_undo()
        self._save_path.set("")
        self._interval_var.set("30")
        self._render_log_types()
        self._append_log("配置已重置为默认状态")

    # ═══════════════════════════════════════════════════════
    #  路径 / 配置
    # ═══════════════════════════════════════════════════════

    def _browse_path(self):
        p = filedialog.askdirectory(title="选择日志保存目录")
        if p:
            self._save_path.set(p)
            self._save_config()

    def _save_config(self):
        try:
            # 先把当前界面的值同步到 _projects
            self._sync_ui_to_projects()

            # 同时更新 enabled 状态
            proj = self._current_project.get()
            if proj in self._projects:
                for lt in self._projects[proj]:
                    k = lt["key"]
                    if k in self._log_vars:
                        lt["enabled"] = self._log_vars[k].get()

            cfg = {
                "projects": self._projects,
                "current_project": self._current_project.get(),
                "save_path": self._save_path.get(),
                "interval": self._interval_var.get(),
                "selection_defaults_v2": True,
            }
            with open(CONFIG_PATH, "w") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _load_config(self):
        try:
            with open(CONFIG_PATH) as f:
                cfg = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            cfg = {}

        raw = cfg.get("projects")
        reset_enabled_defaults = cfg.get("selection_defaults_v2") is not True
        if raw and isinstance(raw, dict):
            self._projects = {}
            for pname, pts in raw.items():
                self._projects[pname] = [
                    {
                        "key": lt["key"],
                        "label": DEFAULT_LABELS.get(lt["key"], lt["label"]),
                        "device_path": lt.get("device_path", ""),
                        "pull_type": lt.get("pull_type", "tar"),
                        "enabled": (False if reset_enabled_defaults
                                    else lt.get("enabled", False)),
                    }
                    for lt in pts
                ]
        else:
            # 首次运行：示例项目带示例路径
            self._projects = {"Example Project": _copy_defaults(paths=True)}

        self._refresh_project_menu()
        cur = cfg.get("current_project", "Example Project")
        if cur not in self._projects:
            cur = next(iter(self._projects), "Example Project")
        self._current_project.set(cur)
        self._render_log_types()

        if reset_enabled_defaults:
            self._save_config()

        if cfg.get("save_path"):
            self._save_path.set(cfg["save_path"])
        if cfg.get("interval"):
            self._interval_var.set(cfg["interval"])
    # ═══════════════════════════════════════════════════════
    #  定时
    # ═══════════════════════════════════════════════════════

    def _toggle_schedule(self):
        if self._schedule_active:
            self._stop_schedule(reason="用户手动停止")
        else:
            self._start_schedule()

    def _start_schedule(self):
        if not self._device_connected:
            messagebox.showwarning("设备未连接", "请先连接 Android 设备")
            return
        if not self._save_path.get().strip():
            messagebox.showwarning("路径未设置", "请先选择本地保存路径")
            return
        self._schedule_active = True
        self._schedule_btn.config(text="停止定时")
        self._append_log(f"定时导出已启动，间隔: {self._interval_var.get()} 分钟")
        self._schedule_next()

    def _stop_schedule(self, reason=""):
        self._schedule_active = False
        self._schedule_btn.config(text="开始定时")
        if self._schedule_timer:
            self._schedule_timer.cancel()
            self._schedule_timer = None
        self._append_log("定时导出已停止" + (f"（{reason}）" if reason else ""))

    def _schedule_next(self):
        if not self._schedule_active:
            return
        mins = int(self._interval_var.get())
        self._schedule_timer = threading.Timer(
            mins * 60, self._scheduled_export)
        self._schedule_timer.daemon = True
        self._schedule_timer.start()

    def _scheduled_export(self):
        if not self._schedule_active:
            return
        self._manual_export(is_scheduled=True)

    # ═══════════════════════════════════════════════════════
    #  导出
    # ═══════════════════════════════════════════════════════

    def _get_log_types_for_export(self):
        """返回当前项目启用的日志类型列表（数据已预同步）。"""
        proj = self._current_project.get()
        types = self._projects.get(proj, [])
        result = []
        for lt in types:
            if not lt.get("enabled", False):
                continue
            entry = {
                "key": lt["key"],
                "label": lt["label"],
                "device_path": lt["device_path"],
                "pull_type": lt["pull_type"],
            }
            result.append(entry)
        return result

    def _manual_export(self, is_scheduled=False):
        if self._export_in_progress:
            self._enqueue_log("导出正在进行中，请等待…")
            return
        if not self._adb_available:
            messagebox.showerror("adb 未找到", "请先安装 adb 并加入 PATH")
            return
        if not self._device_connected:
            messagebox.showerror("设备未连接", "请先连接 Android 设备")
            return
        path = self._save_path.get().strip()
        if not path:
            messagebox.showerror("路径未设置", "请先选择本地保存路径")
            return
        if not os.path.exists(path):
            try:
                os.makedirs(path)
            except Exception as e:
                messagebox.showerror("路径错误", f"无法创建目录: {e}")
                return

        # 同步界面数据
        self._sync_ui_to_projects()
        selected = self._get_log_types_for_export()
        if not selected:
            messagebox.showwarning("未选择日志", "请至少勾选一种日志类型")
            return
        missing_paths = [lt["label"] for lt in selected
                         if not lt["device_path"].strip()]
        if missing_paths:
            messagebox.showwarning(
                "设备路径未设置",
                "请先填写以下日志的设备路径：\n" + "\n".join(missing_paths),
            )
            return
        self._export_in_progress = True
        self._export_btn.config(state="disabled")

        t = threading.Thread(
            target=self._export_worker, args=(path, is_scheduled), daemon=True)
        t.start()

    def _export_worker_user(self, save_path, is_scheduled):
        """可选的设备认证导出流程，公开示例不内置地址或认证信息。"""
        telnet_host = os.environ.get("ADB_LOG_EXPORTER_TELNET_HOST")
        telnet_password = os.environ.get("ADB_LOG_EXPORTER_TELNET_PASSWORD")
        if not telnet_host or not telnet_password:
            self._enqueue_log("公开示例未配置设备认证导出流程")
            self._msg_queue.put(("export_error", "请在本地配置设备认证参数后再使用此导出模式"))
            self._msg_queue.put(("export_finished", {"tar_files": []}))
            return

        self._enqueue_log("User 模式: 正在建立 telnet 连接…")
        try:
            # 建立 pty 交互会话：adb shell → telnet → 登录
            fd = os.open(os.devnull, os.O_RDONLY)
            pid, fd_master = pty.fork()
            if pid == 0:
                os.close(fd_master)
                os.dup2(fd, 0)
                os.execvp("adb", ["adb", "shell"])
            else:
                os.close(fd)
                # Step 1: adb shell 进入设备
                time.sleep(0.5)
                _pty_write(fd_master, f"busybox telnet {telnet_host}\n")
                self._enqueue_log("  → adb shell: busybox telnet <configured host>")
                # Step 2: 等 3 秒 telnet 连接
                time.sleep(3)
                # Step 3: 输入设备认证信息
                _pty_write(fd_master, f"{telnet_password}\n")
                self._enqueue_log("  → 已发送设备认证信息")
                # Step 4: 等待登录成功
                time.sleep(2)
                ok = _pty_expect(fd_master, [">", "#", "$"], timeout=5)
                if not ok:
                    os.close(fd_master)
                    self._enqueue_log("  ✗ telnet 登录失败")
                    self._msg_queue.put(("export_error", "telnet 登录失败，请检查网络连接"))
                    self._msg_queue.put(("export_finished", {"tar_files": []}))
                    return
                self._enqueue_log("  ✓ telnet 登录成功")

                # Step 5: 在 telnet 会话中压缩所有日志到 sdcard
                timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
                export_dir = os.path.join(save_path, f"log_{timestamp}")
                os.makedirs(export_dir, exist_ok=True)
                self._enqueue_log(f"导出目录: {export_dir}")

                selected = self._get_log_types_for_export()
                if not selected:
                    self._enqueue_log("当前项目未启用任何日志类型，跳过导出")
                    os.close(fd_master)
                    self._msg_queue.put(("export_finished", {"tar_files": []}))
                    return

                # 第一阶段：在 telnet 中压缩所有日志到 sdcard
                tar_names_on_sdcard = []  # 记录 sdcard 上的 tar 文件名
                total = len(selected)
                ok_count = 0

                for i, lt in enumerate(selected, 1):
                    self._enqueue_log(f"[{i}/{total}] 正在压缩 {lt['label']}…")
                    tar_name = f"{lt['device_path'].rstrip('/').rsplit('/', 1)[-1]}_{timestamp}.tar"
                    dev_tar = f"/sdcard/{tar_name}"

                    shell_cmd = f"cd {lt['device_path']} && tar czf {dev_tar} . 2>/dev/null"
                    self._enqueue_log(f"  压缩: cd {lt['device_path']} && tar czf {dev_tar} .")
                    _pty_write(fd_master, f"{shell_cmd}\n")
                    time.sleep(2)
                    _pty_write(fd_master, "echo DONE\n")
                    time.sleep(1)
                    output = _pty_read_all(fd_master, 0.5)
                    if "DONE" not in output:
                        self._enqueue_log("  ✗ 压缩命令未返回")
                        continue

                    # 检查 tar 文件是否存在
                    _pty_write(fd_master, f"ls -l {dev_tar}\n")
                    time.sleep(1)
                    _pty_write(fd_master, "echo DONE\n")
                    time.sleep(1)
                    output = _pty_read_all(fd_master, 0.5)
                    if "No such file" in output or "cannot access" in output:
                        self._enqueue_log(f"  ✗ 压缩失败: {dev_tar} 未生成")
                        continue
                    self._enqueue_log(f"  ✓ 压缩完成: {lt['label']}")
                    tar_names_on_sdcard.append(dev_tar)
                    ok_count += 1

                # 退出 telnet，回到 adb shell
                _pty_write(fd_master, "exit\n")
                time.sleep(1)
                os.close(fd_master)
                self._enqueue_log(f"总进度: {ok_count}/{total} 个日志类型压缩成功")

                if not tar_names_on_sdcard:
                    self._enqueue_log("✗ 没有成功压缩的日志文件")
                    self._msg_queue.put(("export_finished", {"tar_files": []}))
                    return

                # 第二阶段：用 adb pull 拉取所有 tar 文件
                tar_files = []
                self._enqueue_log("正在从 sdcard 拉取压缩文件…")
                for dev_tar in tar_names_on_sdcard:
                    tar_name = dev_tar.split("/")[-1]
                    local_tar = os.path.join(export_dir, tar_name)
                    pull_cmd = ["adb", "pull", dev_tar, local_tar]
                    self._enqueue_log(f"  拉取: {' '.join(pull_cmd)}")
                    try:
                        r = _run_adb(pull_cmd, capture_output=True, text=True)
                        if r.returncode == 0:
                            self._enqueue_log(f"  ✓ {tar_name} -> {local_tar}")
                            tar_files.append(dev_tar)
                        else:
                            self._enqueue_log(f"  ✗ 拉取失败: {tar_name}")
                    except Exception as e:
                        self._enqueue_log(f"  ✗ 拉取异常: {e}")

                self._msg_queue.put(("export_finished", {"tar_files": tar_files}))

                if is_scheduled and self._schedule_active:
                    mins = int(self._interval_var.get())
                    self._enqueue_log(f"等待 {mins} 分钟后执行下一次定时导出…")
                    self._schedule_next()

        except Exception as e:
            self._msg_queue.put(("export_error", str(e)))


    def _export_worker(self, save_path, is_scheduled):
        try:
            selected = self._get_log_types_for_export()
            if not selected:
                self._enqueue_log("当前项目未启用任何日志类型，跳过导出")
                self._msg_queue.put(("export_finished", {"tar_files": []}))
                return

            timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
            export_dir = os.path.join(save_path, f"log_{timestamp}")
            os.makedirs(export_dir, exist_ok=True)
            self._enqueue_log(f"导出目录: {export_dir}")

            tar_files = []
            total = len(selected)
            ok = 0

            for i, lt in enumerate(selected, 1):
                self._enqueue_log(f"[{i}/{total}] 正在导出 {lt['label']}…")
                if lt["pull_type"] == "directory":
                    succ = self._export_directory(lt, export_dir, timestamp)
                else:
                    tf = self._export_tar(lt, export_dir, timestamp)
                    succ = tf is not None
                    if tf:
                        tar_files.append(tf)
                if succ:
                    ok += 1

            self._enqueue_log(f"总进度: {ok}/{total} 个日志类型成功")
            self._msg_queue.put(("export_finished", {"tar_files": tar_files}))

            if is_scheduled and self._schedule_active:
                mins = int(self._interval_var.get())
                self._enqueue_log(f"等待 {mins} 分钟后执行下一次定时导出…")
                self._schedule_next()

        except Exception as e:
            self._msg_queue.put(("export_error", str(e)))

    def _export_directory(self, lt, export_dir, timestamp):
        dest = os.path.join(export_dir, f"{lt['device_path'].rstrip('/').rsplit('/', 1)[-1]}_{timestamp}")
        cmd = ["adb", "pull", lt["device_path"], dest]
        self._enqueue_log(f"  执行: {' '.join(cmd)}")
        try:
            r = _run_adb(cmd, capture_output=True, text=True)
            if r.returncode == 0:
                self._enqueue_log(f"  ✓ {lt['label']} -> {dest}")
                return True
            else:
                self._enqueue_log(f"  ✗ {lt['label']} 失败:\n    {r.stderr.strip()}")
                return False
        except Exception as e:
            self._enqueue_log(f"  ✗ {lt['label']} 异常: {e}")
            return False

    def _export_tar(self, lt, export_dir, timestamp):
        tar_name = f"{lt['device_path'].rstrip('/').rsplit('/', 1)[-1]}_{timestamp}.tar"
        dev_tar = f"/sdcard/{tar_name}"
        local_tar = os.path.join(export_dir, tar_name)

        shell_cmd = (
            f"cd {lt['device_path']} && tar czf {dev_tar} . 2>/dev/null"
        )
        self._enqueue_log(f"  压缩: cd {lt['device_path']} && tar czf {dev_tar} .")
        try:
            _run_adb(["adb", "shell", shell_cmd],
                     capture_output=True, text=True)
        except Exception as e:
            self._enqueue_log(f"  压缩异常: {e}")

        r_ck = _run_adb(
            ["adb", "shell", f"ls -l {dev_tar}"],
            capture_output=True, text=True,
        )
        if r_ck.returncode != 0 or "No such file" in r_ck.stdout:
            self._enqueue_log(f"  ✗ 压缩失败: {dev_tar} 未生成")
            return None
        self._enqueue_log(f"  ✓ 压缩完成: {r_ck.stdout.strip()}")

        pull_cmd = ["adb", "pull", dev_tar, local_tar]
        self._enqueue_log(f"  拉取: {' '.join(pull_cmd)}")
        try:
            r = _run_adb(pull_cmd, capture_output=True, text=True)
            if r.returncode == 0:
                self._enqueue_log(f"  ✓ {lt['label']} -> {local_tar}")
                return dev_tar
            else:
                self._enqueue_log(f"  ✗ 拉取失败:\n    {r.stderr.strip()}")
                return None
        except Exception as e:
            self._enqueue_log(f"  ✗ 拉取异常: {e}")
            return None

    # ═══════════════════════════════════════════════════════
    #  清理
    # ═══════════════════════════════════════════════════════

    def _ask_cleanup(self, tar_files):
        if not tar_files:
            return

        def _do():
            for f in tar_files:
                try:
                    _run_adb(["adb", "shell", f"rm {f}"],
                             capture_output=True, text=True, timeout=10)
                    self._enqueue_log(f"  已删除: {f}")
                except Exception as e:
                    self._enqueue_log(f"  删除失败 {f}: {e}")

        if messagebox.askyesno("清理临时文件",
                               "是否删除 sdcard 上的临时 tar 文件？"):
            self._append_log("正在清理设备临时文件…")
            threading.Thread(target=_do, daemon=True).start()


# ═══════════════════════════════════════════════════════════
#  对话框
# ═══════════════════════════════════════════════════════════

class ProjectDialog(Toplevel):
    def __init__(self, parent, title="项目", initial=""):
        super().__init__(parent)
        self.result = None
        self.title(title)
        self.geometry("350x120")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        Label(self, text="项目名称:", anchor="w").pack(fill="x", padx=15,
                                                      pady=(15, 5))
        self._entry = Entry(self)
        self._entry.insert(0, initial)
        self._entry.pack(fill="x", padx=15, pady=(0, 10))
        self._entry.focus_set()
        self._entry.bind("<Return>", lambda e: self._ok())

        row = Frame(self)
        row.pack()
        Button(row, text="确定", command=self._ok).pack(side="left", padx=5)
        Button(row, text="取消", command=self.destroy).pack(side="left", padx=5)
        self.wait_window()

    def _ok(self):
        self.result = self._entry.get()
        self.destroy()


class LogTypeDialog(Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.result = None
        self.title("添加日志类型")
        self.geometry("450x160")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        Label(self, text="日志名称:", anchor="w").pack(fill="x", padx=15,
                                                      pady=(12, 2))
        self._name = Entry(self)
        self._name.pack(fill="x", padx=15, pady=(0, 5))
        Label(self, text="设备路径:", anchor="w").pack(fill="x", padx=15,
                                                      pady=(0, 2))
        self._path = Entry(self)
        self._path.pack(fill="x", padx=15, pady=(0, 10))

        row = Frame(self)
        row.pack()
        Button(row, text="确定", command=self._ok).pack(side="left", padx=5)
        Button(row, text="取消", command=self.destroy).pack(side="left", padx=5)
        self._name.focus_set()
        self._name.bind("<Return>", lambda e: self._ok())
        self.wait_window()

    def _ok(self):
        name = self._name.get().strip()
        path = self._path.get().strip()
        if not name:
            messagebox.showwarning("提示", "请输入日志名称", parent=self)
            return
        if not path:
            messagebox.showwarning("提示", "请输入设备路径", parent=self)
            return
        self.result = (name, path)
        self.destroy()


def main():
    root = Tk()
    RoadLogTool(root)
    root.mainloop()


if __name__ == "__main__":
    main()
