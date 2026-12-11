#!/bin/bash
# set_time.sh — 调整每日签到时间（本地时区）。
#   ./set_time.sh 00:01
#
# 注意：本脚本最后会重新安装 launchd 任务。plist 含 RunAtLoad=true，
# **重新加载会立即触发一次真实执行**（可能真实领取积分）。
# 只想预览改动请用：./scripts/install.sh --dry-run --time HH:MM
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"

NEW="${1:-}"

if [ -z "$NEW" ]; then
  echo "用法: $0 HH:MM   （例: $0 00:01）"
  exit 2
fi
case "$NEW" in
  [0-9][0-9]:[0-9][0-9]) ;;
  *) echo "时间格式应为 HH:MM（24 小时制）"; exit 2 ;;
esac
HH="${NEW%%:*}"; MM="${NEW##*:}"
if [ "$HH" -gt 23 ] || [ "$MM" -gt 59 ]; then
  echo "非法时间: $NEW"; exit 2
fi

# 首次使用时先从示例创建生效配置
if [ "$CONFIG_FILE" = "$CONFIG_DEFAULT" ] && [ ! -f "$CONFIG_FILE" ] && [ -f "$CONFIG_EXAMPLE" ]; then
  cp "$CONFIG_EXAMPLE" "$CONFIG_FILE"
  chmod 600 "$CONFIG_FILE" 2>/dev/null || true
  echo "已从示例创建配置: $CONFIG_FILE"
fi

# 同步 config.json（单一事实源）
"$PY" - "$CONFIG_FILE" "$NEW" <<'PY'
import json
import sys

path, val = sys.argv[1], sys.argv[2]
with open(path) as f:
    cfg = json.load(f)
cfg["schedule_time"] = val
with open(path, "w") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)
    f.write("\n")
print("config.json 已更新 schedule_time=%s" % val)
PY
chmod 600 "$CONFIG_FILE" 2>/dev/null || true

# 重新安装并加载（install.sh 会用 config.json 的时间渲染 plist）
"$SKILL_ROOT/scripts/install.sh"
