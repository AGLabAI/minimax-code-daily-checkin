# MiniMax Code 每日自动签到

> 一个**非官方**的社区工具：在 macOS 上每天自动为 **MiniMax Code 客户端**领取「每日签到」积分。
> 全流程本地执行，**不调用任何大模型、不消耗任何模型 Token**。

[![Status](https://img.shields.io/badge/status-Preview-orange.svg)](#1-项目状态preview)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](#12-许可证license)
[![Platform](https://img.shields.io/badge/platform-macOS-lightgrey.svg)](#4-系统与软件依赖)
[![Model Token](https://img.shields.io/badge/model%20token-0-blue.svg)](#3-核心功能)

---

## 1. 项目状态（Preview）

> **本项目目前处于 Preview 预览阶段。**
> 这意味着：接口、配置项、目录结构与脚本行为都**可能发生变化**，不承诺向后兼容；
> 请把它当作「可以试用、需要自己承担升级成本」的工具，而不是稳定服务。

| 项目 | 状态 |
|---|---|
| 版本 | `1.3.0-preview.1`（公开预览版） |
| 稳定性 | ⚠️ 未做长期连续运行验证 |
| 兼容性 | ⚠️ 仅在少数 macOS 组合上实测过，见 §14 |
| 许可证 | ✅ **MIT License**，见 §12 与仓库根目录的 `LICENSE` |
| 官方认可 | ❌ 无，与 MiniMax 官方无任何隶属或背书关系 |

**继续使用前请务必先读 §16「合规说明」** —— 维护者已向 MiniMax 官方确认本项目涉及的自动签到与开源分享获得允许（§16.1），但**本项目仍是个人维护的非官方社区工具**，官方协议与使用风险由使用者自行判断。

---

## 2. 项目简介

MiniMax Code 客户端内置了「每日签到」入口（位于左下角用户菜单中），可以领取每日积分与连续签到奖励。这个入口只能在 GUI 里手动点击。

本工具用 **macOS 官方无障碍（Accessibility）接口**驱动已安装的 MiniMax Code 客户端，自动完成：

> 左下角用户菜单 → 「每日签到」面板 → 读取真实状态 → 仅在今日未签到时点击领取 → 回读确认 → 落盘结果 → （可选）发送通知

**本工具不做什么**（硬边界）：

- 不逆向、不抓包、不调用客户端的私有接口；
- 不提取、不存储、不转发客户端的登录凭证；
- 不绕过验证码或任何安全校验；
- 不做积分余额查询、积分兑换；
- 不触碰其它应用的定时任务或配置；
- **不承诺固定积分收益**——积分多少完全由客户端决定，本工具只如实转述界面上可验证的数字；
- **不分发**任何 MiniMax 官方二进制、驱动或资源。

---

## 3. 核心功能

| 功能 | 说明 |
|---|---|
| 定时签到 | 每天固定时间（默认 `00:01`，本地时区）自动执行 |
| 状态预检 | 执行前先读面板，已签到则**一个像素都不点** |
| 结果回读 | 点击后重新读面板，确认「今日已签到」或「签到成功 +N 积分」才算成功 |
| 防重复 | `flock` 互斥锁 + 同日状态去重，同一自然日最多成功领取一次 |
| 失败重试 | 仅对临时故障有限重试；**重试前先复查是否已签到** |
| 免窗口执行 | 复用官方 Computer Use 组件的 daemon，全程不弹任何窗口 |
| 界面自愈 | 侧边栏折叠自动展开并在结束后还原；公告弹层自动关闭 |
| OCR 兜底 | AX 树读不到时用 macOS 内置 Vision 框架做像素级 OCR（无需第三方依赖） |
| 可选通知 | 默认关闭；支持通用 webhook / macOS 信息 App / 外部 Hermes CLI 三种通道 |
| 零模型 Token | 纯本地脚本 + 官方 Cua Driver，不调用任何大模型 |
| 明确退出码 | 成功/已签到/失败/权限/登录/界面变化/并发 等状态各有独立退出码，见 §9.3 |

---

## 4. 系统与软件依赖

| 依赖 | 版本要求 | 说明 |
|---|---|---|
| macOS | 13 Ventura 及以上（arm64 / Intel 均可） | 需要 AppKit、Vision、Accessibility 框架 |
| Python | 3.9+ | 用系统自带的 `/usr/bin/python3` 即可，**无第三方 Python 依赖** |
| MiniMax Code | 已安装且已登录 | 本工具只驱动你本机已安装的官方客户端 |
| MiniMax Computer Use | 随 MiniMax Code 提供的 computer-use 组件 | 界面自动化引擎，**由官方客户端分发**，本项目不分发 |
| Xcode Command Line Tools | 可选 | 只有在需要本地 Vision OCR 兜底时才需要 `clang` |

**第三方运行时依赖：无。** 全部代码只使用 Python 标准库与 macOS 系统框架。

> ⚠️ 上表是**开发环境实测组合**，不是受支持矩阵。其他 macOS 版本、客户端版本与通知通道**未做验证**，见 §14.2。

---

## 5. 工作原理与架构

```
launchd (每天 00:01)  ──►  scripts/run_scheduled.sh  ──►  scripts/checkin.py
                                                                │
                            执行路径（两条，逐级降级）              │
                                                                │
     ① 官方 Computer Use 组件的 daemon                        │
        （bundle com.minimax.computer-use，                    │
          TCC 责任进程是它自己 → launchd 也能用，**免窗口**）    │
                                                                │ 不可用 ↓
     ② 当前进程自己起 daemon                                    │
        （手动从终端跑时继承终端身份）                           │ 无权限 ↓
                                                    明确的失败结果 + 安全退出
                                                    （FAILED / PERMISSION_REQUIRED）
                                                                ▼
              MiniMax 官方 Cua Driver（Accessibility 动作）
                 左下角用户菜单 →「每日签到」面板 → 读取状态 → 领取 → 回读确认
                                                                │
                                                                ▼
                state.json / last_result.json  +  （可选）通知
```

### 5.1 执行路径与失败处理

macOS 的「辅助功能」「屏幕录制」是 **TCC 按责任进程**授权的：

- 从终端手动执行 → 继承终端身份 → 可用；
- **launchd 直接启动的进程** → 责任进程是 `launchd` → **没有**这两个权限。

所以定时任务不能简单地“直接跑”。本工具的做法是：

1. **优先复用官方 daemon**：`MiniMax Computer Use.app` 拉起的 Cua Driver daemon，其 TCC 责任进程是它自己。只要给这个应用授权「辅助功能 + 屏幕录制」，**任何调用方（包括 launchd）都能直接驱动界面自动化**——这就是免窗口路径，也是日常最省事的一条。
2. **降级到自起 daemon**：官方组件不可用时，在当前进程内起一个 daemon（手动从终端跑时能继承终端身份）。
3. **两条都不通**：给出**明确的失败结果并安全退出** —— 官方驱动不可用记 `FAILED`，权限不足记 `PERMISSION_REQUIRED`，两者都会写入结果文件并在启用通知时告知用户。

> **本版不再有窗口转发降级路径。** 早期版本会在无权限时用 `open -gj -a Terminal` 打开一个专用窗口执行，再按 tty 精确回收。该路径涉及窗口生命周期、参数转发与完成判定等一整套边界情况，**首个公开版本不承担这份复杂性**，因此已整体移除（详见 §9.2）。
>
> ⚠️ **官方组件 ≠ 官方公开支持的第三方接口。** 本项目调用的是随官方客户端**分发**的 Computer Use 驱动所暴露的能力；截至本仓库发布时，**没有**找到官方文档明确将其作为「面向第三方工具的公开接口」加以承诺。分发 ≠ 授权，这条边界请自行评估（详见 §16.2）。

### 5.2 界面识别为什么这么“讲究”

界面自动化最常见的坑是**点错东西**。本工具在两个地方做了强约束：

**① 账户入口不能用“左下角有个短文本”来定位。**
折叠的侧边栏会把会话区也挤到窗口最左边，而会话里的状态文案同样满足「短文本 + 在左下角」。因此账户入口必须同时满足：短文案静态文本、位于侧边栏列、贴近窗口底边、**且与账户行的按钮/图标簇同行**。识别不到就换策略，**绝不退化成“随便点个文本”**。

**② 面板状态不能靠全文搜关键词。**
你自己的对话里就可能出现「今日已签到」「暂不可签到」等字样，全局搜会读出自相矛盾的结果。因此面板元素**按角色**识别：`AXHeading 每日签到` / `AXList 签到进度` / `AXButton 今日已签到|签到得 N|暂不可签到`，连续天数再在面板包围盒内解析。

**③ 打开菜单用策略阶梯，每步都验证。**
S1 AXPress 展开侧边栏 + AXPress 账户 → S2 像素点击展开 + 像素点击账户 → S3 直接像素点击账户 → S4 Vision OCR 定位账户名。
每一步之后都重新读 AX 树确认「每日签到」菜单项真的出现——**AXPress 返回成功不等于菜单已打开**。四种策略全失败则安全退出（`UI_CHANGED`），不点任何来路不明的元素。

---

## 6. 安装

```bash
git clone <this-repo> minimax-code-daily-checkin
cd minimax-code-daily-checkin

# 看看将要改动什么（不写文件、不动 launchd、不触发签到）
./scripts/install.sh --dry-run

# 按 config/config.json 里的时间安装（默认 00:01）
./scripts/install.sh

# 或者直接指定时间
./scripts/install.sh --time 00:30
```

### 6.1 安装脚本会做什么（严格限定的作用域）

| 动作 | 路径 |
|---|---|
| 写入 | `~/Library/LaunchAgents/local.minimax-code-daily-checkin.plist` |
| 创建 | `~/.minimax-code-daily-checkin/state` 与 `~/.minimax-code-daily-checkin/logs`（权限 `0700`） |
| 备份 | 覆盖已有 plist 前先存为 `<同名>.bak-<时间戳>` |

**不会**触碰你其它的 LaunchAgent、其它工具的状态目录或日志。

> **⚠️ 安装不是无副作用操作。** 任务使用 `StartCalendarInterval` + `RunAtLoad=true`，因此**安装完成的那一刻 launchd 会立即触发一次实际运行**（会真实读取面板，状态显示「今日已签到」时不会点击）。如果你不希望立即发生任何事情，请先只跑 `--dry-run`。
>
> `--dry-run` 是**唯一完全无副作用**的模式：任何参数组合下（包括 `--dry-run --reload-only`）它都**不写文件、不加载或重载任务、不触发签到**。

### 6.2 任务归属：不会覆盖别人的任务

- 公开版使用独立 Label **`local.minimax-code-daily-checkin`**（`local.` 前缀是 Apple 保留给第三方工具的命名空间，不会占用 MiniMax 的 `com.minimax` 命名空间）。
- plist 内写入归属标记 `EnvironmentVariables.MINIMAX_CHECKIN_SKILL_ROOT`。
- 安装 / 更新 / 暂停 / 恢复 / 卸载**全部先做归属校验**：如果目标 plist 不属于当前 Skill 目录，脚本**拒绝操作并退出**，不会静默覆盖或卸载其它安装实例。
- 公开预览版**不提供多实例支持**：Label 固定为上述值。需要同时跑多份时，请把本仓库复制到另一个目录并各自安装 —— 归属校验会阻止两个实例互相覆盖。

### 6.3 配置

首次安装会从 `config/config.example.json` 复制出 `config/config.json`。所有字段都可以删掉——删掉即使用内置默认值，**默认值不依赖任何个人路径**：

```bash
cp config/config.example.json config/config.json
$EDITOR config/config.json
```

常用项：

| 键 | 说明 |
|---|---|
| `schedule_time` | 每天执行时间 `HH:MM`（本地时区） |
| `device_name` | 通知里显示的设备名；**留空则自动取本机主机名** |
| `app_bundle_id` | 客户端 bundle id（默认 `com.minimax.agent.cn`）；可用 `app_bundle_ids` 列多个候选 |
| `ui.user_menu_label` | 账户显示名；**留空则自动识别**（识别到后会记住） |
| `ui.menu_item_label` | 签到菜单项文案（默认「每日签到」） |
| `ui.ocr_keep_images` | 是否保留 OCR 截图；**强烈建议保持 `false`**（见 §13.2） |
| `notify` | 通知配置，默认 `enabled=false` / `platform=none` |

### 6.4 路径契约（公开预览版只支持默认布局）

> **公开预览版只验证并支持下面这一套默认安装布局。**
> 自定义路径（把状态 / 日志放到别处、换 Python 解释器、换配置目录）
> **不属于本版承诺的能力**，也不建议自行改。

| 项 | 默认值 |
|---|---|
| 运行数据根目录 | `~/.minimax-code-daily-checkin/` |
| 状态 / 结果 / 锁 | `<运行数据根目录>/state/` |
| 日志 | `<运行数据根目录>/logs/` |
| 生效配置文件 | `<仓库>/config/config.json`（不存在时回退到 `config/config.example.json`） |
| Python 解释器 | `/usr/bin/python3` |
| LaunchAgent Label | `local.minimax-code-daily-checkin` |

**安装时会把上面这套路径固化进 LaunchAgent 的 `EnvironmentVariables`**
（只含路径，不含任何凭据、收件人或 Token）。因此：

> **手动执行与定时执行，始终使用同一套路径与配置。**

安装路径含**空格、中文或 XML 特殊字符**（`&`、`<`、`>`、`"`、单引号）均可正常工作：

- plist 采用结构化 XML 转义渲染，安装前用 `plutil -lint` 做语法校验，**校验不通过就不会安装**。

> 代码内部保留了若干同名环境变量，但它们是**自动化测试的隔离机制**（让测试能在临时目录里跑），
> **不是**面向用户的配置项；定时任务下由 plist 固化的值决定，不受你的 shell环境影响。
>
> **唯一的例外**：`MINIMAX_CHECKIN_DISABLE_OCR=1` 是面向用户的安全开关 ——
> 设置后完全关闭 OCR 兜底，**永不产生截图**（见 §13.2）。

---

## 7. 权限配置（辅助功能 / 屏幕录制）

界面自动化必须拿到这两个权限：

> 系统设置 → 隐私与安全性 → **辅助功能** → 打开 **MiniMax Computer Use**（或你的终端）
> 系统设置 → 隐私与安全性 → **屏幕与系统音频录制** → 同上

授权到 **MiniMax Computer Use.app** 即可享受**免窗口**路径——launchd 也能直接驱动界面自动化，不需要给终端或脚本单独授权，也不需要每次弹窗。

> 权限是**按责任进程**授予的。如果只给了终端而没给 **MiniMax Computer Use.app**，那么 launchd 定时任务会拿不到权限；本版**不再有窗口转发兜底**，任务会明确返回 `PERMISSION_REQUIRED` 并安全退出（见 §5.1）。

检查权限是否生效：

```bash
./scripts/checkin.py --dry-run --json
```

返回 `PERMISSION_REQUIRED` 就是权限没给对。

---

## 8. 定时签到

```bash
./scripts/set_time.sh 00:30      # 改时间（会重装 launchd 任务）
./scripts/pause.sh               # 暂停（保留配置与历史）
./scripts/resume.sh              # 恢复
./scripts/status.sh              # 看状态 / 下次执行时间 / 最近结果
./scripts/uninstall.sh           # 卸载（**保留全部运行数据**）
```

任务采用 `StartCalendarInterval` + `RunAtLoad=true`：

- 错过时间点、或机器重启后登录，会**补跑一次**；
- 同日去重规则保证**不会重复领取**。

> `set_time.sh` 与 `resume.sh` 都会重新安装/加载任务，**因此同样会触发一次实际运行**（`RunAtLoad`）。`resume.sh` 不会自动 `kickstart` 补跑；需要立刻补签请显式执行 `scripts/checkin.py --source manual`。

### 8.1 卸载

```bash
./scripts/uninstall.sh
```

卸载**只做两件事**：卸载并删除**属于本 Skill 目录**的那一个 LaunchAgent plist，然后打印运行数据的位置。

- **不删除任何运行数据**（状态、结果、日志、OCR 临时目录一律保留）；
- **没有 `--purge` 选项**——本版本已彻底移除自动删除数据目录的功能。若你传入 `--purge`，脚本会拒绝并返回退出码 `2`，同时告诉你数据目录在哪里，由你确认内容后手工清理。

---

## 9. 手动测试与 dry-run

```bash
# 只读面板状态，绝不点击签到按钮
./scripts/checkin.py --dry-run --json

# 立即手动执行一次（会真实领取）
./scripts/checkin.py --json

# 强制重跑且不发通知
./scripts/checkin.py --json --no-notify --force

# 离线模拟测试（98 项，不触碰真实客户端、不发真实通知、不领取积分）
python3 tests/test_checkin.py
```

`--dry-run` 仍会启动客户端并读取面板（这是唯一能确认界面是否可识别的办法），但**不会点击任何签到按钮**。

### 9.1 dry-run 的硬保证

`--dry-run` 在**任何执行路径**下都满足：

| 保证 | 说明 |
|---|---|
| 不点击 | 不触发任何「签到得 N」按钮 |
| 不通知 | `--dry-run` 强制关闭通知（即使配置里开着） |
| 不写正式状态 | **不**覆盖 `state.json` / `last_result.json`，结果单独写入 `last_dry_run.json` |
| 不受同日去重限制 | 已在当天签到过的机器也能再跑一次 dry-run 做检查 |

### 9.2 已移除的能力：窗口转发降级

早期版本在无 GUI 权限时，会把执行转发到一个专用的 Terminal 窗口（参数经请求文件传递，
结束后按 tty 精确回收窗口）。该路径涉及参数转发契约、父子进程完成判定、窗口生命周期
等一整套边界情况。

**本版已整体移除**：

- 删除 `scripts/run_with_gui.sh`、`scripts/close_terminal_window.sh` 与 Terminal 配置模板；
- `checkin.py` 不再有任何转发函数、转发请求 / 完成标记文件；
- 安装脚本不再生成 Terminal 安装产物；
- 退出码 `8`（转发失败）与 `9`（转发请求损坏）不再产生。

取而代之的是**明确的失败结果**：官方驱动不可用记 `FAILED`，权限不足记 `PERMISSION_REQUIRED`，
两者都会写入结果文件、按配置通知，并返回**非零**退出码 —— 不会出现「静默不执行」的情况。

### 9.3 退出码契约

| 退出码 | 含义 |
|---|---|
| `0` | 签到成功 / 今日已签到 / 今日已执行过 / dry-run 完成 |
| `1` | 业务失败（签到未完成） |
| `2` | 参数或配置错误 |
| `3` | 缺少辅助功能或屏幕录制权限 |
| `4` | 客户端需要重新登录 |
| `5` | 客户端界面无法识别 |
| `6` | 桌面会话不可用（锁屏 / 休眠） |
| `7` | 已有任务在执行（并发占用） |

> 早期版本还有 `8`（转发到 GUI 身份失败）与 `9`（转发请求损坏）两个转发专用退出码，
> 随窗口转发路径一并移除（见 §9.2）。

> **不要把 `rc=0` 单独当作「签到成功」的依据。** `0` 同时覆盖了「已签到」「今天已经跑过」和「dry-run 完成」。**权威状态是结果 JSON 的 `status` 字段**，其中同时写入 `status` 与 `exit_code` 两个字段。
>
> 通知失败**不会**改变签到退出码——签到状态先落盘，通知独立记录、独立重试。

---

## 10. 可选通知配置

通知**完全可选，默认关闭**。需要时在 `config/config.json` 的 `notify` 段里选一种通道。

配置结构是**嵌套**的（`notify.webhook.url`、`notify.imessage.target` …），与 `config/config.example.json` 和本节示例完全一致。

### 10.1 通用 webhook（推荐，最通用）

```json
"notify": {
  "enabled": true,
  "platform": "webhook",
  "attempts": 2,
  "webhook": {
    "url": "https://example.com/your-hook",
    "method": "POST",
    "headers": {}
  }
}
```

请求体是 JSON：`{"subject": "...", "body": "...", "text": "..."}`。
地址也可以用环境变量提供：`MINIMAX_CHECKIN_NOTIFY_WEBHOOK_URL`。
需要鉴权时把 Header 写进 `headers`（例如 `Authorization`）——**不要写进代码，也不要提交到仓库**。

### 10.2 macOS「信息」App

```json
"notify": {
  "enabled": true,
  "platform": "imessage",
  "imessage": { "target": "+15550100" }
}
```

收件人可用环境变量 `MINIMAX_CHECKIN_NOTIFY_IMESSAGE_TARGET` 提供。
首次运行会请求「自动化 / 信息」权限。

### 10.3 外部 Hermes CLI（bluebubbles 等平台）

```json
"notify": {
  "enabled": true,
  "platform": "hermes",
  "hermes": {
    "binary": "/absolute/path/to/hermes",
    "channel_directory": "/absolute/path/to/channel_directory.json",
    "platform": "bluebubbles",
    "target": ""
  }
}
```

`target` 留空时从 `channel_directory.json` 里解析。也可分别用
`MINIMAX_CHECKIN_HERMES_BIN`、`MINIMAX_CHECKIN_CHANNEL_DIRECTORY` 提供。

### 10.4 通知错误信息的处理方式

通知失败时的输出**不会**原样写入日志。原则是：

> **外部程序的原始 stderr / stdout / 异常正文一律不记录、不落盘。**

外部程序（`osascript`、外部 Hermes CLI、HTTP 客户端）的输出可能夹带任意形态的凭证
（`X-API-Key: …` 这类自定义 Header 就可能整体绕过正则），因此本项目**不再依赖正则去猜**
哪些内容像凭证，而是**根本不记录原文**。失败时只保留：

| 信息 | 是否保留 |
|---|---|
| 固定的错误类别（如「webhook 请求失败（网络错误）」） | ✅ |
| HTTP 状态码 | ✅ |
| 外部程序的退出码 | ✅ |
| 外部程序的 stderr / stdout 原文 | ❌ 不记录 |
| 异常正文 | ❌ 不记录 |
| 外部返回的标识（如 `message_id`、`platform`） | ❌ **完全不记录**（外部可控的任意字符串，可能夹带凭证） |

`tools/scan_secrets.py` 也会对仓库做同类扫描。**零命中不等于安全，请配合人工审阅。**

---

## 11. 安全设计

- **最小权限**：只使用无障碍动作，不读写客户端的登录凭证，不注入、不 hook、不抓包。
- **不移动真实鼠标、不抢前台焦点**：全部走 AX 语义动作；只有在展开子面板这一处做一次真实像素点击，坐标由 AX 帧**动态换算**（不是固定屏幕坐标）。
- **不误伤用户环境**：
  - 侧边栏若原本是折叠态，签到结束后会**还原**；
  - 安装 / 更新 / 暂停 / 恢复 / 卸载只操作**通过归属校验**的自己的 Label 与自己的数据目录；
  - 卸载**不删除**任何运行数据。
- **运行数据最小暴露**：
  - 状态目录与日志目录权限 `0700`；
  - 状态 / 结果 / 日志文件权限 `0600`，写入采用**原子写**（临时文件 + rename）；
  - 配置文件若含凭据，建议自行 `chmod 600`。
- **不记录敏感内容**：日志与状态文件只记录状态码、时间、积分、连续天数；通知失败只留**脱敏后**的错误摘要。
- **凭据不入库**：所有收件人、地址、Token 都来自配置或环境变量，代码里没有任何真实值。
- **默认不打扰**：通知默认关闭；`--dry-run` 不点击、不通知；离线测试不碰真实客户端、不发真实通知。
- **自带扫描器**：
  - `tools/scan_secrets.py` —— 扫描仓库里的个人路径、邮箱、长数字串、疑似凭据与高熵字符串；
  - `tools/lint_shell_vars.py` —— 检查 Shell 脚本中「`$VAR` 后紧跟非 ASCII 字符导致变量名被吞掉」的隐患（本项目输出为中文，此类缺陷极易发生）。

---

## 12. 许可证（License）

本项目采用 **[MIT License](LICENSE)**，完整许可证文本见仓库根目录的 `LICENSE` 文件。

- 版权署名：`Copyright (c) 2026 jun`（使用 GitHub 公开昵称，不含真实姓名或个人邮箱）；
- 本仓库**不含**任何第三方专有代码：全部脚本与源码均为本项目原创，
  运行时只依赖 Python 标准库与 macOS 系统框架（详见 §4）；
- 随官方客户端分发的 MiniMax Computer Use 驱动**不在本仓库内**，因此**不在** MIT 授权范围内。

> 本项目为**非官方社区工具**，与 MiniMax 官方没有任何隶属或背书关系。
> 采用 MIT 许可证**不等于**获得官方背书，也不代表官方对第三方工具的质量承诺。

---

## 13. 已知限制

### 13.1 运行与兼容性

- **尚未完成长期稳定性验证**：本工具在开发者的 macOS 机器上跑通过真实签到，但**没有做过长时间、多轮、跨机器的连续运行验证**。请把它当作「能跑」的社区工具，而不是「久经验证」的稳定服务。
- **锁屏 / 休眠是硬限制**：屏幕锁定或机器休眠时 GUI 会话不可用，任务会得到 `SESSION_UNAVAILABLE`，**不会**在解锁后自动补领（macOS 唤醒后可能补跑定时任务，但界面操作仍需要已解锁的桌面会话）。解锁后请手动补签一次。
- **界面改版会失效**：客户端改版可能改变文案或结构，表现为 `UI_CHANGED`。可用 `--dry-run` 查看当前面板文案，再调整 `ui.menu_item_label` 等配置。
- **积分不固定**：积分多少由服务端决定，本工具只如实转述界面上可验证的数字。
- **权限依赖官方组件**：`MiniMax Computer Use.app` 必须由官方渠道安装并授权；本项目**不分发**任何官方二进制或驱动。
- **仅 macOS**：依赖 launchd、AX、Vision、TCC，没有跨平台版本。
- **需要客户端已登录**：未登录时返回 `LOGIN_REQUIRED`，不会尝试登录。
- **Preview 阶段**：配置结构、目录布局、退出码都可能在后续版本变化。

### 13.2 OCR 截图的隐私边界

OCR 兜底需要**整窗截图**，因此截图里**必然包含**该窗口的其它内容（例如会话正文）。为此：

- 截图统一写入 `<state_dir>/ocr-tmp/`（权限 `0700`），**识别完成后立即删除**；
- `ui.ocr_keep_images` 默认 `false`；改为 `true` 才会保留（**不建议**）；
- 需要完全禁用 OCR 时设置 `MINIMAX_CHECKIN_DISABLE_OCR=1`。

### 13.3 提 Issue 时的隐私要求

> **请勿在 Issue / PR 中直接粘贴未脱敏的截图、日志、AX 树或 OCR 结果。**

这些内容可能包含你的会话正文、账户信息与其它隐私。提交前请：

1. 只保留**与问题相关**的最小片段；
2. 删除账户名、邮箱、手机号、路径中的用户名；
3. 贴日志前先跑一遍脱敏（或直接用 `tools/scan_secrets.py` 检查）；
4. 截图请手工涂抹后再上传。

---

## 14. 测试与验证情况

### 14.1 自动化测试

```bash
python3 tests/test_checkin.py
```

**98 项**离线模拟测试，全部使用假客户端、临时隔离目录与虚构数据：

| 分组（测试类） | 项数 | 覆盖内容 |
|---|---|---|
| `TestPanelRoleBasedParsing` | 3 | 对话文本不污染面板状态；按钮角色驱动状态；已签到按钮驱动状态 |
| `TestSidebarAndModal` | 7 | 折叠自动展开与还原；账户入口不与会话文案混淆；AXPress 无效时升级策略；四策略全失败安全退出；公告弹层自动关闭；无弹层时无害退出 |
| `TestAlreadyCheckedIn` + `TestClaimFlow` | 2 | 今日已签到不点击、点击并回读确认 |
| `TestUIChanged` + `TestLoginRequired` + `TestRetry` + `TestPermission` | 5 | 菜单项缺失、登录态识别、临时故障重试后成功、确定性错误不重试、权限不足 |
| `TestStateAndLock` | 2 | 同日去重、flock 互斥 |
| `TestMessageFormat` + `TestPanelParsing` | 7 | 各状态文案格式、积分不编造、连续天数与积分解析、已签到解析 |
| `TestNotifyTarget` | 2 | 从通道目录解析目标、缺失目标抛错 |
| `TestGeneralization` | 11 | 源码无个人标识、示例配置无个人值、设备名动态化、运行路径隔离、bundle id 回退、通知默认关闭、webhook 实际投递 JSON、各通道安全降级、未知通道拒绝 |
| `TestDryRunSafety` | 3 | 不写正式状态/结果、不发通知、不受同日去重限制 |
| `TestInstallUninstallSafety` | 8 | 安装 dry-run 不重载 launchd、不写配置、无 `--purge`、卸载保留运行数据、拒绝操作他人 plist、Label 不与生产冲突、特殊字符路径渲染出合法 plist、拒绝覆盖他人 plist |
| `TestNotificationContract` | 6 | 扁平写法不被接受、嵌套配置与示例一致、config→checkin→notify 全链路集成、异常日志脱敏、脱敏效果、通知详情落盘已脱敏 |
| `TestRuntimeDataPermissions` | 3 | 状态/日志目录私有、OCR 临时文件用后即删、保留开关需显式开启 |
| `TestExitCodeContract` | 3 | 状态→退出码映射、并发独立退出码、结果 JSON 同时含 status 与 exit_code |
| `TestPathContractConsistency` | 4 | Python 与 Shell 解析出同一套目录、环境变量优先于配置、配置文件生效、含空格/中文的 Skill 路径下 Shell 解析正确 |
| `TestShellVarLint` | 5 | lint 工具存在、仓库无吞字隐患、工具能抓到缺陷、`${VAR}` 形式安全、全部脚本语法通过 |
| **`TestNotifyNoRawExternalOutput`** | **4** | 外部 stderr 不外泄；**外部 message_id / platform 原文不记录**；webhook 失败不回显 URL；HTTP 错误只留状态码 |
| **`TestLaunchdPathPinning`** | **2** | plist 固化解析后的路径且**不含任何凭据**；沙箱隔离自检生效 |
| **`TestForwardingRemoved`** 🆕 | **5** | 转发相关文件确已删除；`checkin.py` 不再暴露任何转发符号；转发退出码与 `--inner` 已移除；安装不再产生 Terminal 产物 |
| **`TestDriverUnavailable`** 🆕 | **4** | 官方驱动不可用 → 写出明确失败结果、**不抛未捕获异常**；权限不足 → `PERMISSION_REQUIRED`；官方 daemon 探测失败只是一次可预期降级 |
| **`TestNotifySafeExceptionHandling`** 🆕 | **6** | 非法 URL、headers 非对象、通道目录损坏 / 读不到 → 全部安全失败；`send()` / `send_with_retry()` 任何情况下都不抛异常 |
| **`TestInstallPortableMktemp`** 🆕 | **2** | `install.sh` 使用**显式 mktemp 模板**；全部脚本都不再用 `mktemp -t`（跨 macOS / Linux） |
| **合计** | **98** | |

> 测试**不触碰真实客户端、不发送真实通知、不领取任何积分**。

### 14.2 已验证 / 未验证

| 场景 | 状态 |
|---|---|
| 离线单元测试（98 项） | ✅ 通过 |
| 免窗口路径（复用官方 daemon） | ✅ 在开发者的个人生产版本上真实验证过 |
| OCR 兜底路径 | ✅ 在开发者的个人生产版本真实执行中验证过 |
| 通知通道（webhook） | ✅ 本地 HTTP 服务端到端验证 |
| 通知通道（信息 App / Hermes） | ⚠️ 仅做了配置路径与安全降级验证，未做端到端联调 |
| 公开版在真实客户端上的端到端签到 | ❌ **未验证**——本仓库是通用化后的公开预览版，未在真实客户端上跑过完整签到流程 |
| 多机 / 多系统版本 | ❌ 未验证 |
| 长期连续运行（数周） | ❌ **未验证** |
| 锁屏 / 休眠期间 | ❌ 无法签到，属已知限制 |
| 其它 macOS / 其它客户端版本 | ❌ 未验证 |

> **请严格区分两类测试**：
> - ✅「开发者个人生产版本」的**真实环境**验证 —— 指的是维护者在自己机器上长期使用的那份带个人配置的版本；
> - ✅「本公开预览版」的**离线模拟**测试 —— 指的是本仓库里 98 项用假客户端、假通知端点跑出来的自动化测试。
>
> 公开预览版**尚未**在真实客户端上完成端到端签到验证。上表第一列标注「开发者个人生产版本」的行**不可**被理解为本公开仓库的验收结论。

---

## 15. 常见问题

| 现象 | 排查方向 |
|---|---|
| `UI_CHANGED` | 客户端改版导致控件文案/结构变化；用 `--dry-run` 看当前面板文案，调整 `ui.menu_item_label` |
| `PERMISSION_REQUIRED` | 系统设置 → 隐私与安全性 → 辅助功能 / 屏幕与系统音频录制，确认给对了应用 |
| `SESSION_UNAVAILABLE` | 屏幕已锁定或机器休眠；解锁后手动补签 |
| `LOGIN_REQUIRED` | 客户端掉登录态，重新登录后手动执行一次 |
| 任务没触发 | `launchctl print gui/$(id -u)/local.minimax-code-daily-checkin` 看 `state`；确认没被 `pause.sh` disable |
| 通知没收到 | 日志里看「通知结果」一行；确认 `notify.enabled=true` 且通道配置完整 |
| 定时任务报 `PERMISSION_REQUIRED` | 本版没有窗口转发兜底：请给 **MiniMax Computer Use.app**（系统设置 → 隐私与安全性 → 辅助功能 / 屏幕与系统音频录制）授权 |
| 找不到 Cua Driver | 确认 MiniMax Code 的 computer-use 组件已下载；或用 `MINIMAX_CUA_BIN` 指向驱动可执行文件 |
| 卸载报「拒绝操作」 | 该 plist 不属于当前 Skill 目录（可能是另一个安装实例）；本脚本拒绝操作它，请确认你操作的是正确的安装副本 |

---

## 16. 免责声明与合规说明

本项目是**个人维护的非官方社区工具**，与 MiniMax 官方没有任何隶属、赞助或背书关系。

### 16.1 与官方服务条款的关系（请认真读）

本工具只对**你自己已安装、已登录**的 MiniMax Code 客户端执行「每日签到」这一个动作。

> **✅ 维护者声明（2026-12-11）：已向 MiniMax 官方确认，本项目涉及的自动签到与开源分享获得允许。**
> 因此合规性**不再**是本项目的发布阻塞项。
>
> 需要强调的是：这一确认来自维护者与官方的直接沟通，**不是**公开协议文本的一部分。
> 下面仍然如实列出协议原文与本工具的对照关系，供你自行判断；
> 协议可能随时更新，若你的理解与官方最新协议不一致，请停止使用本工具。

**《MiniMax Code 用户协议》（中文版，更新日期 2026-11-06，生效日期 2026-11-13）关键条款：**

| 协议条款 | 原文要点 | 本工具的对照 |
|---|---|---|
| 一、2 | 「MiniMax **Code 产品**……是指我们运营的 MiniMax Code 相关**网站、客户端**、移动应用程序（APP）、小程序等」 | 协议中的「产品」**明确包含客户端**，因此针对「产品」的条款**不只**约束网页端 |
| 三、3（4） | 「使用未经我们授权或许可的任何插件、外挂、系统或第三方工具对产品和服务的正常运行进行**干扰、破坏、修改或施加其他影响**」 | 本工具不修改客户端、不注入、不 hook、不抓包，只在界面上执行一次等价点击 |
| 五、1 | 「未经我们事先书面许可，任何人不得擅自使用（包括但不限于通过任何**机器人、爬虫等程序或设备监视、复制**……）本产品和服务中的**自有内容**」 | 本工具**不抓取**任何内容：只读取积分数字与连续签到天数这两个界面数值，不复制、不传播、不镜像任何对话或自有内容 |
| 二、2 | 「具体功能的创建、修改、存续、中断、终止……我们有权自行对服务进行调整」 | 「每日签到」功能是否保留、规则如何变化，**完全由官方决定**；本工具不做任何承诺 |

**《MiniMax AI App and Web Terms of Service》（英文版，Updated: January 19, 2026）关键条款：**

| 协议条款 | 原文要点 | 需要注意的地方 |
|---|---|---|
| Acceptance / 适用范围 | The Terms govern access to and use of our websites **and software applications**, (collectively, the "Services") | ⚠️ **「Services」的定义包含软件应用**，因此下面的自动化限制**可能同样适用于软件客户端**，而不只是网页 |
| Prohibited Uses | 「Use any **robot, spider, or other automatic device, process, or means to access the Services for any purpose**, including monitoring or copying any of the material on the Services」 | ⚠️ 这是一条**范围很宽**的禁止性表述。本工具的行为（程序自动操作官方客户端界面）在文义上**存在被纳入的可能**；维护者**没有**找到任何官方文档明确豁免「单机、仅自己账号、仅执行一次等价点击」的情形 |
| Prohibited Uses | 「Use any **manual process** to monitor or copy any of the material on the Services, or for any other purpose **not expressly authorized** in these Terms of Use, without our prior written consent」 | 同上，「未经明示授权的自动化用途」是风险点 |
| Access to Your Device（Local Access Features） | 「the Company shall not be responsible or liable for any consequences arising from **third-party services** detecting, restricting, or terminating your access as a result of automated actions performed through Local Access Features」 | ⚠️ 这条免责针对的是**第三方服务**因自动化而限制访问的后果。**它不是** MiniMax 对「自动领取自身平台积分」的许可，也**不构成**对官方服务本身的自动化授权 |
| Browser Agent Functionality | 官方 Agent 桌面端提供浏览器代操作能力 | 这是**官方明确提供的功能**，但它面向**网页浏览**，与「自动领取客户端内置签到积分」不是一回事；**不要**据此推断本工具已被官方认可 |

**综合结论（请自行判断，不要依赖本项目的结论）：**

1. 维护者已向 MiniMax 官方确认本项目涉及的自动签到与开源分享**获得允许**（见本节开头的声明）；
2. 但这项确认**不是**公开协议文本的一部分。公开协议中，英文版把「软件应用」纳入 Services 定义，
   其自动化限制**在文义上仍然适用于客户端**；Local Access Features 条款是**面向第三方服务**的风险免责；
3. 官方**分发** Computer Use 驱动 ≠ 官方**公开支持**第三方调用该接口。发布时未找到明确的官方接口文档；
4. 协议可能随时更新，且中文版与英文版措辞不完全一致；
5. **使用本工具的其余合规判断与风险仍由使用者自己承担。**
6. **MIT 许可证只覆盖本仓库的代码**，**不等于**官方许可，也不构成官方背书。

> 本节引用的协议文本抓取自：
> `https://code.minimax.cn/doc/zh/terms-of-service.html`（中文，2026-11-06 更新）
> `https://code.minimax.cn/doc/en/terms-of-service.html`（英文，2026-01-19 更新）
> 请以你客户端内「设置 → 关于 → 用户协议」显示的**最新版**为准。

### 16.2 使用风险

- 本工具不修改 MiniMax Code 客户端，**不分发**任何官方二进制、驱动或资源；
- 使用本工具即表示你理解并接受：自动化操作可能因客户端改版、协议更新或官方策略调整而失效，风险由使用者自行承担；
- 请遵守 MiniMax 的服务条款与所在地区的法律法规；
- 对因使用本工具造成的任何损失（包括积分、账号或数据），维护者不承担责任。

---

## 17. 参与贡献

欢迎提 issue 和 PR，尤其是：

- 客户端改版后的控件定位修复（附 `--dry-run` 输出的面板文案，**脱敏后**）；
- 新的通知通道；
- 更多平台/架构的兼容性反馈。

> 提交前请阅读 §13.3 的隐私要求：**不要上传未脱敏的截图、日志、AX 数据。**

改动请先跑：

```bash
python3 tests/test_checkin.py     # 98 项离线测试
python3 tools/scan_secrets.py .    # 敏感信息扫描
python3 tools/lint_shell_vars.py scripts   # Shell 变量吞字检查
```

---

**English README: [README.en.md](README.en.md)**
