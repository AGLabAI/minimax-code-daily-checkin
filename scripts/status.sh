#!/bin/bash
# status.sh — 查询最近一次签到结果、当前定时任务状态与下一次执行时间。
set -u
source "$(cd "$(dirname "$0")" && pwd)/common.sh"

TIME_HH="$(schedule_time)"

echo "===== MiniMax Code 每日签到 · 状态 ====="
echo
echo "[安装位置]"
echo "  Skill 目录: $SKILL_ROOT"
echo "  配置文件:   $CONFIG_FILE"
echo "  运行数据:   $CHECKIN_HOME"
echo "  定时任务:   $LABEL"

echo
echo "[任务归属]"
owner_rc=0
plist_owner "$PLIST_DST" || owner_rc=$?
case "$owner_rc" in
  0) echo "  已安装，且属于当前 Skill 目录" ;;
  1) echo "  未安装（$PLIST_DST 不存在）" ;;
  2) echo "  ${PLIST_DST} 存在但**不属于**当前 Skill 目录 —— 本工具不会操作它" ;;
esac

echo
echo "[通知]"
echo "  enabled:  $(cfg_get notify.enabled "false")"
echo "  platform: $(cfg_get notify.platform "none")"

echo
echo "[定时任务]"
if launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1; then
  launchctl print "gui/$(id -u)/$LABEL" 2>/dev/null \
    | grep -E "^\s*(state|runs|last exit code|program) " | sed 's/^/  /' | head -6
  if launchctl print-disabled "gui/$(id -u)" 2>/dev/null | grep -q "\"$LABEL\" => true"; then
    echo "  状态：已暂停（disabled）"
  else
    echo "  状态：已启用"
  fi
else
  echo "  未安装或未加载（${LABEL}）"
fi

echo
echo "[下一次计划执行]"
if [ -n "${TIME_HH:-}" ]; then
  echo "  每天 ${TIME_HH}（本地时区 $(date +%Z)）"
  print_next_run "$TIME_HH"
fi

echo
echo "[最近一次结果]"
if [ -f "$LAST_RESULT_FILE" ]; then
  "$PY" - "$LAST_RESULT_FILE" <<'PY'
import json
import sys

d = json.load(open(sys.argv[1]))
for k in ("status", "exit_code", "date", "time", "points", "streak", "reason",
          "notify"):
    if k in d and d[k] not in (None, ""):
        print("  %-10s %s" % (k + ":", json.dumps(d[k], ensure_ascii=False)))
PY
else
  echo "  尚无执行记录"
fi

echo
echo "[最近一次 dry-run]"
if [ -f "$DRYRUN_RESULT_FILE" ]; then
  "$PY" - "$DRYRUN_RESULT_FILE" <<'PY'
import json
import sys

d = json.load(open(sys.argv[1]))
print("  status: %s" % d.get("status"))
print("  time:   %s" % d.get("time"))
PY
else
  echo "  尚无 dry-run 记录"
fi

echo
echo "[本地状态]"
if [ -f "$STATE_FILE" ]; then
  cat "$STATE_FILE" | sed 's/^/  /'
else
  echo "  尚无状态文件"
fi

echo
echo "[最近日志]"
if [ -f "$LOG_FILE" ]; then
  tail -n 12 "$LOG_FILE" | sed 's/^/  /'
else
  echo "  尚无日志"
fi
echo
echo "提示：$SKILL_ROOT/scripts/checkin.py --json 可立即执行一次并输出 JSON。"
echo "提示：退出码只是便捷信号，权威状态是结果 JSON 里的 status 字段。"
