#!/bin/bash
# run_scheduled.sh — launchd LaunchAgent 的执行入口。
#
# 职责：
#   1. 固定工作目录与 PATH；
#   2. "今日是否已执行"的快速判断由 checkin.py 内部完成（带锁）；
#   3. 调用 checkin.py --source scheduled；
#   4. 把 stdout/stderr 全部落到本工具自己的日志目录。
#
# 不调用任何大模型，不消耗模型 Token。
set -u
source "$(cd "$(dirname "$0")" && pwd)/common.sh"

ensure_dirs

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export PYTHONUNBUFFERED=1

echo "===== [$(date '+%Y-%m-%d %H:%M:%S')] launchd 触发 =====" >> "$LOG_FILE"
"$PY" "$SKILL_ROOT/scripts/checkin.py" --source scheduled "$@"
RC=$?
echo "===== [$(date '+%Y-%m-%d %H:%M:%S')] 结束 rc=$RC =====" >> "$LOG_FILE"
exit $RC
