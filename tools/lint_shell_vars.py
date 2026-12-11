#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""lint_shell_vars.py — 检查 Shell 脚本中「变量名被非 ASCII 字符吞掉」的隐患。

背景
----
Bash 在解析 `$NAME` 时，会把紧随其后的**非 ASCII 字节**也当作变量名的一部分。
于是在 UTF-8 locale 下：

    echo "未找到 $PLIST_DST（可能未安装）"

会被解析成变量名 `PLIST_DST（可能未安装），无需卸载。`，
在 `set -u` 下直接以 `unbound variable` 退出。

这条规则对本项目影响特别大，因为脚本的输出文案是中文。

规则
----
对每个 `.sh` 文件逐字节扫描 `$NAME`（`NAME` 形如 `[A-Za-z_][A-Za-z0-9_]*`），
若其后紧跟的字节 >= 0x80，则判定为隐患。
`${NAME}` 形式不受影响，因为 `}` 已经明确结束了变量名。

用法
----
    python3 tools/lint_shell_vars.py <目录或文件> [...]
    # 退出码 0 = 无隐患；1 = 发现隐患；2 = 参数错误
"""

from __future__ import print_function

import os
import re
import sys

VAR_RE = re.compile(rb"\$[A-Za-z_][A-Za-z0-9_]*")


def iter_shell_files(paths):
    """展开目录为其中的 .sh 文件列表（确定性排序）。"""
    out = []
    for p in paths:
        if os.path.isdir(p):
            for root, dirs, files in os.walk(p):
                dirs.sort()
                for name in sorted(files):
                    if name.endswith(".sh"):
                        out.append(os.path.join(root, name))
        elif os.path.isfile(p):
            out.append(p)
        else:
            print("跳过不存在的路径：%s" % p, file=sys.stderr)
    return out


def scan_file(path):
    """返回 [(行号, 变量名, 后随字符)] 隐患列表。"""
    with open(path, "rb") as fh:
        data = fh.read()
    hits = []
    for lineno, line in enumerate(data.split(b"\n"), 1):
        for m in VAR_RE.finditer(line):
            end = m.end()
            if end < len(line) and line[end] >= 0x80:
                nxt = line[end:end + 4].decode("utf-8", "replace")
                hits.append((lineno, m.group()[1:].decode("ascii"), nxt))
    return hits


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2

    files = iter_shell_files(argv[1:])
    total = 0
    for path in files:
        for lineno, var, nxt in scan_file(path):
            total += 1
            print("隐患 %s:%d  $%s 紧跟非 ASCII 字符 %r（请改写为 ${%s}）"
                  % (path, lineno, var, nxt, var))

    if total:
        print("\n共发现 %d 处隐患。" % total)
        return 1

    print("检查通过：%d 个脚本，未发现变量名吞字隐患。" % len(files))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
