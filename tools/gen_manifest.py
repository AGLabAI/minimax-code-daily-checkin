#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gen_manifest.py — 程序化生成 / 校验发布文件的 SHA-256 清单。

为什么需要这个工具
------------------
第二轮的审查材料里，逐文件 SHA-256 清单曾因**手工转录**出错
（某个哈希被多打了 2 个字符，长度 66 而不是 64），而当时的人工复验
没有覆盖到那一次改动。哈希清单必须由程序生成、由程序复验。

本工具做两件事：

1. ``--emit``  ：按白名单生成清单（Markdown 表格 + SHA256SUMS 格式）；
2. ``--verify``：把清单与磁盘上的实际文件逐条比对，**并断言每个哈希
   恰好是 64 位十六进制**。

用法
----
    # 生成 Markdown 表格
    python3 tools/gen_manifest.py --root . --list files.txt --emit markdown

    # 生成 SHA256SUMS 格式（可直接用 shasum -c 校验）
    python3 tools/gen_manifest.py --root . --list files.txt --emit sha256sums

    # 校验一份已有的 SHA256SUMS
    python3 tools/gen_manifest.py --root . --list files.txt --verify SHA256SUMS.txt

退出码：0 = 全部一致；1 = 存在不一致或格式错误；2 = 参数错误。
"""

from __future__ import print_function

import hashlib
import os
import re
import sys

HEX64 = re.compile(r"^[0-9a-f]{64}$")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_list(list_path):
    """读取白名单文件：每行一个相对路径，忽略空行与 # 注释。"""
    items = []
    with open(list_path, "r") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            items.append(s)
    return items


def compute(root, rels):
    """返回 [(相对路径, sha256)]，并断言哈希长度合法。"""
    out = []
    for rel in rels:
        p = os.path.join(root, rel)
        if not os.path.isfile(p):
            raise SystemExit("清单里的文件不存在: %s" % rel)
        digest = sha256_file(p)
        if not HEX64.match(digest):
            raise SystemExit("哈希格式非法（应为 64 位十六进制）: %s -> %r"
                             % (rel, digest))
        out.append((rel, digest))
    return out


def emit_markdown(root, rels, entries):
    lines = ["| 文件 | SHA-256 |", "|---|---|"]
    for rel, digest in entries:
        lines.append("| `%s` | `%s` |" % (rel, digest))
    return "\n".join(lines) + "\n"


def emit_sha256sums(root, rels, entries):
    return "".join("%s  %s\n" % (d, r) for r, d in entries)


def verify(root, rels, entries, manifest_path):
    """把清单文件与磁盘实际内容逐条比对。"""
    expected = {}
    with open(manifest_path, "r") as f:
        for lineno, line in enumerate(f, 1):
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            parts = s.split(None, 1)
            if len(parts) != 2:
                # 整行只有一个 token：要么是哈希长度抄错了，要么是缺文件名。
                # 两种都要说清楚，避免只报"格式非法"而看不出到底哪里错了。
                token = parts[0] if parts else ""
                if re.match(r"^[0-9a-fA-F]+$", token) and len(token) != 64:
                    print("清单第 %d 行哈希长度非法（应为 64 位十六进制，实际 %d 位）: %r"
                          % (lineno, len(token), s), file=sys.stderr)
                else:
                    print("清单第 %d 行格式非法: %r" % (lineno, s), file=sys.stderr)
                return 1
            digest, rel = parts[0], parts[1].strip().lstrip("*")
            expected[rel] = digest

    bad = 0
    for rel, digest in entries:
        claimed = expected.get(rel)
        if claimed is None:
            print("✗ %s：清单中缺失" % rel)
            bad += 1
        elif not HEX64.match(claimed):
            print("✗ %s：清单里的哈希不是 64 位十六进制（%d 位）"
                  % (rel, len(claimed)))
            bad += 1
        elif claimed != digest:
            print("✗ %s：不一致\n    清单 %s\n    实际 %s" % (rel, claimed, digest))
            bad += 1
        else:
            print("✓ %s" % rel)
    extra = set(expected) - set(r for r, _ in entries)
    for rel in sorted(extra):
        print("✗ %s：清单里有，但白名单里没有" % rel)
        bad += 1
    if bad:
        print("\n共 %d 处不一致。" % bad)
        return 1
    print("\n全部 %d 个文件一致，且哈希长度均为 64 位十六进制。" % len(entries))
    return 0


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    root = "."
    list_path = None
    emit = None
    verify_path = None
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--root" and i + 1 < len(argv):
            root = argv[i + 1]; i += 2
        elif a == "--list" and i + 1 < len(argv):
            list_path = argv[i + 1]; i += 2
        elif a == "--emit" and i + 1 < len(argv):
            emit = argv[i + 1]; i += 2
        elif a == "--verify" and i + 1 < len(argv):
            verify_path = argv[i + 1]; i += 2
        else:
            print("未知参数: %s" % a)
            return 2
    if not list_path:
        print("缺少 --list")
        return 2
    rels = read_list(list_path)
    entries = compute(root, rels)

    if emit == "markdown":
        sys.stdout.write(emit_markdown(root, rels, entries))
        return 0
    if emit == "sha256sums":
        sys.stdout.write(emit_sha256sums(root, rels, entries))
        return 0
    if verify_path:
        return verify(root, rels, entries, verify_path)
    print("请指定 --emit markdown|sha256sums 或 --verify <清单文件>")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
