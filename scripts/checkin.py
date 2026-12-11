#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""checkin.py — MiniMax Code 每日自动签到主执行器。

执行协议（与 SKILL.md 一致）
---------------------------
1. 加锁，杜绝并发重复执行。
2. 同一自然日最多成功领取一次（本地状态 + 客户端「今日已签到」双重保障）。
3. 客户端未运行则正常启动，已运行直接复用（绝不重启客户端）。
4. 打开左下角用户菜单 → AXShowMenu 展开「每日签到」面板。
5. 读取面板真实状态：今日已签到 / 可领取积分 / 连续签到天数。
6. 今日未签到才点击「签到得 N」按钮，随后重新读取面板确认。
7. 临时故障有限重试；重试前重新检查是否已经签到。
8. 落盘结构化结果，最后发送唯一一条 iMessage 通知。

全程不调用大模型、不消耗任何模型 Token。
"""

import argparse
import fcntl
import json
import os
import re
import socket
import subprocess
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cua_client  # noqa: E402
import notify  # noqa: E402

# ------------------------------------------------------------------ 常量

STATUS_SUCCESS = "SUCCESS"
STATUS_ALREADY = "ALREADY_CHECKED_IN"
STATUS_FAILED = "FAILED"
STATUS_LOGIN = "LOGIN_REQUIRED"
STATUS_UI_CHANGED = "UI_CHANGED"
STATUS_PERMISSION = "PERMISSION_REQUIRED"
STATUS_SESSION = "SESSION_UNAVAILABLE"
STATUS_SKIPPED = "SKIPPED"

# 运行数据与代码分离：默认放在用户自己的目录，不依赖任何其它工具的私有目录。
DEFAULT_HOME = "~/.minimax-code-daily-checkin"


def resolve_dirs(cfg):
    """统一解析运行目录。

    **优先级（Python 与 scripts/common.sh 必须完全一致）**：
        环境变量 > 配置文件 > MINIMAX_CHECKIN_HOME 派生 > 默认值

    环境变量：MINIMAX_CHECKIN_STATE_DIR / MINIMAX_CHECKIN_LOG_DIR /
              MINIMAX_CHECKIN_HOME
    """
    home = os.environ.get("MINIMAX_CHECKIN_HOME") or os.path.expanduser(DEFAULT_HOME)
    state = (os.environ.get("MINIMAX_CHECKIN_STATE_DIR")
             or str(cfg.get("state_dir") or "").strip()
             or os.path.join(home, "state"))
    log = (os.environ.get("MINIMAX_CHECKIN_LOG_DIR")
           or str(cfg.get("log_dir") or "").strip()
           or os.path.join(home, "logs"))
    return os.path.expanduser(state), os.path.expanduser(log)


SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 状态 → (通知里的中文状态行, 处理建议)
STATUS_TEXT = {
    STATUS_SUCCESS: "签到成功",
    STATUS_ALREADY: "今日已签到，无需重复操作",
    STATUS_FAILED: "签到失败",
    STATUS_LOGIN: "签到失败，需要重新登录",
    STATUS_UI_CHANGED: "签到失败，客户端界面无法识别",
    STATUS_PERMISSION: "签到失败，系统权限不足",
    STATUS_SESSION: "签到失败，桌面会话不可用",
    STATUS_SKIPPED: "今日已执行，已跳过",
}

ADVICE = {
    STATUS_LOGIN: "请重新登录 MiniMax Code 后手动执行一次签到",
    STATUS_UI_CHANGED: "客户端界面已变化，需要更新签到流程的控件定位规则",
    STATUS_PERMISSION: ("在「系统设置 → 隐私与安全性」中为 MiniMax Computer Use "
                         "开启「辅助功能」与「屏幕录制」"),
    STATUS_SESSION: "解锁 Mac 并保持登录后，手动执行一次补签",
    STATUS_FAILED: "请手动打开 MiniMax Code → 左下角用户菜单 → 每日签到 手动领取",
}


class CheckinError(Exception):
    def __init__(self, status, reason):
        Exception.__init__(self, reason)
        self.status = status
        self.reason = reason


def ensure_private_dir(path):
    """创建目录并收紧权限（0700）。

    运行数据目录里可能落有状态、日志与 OCR 截图，不应被同机其它用户读取。
    """
    try:
        os.makedirs(path, exist_ok=True)
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def log_line(logfile, msg):
    line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        d = os.path.dirname(logfile)
        if d:
            ensure_private_dir(d)
        exists = os.path.exists(logfile)
        with open(logfile, "a") as f:
            f.write(line + "\n")
        if not exists:
            try:
                os.chmod(logfile, 0o600)
            except OSError:
                pass
    except Exception:
        pass
    print(line)


def load_config(path=None):
    """读取生效配置。

    优先级（与 scripts/common.sh 一致）：
        --config 参数 > MINIMAX_CHECKIN_CONFIG > <Skill 目录>/config/config.json
        > config/config.example.json > 内置默认值
    文件缺失或 JSON 损坏时静默回退，不让运维脚本因一个坏 JSON 整个崩掉。
    """
    if not path:
        path = os.environ.get("MINIMAX_CHECKIN_CONFIG") or \
            os.path.join(SKILL_ROOT, "config", "config.json")
    cfg = {}
    for candidate in (path, os.path.join(SKILL_ROOT, "config",
                                        "config.example.json")):
        try:
            with open(candidate, "r") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg = data
                break
        except (IOError, OSError, ValueError):
            continue
    cfg.setdefault("app_bundle_id", "com.minimax.agent.cn")
    cfg.setdefault("app_name", "MiniMax Code")
    cfg.setdefault("schedule_time", "00:01")
    cfg.setdefault("max_retries", 2)
    cfg.setdefault("retry_backoff_seconds", [30, 60])
    # 设备名：未配置时动态取本机主机名（不写死任何具体设备名）
    if not cfg.get("device_name"):
        cfg["device_name"] = socket.gethostname().split(".")[0]
    cfg["state_dir"], cfg["log_dir"] = resolve_dirs(cfg)
    cfg.setdefault("notify", {})
    cfg.setdefault("ui", {})
    return cfg


def today_str():
    return time.strftime("%Y-%m-%d")


def now_str():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def state_paths(cfg):
    d = cfg["state_dir"]
    ensure_private_dir(d)
    return (os.path.join(d, "state.json"), os.path.join(d, "last_result.json"),
            os.path.join(d, "checkin.lock"))


def dryrun_path(cfg):
    """dry-run 结果单独存放 —— 绝不覆盖正式签到结果。"""
    return os.path.join(cfg["state_dir"], "last_dry_run.json")


def read_state(path):
    try:
        with open(path, "r") as f:
            return json.load(f)
    except Exception:
        return {}


def write_json(path, data):
    """原子写入 JSON；文件权限 0600，目录权限 0700。"""
    d = os.path.dirname(path)
    if d:
        ensure_private_dir(d)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


# ------------------------------------------------------------------ 锁

class RunLock(object):
    """基于 flock 的互斥锁，防止并发重复执行。"""

    def __init__(self, path):
        self.path = path
        self.fh = None

    def acquire(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.fh = open(self.path, "a+")
        try:
            fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (IOError, OSError):
            self.fh.close()
            self.fh = None
            return False
        self.fh.seek(0)
        self.fh.truncate()
        self.fh.write("%d %s\n" % (os.getpid(), now_str()))
        self.fh.flush()
        return True

    def release(self):
        if self.fh:
            try:
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            self.fh.close()
            self.fh = None


# ------------------------------------------------------------------ UI 交互

class CheckinUI(object):
    """封装 MiniMax Code 客户端的签到界面交互（全部走 AX，不依赖坐标）。"""

    def __init__(self, cua, cfg, log):
        self.cua = cua
        self.cfg = cfg
        self.log = log
        self.pid = None
        self.window_id = None
        self._sidebar_expanded_by_us = False
        ui = cfg.get("ui") or {}
        self.menu_wait = float(ui.get("menu_wait_seconds", 6))
        self.panel_wait = float(ui.get("panel_wait_seconds", 12))
        # AX 节点预算：签到面板与用户菜单位于 AX 树的**末尾**（实测 400+ 位），
        # 预算给小了会被整段截断 —— 客户端会话越长、树越大越容易读不到。
        self.ax_budget = int(ui.get("ax_max_elements", 2000))
        self.poll = float(ui.get("poll_seconds", 0.8))

    # -- 客户端 ------------------------------------------------------
    def _bundle_ids(self):
        """待尝试的客户端 bundle id 列表（按优先级）。

        默认包含官方客户端的中英文渠道 bundle id；用户可在 config.json 里用
        app_bundle_id / app_bundle_ids 覆盖。
        """
        ids = []
        primary = self.cfg.get("app_bundle_id")
        if primary:
            ids.append(str(primary))
        extra = self.cfg.get("app_bundle_ids")
        if isinstance(extra, list):
            ids.extend([str(x) for x in extra if x])
        for bid in ("com.minimax.agent.cn", "com.minimax.agent"):
            if bid not in ids:
                ids.append(bid)
        return ids or ["com.minimax.agent.cn"]

    def ensure_app(self):
        bundle = self._bundle_ids()[0]
        pid = None
        for bid in self._bundle_ids():
            pid = self.cua.app_pid(bid)
            if pid:
                bundle = bid
                break
        if pid:
            self.log("客户端已在运行 pid=%s，直接复用" % pid)
            return pid
        self.log("客户端未运行，正常启动（不重启已运行实例）")
        try:
            self.cua.launch_app(bundle)
        except cua_client.CuaError as e:
            raise CheckinError(STATUS_SESSION, "启动客户端失败: %s" % e)
        deadline = time.time() + 90
        while time.time() < deadline:
            time.sleep(2)
            for bid in self._bundle_ids():
                pid = self.cua.app_pid(bid)
                if pid:
                    self.log("客户端启动完成 pid=%s" % pid)
                    return pid
        raise CheckinError(STATUS_SESSION, "客户端启动超时（90s）")

    def attach_window(self):
        win = self.cua.main_window(self.pid)
        if not win:
            raise CheckinError(STATUS_SESSION, "客户端没有可见窗口（屏幕可能已锁定）")
        self.window_id = win["window_id"]
        self.log("已定位客户端窗口 window_id=%s bounds=%s"
                 % (self.window_id, win.get("bounds")))
        return self.window_id

    # -- 前置界面整理 ------------------------------------------------
    def _window_bounds(self):
        win = self.cua.main_window(self.pid) or {}
        return win.get("bounds", {}) or {}

    def _ax_timeout(self):
        return int((self.cfg.get("ui") or {}).get("ax_timeout_ms", 6000))

    def _read_tree(self):
        """读取整棵 AX 树（预算给足，避免末尾节点被截断）。"""
        return self.cua.elements(self.pid, self.window_id,
                                 max_elements=self.ax_budget,
                                 timeout_ms=self._ax_timeout())

    def find_account_entry(self):
        """按 AX 语义定位左下角账户入口（用户区块）。

        判据全部来自 AX 语义，不依赖固定屏幕坐标：

          1. 角色为 AXStaticText 且文案短（≤16 字）——排除会话正文；
          2. 位于窗口最左列（侧边栏列）：展开态下该列只属于侧边栏，
             会话正文在更靠右的位置；
          3. 贴近窗口底边：账户行锚定在窗口底部（实测距底 46px）；
          4. **同一行必须存在账户行的按钮/图标簇**（用量、站内信、头像），
             用它把「恰好落在左下角的会话文案」排除掉。

        找不到时返回 None —— 调用方必须换策略，
        绝不允许退化成「随便点某个静态文本」。
        """
        ui = self.cfg.get("ui") or {}
        col_limit = float(ui.get("account_column_limit", 120))
        row_limit = float(ui.get("account_row_limit", 260))
        bottom_limit = float(ui.get("account_bottom_limit", 60))
        b = self._window_bounds()
        H = b.get("height", 0)
        if not H:
            return None
        try:
            els = self._read_tree()
        except cua_client.CuaError:
            return None
        if not els:
            return None

        # 账户行簇：贴近底边、位于侧边栏列内的按钮/图标
        # （用量、站内信、头像 —— 账户名与它们同一行，是排除会话文案的结构依据）
        row_cluster = []
        for e in els:
            if e.get("role") == "AXStaticText":
                continue
            f = e.get("frame") or {}
            if not f or f.get("h", 0) <= 0:
                continue
            rx = f.get("x", 0) - b.get("x", 0)
            ry = f.get("y", 0) - b.get("y", 0)
            if rx < row_limit and ry > H - bottom_limit:
                row_cluster.append((f.get("y", 0), e))

        cands = []
        for e in els:
            if e.get("role") != "AXStaticText":
                continue
            lbl = str(e.get("label") or "")
            f = e.get("frame") or {}
            if not lbl or len(lbl) > 16 or not f or f.get("h", 0) <= 0:
                continue
            rx = f.get("x", 0) - b.get("x", 0)
            ry = f.get("y", 0) - b.get("y", 0)
            if rx >= col_limit or ry <= H - bottom_limit:
                continue
            cands.append(e)
        if not cands:
            return None

        # ① 已知账户名优先：精确匹配最可靠
        known = self._known_account_label()
        if known:
            for e in cands:
                if str(e.get("label") or "") == known:
                    return e
        # ② 用账户行的按钮/图标簇做结构校验，排除「恰好落在左下角的会话文案」
        clustered = [e for e in cands
                     if any(abs(y - (e.get("frame") or {}).get("y", 0)) <= 14
                            for y, _ in row_cluster)]
        if not clustered:
            return None
        # ③ 同一行里最靠上的那个就是账户名（套餐名在其下方）
        clustered.sort(key=lambda e: (e.get("frame") or {}).get("y", 0))
        return clustered[0]

    def _known_account_label(self):
        """已知的账户显示名：配置优先，其次是上次成功识别后记住的。"""
        want = (self.cfg.get("ui") or {}).get("user_menu_label")
        if want:
            return want
        path = os.path.join(self.cfg["state_dir"], "account_label")
        try:
            with open(path) as f:
                return f.read().strip() or None
        except (IOError, OSError):
            return None

    def _remember_account_label(self, label):
        if not label:
            return
        path = os.path.join(self.cfg["state_dir"], "account_label")
        try:
            with open(path, "w") as f:
                f.write(label)
        except (IOError, OSError):
            pass

    def _account_entry_visible(self):
        """账户入口当前是否可点（宽度 > 4px，说明侧边栏已展开）。"""
        el = self.find_account_entry()
        if el is None:
            return None, False
        w = (el.get("frame") or {}).get("w", 0)
        return el, w > 4

    def ensure_sidebar_expanded(self):
        """展开侧边栏（账户入口在折叠态被压成 1px，点不动）。

        客户端左上角有语义化按钮「展开侧边栏」/「收起侧边栏」。
        这里用两种不同策略依次尝试（AXPress → 像素点击），每种都**验证**
        账户入口是否真的变宽；两种都失败就返回 False，由调用方换策略，
        绝不带着"以为展开了"的假设继续往下走。
        """
        if self._sidebar_expanded_by_us:
            return True
        for strategy in ("axpress", "pixel"):
            btn = self._find_sidebar_toggle()
            if btn is None:
                return False
            if strategy == "axpress":
                self.log("侧边栏处于折叠状态，尝试展开（策略1：AXPress）")
                try:
                    self.cua.press(self.pid, btn.get("element_token"),
                                   window_id=self.window_id)
                except cua_client.CuaError as e:
                    self.log("AXPress 展开侧边栏失败: %s" % e)
                    continue
            else:
                self.log("尝试展开侧边栏（策略2：像素点击）")
                try:
                    self.cua.click_frame(self.pid, self.window_id,
                                         btn.get("frame") or {})
                except cua_client.CuaError as e:
                    self.log("像素点击展开侧边栏失败: %s" % e)
                    continue
            if self._wait_sidebar_expanded():
                self._sidebar_expanded_by_us = True
                self.log("侧边栏已展开")
                return True
            self.log("策略%s 未使账户入口变宽，换一种策略" % strategy)
        self.log("两种策略均未能展开侧边栏")
        return False

    def _find_sidebar_toggle(self):
        try:
            els = self._read_tree()
        except cua_client.CuaError:
            return None
        for e in els:
            if e.get("role") != "AXButton":
                continue
            if str(e.get("label") or "") == "展开侧边栏":
                return e
        return None

    def _wait_sidebar_expanded(self, seconds=6):
        deadline = time.time() + seconds
        while time.time() < deadline:
            time.sleep(0.5)
            el, visible = self._account_entry_visible()
            if el is not None and visible:
                return True
        return False

    def restore_sidebar(self):
        """还原用户原本的侧边栏折叠状态（签到结束后调用）。"""
        if not self._sidebar_expanded_by_us:
            return
        self._sidebar_expanded_by_us = False
        try:
            els = self.cua.elements(self.pid, self.window_id, max_elements=self.ax_budget,
                                    timeout_ms=int((self.cfg.get("ui") or {}).get("ax_timeout_ms", 6000)))
            for e in els:
                if e.get("role") == "AXButton" and str(e.get("label") or "") == "收起侧边栏":
                    self.cua.press(self.pid, e.get("element_token"),
                                   window_id=self.window_id)
                    self.log("侧边栏已还原为折叠状态")
                    return
        except Exception as e:
            self.log("还原侧边栏状态失败（不影响签到结果）: %s" % e)

    def dismiss_announcement(self):
        """关闭客户端的公告弹层。

        「M4 首发上线」这类公告模态层会正好盖住「每日签到」子面板展开的
        位置，导致面板读不到。这里只针对带「立即体验」按钮的公告层，
        并且只点它右上角的「关闭」，不点「立即体验」。
        """
        try:
            els = self.cua.elements(self.pid, self.window_id, max_elements=self.ax_budget,
                                    timeout_ms=int((self.cfg.get("ui") or {}).get("ax_timeout_ms", 6000)))
        except cua_client.CuaError:
            return False
        cta = None
        for e in els:
            if str(e.get("label") or "") == "立即体验":
                cta = e
                break
        if cta is None:
            return False
        cf = cta.get("frame") or {}
        close_btn = None
        for e in els:
            if e.get("role") != "AXButton":
                continue
            if str(e.get("label") or "") != "关闭":
                continue
            f = e.get("frame") or {}
            # 公告层右上角的「关闭」：位于「立即体验」上方且更靠右
            if f.get("x", 0) >= cf.get("x", 0) and f.get("y", 1e9) < cf.get("y", 0):
                close_btn = e
                break
        if close_btn is None:
            return False
        self.log("检测到客户端公告弹层，先关闭")
        try:
            self.cua.press(self.pid, close_btn.get("element_token"),
                           window_id=self.window_id)
        except cua_client.CuaError as e:
            self.log("关闭公告弹层失败: %s" % e)
            return False
        deadline = time.time() + 8
        while time.time() < deadline:
            time.sleep(0.5)
            try:
                els = self.cua.elements(self.pid, self.window_id, max_elements=self.ax_budget,
                                        timeout_ms=int((self.cfg.get("ui") or {}).get("ax_timeout_ms", 6000)))
            except cua_client.CuaError:
                continue
            if not any(str(e.get("label") or "") == "立即体验" for e in els):
                self.log("公告弹层已关闭")
                return True
        return False

    # -- 用户菜单 ----------------------------------------------------
    def _login_required(self):
        """界面是否处于需要重新登录的状态。

        只看**按钮**：用户对话里出现「请登录」等字样不代表客户端掉登录态；
        且按钮要么文案就是登录提示，要么位于侧边栏列。
        """
        exact = ("登录", "请登录", "重新登录", "去登录", "登录以继续",
                 "登录 MiniMax", "登录后继续")
        try:
            els = self.cua.elements(self.pid, self.window_id, max_elements=self.ax_budget,
                                    timeout_ms=self._ax_timeout())
        except Exception:
            return False
        b = self._window_bounds()
        H = b.get("height", 0)
        for e in els:
            if e.get("role") != "AXButton":
                continue
            lbl = str(e.get("label") or "").strip()
            if not lbl:
                continue
            if lbl in exact:
                return True
            if "登录" not in lbl or not b:
                continue
            f = e.get("frame") or {}
            rx = f.get("x", 0) - b.get("x", 0)
            ry = f.get("y", 0) - b.get("y", 0)
            if rx < 260 and ry > H - 140:
                return True
        return False

    def _menu_open(self):
        """用「查询式读取」判断用户菜单是否展开。

        注意：不能用全量读取判断 —— 该窗口的 AX 树在菜单展开时可达 500+ 节点，
        而驱动在低节点预算下只回传前 ~215 个节点，菜单（位于第 330+ 位）
        会被截断掉，导致误判为"菜单未打开"。
        """
        label = (self.cfg.get("ui") or {}).get("menu_item_label", "每日签到")
        els = self.cua.elements(self.pid, self.window_id, query=label,
                                max_elements=self.ax_budget)
        return any(e.get("role") == "AXMenuItem" for e in els)

    def _any_user_menu_open(self):
        """用户菜单是否处于展开状态（不论是否含目标项）。

        菜单是渲染出来的 DOM，残留的展开状态可能是缺少「每日签到」的旧快照，
        必须能识别出来并复位。
        """
        anchors = ((self.cfg.get("ui") or {}).get("menu_anchor_labels")
                   or ["退出登录", "每日签到", "用量"])
        for lbl in anchors:
            try:
                els = self.cua.elements(self.pid, self.window_id, query=lbl,
                                        max_elements=self.ax_budget)
            except cua_client.CuaError:
                continue
            if any(e.get("role") == "AXMenuItem" for e in els):
                return True
        return False

    def _reset_menu(self):
        """用 Esc 复位残留的用户菜单 / 面板。"""
        try:
            self.cua.press_key(self.pid, "escape")
        except Exception:
            return False
        time.sleep(0.8)
        return True

    def _try_open_menu_by(self, entry, action):
        """对账户入口执行一次动作，并**验证**菜单是否真的展开。

        action: 'axpress' | 'pixel'
        返回 True 表示菜单确实已展开。
        """
        label = str(entry.get("label") or "")
        if action == "axpress":
            self.log("尝试打开用户菜单（AXPress 账户入口 %r）" % label)
            try:
                self.cua.press(self.pid, entry.get("element_token"),
                               window_id=self.window_id)
            except cua_client.CuaError as e:
                self.log("AXPress 账户入口失败: %s" % e)
                return False
        else:
            frame = entry.get("frame") or {}
            self.log("尝试打开用户菜单（像素点击账户入口 %r）" % label)
            try:
                self.cua.click_frame(self.pid, self.window_id, frame)
            except cua_client.CuaError as e:
                self.log("像素点击账户入口失败: %s" % e)
                return False
        deadline = time.time() + self.menu_wait
        while time.time() < deadline:
            time.sleep(self.poll)
            if self._menu_open():
                self.log("用户菜单已确认展开")
                self._remember_account_label(label)
                return True
        self.log("该动作后未检测到菜单（AXPress 返回成功也不算数）")
        return False

    def _try_open_menu_by_ocr(self):
        """Vision OCR 辅助：左下角找不到 AX 账户入口时，用 OCR 定位并点击。

        只在**已知账户名**（配置给出或上次成功后记住）时使用，
        避免 OCR 把会话文案当成账户名。
        """
        known = self._known_account_label()
        if not known:
            return False
        cap, regions = self._ocr_bottom_left()
        if not regions:
            return False
        target = None
        for r in regions:
            if self._norm(r.get("text")) == self._norm(known):
                target = r
                break
        if target is None:
            return False
        x = int(target.get("x", 0) + target.get("w", 0) / 2.0)
        y = int(target.get("y", 0) + target.get("h", 0) / 2.0)
        self.log("OCR 定位到账户名 %r @(%d,%d)，像素点击" % (known, x, y))
        try:
            self.cua.click_pixels(self.pid, self.window_id, cap.get("capture_id"), x, y)
        except cua_client.CuaError as e:
            self.log("OCR 点击失败: %s" % e)
            return False
        deadline = time.time() + self.menu_wait
        while time.time() < deadline:
            time.sleep(self.poll)
            if self._menu_open():
                self.log("用户菜单已确认展开（OCR 路径）")
                return True
        return False

    def open_user_menu(self):
        """打开左下角用户菜单。

        采用**策略阶梯**：每一步动作都不同，且每步之后都用 AX 重新读树
        确认菜单里真的出现了「每日签到」——绝不把 AXPress 的成功返回
        当成"菜单已打开"。

          S1 展开侧边栏（AXPress 切换）→ AXPress 账户入口 → 验证
          S2 展开侧边栏（像素点击切换）→ 像素点击账户入口 → 验证
          S3 账户入口已可用时，直接像素点击 → 验证
          S4 Vision OCR 定位账户名 → 像素点击 → 验证
          全部失败 → 安全退出（UI_CHANGED），由上层发 iMessage 告知
        """
        if self._any_user_menu_open():
            self.log("检测到残留的用户菜单，先复位")
            self._reset_menu()

        # 未登录时侧边栏只有「登录」按钮，根本没有账户入口 —— 直接判失败，
        # 不去猜、不去点任何元素。
        if self._login_required():
            raise CheckinError(STATUS_LOGIN, "客户端处于未登录状态")

        # S1 / S2：先确保账户入口可点，再按两种动作分别尝试
        for expand_strategy in ("axpress", "pixel"):
            if expand_strategy == "axpress":
                self.ensure_sidebar_expanded()
            else:
                if not self._sidebar_expanded_by_us:
                    self.ensure_sidebar_expanded()
            entry, visible = self._account_entry_visible()
            if entry is None:
                self.log("未能在 AX 树中定位账户入口（不猜、不点任何文本）")
                continue
            action = "axpress" if expand_strategy == "axpress" else "pixel"
            if not visible:
                self.log("账户入口 %r 当前不可点（宽 %.0fpx），先展开侧边栏"
                         % (entry.get("label"),
                            (entry.get("frame") or {}).get("w", 0)))
                if not self.ensure_sidebar_expanded():
                    continue
                entry, visible = self._account_entry_visible()
                if entry is None or not visible:
                    continue
            if self._try_open_menu_by(entry, action):
                return True
            self._reset_menu()

        # S3：账户入口可能自己变可点了（客户端状态变化），再试一次像素点击
        entry, visible = self._account_entry_visible()
        if entry is not None and visible:
            if self._try_open_menu_by(entry, "pixel"):
                return True
            self._reset_menu()

        # S4：Vision OCR 兜底
        if self._try_open_menu_by_ocr():
            return True

        if self._login_required():
            raise CheckinError(STATUS_LOGIN, "客户端处于未登录状态")
        raise CheckinError(STATUS_UI_CHANGED,
                           "用户菜单未能打开（已依次尝试 4 种不同策略）")

    def open_checkin_panel(self):
        """展开「每日签到」面板。

        面板是「每日签到」菜单项的子面板。实测结论（0.47.9 驱动）：
          * AXShowMenu 只把动作派发出去，子面板并不展开；
          * 窗口作用域的 move_cursor 只移动代理光标，后台应用收不到 hover；
          * 对菜单项做一次**真实像素点击**可以稳定展开子面板。
        因此主路径是像素点击（坐标由 AX 帧动态换算，不是固定屏幕坐标），
        AXShowMenu 与悬停作为回退。
        """
        label = (self.cfg.get("ui") or {}).get("menu_item_label", "每日签到")

        state = self.read_panel()
        if state.get("login_required"):
            raise CheckinError(STATUS_LOGIN, "签到面板提示需要登录")
        if state.get("panel_open") and self._panel_state_complete(state):
            self.log("签到面板已处于展开状态，直接复用")
            return state

        for attempt in range(1, 3):
            item = self.cua.find_element(self.pid, self.window_id, label,
                                         role="AXMenuItem",
                                         max_elements=self.ax_budget)
            if item is None:
                item = self.cua.find_element(self.pid, self.window_id, label,
                                             max_elements=self.ax_budget)
            if item is None:
                raise CheckinError(STATUS_UI_CHANGED,
                                   "用户菜单中没有找到「%s」" % label)
            frame = item.get("frame") or {}
            self.log("展开「%s」面板（第 %d 次）" % (label, attempt))

            # 主路径：真实像素点击菜单项
            if frame:
                try:
                    r = self.cua.click_frame(self.pid, self.window_id, frame)
                    self.log("像素点击菜单项: %s"
                             % json.dumps(r.get("_pixel"), ensure_ascii=False))
                except cua_client.CuaError as e:
                    self.log("像素点击失败: %s" % e)
                state = self._wait_panel(label)
                if state is not None:
                    return state

            # 回退 1：AXShowMenu
            try:
                self.cua.show_menu(self.pid, self.window_id, label)
            except cua_client.CuaError as e:
                self.log("show_menu 失败: %s" % e)
            state = self._wait_panel(label)
            if state is not None:
                return state

            # 回退 2：悬停触发（子面板由 hover 展开）
            if frame:
                try:
                    hv = self.cua.hover_frame(self.pid, self.window_id, frame)
                    self.log("悬停回退: %s" % json.dumps(hv.get("_pixel"), ensure_ascii=False))
                except cua_client.CuaError as e:
                    self.log("悬停回退失败: %s" % e)
                state = self._wait_panel(label)
                if state is not None:
                    return state

            # 面板没开：复位菜单后重试一次（菜单可能是上一次遗留的旧状态）
            self._reset_menu()
            try:
                self.open_user_menu()
            except CheckinError:
                pass
        raise CheckinError(STATUS_UI_CHANGED, "「%s」面板未能展开" % label)

    def _wait_panel(self, label):
        """等待签到面板展开且状态读全；超时返回 None。

        只认「读全」的状态：面板刚展开时按钮可能还没渲染出来，
        那种半成品状态绝不能用来做签到/不签到的判断。
        """
        deadline = time.time() + self.panel_wait
        while time.time() < deadline:
            time.sleep(self.poll)
            state = self.read_panel()
            if state.get("login_required"):
                raise CheckinError(STATUS_LOGIN, "签到面板提示需要登录")
            if state.get("panel_open"):
                if self._panel_state_complete(state):
                    self.log("签到面板已打开：%s"
                             % json.dumps({k: v for k, v in state.items()
                                           if not k.startswith("_")},
                                          ensure_ascii=False))
                    return state
                self.log("面板已展开但状态尚未读全，继续等待")
        return None

    # -- 面板读取 ----------------------------------------------------
    @staticmethod
    def _panel_elements(els):
        """从 AX 树里筛出**签到面板自身**的元素。

        关键：绝不能在整个窗口的文本里搜关键词。用户自己的对话里就可能
        出现「今日已签到」「暂不可签到」「本轮已连续签到」等字样
        （本次故障排查中，这个 Skill 自己的对话就命中了），
        全局搜会把对话内容当成面板状态，出现 `already` 与 `unavailable`
        同时为真的自相矛盾结果。

        面板元素有明确的**角色特征**，据此识别不会受对话内容干扰：
          AXHeading「每日签到」          —— 面板标题
          AXList「签到进度」             —— 进度列表
          AXButton「今日已签到」          —— 已签到状态按钮
          AXButton「签到得 N」            —— 可领取状态按钮
          AXButton「暂不可签到」          —— 不可领取状态按钮
        """
        out = []
        for e in els or []:
            role = e.get("role")
            lbl = str(e.get("label") or "").strip()
            if role == "AXHeading" and lbl == "每日签到":
                out.append(e)
            elif role == "AXList" and "签到进度" in lbl:
                out.append(e)
            elif role == "AXButton" and (
                    lbl == "今日已签到"
                    or re.match(r"^签到得\s*[0-9][0-9,]*\s*(?:积分)?$", lbl)
                    or "暂不可签到" in lbl):
                out.append(e)
        return out

    @staticmethod
    def _panel_region(panel_els):
        """面板自身的包围盒（由面板元素自身的帧推出）。"""
        xs0, ys0, xs1, ys1 = None, None, None, None
        for e in panel_els or []:
            f = e.get("frame") or {}
            if not f or f.get("h", 0) <= 0:
                continue
            x, y = f.get("x", 0), f.get("y", 0)
            w, h = f.get("w", 0), f.get("h", 0)
            xs0 = x if xs0 is None else min(xs0, x)
            ys0 = y if ys0 is None else min(ys0, y)
            xs1 = (x + w) if xs1 is None else max(xs1, x + w)
            ys1 = (y + h) if ys1 is None else max(ys1, y + h)
        if xs0 is None:
            return None
        return (xs0, ys0, xs1, ys1)

    @staticmethod
    def _streak_from_panel(els, region):
        """从面板区域内解析「本轮已连续签到 N 天」的天数。

        面板里是三个独立节点：文案、纯数字、单位「天」，数字节点紧跟在
        文案右侧同一行。必须限制在面板区域内，避免命中对话里的同名文案。
        """
        if not region:
            return None
        rx0, ry0, rx1, ry1 = region
        anchor = None
        for e in els or []:
            if e.get("role") != "AXStaticText":
                continue
            if str(e.get("label") or "").strip() != "本轮已连续签到":
                continue
            f = e.get("frame") or {}
            x, y = f.get("x", 0), f.get("y", 0)
            if rx0 - 20 <= x <= rx1 + 20 and ry0 - 20 <= y <= ry1 + 20:
                anchor = (e, f)
                break
        if anchor is None:
            return None
        _e, f = anchor
        for o in els or []:
            if o.get("role") != "AXStaticText":
                continue
            ol = str(o.get("label") or "").strip()
            if not re.match(r"^[0-9]+$", ol):
                continue
            of = o.get("frame") or {}
            if of.get("x", -1) < f.get("x", 0):
                continue
            if abs(of.get("y", 0) - f.get("y", 0)) > 12:
                continue
            if not (rx0 - 20 <= of.get("x", 0) <= rx1 + 20):
                continue
            return int(ol)
        return None

    def read_panel(self):
        """读取签到面板的真实状态。

        三层保障：
          1) AX 读取 + **按角色**识别面板元素（不受对话文本干扰）；
          2) 面板已展开但关键字段还没渲染完时，等待一小会儿再读（渲染稳定等待）；
          3) 仍然读不全时用像素 OCR 兜底补齐。
        """
        state = self._read_panel_once()
        if state.get("panel_open") and not self._panel_state_complete(state):
            settle = float((self.cfg.get("ui") or {}).get("panel_settle_seconds", 6))
            deadline = time.time() + settle
            while time.time() < deadline:
                time.sleep(self.poll)
                state = self._read_panel_once()
                if self._panel_state_complete(state):
                    break
                if not state.get("panel_open"):
                    break
        if not self._panel_state_complete(state) or state.get("streak") is None:
            self.log("面板状态未读全（%s），AX 读到 %s"
                     % (json.dumps({k: v for k, v in state.items()
                                    if not k.startswith("_")},
                                   ensure_ascii=False),
                        json.dumps(state.get("_ax_labels") or [],
                                   ensure_ascii=False)))
            state = self._merge_ocr(state)
        return state

    @staticmethod
    def _panel_state_complete(state):
        """面板是否已经给出可判定的关键字段。

        面板刚展开时可能只有标题/进度条，按钮与文案还在渲染，
        这时读到的状态是不完整的，必须等它稳定。
        """
        if not state.get("panel_open"):
            return False
        return bool(state.get("already") or state.get("unavailable")
                    or state.get("points") is not None
                    or state.get("success_points") is not None)

    def _merge_ocr(self, state):
        """用像素 OCR 兜底补齐缺失字段。"""
        ocr = self.read_panel_by_ocr()
        if not ocr:
            return state
        for key in ("points", "streak", "success_points"):
            if state.get(key) is None and ocr.get(key) is not None:
                state[key] = ocr[key]
        if ocr.get("already"):
            state["already"] = True
        if ocr.get("unavailable"):
            state["unavailable"] = True
        state["panel_open"] = state["panel_open"] or ocr.get("panel_open", False)
        state["source"] = "ax+ocr"
        return state

    def _read_panel_once(self):
        timeout_ms = self._ax_timeout()
        els = self.cua.elements(self.pid, self.window_id, query="签到",
                                max_elements=self.ax_budget, timeout_ms=timeout_ms)
        if not els:
            els = self.cua.elements(self.pid, self.window_id,
                                    max_elements=self.ax_budget, timeout_ms=timeout_ms)

        # 只认客户端自己的界面元素（按钮/标题/列表），不看对话文本
        panel_els = self._panel_elements(els)
        region = self._panel_region(panel_els)
        buttons = [e for e in panel_els if e.get("role") == "AXButton"]
        headings = [e for e in panel_els if e.get("role") == "AXHeading"]
        lists = [e for e in panel_els if e.get("role") == "AXList"]
        panel_open = bool(headings or lists or buttons)

        if self._login_required():
            return {"panel_open": True, "already": False, "unavailable": False,
                    "points": None, "streak": None, "success_points": None,
                    "login_required": True}

        already = any(str(e.get("label") or "").strip() == "今日已签到"
                      for e in buttons)
        unavailable = any("暂不可签到" in str(e.get("label") or "")
                          for e in buttons)

        points = None
        for e in buttons:
            m = re.match(r"^签到得\s*([0-9][0-9,]*)\s*(?:积分)?$",
                         str(e.get("label") or "").strip())
            if m:
                points = int(m.group(1).replace(",", ""))
                break

        streak = self._streak_from_panel(els, region)
        if streak is None:
            # 查询式读取拿不到「本轮已连续签到」后面的数字节点（它是兄弟
            # 节点，query 过滤后不在结果里），再取一次全量 AX 树。
            full = self.cua.elements(self.pid, self.window_id,
                                     max_elements=self.ax_budget, timeout_ms=timeout_ms)
            streak = self._streak_from_panel(full, region)

        success_text = None
        for e in els:
            if e.get("role") != "AXStaticText":
                continue
            f = e.get("frame") or {}
            if region and not (region[0] - 20 <= f.get("x", 0) <= region[2] + 20):
                continue
            m = re.search(r"签到成功\s*\+?([0-9][0-9,]*)\s*积分",
                          str(e.get("label") or ""))
            if m:
                success_text = int(m.group(1).replace(",", ""))
                break

        state = {"panel_open": panel_open, "already": already,
                 "unavailable": unavailable, "points": points,
                 "streak": streak, "success_points": success_text}
        state["_ax_labels"] = [str(e.get("label") or "")[:24] for e in panel_els[:12]]
        return state

    # -- OCR 兜底 ------------------------------------------------------
    def _ocr_binary(self):
        """返回本地 OCR 辅助程序路径；不可用时返回 None。

        设置 MINIMAX_CHECKIN_DISABLE_OCR=1 可完全关闭 OCR 兜底
        （同时避免在测试或受限环境中触发编译）。
        """
        if os.environ.get("MINIMAX_CHECKIN_DISABLE_OCR") == "1":
            return None
        path = os.path.join(SKILL_ROOT, "scripts", "vision_ocr")
        if not os.path.isfile(path):
            build = os.path.join(SKILL_ROOT, "scripts", "build_vision_ocr.sh")
            if os.path.isfile(build):
                try:
                    subprocess.run(["/bin/bash", build], capture_output=True,
                                   timeout=180)
                except Exception:
                    pass
        return path if os.path.isfile(path) else None

    def _ocr(self, image_path, rect=None, scale=3):
        """对图片做中文 OCR，返回 [{text,conf,x,y,w,h}]（原图像素坐标）。"""
        binary = self._ocr_binary()
        if not binary:
            return []
        cmd = [binary, image_path]
        if rect:
            cmd += [str(int(rect[0])), str(int(rect[1])),
                    str(int(rect[2])), str(int(rect[3]))]
        cmd += [str(scale)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if proc.returncode != 0:
                return []
            return json.loads(proc.stdout or "[]")
        except Exception as e:
            self.log("OCR 调用失败: %s" % e)
            return []

    @staticmethod
    def _norm(text):
        """归一化 OCR 文本，消除常见误识别与空白。"""
        t = str(text or "")
        for a, b in (("己", "已"), ("末", "未"), ("犬", "大"), ("汨", "汨"),
                     (" ", ""), ("\u3000", ""), ("\n", "")):
            t = t.replace(a, b)
        return t

    def _ocr_tmpdir(self):
        """OCR 临时目录：0700 权限，用完即清。

        OCR 需要整窗截图，**必然包含窗口里其它内容**（例如会话正文）。
        因此截图只在识别期间存在于这个私有临时目录里，识别完立即删除，
        绝不长期留存在状态目录或日志目录中。
        """
        d = os.path.join(self.cfg["state_dir"], "ocr-tmp")
        ensure_private_dir(d)
        return d

    def _ocr_cleanup(self, *paths):
        """删除 OCR 截图（除非显式开启 ui.ocr_keep_images 调试开关）。"""
        if (self.cfg.get("ui") or {}).get("ocr_keep_images"):
            return
        for p in paths:
            try:
                if p and os.path.isfile(p):
                    os.remove(p)
            except OSError:
                pass

    def _ocr_bottom_left(self):
        """截取窗口左下角并 OCR，返回 (capture, regions)。

        裁剪区域按**窗口当前尺寸**动态计算（不是固定坐标）：
        左侧 account_column_limit 宽、底部 account_bottom_limit 高。

        截图用完即删：用 finally 保证**所有**返回路径与异常路径都会清理，
        不会因为某个提前 return 而把整窗截图留在磁盘上。
        """
        ui = self.cfg.get("ui") or {}
        col_limit = float(ui.get("account_column_limit", 120))
        bottom_limit = float(ui.get("account_bottom_limit", 60))
        b = self._window_bounds()
        if not b:
            return None, []
        tmpdir = self._ocr_tmpdir()
        img = os.path.join(tmpdir, "corner-%d.png" % os.getpid())
        try:
            cap = self.cua.capture_window(self.pid, self.window_id, img)
            if not cap.get("capture_id"):
                return None, []
            sw = cap.get("width") or b.get("width", 0)
            sh = cap.get("height") or b.get("height", 0)
            if not sw or not sh:
                return None, []
            sx = sw / float(b.get("width", sw))
            sy = sh / float(b.get("height", sh))
            rect = (0, int(sh - bottom_limit * sy) - 4,
                    int(col_limit * sx) + 8, int(bottom_limit * sy) + 8)
            regions = self._ocr(img, rect, scale=3)
            if not regions:
                return cap, []
            return cap, regions
        except cua_client.CuaError as e:
            self.log("OCR 截屏失败: %s" % e)
            return None, []
        finally:
            # 无论走哪条路径（含异常），截图都必须删除
            self._ocr_cleanup(img)

    def _ocr_panel_detail(self):
        """定位签到面板区域并放大 OCR。

        返回 (capture_id, 图片路径, 面板区域识别结果列表) 或 None。
        做法：
          1. 抓取窗口像素；
          2. 整图 OCR 找到「每日签到」的两个出现位置 —— 用户菜单里的那一个
             （靠左）与面板标题那一个（靠右）；
          3. 以面板标题为基准切出面板区域，放大后再 OCR。

        截图用完即删：清理放在 finally，保证任何提前返回 / 异常都不会把
        整窗截图留在磁盘上（整窗截图必然包含会话正文等隐私内容）。
        """
        tmpdir = self._ocr_tmpdir()
        img = os.path.join(tmpdir, "panel-%d.png" % os.getpid())
        try:
            cap = self.cua.capture_window(self.pid, self.window_id, img)
            if not cap.get("capture_id"):
                return None
            regions = self._ocr(img, None, scale=2)
            if not regions:
                return None
            # OCR 可能把图标与文字连成一行（如「🎁 每日签到」），用子串匹配
            titles = [r for r in regions
                      if "每日签到" in self._norm(r.get("text"))]
            if not titles:
                return None
            titles.sort(key=lambda r: r.get("x", 0))
            menu_title = titles[0]
            # 面板标题候选：菜单右侧的每一个「每日签到」。
            # 对话正文里也可能出现这四个字（本次排查就撞上过），
            # 因此按「标题字更大」优先，并逐个验证裁剪结果是否像签到面板。
            cands = [r for r in titles[1:]
                     if r.get("x", 0) > menu_title.get("x", 0) + 80]
            cands.sort(key=lambda r: (-r.get("h", 0), r.get("x", 0)))

            detail = []
            for panel_title in cands[:3]:
                px, py = panel_title.get("x", 0), panel_title.get("y", 0)
                rect = (max(0, int(px - 25)), max(0, int(py - 20)), 420, 240)
                got = self._ocr(img, rect, scale=3)
                if self._looks_like_panel(got):
                    detail = got
                    break
            if not detail and not cands:
                # 面板标题没被整图 OCR 抓到：改在菜单右侧区域放大再找
                mx = int(menu_title.get("x", 0))
                my = int(menu_title.get("y", 0))
                side = self._ocr(img, (max(0, mx + 80), max(0, my - 320),
                                       620, 420), scale=3)
                for r in side:
                    if "每日签到" in self._norm(r.get("text")):
                        detail = self._ocr(img, (max(0, int(r.get("x", 0)) - 25),
                                                 max(0, int(r.get("y", 0)) - 20),
                                                 420, 240), scale=3)
                        break
                if not detail:
                    # 仍找不到面板标题：直接把菜单右侧区域当作面板区域来读
                    detail = side
                    return cap.get("capture_id"), img, detail
            return cap.get("capture_id"), img, detail
        except Exception as e:
            self.log("OCR 面板定位失败: %s" % e)
            return None
        finally:
            # 无论走哪条路径（含异常与提前返回），截图都必须删除
            self._ocr_cleanup(img)

    def _looks_like_panel(self, regions):
        """OCR 裁剪结果是否像签到面板（含状态按钮或进度列表）。"""
        blob = " ".join(self._norm(r.get("text")) for r in regions or [])
        return any(k in blob for k in ("今日已签到", "签到得", "暂不可签到",
                                       "签到进度", "本轮已连续签到"))

    def read_panel_by_ocr(self):
        """用像素 OCR 读取签到面板（AX 遍历够不到时的兜底）。"""
        try:
            res = self._ocr_panel_detail()
            if not res:
                return None
            _cap_id, _img, detail = res
            blob = " ".join(self._norm(r.get("text")) for r in detail)

            out = {"panel_open": True, "already": False, "unavailable": False,
                   "points": None, "streak": None, "success_points": None,
                   "source": "ocr"}
            if "今日已签到" in blob:
                out["already"] = True
            if "暂不可签到" in blob:
                out["unavailable"] = True
            m = re.search(r"签到得\s*([0-9][0-9,]*)\s*积分?", blob)
            if m:
                out["points"] = int(m.group(1).replace(",", ""))
            m = re.search(r"已连续签到\s*([0-9]+)\s*天", blob)
            if m:
                out["streak"] = int(m.group(1))
            m = re.search(r"签到成功\s*\+?([0-9][0-9,]*)\s*积分", blob)
            if m:
                out["success_points"] = int(m.group(1).replace(",", ""))
            # 记录按钮像素位置，供点击兜底使用
            for r in detail:
                t = self._norm(r.get("text"))
                if t.startswith("今日已签到"):
                    out["_btn_already"] = r
                elif t.startswith("签到得"):
                    out["_btn_claim"] = r
            self.log("OCR 面板状态: %s" % json.dumps(
                {k: v for k, v in out.items() if not k.startswith("_")},
                ensure_ascii=False))
            return out
        except Exception as e:
            self.log("OCR 兜底读取失败: %s" % e)
            return None

    def find_claim_button(self):
        """定位「签到得 N」按钮（自身或最近的按钮祖先）。"""
        els = self.cua.elements(self.pid, self.window_id, max_elements=self.ax_budget,
                                timeout_ms=int((self.cfg.get("ui") or {}).get("ax_timeout_ms", 6000)))
        by_index = {}
        for e in els:
            by_index[e.get("element_index")] = e
        for e in els:
            lbl = str(e.get("label") or "")
            if not lbl.startswith("签到得"):
                continue
            if e.get("role") == "AXButton" and "AXPress" in (e.get("actions") or []):
                return e
            # 文本节点 → 向上找按钮祖先
            parent = e.get("parent_index")
            hops = 0
            while parent is not None and hops < 6:
                p = by_index.get(parent)
                if p is None:
                    break
                if p.get("role") == "AXButton" and "AXPress" in (p.get("actions") or []):
                    return p
                parent = p.get("parent_index")
                hops += 1
        return None

    def click_claim(self):
        btn = self.find_claim_button()
        if btn is not None:
            self.log("点击签到按钮（AX）：%r" % btn.get("label"))
            self.cua.press(self.pid, btn.get("element_token"),
                           window_id=self.window_id)
            return "ax"
        # AX 树里找不到时，用 OCR 定位按钮并按像素点击
        res = self._ocr_panel_detail()
        if not res:
            raise CheckinError(STATUS_UI_CHANGED, "未找到「签到得」按钮")
        cap_id, _img, detail = res
        for r in detail:
            if self._norm(r.get("text")).startswith("签到得"):
                x = int(r.get("x", 0) + r.get("w", 0) / 2.0)
                y = int(r.get("y", 0) + r.get("h", 0) / 2.0)
                self.log("点击签到按钮（OCR 像素）：%r @(%d,%d)"
                         % (r.get("text"), x, y))
                self.cua.click_pixels(self.pid, self.window_id, cap_id, x, y)
                return "ocr"
        raise CheckinError(STATUS_UI_CHANGED, "未找到「签到得」按钮")

    def close_menu(self):
        try:
            self.cua.press_key(self.pid, "escape")
        except Exception:
            pass


# ------------------------------------------------------------------ 主流程

def perform_checkin(cfg, ui, log):
    """执行一次签到流程，返回 (status, detail_dict)。"""
    # 权限闸门：辅助功能与屏幕录制缺一不可
    perms = ui.cua.ensure_gui_ready()
    if not (perms.get("accessibility") and perms.get("screen_recording")):
        raise CheckinError(
            STATUS_PERMISSION,
            "当前执行身份缺少「辅助功能」或「屏幕录制」权限")

    pid = ui.ensure_app()
    ui.pid = pid
    ui.attach_window()

    # 公告弹层会盖住「每日签到」子面板展开的位置，先关掉
    ui.dismiss_announcement()

    ui.open_user_menu()
    state = ui.open_checkin_panel()

    if state.get("already"):
        return STATUS_ALREADY, {"streak": state.get("streak"),
                                "points": None,
                                "note": "面板显示「今日已签到」，未做任何点击"}
    if state.get("unavailable"):
        return STATUS_FAILED, {"reason": "客户端显示「暂不可签到」",
                                "streak": state.get("streak")}

    points = state.get("points")
    if points is None:
        raise CheckinError(STATUS_UI_CHANGED, "面板未给出可领取积分信息")

    ui.click_claim()

    # 等待界面响应后重新读取确认
    deadline = time.time() + 30
    confirmed = None
    while time.time() < deadline:
        time.sleep(1.5)
        after = ui.read_panel()
        if after.get("success_points") is not None:
            confirmed = after
            break
        if after.get("already"):
            confirmed = after
            break
        if after.get("points") is None and after.get("panel_open"):
            confirmed = after
            break
    if confirmed is None:
        raise CheckinError(STATUS_FAILED, "点击后未能确认签到结果")

    if confirmed.get("success_points") is not None:
        return STATUS_SUCCESS, {"points": confirmed.get("success_points"),
                                "streak": confirmed.get("streak") or state.get("streak")}
    if confirmed.get("already"):
        return STATUS_SUCCESS, {"points": points,
                                "streak": confirmed.get("streak") or state.get("streak"),
                                "note": "面板回读为「今日已签到」"}
    raise CheckinError(STATUS_FAILED, "点击后签到状态未变化")


def run_with_retry(cfg, ui, log, attempts):
    backoff = cfg.get("retry_backoff_seconds") or [30]
    last_status, last_detail = STATUS_FAILED, {}
    for i in range(max(1, attempts)):
        try:
            status, detail = perform_checkin(cfg, ui, log)
            return status, detail
        except CheckinError as e:
            last_status, last_detail = e.status, {"reason": e.reason}
            log("第 %d 次尝试失败(%s): %s" % (i + 1, e.status, e.reason))
            # 重试前必须重新检查是否已经签到
            try:
                st = ui.read_panel()
                if st.get("already"):
                    log("重试前复查发现已签到，判定为 ALREADY_CHECKED_IN")
                    return STATUS_ALREADY, {"streak": st.get("streak"),
                                            "note": "重试前复查已签到"}
            except Exception:
                pass
            if e.status in (STATUS_LOGIN, STATUS_UI_CHANGED, STATUS_PERMISSION,
                            STATUS_SESSION):
                log("该错误不重试（%s）" % e.status)
                return last_status, last_detail
            if i + 1 < max(1, attempts):
                wait = backoff[min(i, len(backoff) - 1)]
                log("等待 %ds 后重试" % wait)
                time.sleep(wait)
        except cua_client.CuaError as e:
            last_status, last_detail = STATUS_FAILED, {"reason": "驱动错误: %s" % e}
            log("驱动错误: %s" % e)
            if i + 1 < max(1, attempts):
                time.sleep(backoff[min(i, len(backoff) - 1)])
    return last_status, last_detail


def build_message(result):
    status = result["status"]
    lines = ["【MiniMax Code 每日签到】", "状态：%s" % STATUS_TEXT.get(status, status)]
    if status == STATUS_SUCCESS:
        lines.append("时间：%s" % result.get("time"))
        if result.get("points") is not None:
            lines.append("今日获得积分：%s" % result["points"])
        else:
            lines.append("今日获得积分：未获取")
        if result.get("streak") is not None:
            lines.append("连续签到：第%d天" % result["streak"])
        else:
            lines.append("连续签到：未获取")
    elif status == STATUS_ALREADY:
        if result.get("streak") is not None:
            lines.append("连续签到：第%d天" % result["streak"])
    else:
        lines.append("原因：%s" % (result.get("reason") or "未提供"))
        advice = result.get("advice") or ADVICE.get(status)
        if advice:
            lines.append("处理建议：%s" % advice)
    lines.append("执行设备：%s" % result.get("device"))
    return "\n".join(lines)


# ------------------------------------------------------------------ 退出码
#
# 退出码只是**便捷信号**，权威状态始终是结果 JSON 里的 status 字段。
# 不要把 rc=0 单独当作「签到成功」的依据。

EXIT_OK = 0            # 签到成功 / 今日已签到 / 今日已执行过 / dry-run
EXIT_FAILED = 1        # 业务失败（签到未完成）
EXIT_USAGE = 2         # 参数或配置错误
EXIT_PERMISSION = 3    # 缺少辅助功能或屏幕录制权限
EXIT_LOGIN = 4         # 客户端需要重新登录
EXIT_UI_CHANGED = 5    # 客户端界面无法识别
EXIT_SESSION = 6       # 桌面会话不可用（锁屏/休眠）
EXIT_BUSY = 7          # 已有任务在执行（并发占用）

EXIT_BY_STATUS = {
    STATUS_SUCCESS: EXIT_OK,
    STATUS_ALREADY: EXIT_OK,
    STATUS_SKIPPED: EXIT_OK,
    STATUS_FAILED: EXIT_FAILED,
    STATUS_LOGIN: EXIT_LOGIN,
    STATUS_UI_CHANGED: EXIT_UI_CHANGED,
    STATUS_PERMISSION: EXIT_PERMISSION,
    STATUS_SESSION: EXIT_SESSION,
}


def exit_code_for(status):
    """状态 → 退出码。通知失败**不**改变退出码。"""
    return EXIT_BY_STATUS.get(status, EXIT_FAILED)


def main(argv=None):
    ap = argparse.ArgumentParser(description="MiniMax Code 每日自动签到")
    ap.add_argument("--config", default=None,
                    help="配置文件路径（默认取 MINIMAX_CHECKIN_CONFIG "
                         "或 <Skill 目录>/config/config.json）")
    ap.add_argument("--source", default="manual",
                    choices=["manual", "scheduled"], help="触发来源")
    ap.add_argument("--force", action="store_true",
                    help="忽略「今日已执行」标记，强制再跑一次")
    ap.add_argument("--dry-run", action="store_true",
                    help="只读取面板状态，不点击签到（不发通知、不写正式状态）")
    ap.add_argument("--no-notify", action="store_true", help="不发送通知")
    ap.add_argument("--notify-skip", action="store_true",
                    help="今日已执行被跳过时也发通知")
    ap.add_argument("--json", action="store_true", help="输出 JSON 结果")
    args = ap.parse_args(argv)

    # dry-run 硬约束：绝不发送通知
    if args.dry_run:
        args.no_notify = True

    cfg = load_config(args.config)
    ensure_private_dir(cfg["log_dir"])
    logfile = os.path.join(cfg["log_dir"], "minimax-code-daily-checkin.log")
    log = lambda m: log_line(logfile, m)
    # 通知配置：默认关闭（platform=none），收件人/地址/凭据全部来自外部配置
    ncfg = cfg.get("notify") or {}

    state_path, last_path, lock_path = state_paths(cfg)
    # dry-run 的结果落到独立文件，绝不覆盖正式签到结果
    result_path = dryrun_path(cfg) if args.dry_run else last_path

    lock = RunLock(lock_path)
    if not lock.acquire():
        log("已有签到任务在执行，本次退出（防并发）")
        if args.json:
            print(json.dumps({"status": "BUSY", "exit_code": EXIT_BUSY},
                             ensure_ascii=False))
        return EXIT_BUSY

    try:
        state = read_state(state_path)
        today = today_str()
        # dry-run 不领取任何东西，因此**不受**同日去重限制，始终展示当前面板
        already_today = (not args.force and not args.dry_run
                         and state.get("date") == today
                         and state.get("status") in (STATUS_SUCCESS, STATUS_ALREADY))
        if already_today:
            result = {"status": STATUS_SKIPPED, "date": today,
                      "time": now_str(), "device": cfg["device_name"],
                      "reason": "今日已执行过，未重复领取"}
            # exit_code 必须在**首次落盘前**就写好：任何读到结果文件的人
            # 都不该看到一个缺 exit_code 的半成品。
            result["exit_code"] = EXIT_OK
            log("今日已执行过（%s），跳过" % state.get("status"))
            write_json(result_path, result)
            if (not args.no_notify and ncfg.get("enabled", False)
                    and (args.notify_skip or args.source == "manual")):
                body = build_message(result)
                ok, detail = notify.send_with_retry(
                    "MiniMax Code 每日签到", body,
                    attempts=ncfg.get("attempts", 2),
                    platform=ncfg.get("platform", "none"),
                    config=ncfg)
                result["notify"] = {"ok": ok, "detail": detail}
                write_json(result_path, result)
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            return EXIT_OK

        # --- 执行路径选择 ------------------------------------------------
        # 1) 首选：复用官方 Computer Use 组件的 daemon（免窗口）
        # 2) 兜底：在当前进程内起 daemon（手动从终端执行时继承终端身份）
        #
        # 公开预览版**不做** Terminal 窗口转发：两条路径都拿不到 GUI 权限时，
        # 给出明确的失败结果并安全退出 —— 不弹临时窗口，也不做任何猜测。
        cua = None
        try:
            result = None
            try:
                cua = acquire_driver(cfg, log)
                perms = cua.ensure_gui_ready()
                if not (perms.get("accessibility") and perms.get("screen_recording")):
                    raise CheckinError(
                        STATUS_PERMISSION,
                        "当前执行身份缺少「辅助功能」或「屏幕录制」权限")
                ui = CheckinUI(cua, cfg, log)
                try:
                    ui.pid = ui.ensure_app()
                    ui.attach_window()
                    if args.dry_run:
                        ui.dismiss_announcement()
                        ui.open_user_menu()
                        st = ui.open_checkin_panel()
                        result = {"status": STATUS_SKIPPED, "date": today,
                                  "time": now_str(), "device": cfg["device_name"],
                                  "reason": "dry-run 未点击", "dry_run": True,
                                  "panel": st}
                        # exit_code 在首次落盘前就写好
                        result["exit_code"] = EXIT_OK
                        log("dry-run 面板状态: %s"
                            % json.dumps(st, ensure_ascii=False))
                        # 只写 dry-run 独立文件：不覆盖正式签到结果与状态
                        write_json(result_path, result)
                        if args.json:
                            print(json.dumps(result, ensure_ascii=False, indent=2))
                        return EXIT_OK
                    status, detail = run_with_retry(cfg, ui, log,
                                                   cfg.get("max_retries", 2))
                    result = {"status": status, "date": today, "time": now_str(),
                              "device": cfg["device_name"], "source": args.source}
                    result.update(detail or {})
                finally:
                    try:
                        ui.close_menu()
                    except Exception:
                        pass
                    # 还原用户原本的侧边栏折叠状态
                    try:
                        ui.restore_sidebar()
                    except Exception:
                        pass
            except CheckinError as e:
                log("执行失败(%s): %s" % (e.status, e.reason))
                result = {"status": e.status, "date": today, "time": now_str(),
                          "device": cfg["device_name"], "source": args.source,
                          "reason": e.reason}
            except cua_client.CuaError as e:
                log("驱动错误: %s" % e)
                result = {"status": STATUS_FAILED, "date": today,
                          "time": now_str(), "device": cfg["device_name"],
                          "source": args.source, "reason": "驱动错误: %s" % e}
        finally:
            if cua is not None:
                cua.stop_daemon()

        # --- 落盘 + 通知 ---------------------------------------------
        code = exit_code_for(result["status"])
        result["exit_code"] = code
        if not args.dry_run:
            write_json(state_path, {"date": result["date"], "status": result["status"],
                                    "time": result.get("time"),
                                    "points": result.get("points"),
                                    "streak": result.get("streak"),
                                    "reason": result.get("reason")})
        write_json(result_path, result)
        log("签到结果: %s %s" % (result["status"],
                                json.dumps(result, ensure_ascii=False)))

        if not args.no_notify and ncfg.get("enabled", False):
            body = build_message(result)
            ok, detail = notify.send_with_retry(
                "MiniMax Code 每日签到", body,
                attempts=ncfg.get("attempts", 2),
                platform=ncfg.get("platform", "none"),
                config=ncfg)
            result["notify"] = {"ok": ok, "detail": detail}
            write_json(result_path, result)
            log("通知结果: ok=%s %s" % (ok, detail))
            # 通知失败**不**改变退出码：签到本身可能已经成功

        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return code
    finally:
        lock.release()


def try_official_daemon(cfg, log):
    """尝试直接复用 MiniMax 官方 Computer Use 组件的 daemon（免窗口路径）。

    官方 daemon 由 `MiniMax Computer Use.app`（bundle `com.minimax.computer-use`）
    拉起，它的 TCC 责任进程是应用本身。只要用户给这个应用授予了
    「辅助功能」与「屏幕录制」，**任何调用方**（包括 launchd）都能通过它
    做界面自动化 —— 全程不弹窗口。

    返回可用的 CuaClient；不可用时返回 None（调用方退回「当前进程自起 daemon」）。

    本函数**不抛异常**：任何探测失败都只记录并返回 None，
    保证「官方 daemon 不可用」只是一次可预期的降级，而不是未捕获异常。
    """
    ui = cfg.get("ui") or {}
    if not ui.get("prefer_official_daemon", True):
        return None
    sock = ui.get("official_daemon_socket") or cua_client.default_socket()
    sock = os.path.expanduser(sock)
    if not os.path.exists(sock):
        log("官方 Cua daemon 未在监听（%s 不存在）" % sock)
        return None
    try:
        client = cua_client.CuaClient(
            socket_path=sock,
            session="minimax-daily-checkin-%d" % os.getpid(),
            logger=log,
            allow_daemon_restart=False)
    except Exception as e:
        # 驱动可执行文件找不到 / 不可执行 —— 官方 daemon 路径直接不可用
        log("官方 Cua daemon 客户端创建失败（%s）" % e)
        return None
    try:
        if not client.ping():
            log("官方 Cua daemon 无响应")
            return None
        perms = client.call("check_permissions", {})
    except Exception as e:
        log("官方 Cua daemon 探测失败（%s）" % e)
        return None
    if not (perms.get("accessibility") and perms.get("screen_recording")):
        log("官方 Cua daemon 权限不足")
        return None
    src = (perms.get("source") or {})
    bundle = src.get("bundle_id")
    if bundle and bundle != "com.minimax.computer-use":
        log("官方 Cua daemon 身份异常（%s）" % bundle)
        return None
    # 真实动作探针：确认这个 daemon 能响应动作类工具，而不只是权限查询
    try:
        client.call("list_apps", {})
    except Exception as e:
        log("官方 Cua daemon 动作探针失败（%s）" % e)
        return None
    log("复用官方 Computer Use 组件的 daemon（bundle=%s pid=%s），免窗口执行"
        % (bundle or "com.minimax.computer-use", src.get("pid")))
    return client


def acquire_driver(cfg, log):
    """取得一个可用的官方 Cua 客户端。

    顺序：
      1. 复用官方 Computer Use 组件的 daemon（免窗口）；
      2. 在当前进程内自起 daemon（手动从终端执行时继承终端身份）。

    公开预览版**不做** Terminal 窗口转发 —— 两条路径都拿不到驱动时，
    抛 CheckinError，由调用方生成明确的失败结果并安全退出。
    绝不向上抛未捕获异常。
    """
    cua = try_official_daemon(cfg, log)
    if cua is not None:
        return cua
    try:
        return cua_client.CuaClient(
            socket_path=os.path.join(cfg["state_dir"],
                                     "cua-%d.sock" % os.getpid()),
            session="minimax-daily-checkin-%d" % os.getpid(),
            logger=log)
    except Exception as e:
        raise CheckinError(STATUS_FAILED,
                           "官方 Cua Driver 不可用: %s" % e)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        sys.exit(EXIT_FAILED)
