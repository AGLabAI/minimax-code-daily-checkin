#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scan_secrets.py — 通用型敏感信息扫描器（零第三方依赖）。

用途
----
在提交/发布前扫描仓库内容，找出可能不该公开的：
  * 个人绝对路径（/Users/<name>、/home/<name>）
  * 邮箱地址
  * 疑似手机号 / 长数字串
  * 疑似凭据（API Key、Token、密码、Bearer、Cookie、私钥）
  * 高熵字符串（可能是被硬编码的密钥）
  * 云厂商 / 常见服务的访问密钥格式

设计约束
--------
* **只使用通用规则**，脚本里不写死任何具体用户名、域名或密钥片段 ——
  这样它本身可以安全地随仓库一起公开。
* 命中内容一律**脱敏输出**（只显示类型与位置，不回显完整密钥）。
* 扫描器零命中**不等于**安全审查通过：仍需人工逐文件审阅。

用法
----
    python3 tools/scan_secrets.py <目录>
    python3 tools/scan_secrets.py <目录> --extra-patterns my_patterns.txt
"""

import argparse
import math
import os
import re
import sys

# ---------------------------------------------------------------- 规则表

RULES = (
    ("个人绝对路径", re.compile(r"/Users/[A-Za-z0-9._-]+")),
    ("个人家目录", re.compile(r"/home/[A-Za-z0-9._-]+")),
    ("邮箱地址", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("疑似手机号", re.compile(r"(?<![\w.])\+?\d{11,15}(?![\w.])")),
    ("私钥头", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("AWS Access Key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub Token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("OpenAI 风格 Key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("Slack Token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("Google API Key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("疑似凭据赋值", re.compile(
        r"(?i)\b(api[_-]?key|access[_-]?token|refresh[_-]?token|secret|"
        r"passwd|password|authorization|bearer|cookie|session[_-]?id)\b"
        r"\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']")),
    ("HTTP Authorization 头", re.compile(
        r"(?i)authorization\s*[:=]\s*[\"']?\s*(bearer|basic|token)\s+\S{8,}")),
)

# 高熵字符串：长度 >= 28 且 Shannon 熵 >= 4.0，且同时含数字/小写/大写
# （只含大写+下划线的是环境变量名，只含字母的是类型名 —— 两者都不算密钥）
MIN_ENTROPY_LEN = 28
MIN_ENTROPY = 4.0
ENTROPY_TOKEN = re.compile(r"[A-Za-z0-9+/=]{%d,}" % MIN_ENTROPY_LEN)

# 这些目录/文件不扫描
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv",
             "runtime", "logs", ".idea", ".vscode", ".pytest_cache"}
SKIP_SUFFIX = (".pyc", ".pyo", ".so", ".dylib", ".png", ".jpg", ".jpeg",
               ".gif", ".zip", ".tar", ".gz", ".pdf", ".icns", ".app")


def shannon_entropy(text):
    if not text:
        return 0.0
    freq = {}
    for ch in text:
        freq[ch] = freq.get(ch, 0) + 1
    n = float(len(text))
    return -sum((c / n) * math.log(c / n, 2) for c in freq.values())


def redact(text):
    """脱敏：只保留首 4 个字符与长度。"""
    if len(text) <= 6:
        return "*" * len(text)
    return "%s…(%d chars)" % (text[:4], len(text))


def iter_files(root):
    if os.path.isfile(root):
        yield root
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if name.endswith(SKIP_SUFFIX):
                continue
            yield os.path.join(dirpath, name)


def scan_file(path, extra_patterns):
    findings = []
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except (IOError, OSError):
        return findings
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        findings.append((path, 0, "二进制文件", "非 UTF-8 文本，未做文本扫描"))
        return findings

    lines = text.splitlines()
    for idx, line in enumerate(lines, 1):
        for kind, pattern in RULES:
            m = pattern.search(line)
            if m:
                findings.append((path, idx, kind, redact(m.group(0).strip())))
        for kind, pattern in extra_patterns:
            m = pattern.search(line)
            if m:
                findings.append((path, idx, kind, redact(m.group(0).strip())))
        for m in ENTROPY_TOKEN.finditer(line):
            token = m.group(0)
            if len(token) < MIN_ENTROPY_LEN:
                continue
            has_digit = any(c.isdigit() for c in token)
            has_lower = any(c.islower() for c in token)
            has_upper = any(c.isupper() for c in token)
            if not (has_digit and has_lower and has_upper):
                # 环境变量名 / 类型名 / 路径片段 —— 不是密钥
                continue
            if shannon_entropy(token) >= MIN_ENTROPY:
                findings.append((path, idx, "高熵字符串", redact(token)))
    return findings


def main(argv=None):
    ap = argparse.ArgumentParser(description="通用型敏感信息扫描器")
    ap.add_argument("path", help="要扫描的目录或文件")
    ap.add_argument("--extra-patterns", default=None,
                    help="额外规则文件：每行一条正则（用于项目自定义的敏感词）")
    args = ap.parse_args(argv)

    extra = []
    if args.extra_patterns:
        with open(args.extra_patterns, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                extra.append(("自定义规则", re.compile(line)))

    if not os.path.exists(args.path):
        print("路径不存在: %s" % args.path)
        return 2

    total = 0
    scanned = 0
    for path in iter_files(args.path):
        scanned += 1
        for finding in scan_file(path, extra):
            total += 1
            print("%s:%d  [%s]  %s" % (finding[0], finding[1],
                                       finding[2], finding[3]))
    print("---")
    print("扫描文件数: %d" % scanned)
    print("命中条数: %d" % total)
    if total == 0:
        print("注意：零命中不等于安全审查通过，仍需人工逐文件审阅。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
