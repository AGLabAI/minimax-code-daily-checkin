#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cua_client.py — MiniMax 官方 Cua Driver（minimax-computer-use）的 Python 封装。

设计要点
--------
* 只使用 MiniMax Code 自带的官方 GUI 自动化引擎，不逆向任何私有接口。
* 每次运行使用**独立 socket** 启动一个自己的 daemon：daemon 的 TCC 身份继承
  启动它的进程链，这样"谁启动它"就决定了它有没有无障碍/录屏权限。
* 全部交互走 Accessibility（AX）动作（AXPress / AXShowMenu），不依赖固定坐标，
  不移动真实鼠标，不抢前台焦点。

Python 3.9 兼容（macOS 自带 /usr/bin/python3）。
"""

import json
import os
import shutil
import subprocess
import time


# ---------------------------------------------------------------- 异常类型

class CuaError(RuntimeError):
    """驱动调用失败（连接、参数、权限、驱动缺失等）。

    放在文件头部，使 `find_driver()` 也能直接抛它 ——
    「驱动找不到」与「驱动调用失败」是同一类可预期错误，
    调用方用同一个 except 分支处理即可，不需要额外捕获 RuntimeError。
    """


# ---------------------------------------------------------------- 驱动定位

def _candidate_bins():
    """官方 Cua Driver 可执行文件的候选位置（全部动态推导，不写死版本号）。

    * 官方 App 包内的可执行文件（/Applications 或 ~/Applications）；
    * MiniMax Code 托管的 computer-use 组件缓存（见 _glob_candidates 兜底遍历）。
    """
    return [
        "/Applications/MiniMax Computer Use.app/Contents/MacOS/minimax-computer-use",
        os.path.expanduser(
            "~/Applications/MiniMax Computer Use.app/Contents/MacOS/"
            "minimax-computer-use"),
    ]


# 组件缓存里其它版本/架构（通配兜底）
_GLOB_ROOTS = [
    os.path.expanduser("~/.minimax/computer-use/components"),
]


def _glob_candidates():
    out = []
    for root in _GLOB_ROOTS:
        if not os.path.isdir(root):
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                if name == "minimax-computer-use":
                    out.append(os.path.join(dirpath, name))
    return sorted(out)


def find_driver():
    """返回官方驱动可执行文件路径，找不到则抛 RuntimeError。"""
    env = os.environ.get("MINIMAX_CUA_BIN")
    if env and os.path.isfile(env):
        return env
    for p in _candidate_bins():
        if os.path.isfile(p):
            return p
    for p in _glob_candidates():
        if os.path.isfile(p):
            return p
    raise CuaError(
        "找不到 MiniMax 官方 Cua Driver（minimax-computer-use）。"
        "请确认 MiniMax Code 已安装且 computer-use 组件已下载，"
        "或用环境变量 MINIMAX_CUA_BIN 指向驱动可执行文件。"
    )


def default_socket():
    return os.path.expanduser(
        "~/Library/Caches/minimax-computer-use/minimax-computer-use.sock"
    )


# ---------------------------------------------------------------- 客户端

class CuaClient(object):
    def __init__(self, socket_path=None, session="minimax-daily-checkin", timeout=180,
                 logger=None, allow_daemon_restart=True):
        self.binary = find_driver()
        self.socket = socket_path or default_socket()
        self.session = session
        self.timeout = timeout
        self._log = logger or (lambda *a, **k: None)
        self._daemon = None
        # 复用别人（官方 Computer Use 组件）拉起的 daemon 时必须禁止重启，
        # 否则会把共享 daemon 停掉或在同一 socket 上启动失败。
        self.allow_daemon_restart = allow_daemon_restart

    # -- 低层调用 ------------------------------------------------------
    def _run_cli(self, args, timeout=None):
        cmd = [self.binary] + list(args)
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=timeout or self.timeout)
        except subprocess.TimeoutExpired:
            raise CuaError("Cua Driver 调用超时: %s" % " ".join(args[:2]))
        return proc

    def call(self, tool, args=None, timeout=None, _retry=True):
        """调用一个 MCP 工具，返回解析后的 JSON（失败时抛 CuaError）。"""
        payload = dict(args or {})
        payload.setdefault("session", self.session)
        proc = self._run_cli(["call", tool, json.dumps(payload, ensure_ascii=False),
                              "--socket", self.socket], timeout=timeout)
        out = (proc.stdout or "").strip()
        if not out:
            err = (proc.stderr or "")[-300:]
            # 会话名在 daemon 里已结束时，普通动作不会自动复活它；
            # 这里显式 start_session 复活后重试一次，避免长时间运行后
            # 整个签到流程因会话失效而失败。
            if _retry and "session has ended" in err:
                try:
                    self._run_cli(["call", "start_session",
                                   json.dumps({"session": self.session}),
                                   "--socket", self.socket], timeout=60)
                except Exception:
                    pass
                return self.call(tool, args, timeout=timeout, _retry=False)
            raise CuaError("Cua Driver 无输出: rc=%s err=%s"
                           % (proc.returncode, err))
        try:
            data = json.loads(out)
        except ValueError:
            raise CuaError("Cua Driver 返回非 JSON: %s" % out[:300])
        # 驱动用 {status: refused, refusal: {...}} 表示拒绝
        if isinstance(data, dict) and data.get("status") == "refused":
            ref = data.get("refusal") or {}
            raise CuaError("驱动拒绝操作(%s): %s"
                           % (ref.get("code", "?"), ref.get("message", "")[:200]))
        return data

    # -- daemon 生命周期 ----------------------------------------------
    def ping(self):
        """在该 socket 上做一次真实调用，判断守护进程是否在监听。

        注意：不能用 `cua-driver status` 判断 —— 它回报的是全局跟踪的
        那个守护进程，即使本 socket 上并没有进程监听也会显示 running。
        """
        try:
            self.call("get_config", {}, timeout=30)
            return True
        except Exception:
            return False

    def daemon_running(self):
        return self.ping()

    def start_daemon(self, wait_seconds=30):
        """以当前进程为父启动 daemon（继承当前 TCC 身份）。"""
        d = os.path.dirname(self.socket)
        if d:
            os.makedirs(d, exist_ok=True)
        log_path = os.path.join(d or ".", "daemon-%d.log" % os.getpid())
        logf = open(log_path, "a")
        self._daemon = subprocess.Popen(
            [self.binary, "serve", "--socket", self.socket],
            stdout=logf, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, start_new_session=True)
        self._daemon_log = log_path
        for _ in range(int(max(3, wait_seconds) * 2)):
            if self._daemon.poll() is not None:
                raise CuaError("Cua Driver daemon 启动即退出，详见 %s" % log_path)
            if self.ping():
                self._log("cua daemon 已启动 pid=%s socket=%s"
                          % (self._daemon.pid, self.socket))
                return True
            time.sleep(0.5)
        raise CuaError("Cua Driver daemon 启动超时")

    def stop_daemon(self):
        """只停止本 client 自己启动的守护进程（按 pid 精确匹配）。"""
        if not self._daemon:
            return
        pid = self._daemon.pid
        try:
            self._run_cli(["stop", "--socket", self.socket,
                           "--expected-pid", str(pid)], timeout=30)
        except Exception:
            pass
        try:
            if self._daemon.poll() is None:
                self._daemon.terminate()
                self._daemon.wait(timeout=10)
        except Exception:
            pass
        self._daemon = None

    def ensure_daemon(self):
        if self.ping():
            return
        self.start_daemon()

    # -- 权限 ----------------------------------------------------------
    def permissions(self):
        """返回 {accessibility, screen_recording, ...}。

        注意：这里反映的是 **daemon 进程链的 TCC 身份**，
        也就是"谁启动了 daemon"，而不是调用者 shell 的身份。
        """
        self.ensure_daemon()
        try:
            return self.call("check_permissions", {})
        except CuaError:
            return {"accessibility": False, "screen_recording": False}

    def has_gui_permission(self):
        p = self.permissions()
        return bool(p.get("accessibility")) and bool(p.get("screen_recording"))

    def ensure_gui_ready(self):
        """确保守护进程在监听，且其 TCC 身份具备辅助功能与录屏权限。

        若当前在监听的守护进程权限不足（例如由 launchd 直接启动、无授权），
        会先精确停止它，再以当前进程为父重启一个，从而继承当前身份。
        """
        self.ensure_daemon()
        p = self.permissions()
        if p.get("accessibility") and p.get("screen_recording"):
            return p
        if not self.allow_daemon_restart:
            self._log("共享 daemon 权限不足，且不允许重启，直接返回当前权限")
            return p
        self._log("当前守护进程权限不足（accessibility=%s screen_recording=%s），"
                  "以当前身份重启" % (p.get("accessibility"), p.get("screen_recording")))
        self.stop_daemon()
        self.start_daemon()
        p = self.permissions()
        return p

    # -- 应用与窗口 ----------------------------------------------------
    def list_apps(self):
        r = self.call("list_apps", {})
        apps = r.get("apps", r if isinstance(r, list) else [])
        return apps if isinstance(apps, list) else []

    def app_pid(self, bundle_id):
        for a in self.list_apps():
            if a.get("bundle_id") == bundle_id:
                return a.get("pid")
        return None

    def app_running(self, bundle_id):
        return self.app_pid(bundle_id) is not None

    def launch_app(self, bundle_id):
        return self.call("launch_app", {"bundle_id": bundle_id})

    def list_windows(self, pid):
        r = self.call("list_windows", {"pid": pid})
        return r.get("windows", [])

    def main_window(self, pid):
        wins = [w for w in self.list_windows(pid) if w.get("is_on_screen")]
        if not wins:
            return None
        return max(wins, key=lambda w: w.get("bounds", {}).get("width", 0)
                   * w.get("bounds", {}).get("height", 0))

    # -- 窗口快照 ------------------------------------------------------
    def window_state(self, pid, window_id, query=None, max_elements=2000,
                     timeout_ms=None):
        args = {"pid": pid, "window_id": window_id,
                "include_screenshot": False, "tree_format": "elements",
                "max_elements": max_elements}
        if query:
            args["query"] = query
        if timeout_ms:
            # AX 遍历默认只有 1000ms 预算；客户端会话变长后会在到达签到面板
            # 之前被截断，这里按需放宽。
            args["timeout_ms"] = int(timeout_ms)
        return self.call("get_window_state", args)

    def elements(self, pid, window_id, query=None, max_elements=2000,
                 timeout_ms=None):
        r = self.window_state(pid, window_id, query=query,
                              max_elements=max_elements, timeout_ms=timeout_ms)
        return r.get("elements", []) or []

    def find_element(self, pid, window_id, label, role=None, query=None,
                     exact=True, max_elements=2000):
        """按 label 定位元素，返回元素字典（含 element_token）。"""
        q = query if query is not None else label
        for el in self.elements(pid, window_id, query=q, max_elements=max_elements):
            lbl = el.get("label")
            val = el.get("value")
            hit = (lbl == label or val == label) if exact else (
                label in str(lbl) + str(val))
            if not hit:
                continue
            if role and el.get("role") != role:
                continue
            return el
        return None

    # -- 动作 ----------------------------------------------------------
    def press(self, pid, element_token, window_id=None, action="press"):
        args = {"pid": pid, "element_token": element_token, "action": action}
        if window_id is not None:
            args["window_id"] = window_id
        return self.call("click", args)

    def press_label(self, pid, window_id, label, role=None, exact=True, action="press"):
        el = self.find_element(pid, window_id, label, role=role, exact=exact)
        if not el:
            return None
        return self.press(pid, el.get("element_token"), window_id=window_id, action=action)

    def show_menu(self, pid, window_id, label):
        """AXShowMenu：用于展开带子菜单的条目（如「每日签到」）。

        必须优先命中 AXMenuItem —— 面板展开后，同名文本还会出现在
        AXHeading / AXStaticText 上，命中错对象会导致展开失败。
        """
        el = self.find_element(pid, window_id, label, role="AXMenuItem")
        if el is None:
            el = self.find_element(pid, window_id, label)
        if el is None:
            return None
        return self.press(pid, el.get("element_token"), window_id=window_id,
                          action="show_menu")

    def press_key(self, pid, key):
        return self.call("press_key", {"pid": pid, "key": key})

    # -- 截图 ----------------------------------------------------------
    def capture_window(self, pid, window_id, path):
        """抓取窗口像素，返回 {capture_id, width, height, bounds}。"""
        r = self.call("get_window_state",
                      {"pid": pid, "window_id": window_id,
                       "include_accessibility_tree": False,
                       "screenshot_out_file": path})
        return {"capture_id": r.get("capture_id"),
                "width": r.get("screenshot_width"),
                "height": r.get("screenshot_height"),
                "bounds": r.get("window_bounds") or {}}

    def click_pixels(self, pid, window_id, capture_id, x, y):
        """按捕获图像素坐标点击（AX 树够不到时的兜底）。"""
        args = {"pid": pid, "x": int(x), "y": int(y)}
        if window_id is not None:
            args["window_id"] = window_id
        if capture_id:
            args["capture_id"] = capture_id
        return self.call("click", args)

    # -- 悬停（子面板展开的可靠触发方式） --------------------------
    def _window_geometry(self, pid, window_id):
        st = self.call("get_window_state",
                       {"pid": pid, "window_id": window_id,
                        "include_accessibility_tree": False})
        wb = st.get("window_bounds") or {}
        sw = st.get("screenshot_width") or wb.get("width")
        if not wb.get("width") or not sw:
            raise CuaError("无法取得窗口几何信息")
        return wb, float(sw) / float(wb["width"])

    def _frame_to_pixel(self, pid, window_id, frame):
        wb, scale = self._window_geometry(pid, window_id)
        x = int(round((frame["x"] + frame.get("w", 0) / 2.0 - wb["x"]) * scale))
        y = int(round((frame["y"] + frame.get("h", 0) / 2.0 - wb["y"]) * scale))
        return x, y

    def click_frame(self, pid, window_id, frame):
        """按 AX 元素的中心做一次真实像素点击。

        截图像素 = (屏幕点 - 窗口原点) * (截图像素宽 / 窗口宽)，
        坐标由 AX 帧动态换算，不依赖固定屏幕坐标。
        """
        x, y = self._frame_to_pixel(pid, window_id, frame)
        res = self.call("click", {"pid": pid, "window_id": window_id,
                                  "x": x, "y": y})
        res["_pixel"] = {"x": x, "y": y}
        return res

    def hover_frame(self, pid, window_id, frame):
        """把代理光标移动到某个 AX 元素的中心（坐标由 AX 帧动态换算，非固定坐标）。

        截图像素 = (屏幕点 - 窗口原点) * (截图像素宽 / 窗口宽)
        """
        x, y = self._frame_to_pixel(pid, window_id, frame)
        res = self.call("move_cursor", {"target": {"kind": "window", "pid": pid,
                                                   "window_id": window_id},
                                        "x": x, "y": y})
        res["_pixel"] = {"x": x, "y": y}
        return res
