#!/bin/bash
# uninstall.sh — 卸载本工具自己的定时任务。
#
#   ./uninstall.sh    卸载 launchd 任务，**保留全部运行数据**（状态、日志、OCR 临时目录）
#
# ── 设计说明（第二轮审查整改）─────────────────────────────────────────────
# 本版本**不再提供 --purge / 自动删除数据目录的功能**。
# 原因：目录删除一旦路径判断有偏差，可能误删用户其它目录；公开工具应当
# 采取「最小破坏」原则。因此：
#   * 只操作本工具自己的 LaunchAgent（且必须通过归属校验）；
#   * **绝不删除**用户的运行数据；
#   * 卸载后明确打印运行数据的位置，由用户自行决定是否手工清理。
#
# 操作范围（严格限定）：
#   删除  ~/Library/LaunchAgents/<LABEL>.plist（且仅当归属校验通过）
#   删除  <Skill 目录>/config/minimax-checkin.terminal（历史版本遗留的安装产物）
#   保留  <运行数据目录>（状态 / 日志 / 锁 / OCR 临时目录）
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"

if [ "${1:-}" = "--purge" ]; then
  echo "本版本不支持 --purge（自动删除运行数据）。" >&2
  echo "卸载只移除本工具自己的定时任务，运行数据会被完整保留。" >&2
  echo "如需清理，请在确认内容后手工删除：$CHECKIN_HOME" >&2
  exit 2
fi

# ── 归属校验：只卸载属于当前 Skill 目录的任务 ───────────────────────────
owner_rc=0
plist_owner "$PLIST_DST" || owner_rc=$?
if [ "$owner_rc" = "2" ]; then
  echo "拒绝操作：${PLIST_DST} 不属于当前 Skill 目录（${SKILL_ROOT}）。"
  echo "它可能属于另一个安装实例；本脚本不会动它。"
  echo
  echo "运行数据**已保留**（本脚本不做任何删除）："
  echo "  状态 / 结果 / 锁: $STATE_DIR"
  echo "  日志:              $LOG_DIR"
  exit 1
fi

if [ "$owner_rc" = "1" ]; then
  echo "未找到 ${PLIST_DST}（可能未安装），无需卸载。"
  echo
  echo "运行数据**已保留**（本脚本不做任何删除）："
  echo "  状态 / 结果 / 锁: $STATE_DIR"
  echo "  日志:              $LOG_DIR"
  exit 0
fi

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl enable "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$PLIST_DST"
echo "已删除 $PLIST_DST"
echo "已卸载 $LABEL"

# 清理历史版本遗留的 Terminal 转发安装产物（本工具自己生成的文件）。
# 转发功能已从公开预览版移除，这个文件不会再被创建。
LEGACY_TERM="$SKILL_ROOT/config/minimax-checkin.terminal"
if [ -f "$LEGACY_TERM" ]; then
  rm -f "$LEGACY_TERM"
  echo "已清理历史安装产物: $LEGACY_TERM"
fi
echo
echo "运行数据**已保留**（本脚本不做任何删除）："
echo "  状态 / 结果 / 锁: $STATE_DIR"
echo "  日志:              $LOG_DIR"
echo "如需清理，请自行确认后手工删除上述目录。"
