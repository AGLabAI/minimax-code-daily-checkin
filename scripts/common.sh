#!/bin/bash
# common.sh — 所有脚本共用的路径解析、配置读取与任务归属校验。
#
# 设计约束（开源版）：
#   * 任何路径都由脚本自身位置与 $HOME 推导，不写死用户名、主目录或设备名；
#   * 运行数据与代码分离，默认落在用户自己的目录 ~/.minimax-code-daily-checkin/；
#   * 全部路径都可用环境变量覆盖，便于多实例 / 隔离测试。
#
# 路径解析优先级（**必须与 scripts/checkin.py 完全一致**）：
#   环境变量 > 配置文件 > MINIMAX_CHECKIN_HOME 派生 > 默认值
#
# 用法：source "$(dirname "$0")/common.sh"
# 本文件只应被 source，不要单独执行。

# --- 基础路径 ---------------------------------------------------------------
#
# 说明（第四轮整改）：公开预览版**只支持默认安装布局** ——
#   运行数据  ~/.minimax-code-daily-checkin/{state,logs}
#   配置文件  <Skill 目录>/config/config.json
#   解释器    /usr/bin/python3
#   Label     local.minimax-code-daily-checkin
#
# 下面这些环境变量是**内部机制**（供自动化测试隔离运行目录使用），
# **不是**面向用户的功能承诺：install.sh 会把解析结果固化进 LaunchAgent，
# 因此定时任务与手动执行始终使用同一套路径。

SKILL_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# launchd 任务 Label
#   公开版使用**独立** Label，与任何已有的个人安装实例互不冲突。
LABEL="${MINIMAX_CHECKIN_LABEL:-local.minimax-code-daily-checkin}"

# 解释器：默认用 macOS 自带的 /usr/bin/python3（Python 3.9，launchd 环境下最稳）
PY="${MINIMAX_CHECKIN_PYTHON:-/usr/bin/python3}"

# 生效配置文件（不存在时回退到 config/config.example.json，再回退到内置默认值）
CONFIG_DEFAULT="$SKILL_ROOT/config/config.json"
CONFIG_FILE="${MINIMAX_CHECKIN_CONFIG:-$CONFIG_DEFAULT}"
CONFIG_EXAMPLE="$SKILL_ROOT/config/config.example.json"

# 运行数据根目录：状态与日志都放在这里，与其它工具完全隔离
DEFAULT_HOME="$HOME/.minimax-code-daily-checkin"

# --- 配置读取 ---------------------------------------------------------------

# cfg_get <dotted.key> [default]
# 依次尝试：生效配置 → 示例配置 → 传入的默认值。
# 配置文件不存在或损坏时静默回退，不让运维脚本因为一个坏 JSON 直接失败。
cfg_get() {
  "$PY" - "$CONFIG_FILE" "$CONFIG_EXAMPLE" "$1" "${2:-}" <<'PY'
import json
import os
import sys

cfg_path, example_path, key, default = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]


def read(path):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return None


def pick(cfg, key, default):
    cur = cfg
    for part in key.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    if cur is None or cur == "":
        return default
    return cur


value = default
for path in (cfg_path, example_path):
    data = read(path)
    if data is None:
        continue
    value = pick(data, key, value)
    break

if isinstance(value, (dict, list)):
    value = json.dumps(value, ensure_ascii=False)
print(value)
PY
}

# 展开 ~ 开头
expand_home() {
  case "$1" in
    "~") printf '%s' "$HOME" ;;
    "~/"*) printf '%s' "$HOME/${1#~/}" ;;
    *) printf '%s' "$1" ;;
  esac
}

# --- 运行目录解析（与 checkin.py 一致）---------------------------------------

CHECKIN_HOME="$(expand_home "${MINIMAX_CHECKIN_HOME:-$DEFAULT_HOME}")"

_cfg_state="$(cfg_get state_dir "")"
if [ -n "${MINIMAX_CHECKIN_STATE_DIR:-}" ]; then
  STATE_DIR="$(expand_home "$MINIMAX_CHECKIN_STATE_DIR")"
elif [ -n "$_cfg_state" ]; then
  STATE_DIR="$(expand_home "$_cfg_state")"
else
  STATE_DIR="$CHECKIN_HOME/state"
fi

_cfg_log="$(cfg_get log_dir "")"
if [ -n "${MINIMAX_CHECKIN_LOG_DIR:-}" ]; then
  LOG_DIR="$(expand_home "$MINIMAX_CHECKIN_LOG_DIR")"
elif [ -n "$_cfg_log" ]; then
  LOG_DIR="$(expand_home "$_cfg_log")"
else
  LOG_DIR="$CHECKIN_HOME/logs"
fi

LOG_FILE="$LOG_DIR/minimax-code-daily-checkin.log"
STATE_FILE="$STATE_DIR/state.json"
LAST_RESULT_FILE="$STATE_DIR/last_result.json"
DRYRUN_RESULT_FILE="$STATE_DIR/last_dry_run.json"

# --- 任务归属校验 -----------------------------------------------------------

PLIST_DST="$HOME/Library/LaunchAgents/$LABEL.plist"

# plist_owner <plist_path>
#   0 -> 该 plist 由**本 Skill 目录**创建（可安全操作）
#   1 -> 该 plist 不存在
#   2 -> 该 plist 存在但**不属于本 Skill**（属于别的安装实例或他人文件）
#
# 归属依据：plist 内的 MINIMAX_CHECKIN_SKILL_ROOT 与当前 SKILL_ROOT 一致。
# 这样多实例并存时，本脚本绝不会覆盖或卸载别人的任务。
plist_owner() {
  local p="$1"
  [ -f "$p" ] || return 1
  local root
  root="$(/usr/libexec/PlistBuddy -c "Print :EnvironmentVariables:MINIMAX_CHECKIN_SKILL_ROOT" "$p" 2>/dev/null || true)"
  if [ -n "$root" ] && [ "$root" = "$SKILL_ROOT" ]; then
    return 0
  fi
  return 2
}

# require_own_task —— 不属于本 Skill 就拒绝操作
require_own_task() {
  local p="${1:-$PLIST_DST}"
  local rc=0
  plist_owner "$p" || rc=$?
  case "$rc" in
    0) return 0 ;;
    1) echo "未安装：$p"; return 1 ;;
    2)
      echo "拒绝操作：${p} 不属于当前 Skill 目录（${SKILL_ROOT}）。"
      echo "它可能属于另一个安装实例；本脚本不会动它。"
      return 1
      ;;
  esac
}

# --- 常用动作 ---------------------------------------------------------------

ensure_dirs() {
  mkdir -p "$STATE_DIR" "$LOG_DIR" 2>/dev/null || true
  chmod 700 "$STATE_DIR" "$LOG_DIR" 2>/dev/null || true
}

# schedule_time（HH:MM），缺省 00:01
schedule_time() {
  cfg_get schedule_time "00:01"
}

# 下一次计划执行时间（本地时区）
print_next_run() {
  local t="$1"
  "$PY" - "$t" <<'PY'
import datetime
import sys

raw = sys.argv[1]
try:
    h, m = [int(x) for x in raw.split(":")[:2]]
    now = datetime.datetime.now()
    t = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if t <= now:
        t += datetime.timedelta(days=1)
    print("  下一次：" + t.strftime("%Y-%m-%d %H:%M:%S"))
except Exception:
    pass
PY
}
