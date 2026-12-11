#!/bin/bash
# pause.sh — 暂停每日定时签到（保留配置与历史记录，不卸载任务）。
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"

# 只操作属于当前 Skill 目录的任务
require_own_task "$PLIST_DST" || exit 1

launchctl disable "gui/$(id -u)/$LABEL"

TIME_HH="$(schedule_time)"
echo "已暂停 ${LABEL}（每天 $TIME_HH 本地时间不再自动执行）"
echo "恢复：$(dirname "$0")/resume.sh"
