#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""notify.py — 可选的签到结果通知（多通道，开箱默认关闭）。

设计要点
--------
* **默认不发送任何东西**：`platform="none"` 时直接返回，不会碰任何外部服务。
* **不内置任何收件人、服务地址或凭据**：全部来自外部配置（config.json 的
  notify 段）或环境变量，代码里没有任何真实号码、URL 或 Token。
* **不依赖 Hermes / BlueBubbles**：那是可选通道之一，没有这些组件的用户
  完全可以不配置通知，签到功能本身不受影响。
* **通知失败不影响签到结果**：签到状态先落盘，通知是最后一步且独立记录。
* **不记录外部程序的原始输出**：外部命令（osascript / hermes CLI / HTTP 客户端）
  的 stderr、stdout 与异常正文**一律不落盘、不进结果文件**。
  失败时只保留**固定错误类别 + 退出码 / HTTP 状态码**。
  这比「用正则去猜哪些内容像凭证」可靠得多 —— 正则无法穷举所有凭证格式
  （例如 `X-API-Key: …` 这类自定义 Header 就可能整体漏过）。
  `_redact()` 只作为**第二道防线**保留，用于我们自己配置里的路径等文本。
* **不保存外部返回的标识原文**：外部 CLI 返回的 `message_id` / `platform`
  是外部可控的任意字符串，可能夹带凭证，因此**完全不记录** ——
  只保留固定的通道名称（`hermes`）与成功与否。
* **配置解析、请求构建、执行**统一纳入安全异常处理：任何一步出错都只返回
  固定错误类别，不会把异常正文带进日志或结果文件。

配置契约（与 config/config.example.json 一致，**嵌套结构**）::

    "notify": {
      "enabled": false,
      "platform": "none",
      "attempts": 2,
      "webhook":  {"url": "", "method": "POST", "headers": {}},
      "imessage": {"target": ""},
      "hermes":   {"binary": "", "channel_directory": "",
                   "platform": "bluebubbles", "target": "", "port_candidates": []}
    }

各通道只读取自己那一段；`_` 前缀的键（行内注释）一律忽略。

支持的通道
----------
==========  ==========================================================
platform    说明
==========  ==========================================================
none        不通知（默认）
webhook     通用 HTTP POST（JSON）。适合 Bark / 自建服务 / 各类机器人
imessage    通过 macOS「信息」App（Messages）发送，需要自动化权限
hermes      复用外部 Hermes CLI + 通道目录（bluebubbles 等平台）
==========  ==========================================================
"""

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request

# 通道目录路径：完全由外部指定，默认为空（表示不启用 hermes 通道）
CHANNEL_DIRECTORY = os.environ.get("MINIMAX_CHECKIN_CHANNEL_DIRECTORY", "")

# 通用 webhook 地址（可被配置里的 webhook.url 或环境变量覆盖）
WEBHOOK_URL_ENV = "MINIMAX_CHECKIN_NOTIFY_WEBHOOK_URL"

PLATFORMS = ("none", "webhook", "imessage", "hermes")

# ------------------------------------------------------------------ 脱敏

# URL（含查询串）—— 查询串里常常藏着 token / key
_RE_URL = re.compile(r"(https?://)([^\s/?#]+)([^\s]*)")
# 连续 7 位以上的数字 —— 电话、号码、账号
_RE_NUMBER = re.compile(r"(?<!\w)\+?\d{7,}(?!\w)")
# 邮箱
_RE_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Bearer / Basic / token 形式的凭证
_RE_TOKEN = re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._\-+/=]{6,}")


def _redact(text, limit=200):
    """脱敏一段对外文本：URL 只留主机、号码与邮箱打码、凭证打码。"""
    if text is None:
        return ""
    s = str(text)
    s = _RE_URL.sub(lambda m: "%s%s/***" % (m.group(1), m.group(2)), s)
    s = _RE_NUMBER.sub("***", s)
    s = _RE_EMAIL.sub("***", s)
    s = _RE_TOKEN.sub(lambda m: "%s ***" % m.group(1), s)
    s = s.replace("\n", " ").strip()
    return s[:limit]


def _cfg_section(config, name):
    """取配置里某个通道的嵌套段；忽略 `_` 开头的注释键。"""
    if not isinstance(config, dict):
        return {}
    sec = config.get(name)
    if not isinstance(sec, dict):
        return {}
    return {k: v for k, v in sec.items() if not str(k).startswith("_")}


def _cfg_value(config, name, key, env=None, default=""):
    """取嵌套段里的一个值；环境变量优先于配置文件。"""
    if env:
        v = os.environ.get(env)
        if v:
            return v
    v = _cfg_section(config, name).get(key)
    if v in (None, ""):
        return default
    return v


class NotifyError(RuntimeError):
    pass


def _log(msg):
    print("[notify] %s" % _redact(msg))


# ------------------------------------------------------------------ 收件目标

def resolve_target(platform="bluebubbles", channel_directory=None):
    """从通道目录解析收件目标，例如 'any;-;+1555…'。

    通道目录路径来自外部配置（notify.hermes.channel_directory 或环境变量
    MINIMAX_CHECKIN_CHANNEL_DIRECTORY）。找不到时抛 NotifyError ——
    不猜测、不硬编码号码。
    """
    directory = channel_directory or CHANNEL_DIRECTORY
    if not directory:
        raise NotifyError("未配置通道目录（notify.hermes.channel_directory）")
    if not os.path.isfile(directory):
        raise NotifyError("通道目录不存在: %s" % _redact(directory))
    try:
        with open(directory, "r") as f:
            data = json.load(f)
    except Exception:
        # 通道目录读不到 / 内容不是合法 JSON —— 不记录原文
        raise NotifyError("通道目录无法读取或内容非法")
    if not isinstance(data, dict):
        raise NotifyError("通道目录内容非法")
    entries = (data.get("platforms") or {}).get(platform) or []
    for e in entries:
        if e.get("id"):
            return e["id"]
    raise NotifyError("通道目录中没有 %s 收件目标" % platform)


# ------------------------------------------------------------------ webhook

def _send_webhook(subject, body, config, timeout):
    """通用 webhook 通道。

    **配置解析、请求构建、执行**全部在同一个 try 里 —— 任何一步出错都只返回
    固定错误类别，不会把异常正文（可能含带密钥的 URL）写进日志或结果文件。
    """
    try:
        url = str(_cfg_value(config, "webhook", "url", WEBHOOK_URL_ENV)).strip()
        if not url:
            return False, "未配置 webhook 地址（notify.webhook.url）"
        method = str(_cfg_section(config, "webhook").get("method") or "POST").upper()
        headers = {"Content-Type": "application/json; charset=utf-8"}
        raw_headers = _cfg_section(config, "webhook").get("headers") or {}
        if not isinstance(raw_headers, dict):
            return False, "webhook 配置非法（headers 不是对象）"
        for k, v in raw_headers.items():
            if str(k).startswith("_"):
                continue
            headers[str(k)] = str(v)
        payload = json.dumps({"subject": subject, "body": body, "text": body},
                             ensure_ascii=False).encode("utf-8")
        # 请求构建也纳入 try：非法 URL 会在构造 Request 时抛异常
        req = urllib.request.Request(url, data=payload, headers=headers,
                                     method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = resp.getcode()
        if 200 <= int(code) < 300:
            return True, "webhook 已投递 http=%s" % code
        return False, "webhook 返回 http=%s" % code
    except urllib.error.HTTPError as e:
        # 只保留 HTTP 状态码；响应正文可能含服务端回显的请求头/凭证
        return False, "webhook HTTP 错误 http=%s" % e.code
    except urllib.error.URLError:
        # 异常正文可能带完整 URL（含密钥）—— 不记录原文
        return False, "webhook 请求失败（网络错误）"
    except Exception:
        # 配置非法、请求构建失败、超时及其它一切异常 —— 一律不记录原文
        return False, "webhook 请求失败（异常）"


# ------------------------------------------------------------------ imessage

def _send_imessage(subject, body, config, timeout):
    target = str(_cfg_value(config, "imessage", "target",
                             "MINIMAX_CHECKIN_NOTIFY_IMESSAGE_TARGET")).strip()
    if not target:
        return False, "未配置 iMessage 收件人（notify.imessage.target）"
    text = "%s\n%s" % (subject, body) if subject else body
    # 用 run argv 传参，避免把正文/收件人拼进 AppleScript 源码
    script = ('on run argv\n'
              '  tell application "Messages" to send (item 1 of argv) '
              'to buddy (item 2 of argv)\n'
              'end run')
    try:
        proc = subprocess.run(
            ["/usr/bin/osascript", "-e", script, "--", text, target],
            capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "iMessage 发送超时"
    except Exception:
        return False, "iMessage 发送异常"
    if proc.returncode == 0:
        return True, "iMessage 已投递"
    # osascript 的 stderr 可能含收件人或自动化报错细节 —— **不记录原文**
    return False, "iMessage 发送失败 rc=%s" % proc.returncode


# ------------------------------------------------------------------ hermes

def _port_in_use(port):
    try:
        out = subprocess.run(["lsof", "-nP", "-iTCP:%d" % port, "-sTCP:LISTEN"],
                             capture_output=True, text=True, timeout=20)
        return out.returncode == 0 and bool((out.stdout or "").strip())
    except Exception:
        return True


def _pick_port(candidates):
    for p in candidates:
        if not _port_in_use(p):
            return p
    return candidates[-1]


def _send_hermes(subject, body, config, timeout):
    binary = str(_cfg_value(config, "hermes", "binary",
                             "MINIMAX_CHECKIN_HERMES_BIN")).strip()
    if not binary:
        return False, "未配置 hermes 可执行文件（notify.hermes.binary）"
    if not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        return False, "hermes 不可执行: %s" % _redact(binary)

    channel = _cfg_section(config, "hermes").get("platform") or "bluebubbles"
    try:
        target = str(_cfg_section(config, "hermes").get("target") or "").strip()
        if not target:
            target = resolve_target(
                channel,
                _cfg_section(config, "hermes").get("channel_directory") or None)
    except NotifyError as e:
        return False, _redact(e)
    except Exception:
        # 通道目录解析过程中的任何意外 —— 不记录原文
        return False, "hermes 收件目标解析失败"

    ports = _cfg_section(config, "hermes").get("port_candidates") or \
        [8646, 8647, 8648, 8649]
    try:
        ports = [int(p) for p in ports] or [8646]
    except (TypeError, ValueError):
        ports = [8646]
    port = _pick_port(ports)
    env = dict(os.environ)
    env["BLUEBUBBLES_WEBHOOK_PORT"] = str(port)
    env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)

    try:
        proc = subprocess.run(
            [binary, "send", "-t", "%s:%s" % (channel, target),
             "-s", subject, "--json"],
            input=body + "\n", capture_output=True, text=True,
            env=env, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "hermes 发送超时"
    except Exception:
        return False, "hermes 发送异常"

    # **不保存外部程序返回的 message_id / platform 原文** ——
    # 那是外部可控的任意字符串，可能夹带凭证。只保留固定的通道名称与成功与否。
    if proc.returncode == 0:
        return True, "hermes 已投递"
    # 失败时**只**保留退出码：stderr / stdout 可能含收件人或凭证
    return False, "hermes 发送失败 rc=%s" % proc.returncode


# ------------------------------------------------------------------ 对外接口

def send(subject, body, platform="none", config=None, timeout=120):
    """发送一条通知。返回 (ok: bool, detail: str)。

    config 为 notify 配置段（嵌套结构），见模块头部契约说明。

    **任何异常都不向上抛** —— 通知失败绝不能中断签到流程，
    更不能把异常正文（可能含凭据）带进日志。
    """
    try:
        platform = str(platform or "none").strip().lower()
        config = config if isinstance(config, dict) else {}
        if platform == "none":
            return False, "通知已关闭（platform=none）"
        if platform == "webhook":
            return _send_webhook(subject, body, config, timeout)
        if platform == "imessage":
            return _send_imessage(subject, body, config, timeout)
        if platform == "hermes":
            return _send_hermes(subject, body, config, timeout)
        return False, "未知通知通道: %s（可选: %s）" % (platform,
                                                    ", ".join(PLATFORMS))
    except Exception:
        return False, "通知发送异常"


def send_with_retry(subject, body, attempts=2, delay=20, platform="none",
                    config=None, timeout=120):
    last = "未知错误"
    for i in range(max(1, attempts)):
        try:
            ok, detail = send(subject, body, platform=platform, config=config,
                              timeout=timeout)
        except Exception:
            # send() 本身已经兜底，这里是最后一道保险
            ok, detail = False, "通知发送异常"
        if ok:
            return True, detail
        last = detail
        _log("通知失败(%d/%d): %s" % (i + 1, attempts, detail))
        if i + 1 < max(1, attempts):
            time.sleep(delay)
    return False, last
