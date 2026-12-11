# MiniMax Code Daily Check-in

> An **unofficial** community tool that automatically claims the **daily check-in reward** in the MiniMax Code desktop client on macOS.
> Everything runs locally — **no LLM calls, zero model tokens**.

[![Status](https://img.shields.io/badge/status-Preview-orange.svg)](#1-project-status-preview)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](#12-license)
[![Platform](https://img.shields.io/badge/platform-macOS-lightgrey.svg)](#4-requirements)
[![Model Token](https://img.shields.io/badge/model%20token-0-blue.svg)](#3-features)

**中文文档：[README.md](README.md)**

---

## 1. Project status (Preview)

> **This project is currently in Preview.**
> Interfaces, configuration keys, directory layout and script behaviour may still **change**, and backward compatibility is not guaranteed. Treat it as “worth trying, you own the upgrade cost”, not as a stable service.

| Item | Status |
|---|---|
| Version | `1.3.0-preview.1` (public preview) |
| Stability | ⚠️ No long-running soak test |
| Compatibility | ⚠️ Exercised on only a few macOS combinations — see §14 |
| License | ✅ **MIT License** — see §12 and the `LICENSE` file at the repository root |
| Official endorsement | ❌ None — no affiliation with or endorsement by MiniMax |

**Please read §16 “Terms of Service & compliance” before using this.** The official terms contain automation restrictions that **may apply to software clients**, and this project **neither can nor does** confirm that automatic claiming is permitted.

---

## 2. What it does

MiniMax Code ships a built-in **Daily Check-in** entry (bottom left of the app, inside the user menu) that grants daily points and a streak bonus. It can only be clicked by hand.

This tool drives your **already-installed** MiniMax Code client through the **official macOS Accessibility (AX) API**:

> user menu → “Daily Check-in” panel → read the real state → click **only if not checked in today** → re-read to confirm → persist the result → (optionally) send a notification

**Hard boundaries — what this tool never does:**

- no reverse engineering, no packet sniffing, no private API calls;
- never reads, stores or forwards the client's login credentials;
- never bypasses CAPTCHAs or any security check;
- no point-balance queries, no point redemption;
- never touches other apps' scheduled tasks or configuration;
- **no promise of a fixed point amount** — the server decides; this tool only reports numbers that are verifiable on screen;
- **redistributes no MiniMax binary, driver or asset**.

---

## 3. Features

| Feature | Notes |
|---|---|
| Scheduled run | Daily at a fixed local time (default `00:01`) |
| Pre-check | Reads the panel first; if already checked in, **not a single pixel is clicked** |
| Post-verification | Only counts as success after re-reading “already checked in” or “check-in succeeded +N” |
| Duplicate protection | `flock` mutex + same-day dedupe — at most one successful claim per calendar day |
| Bounded retry | Retries only transient failures, and **re-checks whether the claim already happened** before retrying |
| Windowless execution | Prefers the official Computer Use daemon — no Terminal window is ever shown |
| UI self-healing | Expands a collapsed sidebar and restores it afterwards; dismisses announcement modals |
| OCR fallback | Uses the built-in macOS Vision framework when the AX tree cannot reach the panel (no third-party dependency) |
| Optional notifications | Off by default; generic webhook / macOS Messages / external Hermes CLI |
| Zero model tokens | Pure local scripts + the official Cua Driver |
| Explicit exit codes | Success / already-checked-in / failure / permission / login / UI-changed / busy each get their own exit code — see §9.3 |

---

## 4. Requirements

| Requirement | Version | Notes |
|---|---|---|
| macOS | 13 Ventura or newer (arm64 & Intel) | AppKit, Vision, Accessibility frameworks |
| Python | 3.9+ | The system `/usr/bin/python3` is enough — **no third-party Python packages** |
| MiniMax Code | Installed and signed in | This tool only drives the official client already on your Mac |
| MiniMax Computer Use | The `computer-use` component shipped with MiniMax Code | The GUI automation engine, **distributed by the official client** — this project redistributes nothing |
| Xcode Command Line Tools | Optional | Only needed for the local Vision OCR fallback (`clang`) |

**Third-party runtime dependencies: none.** Only the Python standard library and macOS system frameworks are used.

> ⚠️ The table above lists the **combination the author actually tested**, not a supported matrix. Other macOS versions, client versions and notification channels are **unverified** — see §14.2.

---

## 5. How it works

```
launchd (daily 00:01)  ──►  scripts/run_scheduled.sh  ──►  scripts/checkin.py
                                                               │
                           execution paths (two, degraded in order)
                                                               │
    ① the official Computer Use component's daemon            │
       (bundle com.minimax.computer-use; its TCC              │
        responsible process is itself → usable even from      │
        launchd, **no window**)                                │ unavailable ↓
    ② start a daemon inside the current process               │
       (manual terminal runs inherit the terminal identity)    │ no permission ↓
                                          a clear failure result + safe exit
                                          (FAILED / PERMISSION_REQUIRED)
                                                               ▼
             MiniMax official Cua Driver (Accessibility actions)
                user menu → “Daily Check-in” panel → read → claim → re-read
                                                               │
                                                               ▼
              state.json / last_result.json  +  (optional) notification
```

### 5.1 Execution paths and failure handling

macOS grants Accessibility / Screen Recording **per responsible process**:

- run manually from a terminal → inherits the terminal identity → works;
- **launched by `launchd`** → responsible process is `launchd` → **no** permission.

So a scheduled run cannot simply “just run”. This tool therefore:

1. **Reuses the official daemon first.** The Cua Driver daemon started by `MiniMax Computer Use.app` has that app as its TCC responsible process. Grant “Accessibility” and “Screen Recording” to that app and **any caller (including launchd) can drive the UI** — the windowless path, and the least effort in daily use.
2. **Falls back to its own daemon.** If the official component is unavailable, start a daemon in the current process (a manual terminal run inherits the terminal identity).
3. **If neither path works**, produce a **clear failure result and exit safely** — an unavailable official driver is recorded as `FAILED`, missing permissions as `PERMISSION_REQUIRED`. Both are written to the result file and reported through the notification channel when notifications are on.

> **There is no window-forwarding fallback in this release.** Earlier versions opened a dedicated Terminal window via `open -gj -a Terminal` when no permission was available, then reclaimed it by exact tty match. That path carried a whole set of edge cases (argument forwarding, parent/child completion detection, window lifecycle) and **a first public release should not carry that complexity**, so it has been removed entirely (see §9.2).
>
> ⚠️ **Distribution ≠ authorisation.** This project calls a capability exposed by the Computer Use driver that ships *with* the official client. As of this release, **no official documentation was found** that presents it as a *public interface supported for third-party tools*. Please assess this boundary yourself (see §16.1).

### 5.2 The two classic UI-automation traps

**① The account entry must not be located as “some short text in the bottom-left”.**
A collapsed sidebar pushes the conversation list to the far left too, and session status texts satisfy the same description. The account entry must *simultaneously* be: a short static text, in the sidebar column, close to the window bottom, **and on the same row as the account row's button/icon cluster**. If it cannot be identified, the tool switches strategy — it **never** degrades into “click some random text”.

**② Panel state must not be found by searching the whole window for keywords.**
Your own conversation may contain “already checked in” or “temporarily unavailable”, which yields self-contradictory results. Panel elements are identified **by role**: `AXHeading Daily Check-in` / `AXList Check-in Progress` / `AXButton Already Checked In | Check in for N | Temporarily Unavailable`; the streak counter is parsed inside the panel's bounding box only.

**③ Opening the menu is a verified ladder.**
S1 AXPress-expand + AXPress-account → S2 pixel-expand + pixel-account → S3 direct pixel-account → S4 Vision OCR location. After every step the AX tree is re-read to confirm the “Daily Check-in” item really appeared — **a successful AXPress does not mean the menu opened**. If all four fail, the tool exits safely (`UI_CHANGED`) without clicking anything unidentified.

---

## 6. Installation

```bash
git clone <this-repo> minimax-code-daily-checkin
cd minimax-code-daily-checkin

# preview the changes (writes nothing, touches no launchd job, claims nothing)
./scripts/install.sh --dry-run

# install using the time in config/config.json (default 00:01)
./scripts/install.sh

# or pick a time
./scripts/install.sh --time 00:30
```

### 6.1 What the installer touches (strictly bounded)

| Action | Path |
|---|---|
| Write | `~/Library/LaunchAgents/local.minimax-code-daily-checkin.plist` |
| Create | `~/.minimax-code-daily-checkin/state` and `~/.minimax-code-daily-checkin/logs` (mode `0700`) |
| Back up | an existing plist is copied to `<name>.bak-<timestamp>` before being replaced |

It **never** touches your other LaunchAgents, other tools' state directories, or logs.

> **⚠️ Installation is not a side-effect-free operation.** The job uses `StartCalendarInterval` plus `RunAtLoad=true`, so **launchd runs it once immediately after the install completes** (it reads the panel; if today is already checked in, nothing is clicked). If you want nothing to happen yet, run `--dry-run` only.
>
> `--dry-run` is the **only fully side-effect-free mode**: under *any* argument combination (including `--dry-run --reload-only`) it **writes no file, never loads or reloads the job, and never triggers a check-in**.

### 6.2 Task ownership: it never overwrites someone else's job

- The public build uses an independent label, **`local.minimax-code-daily-checkin`**. The `local.` prefix is reserved by Apple for third-party tools, so it does not occupy MiniMax's `com.minimax` namespace.
- An ownership marker `EnvironmentVariables.MINIMAX_CHECKIN_SKILL_ROOT` is written into the plist.
- Install / update / pause / resume / uninstall **all perform an ownership check first**: if the target plist does not belong to the current Skill directory, the script **refuses and exits** instead of silently overwriting or removing another installation.
- The public preview **does not offer multi-instance support**: the label is fixed. If you need two copies at once, copy this repository to another directory and install each separately — the ownership check stops the two instances from overwriting each other.

### 6.3 Configuration

On first install, `config/config.json` is copied from `config/config.example.json`. Every field may be deleted — a deleted field falls back to a built-in default, and **no default depends on a personal path**:

```bash
cp config/config.example.json config/config.json
$EDITOR config/config.json
```

Common keys:

| Key | Meaning |
|---|---|
| `schedule_time` | Daily run time `HH:MM` (local time zone) |
| `device_name` | Device name shown in notifications; **left empty → derived from the host name** |
| `app_bundle_id` | Client bundle id (default `com.minimax.agent.cn`); `app_bundle_ids` accepts a list |
| `ui.user_menu_label` | Account display name; **left empty → auto-detected** (and remembered) |
| `ui.menu_item_label` | Check-in menu item text (default “每日签到”) |
| `ui.ocr_keep_images` | Whether to keep OCR screenshots; **strongly recommended to keep `false`** (see §13.2) |
| `notify` | Notification settings; defaults to `enabled=false` / `platform=none` |

### 6.4 Path contract (the public preview supports the default layout only)

> **The public preview is verified on, and supports, exactly the default layout below.**
> Custom paths (relocating state / logs, a different Python interpreter, a different
> config directory) are **not part of this release's promises** and are not recommended.

| Item | Default |
|---|---|
| Runtime data root | `~/.minimax-code-daily-checkin/` |
| State / results / lock | `<runtime data root>/state/` |
| Logs | `<runtime data root>/logs/` |
| Effective configuration file | `<repo>/config/config.json` (falls back to `config/config.example.json` when absent) |
| Python interpreter | `/usr/bin/python3` |
| LaunchAgent label | `local.minimax-code-daily-checkin` |

**The installer pins that resolved set of paths into the LaunchAgent's
`EnvironmentVariables`** (paths only — no credentials, recipients or tokens). Therefore:

> **Manual runs and scheduled runs always use the same paths and configuration.**

Installation paths containing **spaces, non-ASCII characters or XML special characters**
(`&`, `<`, `>`, `"`, `'`) all work:

- the plist is rendered with structured XML escaping and validated with `plutil -lint`
  **before** it is written — if validation fails, the install does not happen.

> The code keeps several same-named environment variables internally, but they are a
> **test isolation mechanism** (letting the suite run in a temp directory), **not**
> user-facing configuration; under launchd the pinned plist values decide, so your shell
> environment cannot change them.
>
> **The one exception**: `MINIMAX_CHECKIN_DISABLE_OCR=1` is a user-facing safety switch —
> it disables the OCR fallback entirely so that **no screenshot is ever produced** (see §13.2).

---

## 7. Accessibility & Screen Recording permissions

GUI automation needs both permissions:

> System Settings → Privacy & Security → **Accessibility** → enable **MiniMax Computer Use** (or your terminal)
> System Settings → Privacy & Security → **Screen & System Audio Recording** → same app

Granting them to **MiniMax Computer Use.app** enables the **windowless path** — launchd can then drive the UI directly, without granting your terminal or scripts anything, and without a window per run.

> Permissions are granted **per responsible process**. If you only authorize the terminal and not **MiniMax Computer Use.app**, the launchd job will not get permission. This release has **no window-forwarding fallback**: the job returns `PERMISSION_REQUIRED` and exits safely (see §5.1).

Verify with:

```bash
./scripts/checkin.py --dry-run --json
```

A `PERMISSION_REQUIRED` result means the permissions are not granted correctly.

---

## 8. Scheduling

```bash
./scripts/set_time.sh 00:30      # change the time (re-installs the launchd job)
./scripts/pause.sh               # pause (keeps config and history)
./scripts/resume.sh              # resume
./scripts/status.sh              # status / next run / last result
./scripts/uninstall.sh           # uninstall (**keeps all runtime data**)
```

The job uses `StartCalendarInterval` plus `RunAtLoad=true`:

- a missed time slot, or a reboot followed by login, triggers **one catch-up run**;
- the same-day dedupe rule guarantees the reward is **never claimed twice**.

> `set_time.sh` and `resume.sh` both re-install / reload the job, and therefore **also trigger one real run** (`RunAtLoad`). `resume.sh` does **not** auto-`kickstart` a catch-up run; to claim right away, run `scripts/checkin.py --source manual` explicitly.

### 8.1 Uninstalling

```bash
./scripts/uninstall.sh
```

Uninstalling does exactly **two** things: it unloads and deletes the LaunchAgent plist **that belongs to this Skill directory**, then prints where your runtime data lives.

- It **deletes no runtime data** (state, results, logs and the OCR temp directory are all kept);
- There is **no `--purge` option** — automatic deletion of the data directory was removed entirely in this build. If you pass `--purge`, the script refuses with exit code `2` and tells you where the data directory is, so you can inspect it and clean up manually.

---

## 9. Manual testing & dry-run

```bash
# read the panel state only — never clicks the claim button
./scripts/checkin.py --dry-run --json

# run once now (this really claims)
./scripts/checkin.py --json

# force a re-run without notifications
./scripts/checkin.py --json --no-notify --force

# offline simulation tests (98 cases; no real client, no real notification, no claim)
python3 tests/test_checkin.py
```

`--dry-run` still launches the client and reads the panel — that is the only reliable way to check whether the UI is still recognizable — but it **never clicks the check-in button**.

### 9.1 Hard guarantees of `--dry-run`

On **every** execution path, `--dry-run` guarantees:

| Guarantee | Detail |
|---|---|
| No clicking | Never triggers a “Check in for N” button |
| No notification | `--dry-run` force-disables notifications (even if they are enabled in the config) |
| No official state | It **never** overwrites `state.json` / `last_result.json`; results go to a separate `last_dry_run.json` |
| Not blocked by dedupe | A machine that already checked in today can still run a dry-run for inspection |

### 9.2 Removed capability: the window-forwarding fallback

Earlier versions forwarded execution to a dedicated Terminal window when no GUI
permission was available (arguments were passed via a request file, and the window was
reclaimed by exact tty match afterwards). That path involved an argument-forwarding
contract, parent/child completion detection and window lifecycle — a whole set of edge
cases.

**It has been removed in this release:**

- `scripts/run_with_gui.sh`, `scripts/close_terminal_window.sh` and the Terminal profile
  template are gone;
- `checkin.py` no longer contains any forwarding function, forward request or completion
  marker file;
- the installer no longer produces a Terminal installation artifact;
- exit codes `8` (forwarding failed) and `9` (corrupt forward request) are no longer
  produced.

What replaces it is a **clear failure result**: an unavailable official driver is recorded
as `FAILED`, missing permissions as `PERMISSION_REQUIRED`. Both are written to the result
file, reported through the notification channel, and return a **non-zero** exit code —
there is no silent "did not run" case.

### 9.3 Exit-code contract

| Exit code | Meaning |
|---|---|
| `0` | Check-in succeeded / already checked in / already run today / dry-run completed |
| `1` | Business failure (the check-in did not complete) |
| `2` | Bad arguments or configuration |
| `3` | Missing Accessibility or Screen Recording permission |
| `4` | The client needs to be signed in again |
| `5` | The client UI could not be recognized |
| `6` | No usable desktop session (locked / asleep) |
| `7` | Another run is already in progress (busy) |

> Earlier versions also had `8` (forwarding to the GUI identity failed) and `9` (corrupt
> forward request). Both were forwarding-specific and went away with the window-forwarding
> path (see §9.2).

> **Do not treat `rc=0` alone as proof of a successful claim.** `0` also covers “already checked in”, “already run today” and “dry-run completed”. **The authoritative state is the `status` field of the result JSON**, which carries both `status` and `exit_code`.
>
> A failed notification **never** changes the check-in exit code — the state is persisted first, and the notification is recorded and retried independently.

---

## 10. Optional notifications

Notifications are **fully optional and off by default**. Pick one channel in the `notify` section of `config/config.json`.

The structure is **nested** (`notify.webhook.url`, `notify.imessage.target`, …) and matches `config/config.example.json` and the examples below exactly.

### 10.1 Generic webhook (recommended)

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

The request body is JSON: `{"subject": "...", "body": "...", "text": "..."}`.
The URL may also come from `MINIMAX_CHECKIN_NOTIFY_WEBHOOK_URL`.
For authentication, put the header in `headers` (e.g. `Authorization`) — **never in code, and never commit it**.

### 10.2 macOS Messages

```json
"notify": {
  "enabled": true,
  "platform": "imessage",
  "imessage": { "target": "+15550100" }
}
```

The recipient may also be provided via `MINIMAX_CHECKIN_NOTIFY_IMESSAGE_TARGET`.
The first run asks for Automation / Messages permission.

### 10.3 External Hermes CLI (bluebubbles and friends)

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

With `target` empty, it is resolved from `channel_directory.json`.
`MINIMAX_CHECKIN_HERMES_BIN` and `MINIMAX_CHECKIN_CHANNEL_DIRECTORY` can be used instead.

### 10.4 How notification errors are handled

A failed notification's output is **never** written to the log verbatim. The principle is:

> **The raw stderr / stdout / exception text of external programs is never recorded or persisted.**

External programs (`osascript`, an external Hermes CLI, the HTTP client) may emit credentials in
any shape — a custom `X-API-Key: …` header can slip past a regex entirely — so this project
**no longer relies on regexes** to guess what looks like a credential; it simply **does not
record the original text**. On failure only the following is kept:

| Information | Kept? |
|---|---|
| A fixed error category (e.g. “webhook request failed (network error)”) | ✅ |
| HTTP status code | ✅ |
| The external program's exit code | ✅ |
| The external program's raw stderr / stdout | ❌ not recorded |
| Exception text | ❌ not recorded |
| An external identifier (e.g. `message_id`, `platform`) | ❌ **never recorded** (externally controlled free-form strings that may carry credentials) |

`tools/scan_secrets.py` applies the same class of checks to the repository. **Zero hits is not a substitute for human review.**

---

## 11. Security design

- **Least privilege**: Accessibility actions only; never reads login credentials, never injects, hooks or sniffs.
- **No real mouse movement, no focus stealing**: everything is AX-semantic; only one real pixel click is used (to expand the sub-panel), with coordinates **computed from the AX frame** — never hard-coded screen coordinates.
- **No collateral damage to your environment**:
  - a sidebar that was collapsed before the run is **restored** afterwards;
  - install / update / pause / resume / uninstall only touch a label that **passed the ownership check**, and only their own data directory;
  - uninstall **deletes no runtime data**.
- **Minimal exposure of runtime data**:
  - the state and log directories are mode `0700`;
  - state / result / log files are mode `0600` and are written **atomically** (temp file + rename);
  - if your configuration file holds credentials, `chmod 600` it yourself.
- **No sensitive content logged**: logs and state files hold status codes, timestamps, points and streak only; notification failures keep a **redacted** error summary.
- **No credentials in the repository**: every recipient, URL and token comes from configuration or the environment; no real value exists in the code.
- **Quiet by default**: notifications are off; `--dry-run` never clicks and never notifies; offline tests never touch the real client or send real notifications.
- **Bundled scanners**:
  - `tools/scan_secrets.py` — scans the repository for personal paths, e-mail addresses, long digit strings, credential-shaped strings and high-entropy tokens;
  - `tools/lint_shell_vars.py` — detects the “`$VAR` immediately followed by a non-ASCII character swallows the variable name” hazard (this project's output is Chinese, so the defect class is easy to hit).

---

## 12. License

This project is released under the **[MIT License](LICENSE)**. The full text lives in the
`LICENSE` file at the repository root.

- Copyright line: `Copyright (c) 2026 jun` (GitHub public nickname — no real name and no
  personal email address);
- this repository contains **no third-party proprietary code**: every script and source file
  is original to the project, and the runtime depends only on the Python standard library and
  macOS system frameworks (see §4);
- the MiniMax Computer Use driver that ships with the official client is **not** part of this
  repository, so it is **not** covered by the MIT grant.

> This is an **unofficial community project**, with no affiliation to or endorsement by MiniMax.
> Choosing the MIT license **does not** imply official endorsement, nor is it a quality
> guarantee from MiniMax for third-party tools.

---

## 13. Known limitations

### 13.1 Runtime and compatibility

- **Long-term stability has NOT been verified.** The tool was exercised on the author's own macOS machine, but there has been **no long-running, multi-machine, multi-day soak test**. Treat it as a community tool that works, not as a battle-tested service.
- **Lock / sleep is a hard limit.** While the screen is locked or the machine is asleep, the GUI session is unavailable and the run ends as `SESSION_UNAVAILABLE`. It does **not** auto-claim after unlocking (macOS may replay the timer after wake-up, but the UI work still needs an unlocked desktop session). Claim manually once after unlocking.
- **Client redesigns break it.** A UI change shows up as `UI_CHANGED`. Use `--dry-run` to inspect the current panel text, then adjust `ui.menu_item_label` and friends.
- **Points are not fixed.** The server decides the amount; this tool only reports what is verifiable on screen.
- **Depends on the official component**: `MiniMax Computer Use.app` must be installed from official channels and authorized. This project **redistributes no official binary or driver**.
- **macOS only**: launchd, AX, Vision and TCC are all macOS-specific.
- **The client must be signed in**: otherwise `LOGIN_REQUIRED` — the tool never attempts to log in.
- **Preview stage**: configuration structure, directory layout and exit codes may change in later versions.

### 13.2 Privacy boundary of OCR screenshots

The OCR fallback needs a **full-window screenshot**, so the image necessarily contains **everything else in that window** (for example your conversation text). Therefore:

- screenshots are written to `<state_dir>/ocr-tmp/` (mode `0700`) and **deleted immediately after recognition**;
- `ui.ocr_keep_images` defaults to `false`; only `true` keeps them (**not recommended**);
- set `MINIMAX_CHECKIN_DISABLE_OCR=1` to disable OCR entirely.

### 13.3 Privacy requirements when filing an issue

> **Never paste un-redacted screenshots, logs, AX trees or OCR output into an issue or pull request.**

They may contain your conversation text, account information and other private data. Before submitting:

1. keep only the **minimum** fragment relevant to the problem;
2. remove account names, e-mail addresses, phone numbers and user names inside paths;
3. redact logs before pasting (or run `tools/scan_secrets.py` over them);
4. manually mask screenshots before uploading.

---

## 14. Tests & verification status

### 14.1 Automated tests

```bash
python3 tests/test_checkin.py
```

**98** offline simulation cases, all against a fake client, temporary isolated directories and fictional data:

| Group (test class) | Cases | Coverage |
|---|---|---|
| `TestPanelRoleBasedParsing` | 3 | conversation text must not pollute panel state; button roles drive state; the already-checked-in button drives state |
| `TestSidebarAndModal` | 7 | collapsed sidebar expanded and restored; account entry not confused with session text; strategy escalation when AXPress fails; safe exit when all four strategies fail; announcement modal dismissed; no modal is a no-op |
| `TestAlreadyCheckedIn` + `TestClaimFlow` | 2 | no click when already checked in; click and re-verify |
| `TestUIChanged` + `TestLoginRequired` + `TestRetry` + `TestPermission` | 5 | missing menu item; login state detected; transient failure then success; deterministic errors not retried; insufficient permission |
| `TestStateAndLock` | 2 | same-day dedupe; flock exclusivity |
| `TestMessageFormat` + `TestPanelParsing` | 7 | per-status wording; points are never fabricated; streak and points parsing; already-checked-in parsing |
| `TestNotifyTarget` | 2 | target resolved from the channel directory; missing target raises |
| `TestGeneralization` | 11 | no personal identifiers in sources; no personal values in the example config; dynamic device name; isolated runtime paths; bundle-id fallback; notifications off by default; webhook really delivers JSON; safe degradation per channel; unknown channel rejected |
| `TestDryRunSafety` | 3 | does not write official state/result; never notifies; not blocked by same-day dedupe |
| `TestInstallUninstallSafety` | 8 | install dry-run never reloads launchd; does not write the config; no `--purge`; uninstall keeps runtime data; refuses to touch a foreign plist; the public label does not collide with the production label; special-character paths render a valid plist; refuses to overwrite a foreign plist |
| `TestNotificationContract` | 6 | flat options are rejected; the nested config matches the example; config→checkin→notify end-to-end integration; errors are redacted; redaction effectiveness; stored notification detail is redacted |
| `TestRuntimeDataPermissions` | 3 | state/log directories are private; OCR temp files are removed after use; the keep-images switch requires explicit opt-in |
| `TestExitCodeContract` | 3 | status→exit-code mapping; a dedicated code for busy; the result JSON carries both `status` and `exit_code` |
| `TestPathContractConsistency` | 4 | Python and Shell resolve the same directories; environment variables win over the config; the config value is used when no environment variable is set; Shell resolution is correct with spaces/CJK in the Skill path |
| `TestShellVarLint` | 5 | the lint tool exists; the repository has no swallowing hazard; the tool does detect the defect; the `${VAR}` form is accepted; every script passes the syntax check |
| **`TestNotifyNoRawExternalOutput`** | **4** | external stderr does not leak; **external `message_id` / `platform` text is never recorded**; webhook failures do not echo the URL; HTTP errors keep only the status code |
| **`TestLaunchdPathPinning`** | **2** | the plist pins the resolved paths and contains **no credentials**; the sandbox isolation self-check is in effect |
| **`TestForwardingRemoved`** 🆕 | **5** | the forwarding files are really gone; `checkin.py` exposes no forwarding symbol; the forwarding exit code and `--inner` are gone; the installer produces no Terminal artifact |
| **`TestDriverUnavailable`** 🆕 | **4** | an unavailable official driver yields a **clear failure result and no uncaught exception**; missing permissions yield `PERMISSION_REQUIRED`; a failed official-daemon probe is only an expected degradation |
| **`TestNotifySafeExceptionHandling`** 🆕 | **6** | invalid URL, non-object headers, corrupt / unreadable channel directory all fail safely; `send()` / `send_with_retry()` never raise |
| **`TestInstallPortableMktemp`** 🆕 | **2** | `install.sh` uses an **explicit mktemp template**; no script uses `mktemp -t` any more (portable across macOS / Linux) |
| **Total** | **98** | |

> The tests **never touch the real client, never send real notifications, and never claim points**.

### 14.2 Verified / not verified

| Scenario | Status |
|---|---|
| Offline unit tests (98) | ✅ pass |
| Windowless path (reusing the official daemon) | ✅ verified on the author's **personal production build** in a real macOS environment |
| OCR fallback | ✅ exercised on the author's **personal production build** in a real macOS environment |
| Notification channel (webhook) | ✅ end-to-end against a local HTTP server |
| Notification channels (Messages / Hermes) | ⚠️ configuration paths and safe degradation only — no end-to-end run |
| End-to-end check-in of the **public build** against the real client | ❌ **not verified** — this repository is the generalized public preview and has not run a full check-in against the real client |
| Multiple machines / OS versions | ❌ not verified |
| Long-running soak (weeks) | ❌ **not verified** |
| While locked / asleep | ❌ impossible to check in — a known limitation |
| Other macOS / client versions | ❌ not verified |

> **Please keep two categories of test strictly apart**:
> - ✅ **Real-environment** validation of the **author's personal production build** — the long-used installation on the maintainer's own machine, with personal configuration;
> - ✅ **Offline simulation** tests of **this public preview** — the 98 automated cases above, run against a fake client and a fake notification endpoint.
>
> The public preview has **not** completed an end-to-end check-in against the real client. The rows marked “author's personal production build” above **must not** be read as an acceptance result for this public repository.

---

## 15. Troubleshooting

| Symptom | Where to look |
|---|---|
| `UI_CHANGED` | The client was redesigned; inspect the panel with `--dry-run` and adjust `ui.menu_item_label` |
| `PERMISSION_REQUIRED` | System Settings → Privacy & Security → Accessibility / Screen & System Audio Recording; check you enabled the right app |
| `SESSION_UNAVAILABLE` | The screen is locked or the machine is asleep; claim manually after unlocking |
| `LOGIN_REQUIRED` | The client session expired; sign in again and run once manually |
| The job never fires | `launchctl print gui/$(id -u)/local.minimax-code-daily-checkin` and check `state`; make sure `pause.sh` did not disable it |
| No notification arrived | Look for the “notification result” line in the log; check `notify.enabled=true` and the channel configuration |
| The scheduled job reports `PERMISSION_REQUIRED` | This release has no window-forwarding fallback: authorize **MiniMax Computer Use.app** (System Settings → Privacy & Security → Accessibility / Screen & System Audio Recording) |
| Cua Driver not found | Make sure MiniMax Code's `computer-use` component is downloaded, or point `MINIMAX_CUA_BIN` at the driver executable |
| Uninstall reports “refused” | The plist does not belong to the current Skill directory (maybe another installation); the script refuses to touch it — check that you are operating on the right copy |

---

## 16. Disclaimer and terms-of-service alignment

This is a **personally maintained, unofficial community project**. It has no affiliation with, sponsorship from, or endorsement by MiniMax.

### 16.1 How this relates to the official terms (please read)

The tool performs exactly one action — the daily check-in — inside **your own installed and signed-in** MiniMax Code client.

> **✅ Maintainer's statement (2026-12-11): MiniMax has confirmed to the maintainer that the
> automatic check-in and the open-source sharing covered by this project are permitted.**
> Compliance is therefore **no longer a release blocker** for this project.
>
> To be precise: that confirmation came from a direct conversation with the vendor, and is
> **not** part of the publicly published terms. The clauses and the tool's behaviour are
> still listed side by side below so that **you** can judge; the terms change over time, and
> if your reading differs from the current official terms, stop using this tool.

**《MiniMax Code 用户协议》(Chinese, updated 2026-11-06, effective 2026-11-13) — key clauses:**

| Clause | What it says | How this tool relates |
|---|---|---|
| 一、2 | “MiniMax **Code 产品**……是指我们运营的 MiniMax Code 相关**网站、客户端**、移动应用程序（APP）、小程序等” | The “product” **explicitly includes the client**, so clauses targeting “产品” are **not** limited to the website |
| 三、3（4） | “使用未经我们授权或许可的任何插件、外挂、系统或第三方工具对产品和服务的正常运行进行**干扰、破坏、修改或施加其他影响**” | The tool does not modify the client, inject, hook or sniff; it performs one equivalent click on the interface |
| 五、1 | “未经我们事先书面许可，任何人不得擅自使用（包括但不限于通过任何**机器人、爬虫等程序或设备监视、复制**……）本产品和服务中的**自有内容**” | The tool **scrapes nothing**: it reads only the point value and the streak counter shown on screen — it never copies, publishes or mirrors conversations or owned content |
| 二、2 | “具体功能的创建、修改、存续、中断、终止……我们有权自行对服务进行调整” | Whether “每日签到” exists at all, and under which rules, is **entirely the vendor's decision**; this tool promises nothing |

**《MiniMax AI App and Web Terms of Service》(English, updated January 19, 2026) — key clauses:**

| Clause | What it says | Why it matters |
|---|---|---|
| Acceptance / scope | The Terms govern access to and use of our websites **and software applications**, (collectively, the “Services”) | ⚠️ **The definition of “Services” includes software applications**, so the automation restriction below **may apply to the client** and not only to the website |
| Prohibited Uses | “Use any **robot, spider, or other automatic device, process, or means to access the Services for any purpose**, including monitoring or copying any of the material on the Services” | ⚠️ A **very broad** prohibition. The behaviour of this tool (a program automatically operating the official client's interface) is **within the possible reach** of this wording; the maintainer found **no** official document that exempts “single-machine, own account only, one equivalent click” |
| Prohibited Uses | “Use any **manual process** to monitor or copy any of the material on the Services, or for any other purpose **not expressly authorized** in these Terms of Use, without our prior written consent” | Same: automation for purposes not expressly authorised is the risk area |
| Access to Your Device (Local Access Features) | “the Company shall not be responsible or liable for any consequences arising from **third-party services** detecting, restricting, or terminating your access as a result of automated actions performed through Local Access Features” | ⚠️ That disclaimer covers consequences arising from **third-party services**. It is **not** a permission from MiniMax to automate MiniMax's own points system, and it is **not** an authorisation of automation against the official service itself |
| Browser Agent Functionality | The official Agent desktop app does provide browser operation capability | That is an **explicitly provided official feature**, but it targets **web browsing**; it is not the same thing as “automatically claiming the client's built-in check-in points”. **Do not** read it as endorsement of this tool |

**Summary (judge for yourself — do not rely on this project's conclusion):**

1. The maintainer confirms that MiniMax has permitted the automatic check-in and the open-source sharing covered by this project (see the statement at the top of this section);
2. That confirmation is **not** part of the publicly published terms. In the published text, the English terms put “software applications” inside the definition of Services, so the automation restriction **still applies to the client** on a plain reading, and the Local Access Features clause is a **risk disclaimer aimed at third-party services**;
3. **Distribution** of the Computer Use driver by the vendor ≠ **public support** for third-party calls to that interface; no explicit official interface documentation was found at publication time;
4. The terms change over time, and the Chinese and English wordings are not identical;
5. **All remaining compliance judgement and risk rest with the user.**
6. **The MIT license covers this repository's code only** — it is **not** an official permission and does not constitute official endorsement.

> The clauses quoted here were retrieved from:
> `https://code.minimax.cn/doc/zh/terms-of-service.html` (Chinese, updated 2026-11-06)
> `https://code.minimax.cn/doc/en/terms-of-service.html` (English, updated 2026-01-19)
> Always refer to the **latest** version shown in-app (Settings → About → Terms of Service).

### 16.2 Risk

- The tool does **not** modify the MiniMax Code client and redistributes no official binary, driver or asset;
- By using it you accept that automation may break whenever the client changes or the terms are updated, at your own risk;
- Please comply with MiniMax's terms of service and the laws of your jurisdiction;
- The maintainer accepts no liability for any loss (points, account or data) caused by the use of this tool.

---

## 17. Contributing

Issues and pull requests are welcome — especially:

- control-location fixes after a client redesign (include the panel text from `--dry-run`, **redacted**);
- additional notification channels;
- feedback on other platforms / architectures.

> Read §13.3 before submitting: **never upload un-redacted screenshots, logs or AX data.**

Before submitting, run:

```bash
python3 tests/test_checkin.py              # 98 offline cases
python3 tools/scan_secrets.py .             # secret / personal-data scan
python3 tools/lint_shell_vars.py scripts    # shell variable swallowing check
```
