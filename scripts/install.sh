#!/bin/bash
# install.sh — 安装/更新 launchd 用户级定时任务。
#
#   ./install.sh                安装或更新（保持既有签到时间）
#   ./install.sh --time 00:01   安装并指定每天执行时间（本地时区）
#   ./install.sh --reload-only  仅重新加载已有任务
#   ./install.sh --dry-run      只打印将要做的改动，不写文件、不动 launchd
#
# ── 副作用声明（重要）──────────────────────────────────────────────────────
# 本 plist 含有 RunAtLoad=true，因此 **launchctl bootstrap / reload 会立即
# 触发一次真实执行**（真实读取客户端界面，可能真实领取积分）。
# `--dry-run` 是唯一完全无副作用的模式：它不写文件、不加载/重载任务、
# 不触发任何签到。任何参数组合下 --dry-run 都优先。
#
# 操作范围（严格限定，不会碰用户其它任何配置）：
#   写入  ~/Library/LaunchAgents/<LABEL>.plist
#   创建  <运行数据目录>/state 与 /logs
#   覆盖已有 plist 前自动备份为 <同名>.bak-<时间戳>
#   若目标 plist 属于**别的**安装实例 → 拒绝覆盖
set -euo pipefail
source "$(cd "$(dirname "$0")" && pwd)/common.sh"

PLIST_SRC="$SKILL_ROOT/launchd/$LABEL.plist.template"

TIME_ARG=""
RELOAD_ONLY=0
DRY_RUN=0
while [ $# -gt 0 ]; do
  case "$1" in
    --time) TIME_ARG="${2:-}"; shift 2 ;;
    --reload-only) RELOAD_ONLY=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    *) echo "未知参数: $1"; exit 2 ;;
  esac
done

# ── 任务归属检查：绝不覆盖别的安装实例 ──────────────────────────────────
owner_rc=0
plist_owner "$PLIST_DST" || owner_rc=$?
OWNERSHIP_CONFLICT=0
if [ "$owner_rc" = "2" ]; then
  OWNERSHIP_CONFLICT=1
fi

# ── 解析时间 ────────────────────────────────────────────────────────────
HH="$(printf '%s' "$(schedule_time)" | cut -d: -f1)"
MM="$(printf '%s' "$(schedule_time)" | cut -d: -f2)"
if [ -n "$TIME_ARG" ]; then
  HH="${TIME_ARG%%:*}"
  MM="${TIME_ARG##*:}"
fi
case "$HH" in [0-9]*) ;; *) echo "非法时间: $HH:$MM"; exit 2 ;; esac
case "$MM" in [0-9]*) ;; *) echo "非法时间: $HH:$MM"; exit 2 ;; esac
HH="$(printf '%02d' "$((10#$HH))")"
MM="$(printf '%02d' "$((10#$MM))")"
if [ "$HH" -gt 23 ] || [ "$MM" -gt 59 ]; then
  echo "非法时间: $HH:$MM"; exit 2
fi

# ── dry-run：任何参数组合下都优先，且完全无副作用 ───────────────────────
if [ "$DRY_RUN" = "1" ]; then
  echo "[dry-run] Label:        $LABEL"
  echo "[dry-run] 将渲染 plist:  ${PLIST_DST}（每天 ${HH}:${MM} 本地时间）"
  echo "[dry-run] 将创建运行数据目录: ${CHECKIN_HOME}"
  echo "[dry-run] 将加载 launchd 任务: ${LABEL}"
  if [ "$OWNERSHIP_CONFLICT" = "1" ]; then
    echo "[dry-run] ⚠ 警告：${PLIST_DST} 不属于当前 Skill 目录，真实安装会被拒绝。"
  fi
  echo "[dry-run] 本模式不写文件、不加载/重载任务、不触发任何签到。"
  exit 0
fi

# 真实安装时若存在归属冲突 → 拒绝覆盖
if [ "$OWNERSHIP_CONFLICT" = "1" ]; then
  echo "拒绝覆盖：${PLIST_DST} 不属于当前 Skill 目录（${SKILL_ROOT}）。"
  echo "它可能属于另一个安装实例；本脚本不会覆盖它。"
  exit 1
fi

# ── 真实安装 ────────────────────────────────────────────────────────────
if [ ! -f "$PLIST_SRC" ]; then
  echo "找不到模板: $PLIST_SRC"; exit 1
fi

# 首次安装：从示例复制一份生效配置（用户之后自行编辑）
if [ "$CONFIG_FILE" = "$CONFIG_DEFAULT" ] && [ ! -f "$CONFIG_FILE" ] \
   && [ -f "$CONFIG_EXAMPLE" ]; then
  cp "$CONFIG_EXAMPLE" "$CONFIG_FILE"
  chmod 600 "$CONFIG_FILE" 2>/dev/null || true
  echo "已从示例创建配置: $CONFIG_FILE"
fi

mkdir -p "$HOME/Library/LaunchAgents"
ensure_dirs

# 覆盖已有 plist 前先备份（只针对本工具自己的 Label）
if [ -f "$PLIST_DST" ]; then
  BAK="$PLIST_DST.bak-$(date +%Y%m%d%H%M%S)"
  cp -p "$PLIST_DST" "$BAK"
  echo "已备份原 plist: $BAK"
fi

# 渲染：占位符做 XML 转义（路径里可能有 & < >），写入临时文件
# 显式模板：macOS 与 GNU mktemp 都要求模板里含 X，
# `mktemp -t` 在 GNU mktemp 下行为不同，这里统一用可移植写法。
TMP_BASE="${TMPDIR:-/tmp}"
TMP_PLIST="$(mktemp "${TMP_BASE}/mcdci-plist.XXXXXX")"
trap 'rm -f "$TMP_PLIST" 2>/dev/null || true' EXIT

"$PY" - "$PLIST_SRC" "$TMP_PLIST" "$SKILL_ROOT" "$LABEL" "$HH" "$MM" "$LOG_DIR" \
        "$CHECKIN_HOME" "$STATE_DIR" "$CONFIG_FILE" "$PY" <<'PY'
import io
import sys

from xml.sax.saxutils import escape


def esc(v):
    return escape(str(v), {'"': "&quot;", "'": "&apos;"})


(src, dst, skill_root, label, hh, mm, log_dir,
 checkin_home, state_dir, config_file, python_bin) = sys.argv[1:12]

with io.open(src, encoding="utf-8") as f:
    content = f.read()
content = (content.replace("@@SKILL_ROOT@@", esc(skill_root))
                    .replace("@@LABEL@@", esc(label))
                    .replace("@@HOUR@@", esc(hh))
                    .replace("@@MINUTE@@", esc(mm))
                    .replace("@@LOG_DIR@@", esc(log_dir))
                    .replace("@@CHECKIN_HOME@@", esc(checkin_home))
                    .replace("@@STATE_DIR@@", esc(state_dir))
                    .replace("@@CONFIG_FILE@@", esc(config_file))
                    .replace("@@PYTHON@@", esc(python_bin)))
with io.open(dst, "w", encoding="utf-8") as f:
    f.write(content)
PY

# ── 语法校验：渲染结果必须是合法 plist / 合法 XML，否则拒绝安装 ────────
if ! /usr/bin/plutil -lint "$TMP_PLIST" >/dev/null 2>&1; then
  echo "渲染出的 plist 未通过 plutil 校验，拒绝安装：" >&2
  /usr/bin/plutil -lint "$TMP_PLIST" >&2 || true
  exit 1
fi
cp "$TMP_PLIST" "$PLIST_DST"
chmod 644 "$PLIST_DST"
echo "已写入 ${PLIST_DST}（每天 $HH:$MM 本地时间）"

if [ "$RELOAD_ONLY" = "1" ]; then
  [ -f "$PLIST_DST" ] || { echo "未安装: $PLIST_DST"; exit 1; }
fi

UID_NUM="$(id -u)"
launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$UID_NUM" "$PLIST_DST"
launchctl enable "gui/$UID_NUM/$LABEL" 2>/dev/null || true

echo "已加载 $LABEL"
echo "注意：plist 含 RunAtLoad=true，加载后 launchd 会**立即执行一次**（可能真实领取积分）。"
echo "      只想预览请用 ./scripts/install.sh --dry-run"
launchctl print "gui/$UID_NUM/$LABEL" 2>/dev/null | grep -E "state =|program =|runs =|last exit code" | head -8 || true
echo
echo "下一次执行时间（本地时区 $(date +%Z)）："
print_next_run "$HH:$MM"
