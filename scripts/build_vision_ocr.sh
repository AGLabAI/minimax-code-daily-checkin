#!/bin/bash
# build_vision_ocr.sh — 编译 macOS Vision OCR 辅助程序（系统框架，无外部依赖）。
set -euo pipefail
SKILL_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$SKILL_ROOT/scripts/vision_ocr.m"
OUT="$SKILL_ROOT/scripts/vision_ocr"

if [ ! -f "$SRC" ]; then
  echo "缺少源文件: $SRC" >&2
  exit 1
fi
if ! command -v clang >/dev/null 2>&1; then
  echo "未找到 clang，无法编译 vision_ocr" >&2
  exit 1
fi
clang -framework Foundation -framework Vision -framework ImageIO -framework CoreGraphics \
      -o "$OUT" "$SRC"
chmod +x "$OUT"
echo "已编译 $OUT"
