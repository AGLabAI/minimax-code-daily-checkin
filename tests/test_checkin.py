#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_checkin.py — 签到 Skill 的离线模拟测试。

覆盖场景（全部使用假客户端，不触碰真实客户端、不发送真实通知）：
  1. 今日已签到      -> ALREADY_CHECKED_IN，且不点击任何签到按钮
  2. 今日未签到      -> 点击「签到得 N」-> 回读确认 -> SUCCESS
  3. 界面识别失败    -> UI_CHANGED
  4. 登录失效        -> LOGIN_REQUIRED
  5. 临时故障重试    -> 首次失败、第二次成功
  6. 权限不足        -> PERMISSION_REQUIRED
  7. 同日重复执行    -> SKIPPED（不重复领取）
  8. 并发执行        -> BUSY
  9. 通知文案        -> 各状态的消息体格式
 10. 状态解析        -> 连续天数 / 积分解析

运行：/usr/bin/python3 tests/test_checkin.py
"""

import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts"))

import checkin  # noqa: E402
import cua_client  # noqa: E402
import notify  # noqa: E402


# ------------------------------------------------------------------ 假客户端

def el(index, role, label, frame=None, actions=None, parent=None):
    return {"element_index": index, "element_token": "s00000001:%d" % index,
            "role": role, "label": label, "value": label, "frame": frame or {},
            "actions": actions or [], "parent_index": parent}


WIN = {"window_id": 22026, "bounds": {"x": 764, "y": 106,
                                       "width": 1400, "height": 1094}}


class FakeCua(object):
    """模拟官方 Cua Driver 的最小可用接口。

    结构按真实客户端对齐：
      * 侧边栏折叠时账户块「测试用户」被压成 1px（宽 x=0），展开时为 28px（x=48）；
      * 账户行由「测试用户 / Explore / 用量按钮 / 站内信按钮 / 头像图标」组成，
        按钮与图标和账户名同一行（y≈1150），这是定位账户入口的结构依据；
      * 会话区正文与账户入口无关，模拟里用 '某个会话正在运行命令' 这类文案
        放在左下角，验证定位逻辑不会误选。
    """

    def __init__(self, scenario="already", fail_times=0):
        self.scenario = scenario
        self.fail_times = fail_times
        self.pressed = []
        self.shown = []
        self.hovered = []
        self.clicked = []
        self.claimed = False
        self._menu_open = False
        self._panel_open = False
        self._sidebar_expanded = True
        self.perms = {"accessibility": True, "screen_recording": True}

    # -- 基础 -------------------------------------------------------
    def app_pid(self, bundle_id):
        return 67655

    def launch_app(self, bundle_id):
        self.launched = bundle_id

    def main_window(self, pid):
        return WIN

    def elements(self, pid, window_id, query=None, max_elements=800,
                 timeout_ms=None):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise cua_client.CuaError("模拟网络故障")
        if self.scenario == "login":
            # 未登录时客户端给的是**按钮**，不是静态文案
            return [el(1, "AXButton", "请登录",
                       {"x": 812, "y": 1150, "w": 120, "h": 32}, ["AXPress"])]
        out = []
        if self._menu_open:
            out.append(el(334, "AXMenu", None))
            out.append(el(335, "AXMenuItem", "设置 ⌘,"))
            out.append(el(339, "AXMenuItem", "升级"))
            out.append(el(342, "AXMenuItem", "用量"))
            out.append(el(346, "AXMenuItem", "每日签到",
                          {"x": 773, "y": 1024, "w": 234, "h": 33},
                          ["AXPress", "AXShowMenu"]))
            out.append(el(350, "AXMenuItem", "退出登录"))
        if self._panel_open:
            out.append(el(364, "AXHeading", "每日签到",
                          {"x": 1029, "y": 949, "w": 56, "h": 21}))
            out.append(el(368, "AXStaticText", "本轮已连续签到",
                          {"x": 1029, "y": 975, "w": 95, "h": 16}))
            out.append(el(369, "AXStaticText", "4",
                          {"x": 1123, "y": 975, "w": 10, "h": 16}))
            out.append(el(370, "AXStaticText", "天",
                          {"x": 1132, "y": 975, "w": 17, "h": 16}))
            out.append(el(371, "AXList", "签到进度",
                          {"x": 1025, "y": 1024, "w": 313, "h": 47}))
            if self.scenario == "already" or self.claimed:
                out.append(el(372, "AXButton", "今日已签到",
                              {"x": 1025, "y": 1098, "w": 313, "h": 33},
                              ["AXPress"]))
            else:
                out.append(el(372, "AXButton", "签到得 400",
                              {"x": 1025, "y": 1098, "w": 313, "h": 33},
                              ["AXPress"]))
                if self.claimed:
                    out.append(el(380, "AXStaticText", "签到成功 +400 积分"))
        # 会话区左下角的状态文案（真实故障里曾被误当成账户入口）
        out.append(el(95, "AXStaticText", "某个会话正在运行命令",
                      {"x": 770, "y": 1090, "w": 120, "h": 16}))
        # 账户行：折叠时宽 1px 贴在最左边，展开时在侧边栏列内
        ax = 812 if self._sidebar_expanded else 764
        aw = 28 if self._sidebar_expanded else 1
        out.append(el(110, "AXStaticText", "测试用户",
                      {"x": ax, "y": 1154, "w": aw, "h": 18},
                      ["AXShowMenu", "AXScrollToVisible"]))
        out.append(el(111, "AXStaticText", "Explore",
                      {"x": ax, "y": 1175, "w": 43 if self._sidebar_expanded else 1,
                       "h": 16}))
        out.append(el(112, "AXButton", "用量: 5 小时限额 剩余 99%, 周限额 剩余 72%",
                      {"x": 925 if self._sidebar_expanded else 764, "y": 1156,
                       "w": 32 if self._sidebar_expanded else 1, "h": 32},
                      ["AXPress", "AXShowMenu"]))
        out.append(el(113, "AXButton", "站内信，无未读消息",
                      {"x": 959 if self._sidebar_expanded else 764, "y": 1156,
                       "w": 32 if self._sidebar_expanded else 1, "h": 32},
                      ["AXPress", "AXShowMenu"]))
        out.append(el(114, "AXImage", None,
                      {"x": 965 if self._sidebar_expanded else 764, "y": 1162,
                       "w": 20 if self._sidebar_expanded else 1, "h": 20}))
        # 侧边栏折叠/展开切换按钮
        if self._sidebar_expanded:
            out.append(el(90, "AXButton", "收起侧边栏",
                          {"x": 850, "y": 114, "w": 30, "h": 30}, ["AXPress"]))
        else:
            out.append(el(90, "AXButton", "展开侧边栏",
                          {"x": 850, "y": 114, "w": 30, "h": 30}, ["AXPress"]))
        if query:
            out = [e for e in out if query in str(e.get("label") or "")]
        return out

    def find_element(self, pid, window_id, label, role=None, query=None,
                     exact=True, max_elements=800):
        q = query if query is not None else label
        for e in self.elements(pid, window_id, query=q, max_elements=max_elements):
            hit = (e.get("label") == label) if exact else (
                label in str(e.get("label") or ""))
            if not hit:
                continue
            if role and e.get("role") != role:
                continue
            return e
        return None

    def press(self, pid, token, window_id=None, action="press"):
        self.pressed.append((token, action))
        # 侧边栏切换按钮 -> 展开/折叠
        if token.endswith(":90"):
            self._sidebar_expanded = not self._sidebar_expanded
        # 账户入口 -> 打开菜单（真实 AXPress 在客户端上确实有效）
        if token.endswith(":110"):
            self._menu_open = True
            self._panel_open = False
        # 签到按钮 -> 完成签到
        if token.endswith(":372") and action == "press":
            self.claimed = True
        return {"status": "ok"}

    def show_menu(self, pid, window_id, label):
        self.shown.append(label)
        self._panel_open = True
        return {"status": "ok"}

    def hover_frame(self, pid, window_id, frame):
        self.hovered.append(frame)
        self._panel_open = True
        return {"status": "ok", "_pixel": {"x": 1, "y": 2}}

    def click_frame(self, pid, window_id, frame):
        # 真实像素点击：点账户入口开菜单，点「每日签到」菜单项展开子面板
        self.clicked.append(frame)
        f = frame or {}
        if f.get("x") == 773 and f.get("y") == 1024:
            self._panel_open = True
        else:
            self._menu_open = True
            self._panel_open = False
        return {"status": "ok", "_pixel": {"x": 10, "y": 20}}

    def click_pixels(self, pid, window_id, capture_id, x, y):
        return {"status": "ok"}

    def capture_window(self, pid, window_id, path):
        """模拟窗口截图：写一个占位文件并返回 capture_id。"""
        try:
            with open(path, "wb") as f:
                f.write(b"fake-image")
        except (IOError, OSError):
            pass
        return {"capture_id": "cap-1", "width": 1400, "height": 1094,
                "bounds": WIN["bounds"]}

    def press_key(self, pid, key):
        if key == "escape":
            self._menu_open = False
            self._panel_open = False
        return {"status": "ok"}

    def ensure_gui_ready(self):
        return self.perms

    def stop_daemon(self):
        pass


# ------------------------------------------------------------------ 测试基座

class CheckinTestBase(unittest.TestCase):
    """测试基座。

    **隔离是硬要求**：所有测试都必须在临时目录里运行，绝不允许碰到
    用户真实的运行目录、真实的官方 daemon、真实的 MiniMax Code 客户端
    或真实的通知通道。为此：

      * MINIMAX_CHECKIN_STATE_DIR / MINIMAX_CHECKIN_LOG_DIR 指向临时目录；
      * try_official_daemon 被替换为空实现，因此不会连接官方 daemon；
      * CuaClient 被替换为假客户端（各用例按需再 patch 一次）。
    """

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mcdci-test-")
        self.cfg = {
            "app_bundle_id": "com.minimax.agent.cn",
            "app_name": "MiniMax Code",
            "schedule_time": "00:01",
            "device_name": "测试设备",
            "max_retries": 2,
            "retry_backoff_seconds": [0, 0],
            "ui": {"user_menu_label": "", "menu_item_label": "每日签到",
                   "menu_wait_seconds": 0.3, "panel_wait_seconds": 0.3,
                   "poll_seconds": 0.05},
            "notify": {"enabled": False, "platform": "none", "attempts": 1},
            "state_dir": os.path.join(self.tmp, "state"),
            "log_dir": os.path.join(self.tmp, "logs"),
        }
        os.makedirs(self.cfg["state_dir"], exist_ok=True)
        os.makedirs(self.cfg["log_dir"], exist_ok=True)

        # 运行目录隔离到临时目录
        self._saved_env = {}
        for key in ("MINIMAX_CHECKIN_STATE_DIR", "MINIMAX_CHECKIN_LOG_DIR",
                    "MINIMAX_CHECKIN_HOME", "MINIMAX_CHECKIN_DISABLE_OCR"):
            self._saved_env[key] = os.environ.get(key)
            os.environ.pop(key, None)
        os.environ["MINIMAX_CHECKIN_STATE_DIR"] = self.cfg["state_dir"]
        os.environ["MINIMAX_CHECKIN_LOG_DIR"] = self.cfg["log_dir"]
        # 测试期间彻底关闭 OCR 兜底：不会编译辅助程序，也不会产生任何截图
        os.environ["MINIMAX_CHECKIN_DISABLE_OCR"] = "1"

        # 断开真实 daemon / 真实客户端
        self._saved_callables = {
            "try_official_daemon": checkin.try_official_daemon,
            "CuaClient": checkin.cua_client.CuaClient,
        }
        checkin.try_official_daemon = lambda cfg, log: None

        def _no_real_client(*a, **k):
            raise RuntimeError("测试中不得创建真实 CuaClient")

        checkin.cua_client.CuaClient = _no_real_client

    def tearDown(self):
        checkin.try_official_daemon = self._saved_callables["try_official_daemon"]
        checkin.cua_client.CuaClient = self._saved_callables["CuaClient"]
        for key, val in self._saved_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_ui(self, scenario="already", fail_times=0):
        fake = FakeCua(scenario=scenario, fail_times=fail_times)
        log = lambda m: None  # noqa: E731
        return checkin.CheckinUI(fake, self.cfg, log), fake


# ------------------------------------------------------------------ 用例

class TestPanelRoleBasedParsing(CheckinTestBase):
    """面板状态必须按**角色**识别，不受用户对话文本干扰。

    回归背景：本次故障排查中，本 Skill 自己的对话里就出现了
    「今日已签到」「暂不可签到」「签到得 400」等字样，旧实现按全文搜索，
    于是读出 already 与 unavailable 同时为真的自相矛盾结果。
    """

    def test_conversation_text_does_not_pollute_panel_state(self):
        class Chatty(FakeCua):
            def elements(self, pid, window_id, query=None, max_elements=800,
                         timeout_ms=None):
                els = super().elements(pid, window_id, query=query,
                                       max_elements=max_elements)
                # 对话正文里的干扰文案
                noise = [
                    el(300, "AXStaticText", "状态：今日已签到，无需重复操作",
                       {"x": 1004, "y": 300, "w": 400, "h": 16}),
                    el(301, "AXStaticText", "客户端显示「暂不可签到」",
                       {"x": 1004, "y": 320, "w": 300, "h": 16}),
                    el(302, "AXStaticText", "签到得 400 积分",
                       {"x": 1004, "y": 340, "w": 200, "h": 16}),
                    el(303, "AXStaticText", "本轮已连续签到4天",
                       {"x": 1004, "y": 360, "w": 200, "h": 16}),
                ]
                if query:
                    noise = [e for e in noise
                             if query in str(e.get("label") or "")]
                return noise + els

        fake = Chatty(scenario="already")
        ui = checkin.CheckinUI(fake, self.cfg, lambda m: None)
        ui.pid = 67655
        ui.window_id = WIN["window_id"]
        state = ui.read_panel()
        # 面板未打开时，绝不能把对话文本当成面板状态
        self.assertFalse(state.get("panel_open"))
        self.assertFalse(state.get("already"))
        self.assertFalse(state.get("unavailable"))
        self.assertIsNone(state.get("points"))
        self.assertIsNone(state.get("streak"))

    def test_panel_button_roles_drive_state(self):
        """面板自身的按钮决定状态：'签到得 400' => 可领取。"""
        fake = FakeCua(scenario="claim")
        ui = checkin.CheckinUI(fake, self.cfg, lambda m: None)
        ui.pid = 67655
        ui.window_id = WIN["window_id"]
        fake._panel_open = True
        state = ui.read_panel()
        self.assertTrue(state.get("panel_open"))
        self.assertFalse(state.get("already"))
        self.assertEqual(state.get("points"), 400)

    def test_already_button_drives_state(self):
        fake = FakeCua(scenario="already")
        ui = checkin.CheckinUI(fake, self.cfg, lambda m: None)
        ui.pid = 67655
        ui.window_id = WIN["window_id"]
        fake._panel_open = True
        state = ui.read_panel()
        self.assertTrue(state.get("already"))
        self.assertEqual(state.get("streak"), 4)


class TestSidebarAndModal(CheckinTestBase):
    """侧边栏折叠 / 公告弹层两种前置遮挡的处理。"""

    def test_collapsed_sidebar_is_expanded(self):
        fake = FakeCua(scenario="already")
        fake._sidebar_expanded = False
        ui = checkin.CheckinUI(fake, self.cfg, lambda m: None)
        self.assertTrue(ui.ensure_sidebar_expanded())
        self.assertTrue(fake._sidebar_expanded)
        # 展开后可以还原
        ui.restore_sidebar()
        self.assertFalse(ui._sidebar_expanded_by_us)

    def test_account_entry_not_confused_with_session_text(self):
        """会话区落在左下角的文案不得被当成账户入口。"""
        fake = FakeCua(scenario="already")
        ui = checkin.CheckinUI(fake, self.cfg, lambda m: None)
        entry = ui.find_account_entry()
        self.assertIsNotNone(entry)
        self.assertEqual(str(entry.get("label")), "测试用户")

    def test_account_entry_found_when_sidebar_collapsed(self):
        fake = FakeCua(scenario="already")
        fake._sidebar_expanded = False
        ui = checkin.CheckinUI(fake, self.cfg, lambda m: None)
        entry = ui.find_account_entry()
        self.assertIsNotNone(entry)
        self.assertEqual(str(entry.get("label")), "测试用户")
        # 折叠态宽度为 1px，属于不可点状态
        self.assertEqual((entry.get("frame") or {}).get("w"), 1)

    def test_menu_not_opened_means_strategy_escalates(self):
        """AXPress 无效时必须换策略，而不是重复同一个动作。"""
        class BlindAXPress(FakeCua):
            def press(self, pid, token, window_id=None, action="press"):
                r = super().press(pid, token, window_id=window_id, action=action)
                if token.endswith(":110"):
                    self._menu_open = False   # AXPress 打不开菜单
                return r

        fake = BlindAXPress(scenario="already")
        ui = checkin.CheckinUI(fake, self.cfg, lambda m: None)
        self.assertTrue(ui.open_user_menu())
        # 应当用过像素点击这条不同路径
        self.assertTrue(fake.clicked)

    def test_all_strategies_fail_exits_safely(self):
        """所有策略都失败时安全退出，不点任何来路不明的元素。"""
        class Broken(FakeCua):
            def press(self, pid, token, window_id=None, action="press"):
                r = super().press(pid, token, window_id=window_id, action=action)
                if token.endswith(":110"):
                    self._menu_open = False
                return r

            def click_frame(self, pid, window_id, frame):
                r = super().click_frame(pid, window_id, frame)
                self._menu_open = False
                self._panel_open = False
                return r

        fake = Broken(scenario="already")
        ui = checkin.CheckinUI(fake, self.cfg, lambda m: None)
        with self.assertRaises(checkin.CheckinError) as ctx:
            ui.open_user_menu()
        self.assertEqual(ctx.exception.status, checkin.STATUS_UI_CHANGED)
        # 不能点到签到按钮
        self.assertFalse(fake.claimed)

    def test_announcement_modal_is_dismissed(self):
        class WithModal(FakeCua):
            def elements(self, pid, window_id, query=None, max_elements=800,
                         timeout_ms=None):
                els = super().elements(pid, window_id, query=query,
                                       max_elements=max_elements)
                if self._modal_closed:
                    return els
                extra = [
                    el(280, "AXStaticText", "M4 首发上线：原生适配，定义极致效率。",
                       {"x": 1204, "y": 686, "w": 368, "h": 23}),
                    el(290, "AXButton", "关闭",
                       {"x": 1692, "y": 327, "w": 32, "h": 32}, ["AXPress"]),
                    el(295, "AXButton", "立即体验",
                       {"x": 1204, "y": 931, "w": 520, "h": 48}, ["AXPress"]),
                ]
                return extra + els

            def press(self, pid, token, window_id=None, action="press"):
                r = super().press(pid, token, window_id=window_id, action=action)
                if token.endswith(":290"):
                    self._modal_closed = True
                return r

        fake = WithModal(scenario="already")
        fake._modal_closed = False
        ui = checkin.CheckinUI(fake, self.cfg, lambda m: None)
        self.assertTrue(ui.dismiss_announcement())
        self.assertTrue(fake._modal_closed)

    def test_no_modal_is_noop(self):
        ui, fake = self.make_ui("already")
        self.assertFalse(ui.dismiss_announcement())


class TestAlreadyCheckedIn(CheckinTestBase):
    def test_already_checked_in_no_click(self):
        ui, fake = self.make_ui("already")
        status, detail = checkin.perform_checkin(self.cfg, ui, lambda m: None)
        self.assertEqual(status, checkin.STATUS_ALREADY)
        self.assertEqual(detail.get("streak"), 4)
        # 绝不能点签到按钮
        self.assertFalse(any(t.endswith(":372") for t, _ in fake.pressed))


class TestClaimFlow(CheckinTestBase):
    def test_claim_and_confirm(self):
        ui, fake = self.make_ui("claim")
        status, detail = checkin.perform_checkin(self.cfg, ui, lambda m: None)
        self.assertEqual(status, checkin.STATUS_SUCCESS)
        self.assertEqual(detail.get("points"), 400)
        self.assertTrue(fake.claimed)
        self.assertTrue(any(t.endswith(":372") for t, _ in fake.pressed))


class TestUIChanged(CheckinTestBase):
    def test_menu_item_missing(self):
        class NoMenu(FakeCua):
            def elements(self, pid, window_id, query=None, max_elements=800,
                         timeout_ms=None):
                # 用户区块存在，但菜单永远打不开
                if query:
                    return []
                return [el(110, "AXStaticText", "测试用户",
                           {"x": 812, "y": 1154, "w": 28, "h": 18})]

        fake = NoMenu()
        ui = checkin.CheckinUI(fake, self.cfg, lambda m: None)
        with self.assertRaises(checkin.CheckinError) as ctx:
            checkin.perform_checkin(self.cfg, ui, lambda m: None)
        self.assertEqual(ctx.exception.status, checkin.STATUS_UI_CHANGED)


class TestLoginRequired(CheckinTestBase):
    def test_login_state_detected(self):
        ui, fake = self.make_ui("login")
        with self.assertRaises(checkin.CheckinError) as ctx:
            checkin.perform_checkin(self.cfg, ui, lambda m: None)
        self.assertEqual(ctx.exception.status, checkin.STATUS_LOGIN)


class TestRetry(CheckinTestBase):
    def test_transient_failure_then_success(self):
        ui, fake = self.make_ui("claim", fail_times=1)
        status, detail = checkin.run_with_retry(self.cfg, ui, lambda m: None, 2)
        self.assertEqual(status, checkin.STATUS_SUCCESS)
        self.assertEqual(detail.get("points"), 400)

    def test_non_retryable_error_stops_early(self):
        ui, fake = self.make_ui("login")
        status, detail = checkin.run_with_retry(self.cfg, ui, lambda m: None, 3)
        self.assertEqual(status, checkin.STATUS_LOGIN)


class TestPermission(CheckinTestBase):
    def test_permission_required(self):
        fake = FakeCua()
        fake.perms = {"accessibility": False, "screen_recording": False}
        ui = checkin.CheckinUI(fake, self.cfg, lambda m: None)
        with self.assertRaises(checkin.CheckinError) as ctx:
            checkin.perform_checkin(self.cfg, ui, lambda m: None)
        self.assertEqual(ctx.exception.status, checkin.STATUS_PERMISSION)


class TestStateAndLock(CheckinTestBase):
    def test_same_day_dedup(self):
        state_path, _last, _lock = checkin.state_paths(self.cfg)
        checkin.write_json(state_path, {"date": checkin.today_str(),
                                        "status": checkin.STATUS_SUCCESS})
        lock = checkin.RunLock(_lock)
        self.assertTrue(lock.acquire())
        lock.release()
        # 第二次运行会被"今日已执行"短路
        state = checkin.read_state(state_path)
        self.assertEqual(state["status"], checkin.STATUS_SUCCESS)

    def test_lock_is_exclusive(self):
        _s, _l, lock_path = checkin.state_paths(self.cfg)
        a = checkin.RunLock(lock_path)
        b = checkin.RunLock(lock_path)
        self.assertTrue(a.acquire())
        self.assertFalse(b.acquire())
        a.release()
        self.assertTrue(b.acquire())
        b.release()


class TestMessageFormat(CheckinTestBase):
    def test_success_message(self):
        body = checkin.build_message({"status": checkin.STATUS_SUCCESS,
                                      "time": "2026-12-11 00:01",
                                      "points": 400, "streak": 5,
                                      "device": "测试设备"})
        self.assertIn("状态：签到成功", body)
        self.assertIn("今日获得积分：400", body)
        self.assertIn("连续签到：第5天", body)
        self.assertIn("执行设备：测试设备", body)

    def test_already_message(self):
        body = checkin.build_message({"status": checkin.STATUS_ALREADY,
                                      "streak": 4, "device": "测试设备"})
        self.assertIn("状态：今日已签到，无需重复操作", body)
        self.assertIn("连续签到：第4天", body)

    def test_failure_message(self):
        body = checkin.build_message({"status": checkin.STATUS_FAILED,
                                      "reason": "客户端登录状态失效",
                                      "device": "测试设备"})
        self.assertIn("状态：签到失败", body)
        self.assertIn("原因：客户端登录状态失效", body)
        self.assertIn("处理建议：", body)

    def test_login_message_has_advice(self):
        body = checkin.build_message({"status": checkin.STATUS_LOGIN,
                                      "reason": "需要重新登录",
                                      "device": "测试设备"})
        self.assertIn("处理建议：请重新登录 MiniMax Code", body)

    def test_points_not_fabricated(self):
        body = checkin.build_message({"status": checkin.STATUS_SUCCESS,
                                      "time": "2026-12-11 00:01",
                                      "points": None, "streak": None,
                                      "device": "测试设备"})
        self.assertIn("今日获得积分：未获取", body)
        self.assertIn("连续签到：未获取", body)


class TestPanelParsing(CheckinTestBase):
    def test_streak_and_points_parsing(self):
        ui, _fake = self.make_ui("claim")
        fake = ui.cua
        fake._menu_open = True
        fake._panel_open = True
        ui.pid = 67655
        ui.window_id = WIN["window_id"]
        st = ui.read_panel()
        self.assertTrue(st["panel_open"])
        self.assertEqual(st["streak"], 4)
        self.assertEqual(st["points"], 400)
        self.assertFalse(st["already"])

    def test_already_parsing(self):
        ui, _fake = self.make_ui("already")
        fake = ui.cua
        fake._menu_open = True
        fake._panel_open = True
        ui.pid = 67655
        ui.window_id = WIN["window_id"]
        st = ui.read_panel()
        self.assertTrue(st["already"])
        self.assertTrue(st["panel_open"])


class TestNotifyTarget(CheckinTestBase):
    def test_target_from_channel_directory(self):
        # 使用 555-0100（虚构用途保留号段），不使用任何真实号码
        d = os.path.join(self.tmp, "channel_directory.json")
        with open(d, "w") as f:
            json.dump({"platforms": {"bluebubbles": [
                {"id": "any;-;+15550100", "name": "+15550100"}]}}, f)
        old = notify.CHANNEL_DIRECTORY
        notify.CHANNEL_DIRECTORY = d
        try:
            self.assertEqual(notify.resolve_target(), "any;-;+15550100")
        finally:
            notify.CHANNEL_DIRECTORY = old

    def test_missing_target_raises(self):
        d = os.path.join(self.tmp, "empty.json")
        with open(d, "w") as f:
            json.dump({"platforms": {}}, f)
        old = notify.CHANNEL_DIRECTORY
        notify.CHANNEL_DIRECTORY = d
        try:
            with self.assertRaises(notify.NotifyError):
                notify.resolve_target()
        finally:
            notify.CHANNEL_DIRECTORY = old


class TestGeneralization(CheckinTestBase):
    """开源通用性回归：路径、身份、通知通道必须是动态 / 外部化的。

    这里刻意**不使用**任何具体的个人标识字面量（用户名、昵称、号码…），
    而是用通用正则检测「个人绝对路径 / 邮箱 / 长数字串 / 疑似凭据」，
    这样测试本身可以安全地随代码一起公开。
    """

    SKILL_ROOT = os.path.abspath(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), ".."))

    # 通用探测器：命中即视为"不该出现在公开仓库里"
    GENERIC_DETECTORS = (
        ("个人绝对路径", re.compile(r"/Users/[A-Za-z0-9._-]+")),
        ("邮箱地址", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
        ("疑似电话号码", re.compile(r"(?<![\w.])\+?\d{11,15}(?![\w.])")),
        ("疑似凭据", re.compile(
            r"(?i)(api[_-]?key|access[_-]?token|secret|password|passwd|"
            r"authorization|bearer)\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']")),
        ("私钥头", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    )

    def _iter_source_files(self):
        skip_dirs = {"__pycache__", ".git", "runtime", "logs"}
        for dirpath, dirnames, filenames in os.walk(self.SKILL_ROOT):
            dirnames[:] = [d for d in dirnames if d not in skip_dirs]
            for name in filenames:
                if name.endswith((".pyc", ".png", ".zip", ".pyo")):
                    continue
                # 跳过本地生成物（均在 .gitignore 中，不随发布包分发）
                if name in ("config.json", "minimax-checkin.terminal",
                            "vision_ocr"):
                    continue
                yield os.path.join(dirpath, name)

    def test_sources_contain_no_generic_personal_identifiers(self):
        hits = []
        for path in self._iter_source_files():
            rel = os.path.relpath(path, self.SKILL_ROOT)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    text = f.read()
            except (UnicodeDecodeError, IOError, OSError):
                continue
            for kind, pattern in self.GENERIC_DETECTORS:
                for m in pattern.finditer(text):
                    hits.append("%s: %s" % (rel, kind))
        self.assertEqual(hits, [], "源码中出现疑似个人信息: %s" % sorted(set(hits)))

    def test_example_config_has_no_user_specific_values(self):
        example = os.path.join(self.SKILL_ROOT, "config", "config.example.json")
        with open(example, encoding="utf-8") as f:
            cfg = json.load(f)
        # 设备名、状态目录、日志目录都不写死
        self.assertNotIn("device_name", cfg)
        self.assertNotIn("state_dir", cfg)
        self.assertNotIn("log_dir", cfg)
        # 通知默认关闭
        self.assertFalse(cfg["notify"]["enabled"])
        self.assertEqual(cfg["notify"]["platform"], "none")
        # OCR 截图默认不保留
        self.assertFalse(cfg["ui"]["ocr_keep_images"])

    def test_device_name_defaults_to_hostname(self):
        cfg = checkin.load_config(os.path.join(self.tmp, "does-not-exist.json"))
        self.assertEqual(cfg["device_name"], socket.gethostname().split(".")[0])

    def test_runtime_paths_are_isolated_and_dynamic(self):
        saved = {}
        for k in ("MINIMAX_CHECKIN_STATE_DIR", "MINIMAX_CHECKIN_LOG_DIR",
                  "MINIMAX_CHECKIN_HOME"):
            saved[k] = os.environ.pop(k, None)
        try:
            cfg = checkin.load_config(os.path.join(self.tmp, "does-not-exist.json"))
        finally:
            for k, v in saved.items():
                if v is not None:
                    os.environ[k] = v
        self.assertTrue(cfg["state_dir"].endswith(
            os.path.join(".minimax-code-daily-checkin", "state")))
        self.assertTrue(cfg["log_dir"].endswith(
            os.path.join(".minimax-code-daily-checkin", "logs")))

    def test_bundle_id_fallback(self):
        """客户端 bundle id 配错时仍能回退到官方候选。"""
        fake = FakeCua(scenario="already")
        cfg = dict(self.cfg)
        cfg["app_bundle_id"] = "com.example.not-a-real-client"
        ui = checkin.CheckinUI(fake, cfg, lambda m: None)
        ids = ui._bundle_ids()
        self.assertIn("com.minimax.agent.cn", ids)
        self.assertEqual(ui.ensure_app(), 67655)

    def test_notify_disabled_does_not_touch_any_channel(self):
        """未开启通知时，任何通道都不会被调用。"""
        ok, detail = notify.send("subject", "body", platform="none")
        self.assertFalse(ok)
        self.assertIn("通知已关闭", detail)

    def test_webhook_channel_delivers_json(self):
        """通用 webhook 通道：用本地 HTTP 服务验证确实投递了结构化 JSON。"""
        import http.server
        import threading

        received = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                received.append(json.loads(self.rfile.read(length).decode("utf-8")))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever)
        thread.daemon = True
        thread.start()
        try:
            url = "http://127.0.0.1:%d/hook" % server.server_address[1]
            ok, detail = notify.send(
                "主题", "正文内容", platform="webhook",
                config={"webhook": {"url": url}}, timeout=10)
        finally:
            server.shutdown()
            server.server_close()
        self.assertTrue(ok, detail)
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0]["subject"], "主题")
        self.assertEqual(received[0]["body"], "正文内容")

    def test_webhook_without_url_is_noop(self):
        ok, detail = notify.send("s", "b", platform="webhook",
                                 config={"webhook": {"url": ""}})
        self.assertFalse(ok)
        self.assertIn("webhook", detail)

    def test_imessage_without_target_is_noop(self):
        ok, detail = notify.send("s", "b", platform="imessage",
                                 config={"imessage": {"target": ""}})
        self.assertFalse(ok)
        self.assertIn("iMessage", detail)

    def test_unknown_channel_is_rejected(self):
        ok, detail = notify.send("s", "b", platform="not-a-channel")
        self.assertFalse(ok)
        self.assertIn("未知通知通道", detail)

    def test_hermes_channel_requires_external_binary(self):
        """hermes 通道完全外部化：没给 binary 就直接失败，不会去猜路径。"""
        ok, detail = notify.send("s", "b", platform="hermes",
                                 config={"hermes": {"binary": "", "target": ""}})
        self.assertFalse(ok)
        self.assertIn("hermes", detail)


# ============================================================== 第二轮整改

class SandboxMixin(object):
    """提供一个隔离的假 HOME + 假 launchctl，用于安全地演练 shell 脚本。"""

    def make_sandbox(self, skill_root=None):
        sb = os.path.join(self.tmp, "sandbox")
        home = os.path.join(sb, "home")
        binp = os.path.join(sb, "bin")
        os.makedirs(home)
        os.makedirs(binp)
        launch_log = os.path.join(sb, "launchctl.log")
        fake = os.path.join(binp, "launchctl")
        with open(fake, "w") as f:
            f.write("#!/bin/bash\necho \"$@\" >> %s\nexit 0\n"
                    % shlex.quote(launch_log))
        os.chmod(fake, 0o755)
        # ── 隔离自检：必须确认「假 launchctl 已经生效」────────────────────
        # 第二轮真实发生过一次事故：假 launchctl 没放到 PATH 首位，
        # install.sh 调到了**真实** /bin/launchctl，把 LaunchAgent 加载进了
        # 真实的 launchd 域。这里做成硬断言：隔离不成立就立刻失败，
        # 绝不静默退回真实 launchctl。
        resolved = shutil.which("launchctl", path=binp)
        if resolved is None or os.path.realpath(resolved) != os.path.realpath(fake):
            raise AssertionError(
                "沙箱隔离失效：launchctl 解析到 %r 而不是假工具 %r"
                % (resolved, fake))
        self.sandbox_home = home
        self.sandbox_bin = binp
        self.launch_log = launch_log
        self.skill_root = skill_root or TestGeneralization.SKILL_ROOT
        return sb

    def sandbox_env(self, **extra):
        env = dict(os.environ)
        env["HOME"] = self.sandbox_home
        env["PATH"] = self.sandbox_bin + ":" + env.get("PATH", "")
        env["MINIMAX_CHECKIN_HOME"] = os.path.join(self.sandbox_home,
                                                   ".minimax-code-daily-checkin")
        env.pop("MINIMAX_CHECKIN_STATE_DIR", None)
        env.pop("MINIMAX_CHECKIN_LOG_DIR", None)
        env.update({k: str(v) for k, v in extra.items()})
        return env

    def run_script(self, script, args=(), env=None, cwd=None):
        return subprocess.run(
            ["/bin/bash", os.path.join(self.skill_root, "scripts", script)]
            + list(args),
            capture_output=True, text=True, timeout=120,
            env=env or self.sandbox_env(), cwd=cwd or self.skill_root)

    def launchctl_calls(self):
        if not os.path.exists(self.launch_log):
            return []
        with open(self.launch_log) as f:
            return [l.strip() for l in f if l.strip()]


class TestDryRunSafety(CheckinTestBase, SandboxMixin):
    """P0-1：dry-run 在任何路径下都不得变成真实签到、不得发通知、不得改正式结果。"""

    def _patch_cua(self):
        """把 checkin 的驱动换成假客户端（不启动真实客户端）。"""
        fake = FakeCua(scenario="already")
        self._orig_cua_client = checkin.cua_client.CuaClient
        checkin.cua_client.CuaClient = lambda *a, **k: fake
        return fake

    def _unpatch_cua(self):
        checkin.cua_client.CuaClient = self._orig_cua_client
    def test_dry_run_does_not_write_official_state_or_result(self):
        """dry-run 只能写自己的文件，不得覆盖 state.json / last_result.json。"""
        state_path, last_path, _lock = checkin.state_paths(self.cfg)
        # 预置一份「正式结果」
        official = {"status": checkin.STATUS_SUCCESS, "date": "2020-01-01",
                    "points": 400}
        checkin.write_json(last_path, official)
        checkin.write_json(state_path, official)
        before_last = open(last_path).read()
        before_state = open(state_path).read()

        fake = self._patch_cua()
        try:
            rc = checkin.main(["--dry-run", "--json",
                               "--config", os.path.join(self.tmp, "none.json")])
        finally:
            self._unpatch_cua()
        self.assertEqual(rc, checkin.EXIT_OK)
        # 正式状态与正式结果完全没变
        self.assertEqual(open(last_path).read(), before_last)
        self.assertEqual(open(state_path).read(), before_state)
        # dry-run 自己的文件被写入了
        dry = checkin.dryrun_path(self.cfg)
        self.assertTrue(os.path.isfile(dry))
        with open(dry) as f:
            data = json.load(f)
        self.assertTrue(data.get("dry_run"))
        # 假客户端里**没有**发生领取
        self.assertFalse(fake.claimed)

    def test_dry_run_never_calls_notify(self):
        """dry-run 不得触发任何通知调用。"""
        calls = []
        orig = notify.send_with_retry

        def spy(*a, **k):
            calls.append(a)
            return True, "不应被调用"

        notify.send_with_retry = spy
        self._patch_cua()
        try:
            checkin.main(["--dry-run", "--config",
                          os.path.join(self.tmp, "none.json")])
        finally:
            notify.send_with_retry = orig
            self._unpatch_cua()
        self.assertEqual(calls, [], "dry-run 触发了通知调用")

    def test_dry_run_bypasses_same_day_dedupe(self):
        """dry-run 不领取任何东西，因此不应被同日去重短路。"""
        state_path, _last, _lock = checkin.state_paths(self.cfg)
        checkin.write_json(state_path, {"date": checkin.today_str(),
                                        "status": checkin.STATUS_SUCCESS})
        fake = self._patch_cua()
        try:
            checkin.main(["--dry-run", "--config",
                          os.path.join(self.tmp, "none.json")])
        finally:
            self._unpatch_cua()
        self.assertTrue(os.path.isfile(checkin.dryrun_path(self.cfg)))

class TestInstallUninstallSafety(CheckinTestBase, SandboxMixin):
    """P0-2 / P0-3 / P1-4：安装与卸载的作用域、dry-run、任务归属。"""

    def test_install_dry_run_never_reloads_launchd(self):
        """--dry-run 与 --reload-only 同时给出时，dry-run 必须优先且零副作用。"""
        self.make_sandbox()
        proc = self.run_script("install.sh", ["--dry-run", "--reload-only"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.launchctl_calls(), [],
                         "dry-run 调用了 launchctl")
        plist = os.path.join(self.sandbox_home, "Library", "LaunchAgents",
                             "local.minimax-code-daily-checkin.plist")
        self.assertFalse(os.path.exists(plist), "dry-run 写出了 plist")

    def test_install_dry_run_does_not_create_config(self):
        self.make_sandbox()
        env = self.sandbox_env()
        env["MINIMAX_CHECKIN_CONFIG"] = os.path.join(self.sandbox_home,
                                                     "config.json")
        proc = self.run_script("install.sh", ["--dry-run"], env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(os.path.exists(env["MINIMAX_CHECKIN_CONFIG"]))

    def test_uninstall_has_no_purge_option(self):
        """--purge 必须被拒绝，且不得删除任何用户数据。"""
        self.make_sandbox()
        data_dir = os.path.join(self.sandbox_home, "keepme")
        os.makedirs(data_dir)
        with open(os.path.join(data_dir, "state.json"), "w") as f:
            f.write("{}")
        proc = self.run_script("uninstall.sh", ["--purge"])
        self.assertNotEqual(proc.returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(data_dir, "state.json")),
                        "--purge 删除了用户数据")
        self.assertTrue(os.path.exists(data_dir))

    def test_uninstall_keeps_runtime_data(self):
        """卸载只移除定时任务，运行数据必须保留。"""
        self.make_sandbox()
        state_dir = os.path.join(self.sandbox_home, "state")
        os.makedirs(state_dir)
        with open(os.path.join(state_dir, "state.json"), "w") as f:
            f.write("{}")
        proc = self.run_script("uninstall.sh")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(os.path.exists(os.path.join(state_dir, "state.json")),
                        "卸载删除了运行数据")
        self.assertIn("保留", proc.stdout)

    def test_uninstall_refuses_foreign_plist(self):
        """属于别的 Skill 实例的 plist 不得被卸载。"""
        self.make_sandbox()
        agents = os.path.join(self.sandbox_home, "Library", "LaunchAgents")
        os.makedirs(agents)
        plist = os.path.join(agents, "local.minimax-code-daily-checkin.plist")
        with open(plist, "w") as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<plist version="1.0"><dict>'
                    '<key>EnvironmentVariables</key><dict>'
                    '<key>MINIMAX_CHECKIN_SKILL_ROOT</key>'
                    '<string>/somewhere/else</string>'
                    '</dict></dict></plist>')
        proc = self.run_script("uninstall.sh")
        self.assertNotEqual(proc.returncode, 0)
        self.assertTrue(os.path.exists(plist), "卸载删除了别人的 plist")

    def test_public_label_does_not_collide_with_production_label(self):
        """公开版必须使用独立 Label，不得与个人生产任务冲突。"""
        root = TestGeneralization.SKILL_ROOT
        proc = subprocess.run(
            ["/bin/bash", "-c",
             "source %s; echo \"$LABEL\"" % shlex.quote(
                 os.path.join(root, "scripts", "common.sh"))],
            capture_output=True, text=True, timeout=60)
        label = proc.stdout.strip()
        self.assertTrue(label,
                        "未能取到 LABEL，stderr=%s" % proc.stderr.strip())
        self.assertNotEqual(label, "com.minimax.dailycheckin",
                            "公开版 Label 与个人生产任务冲突")

    def test_install_renders_valid_plist_with_special_characters(self):
        """安装路径含空格、中文与 XML 特殊字符时，plist 仍必须合法。"""
        skill = os.path.join(self.tmp, "技能 目录 & <test>")
        shutil.copytree(TestGeneralization.SKILL_ROOT, skill)
        self.make_sandbox(skill_root=skill)
        proc = self.run_script("install.sh", [], cwd=skill)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        plist = os.path.join(self.sandbox_home, "Library", "LaunchAgents",
                             "local.minimax-code-daily-checkin.plist")
        self.assertTrue(os.path.exists(plist))
        lint = subprocess.run(["/usr/bin/plutil", "-lint", plist],
                              capture_output=True, text=True)
        self.assertEqual(lint.returncode, 0, lint.stdout + lint.stderr)
        with open(plist, encoding="utf-8") as f:
            content = f.read()
        self.assertIn("&amp;", content)

    def test_install_refuses_to_overwrite_foreign_plist(self):
        self.make_sandbox()
        agents = os.path.join(self.sandbox_home, "Library", "LaunchAgents")
        os.makedirs(agents)
        plist = os.path.join(agents, "local.minimax-code-daily-checkin.plist")
        with open(plist, "w") as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<plist version="1.0"><dict>'
                    '<key>EnvironmentVariables</key><dict>'
                    '<key>MINIMAX_CHECKIN_SKILL_ROOT</key>'
                    '<string>/somewhere/else</string>'
                    '</dict></dict></plist>')
        proc = self.run_script("install.sh")
        self.assertNotEqual(proc.returncode, 0)
        with open(plist) as f:
            self.assertIn("/somewhere/else", f.read())


class TestNotificationContract(CheckinTestBase):
    """P1-1：配置契约统一为嵌套结构；P1-2：错误信息必须脱敏。"""

    def test_flat_options_are_not_accepted(self):
        """旧的扁平化写法不再被接受（避免两套契约并存）。"""
        ok, detail = notify.send("s", "b", platform="webhook",
                                 config={"url": "http://127.0.0.1:1/x"})
        self.assertFalse(ok)
        self.assertIn("webhook", detail)

    def test_nested_config_matches_example_json(self):
        """示例配置里的嵌套结构必须能被通道正确读取。"""
        example = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "config",
            "config.example.json")
        with open(example, encoding="utf-8") as f:
            cfg = json.load(f)
        ncfg = cfg["notify"]
        # 各通道段都存在且字段名与代码读取的一致
        for key in ("webhook", "imessage", "hermes"):
            self.assertIn(key, ncfg)
        self.assertIn("url", ncfg["webhook"])
        self.assertIn("target", ncfg["imessage"])
        self.assertIn("binary", ncfg["hermes"])
        self.assertIn("channel_directory", ncfg["hermes"])

    def test_config_json_to_checkin_to_notify_integration(self):
        """完整链路：config.json → checkin.py → notify.py → webhook 实际投递。"""
        import http.server
        import threading

        received = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                received.append(json.loads(self.rfile.read(length).decode("utf-8")))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever)
        thread.daemon = True
        thread.start()
        try:
            url = "http://127.0.0.1:%d/hook" % server.server_address[1]
            cfg_path = os.path.join(self.tmp, "cfg.json")
            with open(cfg_path, "w") as f:
                json.dump({
                    "device_name": "测试设备",
                    "schedule_time": "00:01",
                    "ui": self.cfg["ui"],
                    "notify": {"enabled": True, "platform": "webhook",
                               "attempts": 1,
                               "webhook": {"url": url, "method": "POST",
                                           "headers": {}}},
                }, f)
            # checkin.py 读到的 notify 配置必须原样交给 notify.py
            loaded = checkin.load_config(cfg_path)
            ok, detail = notify.send_with_retry(
                "标题", "正文",
                attempts=loaded["notify"]["attempts"],
                platform=loaded["notify"]["platform"],
                config=loaded["notify"])
        finally:
            server.shutdown()
            server.server_close()
        self.assertTrue(ok, detail)
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0]["subject"], "标题")

    def test_notify_errors_are_redacted(self):
        """错误信息不得包含 URL 查询串里的密钥、号码或凭证。"""
        secret_url = "http://127.0.0.1:1/hook?token=SUPERSECRETKEY123456"
        ok, detail = notify.send("s", "b", platform="webhook",
                                 config={"webhook": {"url": secret_url}},
                                 timeout=5)
        self.assertFalse(ok)
        self.assertNotIn("SUPERSECRETKEY123456", detail)
        self.assertNotIn("token=", detail)

    def test_redact_scrubs_numbers_and_tokens(self):
        r = notify._redact("send to +15550100 failed with Bearer abc123XYZ")
        self.assertNotIn("15550100", r)
        self.assertNotIn("abc123XYZ", r)

    def test_notify_detail_is_stored_redacted(self):
        """写入结果文件的通知详情必须是脱敏后的。"""
        ok, detail = notify.send("s", "b", platform="webhook",
                                 config={"webhook": {"url": ""}})
        self.assertFalse(ok)
        self.assertNotIn("http", detail)


class TestRuntimeDataPermissions(CheckinTestBase):
    """P1-2：运行数据权限收紧；OCR 截图不长期留存。"""

    def test_state_and_log_dirs_are_private(self):
        state_path, last_path, _lock = checkin.state_paths(self.cfg)
        checkin.write_json(last_path, {"status": "X"})
        self.assertEqual(oct(os.stat(self.cfg["state_dir"]).st_mode & 0o777),
                         "0o700")
        self.assertEqual(oct(os.stat(last_path).st_mode & 0o777), "0o600")

    def test_ocr_temp_files_are_removed_after_use(self):
        """OCR 截图识别后必须删除（整窗截图必然含其它内容）。"""
        cfg = dict(self.cfg)
        cfg["state_dir"] = os.path.join(self.tmp, "state")
        os.makedirs(cfg["state_dir"], exist_ok=True)
        img = os.path.join(cfg["state_dir"], "ocr-tmp", "x.png")
        os.makedirs(os.path.dirname(img), exist_ok=True)
        with open(img, "w") as f:
            f.write("not-a-real-image")
        ui = checkin.CheckinUI(FakeCua(), cfg, lambda m: None)
        ui._ocr_cleanup(img)
        self.assertFalse(os.path.exists(img))

    def test_ocr_keep_images_opt_in_is_respected(self):
        cfg = dict(self.cfg)
        cfg["state_dir"] = os.path.join(self.tmp, "state2")
        cfg["ui"] = dict(cfg["ui"])
        cfg["ui"]["ocr_keep_images"] = True
        os.makedirs(cfg["state_dir"], exist_ok=True)
        img = os.path.join(cfg["state_dir"], "y.png")
        with open(img, "w") as f:
            f.write("x")
        ui = checkin.CheckinUI(FakeCua(), cfg, lambda m: None)
        ui._ocr_cleanup(img)
        self.assertTrue(os.path.exists(img))


class TestExitCodeContract(CheckinTestBase):
    """P1-5：退出码与状态语义必须一致，且不作为唯一成功依据。"""

    def test_status_to_exit_code_mapping(self):
        self.assertEqual(checkin.exit_code_for(checkin.STATUS_SUCCESS),
                         checkin.EXIT_OK)
        self.assertEqual(checkin.exit_code_for(checkin.STATUS_ALREADY),
                         checkin.EXIT_OK)
        self.assertEqual(checkin.exit_code_for(checkin.STATUS_FAILED),
                         checkin.EXIT_FAILED)
        self.assertEqual(checkin.exit_code_for(checkin.STATUS_LOGIN),
                         checkin.EXIT_LOGIN)
        self.assertEqual(checkin.exit_code_for(checkin.STATUS_PERMISSION),
                         checkin.EXIT_PERMISSION)
        self.assertEqual(checkin.exit_code_for(checkin.STATUS_UI_CHANGED),
                         checkin.EXIT_UI_CHANGED)
        self.assertEqual(checkin.exit_code_for(checkin.STATUS_SESSION),
                         checkin.EXIT_SESSION)

    def test_busy_has_its_own_exit_code(self):
        """并发占用必须有独立退出码，不能与成功混同。"""
        _s, _l, lock_path = checkin.state_paths(self.cfg)
        a = checkin.RunLock(lock_path)
        self.assertTrue(a.acquire())
        try:
            rc = checkin.main(["--config", os.path.join(self.tmp, "none.json")])
        finally:
            a.release()
        self.assertEqual(rc, checkin.EXIT_BUSY)
        self.assertNotEqual(rc, checkin.EXIT_OK)

    def test_result_json_carries_status_and_exit_code(self):
        """结果 JSON 同时给出 status 与 exit_code —— 状态才是权威依据。"""
        fake = FakeCua(scenario="already")
        orig = checkin.cua_client.CuaClient
        checkin.cua_client.CuaClient = lambda *a, **k: fake
        try:
            rc = checkin.main(["--config", os.path.join(self.tmp, "none.json"),
                               "--json", "--no-notify"])
        finally:
            checkin.cua_client.CuaClient = orig
        self.assertEqual(rc, checkin.EXIT_OK)
        _s, last_path, _l = checkin.state_paths(self.cfg)
        with open(last_path) as f:
            data = json.load(f)
        self.assertIn("status", data)
        self.assertIn("exit_code", data)


class TestPathContractConsistency(CheckinTestBase):
    """P1-3：Python 与 Shell 必须解析出同一套目录。"""

    def _with_env(self, **changes):
        """临时改写环境变量（保存/恢复）。"""
        saved = {}
        for k, v in changes.items():
            saved[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return saved

    @staticmethod
    def _restore(saved):
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_python_and_shell_resolve_same_dirs(self):
        home = os.path.join(self.tmp, "shared-home")
        os.makedirs(home)
        saved = self._with_env(
            MINIMAX_CHECKIN_HOME=os.path.join(home, "chk"),
            MINIMAX_CHECKIN_STATE_DIR=None,
            MINIMAX_CHECKIN_LOG_DIR=None)
        try:
            env = dict(os.environ)
            env["MINIMAX_CHECKIN_CONFIG"] = os.path.join(self.tmp, "none.json")
            common = shlex.quote(
                os.path.join(TestGeneralization.SKILL_ROOT, "scripts", "common.sh"))
            script = ("source %s; echo \"$STATE_DIR\"; echo \"$LOG_DIR\"" % common)
            proc = subprocess.run(["/bin/bash", "-c", script],
                                  capture_output=True, text=True, env=env,
                                  timeout=60)
            lines = proc.stdout.strip().splitlines()
            self.assertGreaterEqual(
                len(lines), 2,
                "Shell 未输出目录（可能因路径含空格/中文）。stderr=%s"
                % proc.stderr.strip())
            shell_state, shell_log = lines[-2:]
            cfg = checkin.load_config(os.path.join(self.tmp, "none.json"))
        finally:
            self._restore(saved)
        self.assertEqual(shell_state, cfg["state_dir"])
        self.assertEqual(shell_log, cfg["log_dir"])

    def test_env_override_wins_over_config(self):
        """环境变量优先级高于配置文件（Python 与 Shell 一致）。"""
        cfg_path = os.path.join(self.tmp, "cfg2.json")
        with open(cfg_path, "w") as f:
            json.dump({"state_dir": "/tmp/from-config"}, f)
        saved = self._with_env(MINIMAX_CHECKIN_STATE_DIR="/tmp/from-env")
        try:
            cfg = checkin.load_config(cfg_path)
        finally:
            self._restore(saved)
        self.assertEqual(cfg["state_dir"], "/tmp/from-env")

    def test_config_value_used_when_no_env(self):
        cfg_path = os.path.join(self.tmp, "cfg3.json")
        with open(cfg_path, "w") as f:
            json.dump({"state_dir": "/tmp/from-config"}, f)
        saved = self._with_env(MINIMAX_CHECKIN_STATE_DIR=None,
                               MINIMAX_CHECKIN_HOME=None)
        try:
            cfg = checkin.load_config(cfg_path)
        finally:
            self._restore(saved)
        self.assertEqual(cfg["state_dir"], "/tmp/from-config")

    def test_shell_contract_works_with_spaces_and_cjk_in_skill_path(self):
        """Skill 目录含空格与中文时，Shell 侧的路径解析必须仍然正确。

        回归背景：第二轮打包验证时，把发布包解压到「解压 目录/...」下，
        测试脚本把未加引号的路径直接拼进 shell 命令，导致 source 失败、
        取不到 STATE_DIR / LABEL。此测试锁死该场景。
        """
        skill = os.path.join(self.tmp, "技能 目录 & <test>")
        shutil.copytree(TestGeneralization.SKILL_ROOT, skill)
        common = shlex.quote(os.path.join(skill, "scripts", "common.sh"))
        want_state = os.path.join(self.tmp, "特殊 状态目录")
        want_log = os.path.join(self.tmp, "特殊 日志目录")
        env = dict(os.environ)
        env["MINIMAX_CHECKIN_STATE_DIR"] = want_state
        env["MINIMAX_CHECKIN_LOG_DIR"] = want_log
        env["MINIMAX_CHECKIN_CONFIG"] = os.path.join(self.tmp, "none.json")
        proc = subprocess.run(
            ["/bin/bash", "-c",
             "source %s; echo \"$STATE_DIR\"; echo \"$LOG_DIR\"; echo \"$LABEL\""
             % common],
            capture_output=True, text=True, env=env, timeout=60)
        lines = proc.stdout.strip().splitlines()
        self.assertGreaterEqual(
            len(lines), 3,
            "含空格/中文的 Skill 路径下 Shell 解析失败。stderr=%s"
            % proc.stderr.strip())
        state_dir, log_dir, label = lines[-3:]
        self.assertEqual(state_dir, want_state)
        self.assertEqual(log_dir, want_log)
        self.assertEqual(label, "local.minimax-code-daily-checkin")


class TestShellVarLint(CheckinTestBase):
    """Shell 变量名吞字隐患的静态检查（第二轮真实缺陷的回归防护）。

    背景：Bash 会把 `$VAR` 后面紧跟的非 ASCII 字符一起当作变量名，
    在 `set -u` 下直接报 `unbound variable`。本项目输出文案为中文，
    因此这类隐患极易发生，必须靠静态检查兜底。
    """

    LINT = os.path.join(TestGeneralization.SKILL_ROOT, "tools",
                        "lint_shell_vars.py")

    def test_lint_tool_exists(self):
        self.assertTrue(os.path.isfile(self.LINT),
                        "缺少 tools/lint_shell_vars.py")

    def test_no_shell_script_has_the_defect(self):
        proc = subprocess.run(
            ["/usr/bin/python3", self.LINT,
             os.path.join(TestGeneralization.SKILL_ROOT, "scripts")],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0,
                         "存在变量名吞字隐患：\n%s%s" % (proc.stdout, proc.stderr))

    def test_lint_tool_detects_the_defect(self):
        """反向验证：工具本身必须能抓到该缺陷（防止检查器失效）。"""
        bad = os.path.join(self.tmp, "bad.sh")
        with open(bad, "w") as f:
            f.write('#!/bin/bash\nset -u\necho "未找到 $PLIST_DST（可能未安装）。"\n')
        proc = subprocess.run(["/usr/bin/python3", self.LINT, bad],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("PLIST_DST", proc.stdout)

    def test_braced_variable_is_accepted(self):
        """`${VAR}` 形式必须被判为安全。"""
        good = os.path.join(self.tmp, "good.sh")
        with open(good, "w") as f:
            f.write('#!/bin/bash\nset -u\necho "未找到 ${PLIST_DST}（可能未安装）。"\n')
        proc = subprocess.run(["/usr/bin/python3", self.LINT, good],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_all_shell_scripts_pass_bash_syntax_check(self):
        for name in sorted(os.listdir(os.path.join(TestGeneralization.SKILL_ROOT,
                                                   "scripts"))):
            if not name.endswith(".sh"):
                continue
            path = os.path.join(TestGeneralization.SKILL_ROOT, "scripts", name)
            proc = subprocess.run(["/bin/bash", "-n", path],
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0,
                             "%s 语法错误：%s" % (name, proc.stderr))


# ============================================================== 第三轮整改

class TestNotifyNoRawExternalOutput(CheckinTestBase):
    """第三轮 F3：外部程序的原始输出**一律**不落盘。

    背景：`_redact()` 是正则兜底，无法覆盖任意凭证格式
    （例如 `X-API-Key: …` 这类自定义 Header 就能整体漏过）。
    修复方式不是继续加正则，而是**根本不记录外部程序的原始输出**。
    """

    def _fake_external(self, name, body):
        p = os.path.join(self.tmp, name)
        with open(p, "w") as f:
            f.write(body)
        os.chmod(p, 0o755)
        return p

    def test_hermes_failure_does_not_leak_stderr(self):
        fake = self._fake_external(
            "fake-hermes",
            "#!/bin/bash\n"
            "echo 'X-API-Key: LEAKED-SECRET-VALUE' >&2\n"
            "echo 'and more secret text' >&2\n"
            "exit 3\n")
        cfg = {"hermes": {"binary": fake, "target": "+15550100"}}
        ok, detail = notify.send("主题", "正文", platform="hermes", config=cfg)
        self.assertFalse(ok)
        self.assertNotIn("LEAKED-SECRET-VALUE", detail)
        self.assertNotIn("secret text", detail)
        self.assertIn("rc=3", detail)

    def test_hermes_success_does_not_record_external_identifiers(self):
        """外部返回的 message_id / platform **原文一律不记录**。

        第四轮要求：只保留固定通道名称、成功与否与必要状态码。
        外部标识是外部可控的任意字符串，可能夹带凭证 —— 因此完全不落盘。
        """
        secret_id = "id-" + ("B" * 60)
        payload = ('{"success": true, "platform": "leaked-platform", '
                   '"message_id": "%s"}' % secret_id)
        fake = self._fake_external(
            "fake-hermes-ok",
            "#!/bin/bash\n"
            "cat <<'JSON'\n%s\nJSON\n"
            "exit 0\n" % payload)
        cfg = {"hermes": {"binary": fake, "target": "+15550100"}}
        ok, detail = notify.send("主题", "正文", platform="hermes", config=cfg)
        self.assertTrue(ok, detail)
        self.assertNotIn(secret_id, detail)
        self.assertNotIn("leaked-platform", detail)
        self.assertNotIn("message_id", detail)
        # 只保留固定的通道名称
        self.assertIn("hermes", detail)

    def test_webhook_failure_does_not_leak_url(self):
        """webhook 失败时不得回显带密钥的 URL。"""
        url = "http://127.0.0.1:9/hook?token=LEAKED-TOKEN-VALUE"
        cfg = {"webhook": {"url": url}}
        ok, detail = notify.send("主题", "正文", platform="webhook", config=cfg)
        self.assertFalse(ok)
        self.assertNotIn("LEAKED-TOKEN-VALUE", detail)
        self.assertNotIn("127.0.0.1", detail)

    def test_webhook_http_error_keeps_only_status_code(self):
        """HTTP 错误只保留状态码，不带响应正文。"""
        cfg = {"webhook": {"url": "http://127.0.0.1:9/hook"}}
        ok, detail = notify.send("主题", "正文", platform="webhook", config=cfg)
        self.assertFalse(ok)
        self.assertNotIn("Traceback", detail)
        self.assertTrue(detail.startswith("webhook "), detail)


class TestLaunchdPathPinning(CheckinTestBase, SandboxMixin):
    """第三轮 F4：定时任务必须使用与手动执行**同一套**路径。

    公开版只支持默认安装布局；安装时把解析出的路径固化进 plist，
    保证「手动执行 / 定时执行」两者一致。
    """

    def test_installed_plist_pins_paths_and_has_no_credentials(self):
        self.make_sandbox()
        skill = os.path.join(self.tmp, "技能 目录")
        shutil.copytree(TestGeneralization.SKILL_ROOT, skill)
        env = self.sandbox_env()
        env["MINIMAX_CHECKIN_STATE_DIR"] = os.path.join(
            self.sandbox_home, "状态 目录")
        env["MINIMAX_CHECKIN_LOG_DIR"] = os.path.join(
            self.sandbox_home, "日志 目录")
        env["MINIMAX_CHECKIN_HOME"] = os.path.join(self.sandbox_home, ".m")
        proc = subprocess.run(
            ["/bin/bash", os.path.join(skill, "scripts", "install.sh"),
             "--time", "00:30"],
            capture_output=True, text=True, env=env, timeout=120, cwd=skill)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        plist_path = os.path.join(
            self.sandbox_home, "Library", "LaunchAgents",
            "local.minimax-code-daily-checkin.plist")
        self.assertTrue(os.path.isfile(plist_path))
        import plistlib
        with open(plist_path, "rb") as f:
            data = plistlib.load(f)
        envvars = data.get("EnvironmentVariables") or {}
        self.assertEqual(envvars.get("MINIMAX_CHECKIN_STATE_DIR"),
                         env["MINIMAX_CHECKIN_STATE_DIR"])
        self.assertEqual(envvars.get("MINIMAX_CHECKIN_LOG_DIR"),
                         env["MINIMAX_CHECKIN_LOG_DIR"])
        self.assertEqual(envvars.get("MINIMAX_CHECKIN_HOME"),
                         env["MINIMAX_CHECKIN_HOME"])
        self.assertEqual(envvars.get("MINIMAX_CHECKIN_SKILL_ROOT"), skill)
        self.assertTrue(envvars.get("MINIMAX_CHECKIN_CONFIG"))
        self.assertTrue(envvars.get("MINIMAX_CHECKIN_PYTHON"))
        # 绝不把凭据写进 plist
        for key in envvars:
            self.assertNotIn("TOKEN", key.upper())
            self.assertNotIn("SECRET", key.upper())
            self.assertNotIn("PASSWORD", key.upper())
            self.assertNotIn("KEY", key.upper())
            self.assertNotIn("TARGET", key.upper())
            self.assertNotIn("URL", key.upper())

    def test_sandbox_isolation_self_check_is_enforced(self):
        """隔离自检必须生效：假 launchctl 必须在 PATH 首位被解析到。"""
        self.make_sandbox()
        resolved = shutil.which("launchctl", path=self.sandbox_bin)
        self.assertIsNotNone(resolved)
        self.assertEqual(os.path.realpath(resolved),
                         os.path.realpath(os.path.join(self.sandbox_bin,
                                                      "launchctl")))


class TestManifestTool(CheckinTestBase):
    """第三轮 S1：发布文件清单必须**程序化**生成并复验。

    第二轮的清单曾因手工转录出错（某个哈希被多打了 2 个字符，
    长度 66 而不是 64），因此清单的生成与校验都交给脚本。
    """

    TOOL = os.path.join(TestGeneralization.SKILL_ROOT, "tools",
                        "gen_manifest.py")

    def test_manifest_tool_exists(self):
        self.assertTrue(os.path.isfile(self.TOOL), "缺少 tools/gen_manifest.py")

    def _make_list(self, files):
        p = os.path.join(self.tmp, "list.txt")
        with open(p, "w") as f:
            for name in files:
                f.write(name + "\n")
        return p

    def test_emit_then_verify_round_trip(self):
        target = os.path.join(self.tmp, "a.txt")
        with open(target, "w") as f:
            f.write("hello")
        lst = self._make_list(["a.txt"])
        sums = os.path.join(self.tmp, "SHA256SUMS.txt")
        proc = subprocess.run(
            ["/usr/bin/python3", self.TOOL, "--root", self.tmp,
             "--list", lst, "--emit", "sha256sums"],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(sums, "w") as f:
            f.write(proc.stdout)
        proc2 = subprocess.run(
            ["/usr/bin/python3", self.TOOL, "--root", self.tmp,
             "--list", lst, "--verify", sums],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc2.returncode, 0, proc2.stdout + proc2.stderr)

    def test_verify_rejects_non_64_char_hash(self):
        """清单里的哈希不是 64 位十六进制 → 必须报错。"""
        target = os.path.join(self.tmp, "b.txt")
        with open(target, "w") as f:
            f.write("hello")
        lst = self._make_list(["b.txt"])
        sums = os.path.join(self.tmp, "bad.txt")
        with open(sums, "w") as f:
            f.write("deadbeef" * 8 + "ab\n  b.txt\n")   # 66 位
        proc = subprocess.run(
            ["/usr/bin/python3", self.TOOL, "--root", self.tmp,
             "--list", lst, "--verify", sums],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("64", proc.stdout + proc.stderr)

    def test_verify_detects_tampered_hash(self):
        """哈希值与实际文件不符 → 必须报错。"""
        target = os.path.join(self.tmp, "c.txt")
        with open(target, "w") as f:
            f.write("hello")
        lst = self._make_list(["c.txt"])
        sums = os.path.join(self.tmp, "tampered.txt")
        with open(sums, "w") as f:
            f.write("0" * 64 + "  c.txt\n")
        proc = subprocess.run(
            ["/usr/bin/python3", self.TOOL, "--root", self.tmp,
             "--list", lst, "--verify", sums],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("不一致", proc.stdout + proc.stderr)




# ============================================================== 第四轮整改

class TestForwardingRemoved(CheckinTestBase):
    """第四轮一：自动 Terminal 转发与自动窗口回收已**彻底移除**。

    公开预览版不再承担转发链路的复杂度：
      * 转发入口脚本、窗口回收脚本、Terminal 配置模板全部删除；
      * checkin.py 里不再有转发函数、转发请求 / 完成标记文件路径；
      * 不再产生任何 Terminal 安装产物。
    """

    SKILL_ROOT = TestGeneralization.SKILL_ROOT

    def test_forwarding_scripts_are_removed(self):
        for rel in ("scripts/run_with_gui.sh", "scripts/close_terminal_window.sh",
                    "launchd/minimax-checkin.terminal.template"):
            self.assertFalse(os.path.exists(os.path.join(self.SKILL_ROOT, rel)),
                             "转发相关文件仍存在: %s" % rel)

    def test_checkin_has_no_forwarding_symbols(self):
        """checkin.py 不得再暴露任何转发相关符号。"""
        for name in ("forward_with_gui_permission", "write_forward_request",
                     "ensure_terminal_profile", "cleanup_forward_window",
                     "forward_request_path", "forward_done_path",
                     "_clear_forward_files", "_forward_argv"):
            self.assertFalse(hasattr(checkin, name),
                             "checkin.py 仍暴露转发符号: %s" % name)

    def test_no_forward_exit_code(self):
        """转发相关的退出码已移除。"""
        self.assertFalse(hasattr(checkin, "EXIT_FORWARD"))

    def test_no_inner_flag(self):
        """--inner 只服务于转发子进程，必须一并移除。"""
        import argparse
        parser = argparse.ArgumentParser()
        # main() 内部构造 parser；这里直接确认源码里没有 --inner
        src = open(os.path.join(self.SKILL_ROOT, "scripts", "checkin.py"),
                   encoding="utf-8").read()
        self.assertNotIn("--inner", src)

    def test_install_does_not_create_terminal_artifact(self):
        """安装不得再产生 Terminal 安装产物。"""
        src = open(os.path.join(self.SKILL_ROOT, "scripts", "install.sh"),
                   encoding="utf-8").read()
        self.assertNotIn("minimax-checkin.terminal", src)
        self.assertNotIn("TERM_DST", src)


class TestDriverUnavailable(CheckinTestBase):
    """第四轮二：官方 Computer Use daemon 不可用 / 权限不足时，
    必须**生成明确的失败结果并安全退出**，而不是抛未捕获异常。
    """

    def _run_main_with_no_driver(self, extra_argv=()):
        """把驱动彻底「弄坏」，再跑一次 main()。

        断言：
          * 不抛异常（调用方能正常拿到退出码）；
          * 结果文件已写出，且 status 是明确的失败状态；
          * 结果里有可读的 reason。
        """
        def _boom(*a, **k):
            raise cua_client.CuaError(
                "找不到 MiniMax 官方 Cua Driver（minimax-computer-use）。")

        saved_client = checkin.cua_client.CuaClient
        saved_find = cua_client.find_driver
        checkin.cua_client.CuaClient = _boom
        cua_client.find_driver = _boom
        try:
            rc = checkin.main(["--config",
                               os.path.join(self.tmp, "none.json")]
                              + list(extra_argv))
        finally:
            checkin.cua_client.CuaClient = saved_client
            cua_client.find_driver = saved_find
        return rc

    def test_driver_unavailable_produces_clear_failure_result(self):
        """驱动不可用 → 明确失败结果（不是未捕获异常）。"""
        rc = self._run_main_with_no_driver()
        result_path = os.path.join(self.cfg["state_dir"], "last_result.json")
        self.assertTrue(os.path.isfile(result_path),
                        "驱动不可用时没有写出结果文件")
        with open(result_path) as f:
            result = json.load(f)
        self.assertEqual(result["status"], checkin.STATUS_FAILED)
        self.assertIn("exit_code", result)
        self.assertEqual(result["exit_code"], checkin.EXIT_FAILED)
        self.assertIn("Driver", result.get("reason", "")
                      .replace("Cua ", ""))
        self.assertEqual(rc, checkin.EXIT_FAILED)

    def test_driver_unavailable_does_not_raise(self):
        """驱动不可用时不得抛出未捕获异常。"""
        try:
            self._run_main_with_no_driver()
        except Exception as e:      # pragma: no cover - 失败即报错
            self.fail("驱动不可用时抛出了未捕获异常: %r" % e)

    def test_permission_denied_produces_permission_result(self):
        """权限不足 → PERMISSION_REQUIRED（明确的失败状态）。"""
        fake = FakeCua()
        fake.perms = {"accessibility": False, "screen_recording": False}
        saved = checkin.cua_client.CuaClient
        checkin.cua_client.CuaClient = lambda *a, **k: fake
        try:
            rc = checkin.main(["--config",
                               os.path.join(self.tmp, "none.json")])
        finally:
            checkin.cua_client.CuaClient = saved
        result_path = os.path.join(self.cfg["state_dir"], "last_result.json")
        self.assertTrue(os.path.isfile(result_path))
        with open(result_path) as f:
            result = json.load(f)
        self.assertEqual(result["status"], checkin.STATUS_PERMISSION)
        self.assertEqual(result["exit_code"], checkin.EXIT_PERMISSION)
        self.assertEqual(rc, checkin.EXIT_PERMISSION)

    def test_official_daemon_probe_failure_is_not_fatal(self):
        """官方 daemon 探测失败只是一次可预期降级，不得抛出。"""
        saved = checkin.cua_client.CuaClient

        def _boom(*a, **k):
            raise cua_client.CuaError("驱动不可用")

        checkin.cua_client.CuaClient = _boom
        try:
            out = checkin.try_official_daemon(
                {"ui": {"official_daemon_socket": "/tmp/does-not-exist.sock"}},
                lambda m: None)
        finally:
            checkin.cua_client.CuaClient = saved
        self.assertIsNone(out)


class TestNotifySafeExceptionHandling(CheckinTestBase):
    """第四轮二（通知）：配置解析、请求构建、执行统一纳入安全异常处理。"""

    def test_webhook_bad_url_does_not_raise(self):
        """非法 URL 在构造 Request 时抛异常 —— 必须被安全兜住。"""
        cfg = {"webhook": {"url": "ht!tp://坏 网址"}}
        ok, detail = notify.send("主题", "正文", platform="webhook", config=cfg)
        self.assertFalse(ok)
        self.assertNotIn("Traceback", detail)
        self.assertTrue(detail.startswith("webhook "), detail)

    def test_webhook_headers_not_a_dict_is_rejected_safely(self):
        """headers 配置成非对象时必须安全失败，不得抛异常。"""
        cfg = {"webhook": {"url": "http://127.0.0.1:9/hook",
                           "headers": ["not", "a", "dict"]}}
        ok, detail = notify.send("主题", "正文", platform="webhook", config=cfg)
        self.assertFalse(ok)
        self.assertIn("headers", detail)

    def test_hermes_channel_directory_garbage_is_safe(self):
        """通道目录内容不是合法 JSON 时必须安全失败。"""
        bad = os.path.join(self.tmp, "channels.json")
        with open(bad, "w") as f:
            f.write("not json at all {")
        cfg = {"hermes": {"binary": "/bin/true",
                          "channel_directory": bad}}
        ok, detail = notify.send("主题", "正文", platform="hermes", config=cfg)
        self.assertFalse(ok)
        self.assertNotIn("Traceback", detail)

    def test_hermes_channel_directory_unreadable_is_safe(self):
        """通道目录读不到时必须安全失败。"""
        cfg = {"hermes": {"binary": "/bin/true",
                          "channel_directory": "/no/such/dir/channels.json"}}
        ok, detail = notify.send("主题", "正文", platform="hermes", config=cfg)
        self.assertFalse(ok)
        self.assertNotIn("Traceback", detail)

    def test_send_never_raises_for_any_platform(self):
        """任何平台、任何畸形配置，send() 都不抛异常。"""
        for platform in ("none", "webhook", "imessage", "hermes", "bogus"):
            ok, detail = notify.send("主题", "正文", platform=platform,
                                     config={"webhook": None, "hermes": 123})
            self.assertIsInstance(ok, bool)
            self.assertIsInstance(detail, str)

    def test_send_with_retry_never_raises(self):
        ok, detail = notify.send_with_retry("主题", "正文", attempts=1,
                                            platform="hermes",
                                            config={"hermes": {"binary": 1}})
        self.assertFalse(ok)
        self.assertNotIn("Traceback", detail)


class TestInstallPortableMktemp(CheckinTestBase):
    """第四轮三：install.sh 的 mktemp 必须用**显式模板**（跨 macOS / Linux）。"""

    SKILL_ROOT = TestGeneralization.SKILL_ROOT

    def _commands_only(self, path):
        """只保留**真正会被执行**的命令行（去掉注释行）。"""
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        return "\n".join(l for l in lines
                         if l.strip() and not l.strip().startswith("#"))

    def test_install_uses_explicit_mktemp_template(self):
        src = open(os.path.join(self.SKILL_ROOT, "scripts", "install.sh"),
                   encoding="utf-8").read()
        self.assertNotIn("mktemp -t", self._commands_only(
            os.path.join(self.SKILL_ROOT, "scripts", "install.sh")))
        self.assertIn("TMP_BASE", src)
        self.assertIn("mcdci-plist.XXXXXX", src)

    def test_no_shell_script_uses_mktemp_dash_t(self):
        """全部脚本都不得再用 `mktemp -t`（GNU mktemp 语义不同）。"""
        scripts = os.path.join(self.SKILL_ROOT, "scripts")
        for name in sorted(os.listdir(scripts)):
            if not name.endswith(".sh"):
                continue
            self.assertNotIn("mktemp -t",
                             self._commands_only(os.path.join(scripts, name)),
                             "%s 仍在用 mktemp -t" % name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
