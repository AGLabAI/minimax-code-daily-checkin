#!/bin/bash
# resume.sh — 恢复每日定时签到。
#
# 注意：恢复**不会**立即执行一次签到。
#   * 若任务本来就在运行状态，enable 之后会在下一个计划时间点执行；
#   * 若任务未加载（重启后被移除），会重新 bootstrap —— 而 plist 含
#     RunAtLoad=true，**加载后会立即触发一次真实执行**（可能真实领取积分）。
#   * 本脚本刻意**不做** launchctl kickstart，避免任何隐式的立即执行。
#     需要立即补跑请显式执行：scripts/checkin.py --source manual
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"

# 只操作属于当前 Skill 目录的任务
require_own_task "$PLIST_DST" || exit 1

launchctl enable "gui/$(id -u)/$LABEL"

# 若任务未加载（重启后被移除），一并重新加载（注意 RunAtLoad 会立即执行一次）
if ! launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1; then
  echo "任务未加载，正在重新加载（RunAtLoad=true，加载后会立即执行一次）..."
  "$SKILL_ROOT/scripts/install.sh" --reload-only
fi

TIME_HH="$(schedule_time)"
echo "已恢复 ${LABEL}（每天 $TIME_HH 本地时间执行）"
echo "如需立即补跑一次：$SKILL_ROOT/scripts/checkin.py --source manual"
