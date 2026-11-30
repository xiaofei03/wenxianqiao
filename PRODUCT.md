# AbleSci Helper

## TUN 模式下的应助上传（Build 70）

应助时，文献桥先检查科研通返回的 HTTPS 上传域名。常规公网解析沿用原有上传流程。若已知 OSS 域名返回常见的 TUN Fake-IP，客户端向阿里公共 DNS 的固定 HTTPS 端点查询该域名，核对 DNS 应答后连接确定的公网 IP，使用原 OSS 域名校验证书。查询内容仅含存储域名和记录类型。代理配置、账号、PDF、文件名和签名票据均不随 DNS 查询发送。

地址检查已明确阻止发送文件时，记录显示「地址受阻 · 未发送」。打开旧账本时，仅将有明确未发送证据的条目移出自动核对队列；保留原有尝试计数与防重传记录。文件已开始传送、但回执不明的条目仍按原规则核对。

## 应助的暂停、结束与回执（Build 69）

启动一轮应助后，若读取科研通时证书验证失败，工作台显示暂停原因。引擎按退避间隔用 HTTPS 读取账号页，确认安全连接与原账号后才继续。等待计入原定时长；到点或用户停止即结束。有未隔离的上传写入时会中断本轮，保留原回执记录。正常的会话续期与空闲重登共用每 15 分钟最多 6 次的限制，每次失效最多尝试两次。后台重新登录成功后，工作台仍显示本轮的结束原因。

对于回执未明的上传，程序按原求助编号、DOI、上传账号和文件名核对。若两次相隔至少 30 分钟的读取均确认同一求助已关闭或已有应助，且仍无法确认本人上传，条目标记为「已归档 · 回执未明」，停止自动查询。详情中保留手动复查入口。该记录仍占用原上传尝试次数，累计已上传数量仅在取得本人上传凭据后增加。普通回读只记录核对时间，保留处理列表的原有顺序。

## Background account recovery (build 67)

Both desktop clients try the saved session first. The account worker can use the
current session's credentials, including credentials restored from the local
vault when Remember login is enabled. An explicit expiry during account polling,
upload readback or a literature request triggers an official background login.
The worker verifies the original account before waking eligible tasks. A network
outage during idle recovery schedules another attempt with backoff. Logout
cancels that retry. Verification, rejected credentials and account mismatches
require attention in the app. A user pause and any uncertain payment or posting
receipt continue to govern the original task.

## Automatic completion repair (2026-11-13, build64)

Ordinary Zotero jobs retrieve, validate and attach their PDFs automatically in the
original collection. Queued checks and automatic retries are progress, not human
action items. Check results update open details even when a completed job moves
to history. Existing verified free PDFs can finish without waiting for website
history; incomplete history never authorizes a duplicate paid request.

File checks use a bounded cancellable child process and prioritize an existing
task's exact saved file. Relocated Zotero libraries require the same original
item key, DOI, collection and personal-library evidence; original bindings stay
intact. The connector includes Zotero 10 compatibility.

The upload observation queue rotates one record about every five seconds, with
at least two minutes between reads of the same record. Server cooldowns override
this pace and survive restart. No uncertain upload is replayed or marked as a
success merely because its original post ended.

## Automatic follow-up candidate (2026-11-12, build64)

Version 0.6.0 / engine 0.4.0 keeps authorized request follow-up running when the
window closes. The menu bar or tray opens the existing window, pauses/resumes
follow-up, or safely quits. No login autostart or new helping round is enabled.
Mac and Windows share the current/history views, compact records with accessible
details, per-account filters, and MCP reconciliation/archive/pause controls.

Upgraded tasks first pass observation without new paid actions. Continuation
retains each task's original destination, request journal and budget. Uncertain
writes are reconciled without replay. Local acceptance requires the exact source
attachment identity and saved-file hash; a same-paper PDF alone is insufficient.
Native Windows installation and scaling acceptance remain required before a
formal synchronized release. Local Mac acceptance is recorded separately.

## Warm control contrast candidate (2026-10-03, build58)

The Mac and Windows renderers now use the same semantic ink roles for warm
controls. Amber-filled primary and selected-destination buttons use dark ink;
unselected and pale task actions use readable dark ink in light mode and light
ink in dark mode. Disabled buttons use separate disabled ink and surface, not
the active accent. The local/Zotero destination selector is two explicit
segments on both platforms. Source checks enforce at least 4.5:1 text contrast
for declared light and dark state pairs. This is a UI-only candidate; it does
not change provider requests, upload authorization, or saved preferences.

Local Mac packaged/offscreen and macOS-hosted Qt preview checks are not a
Windows-native installed-app acceptance. The previously deferred long-run and
Zotero checks remain untested. The installed v0.5.0 Mac app is untouched.

## Online invitation candidate (2026-10-02, build57)

Mac and Windows share one invitation protocol. A single-use code activates one
installation record; an existing installation may retry the same code. The
client stores its activation credential in the app's private data directory
(Windows DPAPI, Mac file mode 0600) and checks authorization on startup and at
most every 15 minutes while active. Without authorization, research-site login,
assistance, personal PDF requests, and task-mutating operations are blocked.
Offline configuration and local status inspection remain available. There is
no silent offline grace: a service/network outage can temporarily pause work.
The administrator's Mac stores its admin key separately in the encrypted local
vault; neither this key nor issued invitation codes are bundled into installers.
The key is not uploaded to the research site.

The invitation service is an independent WSGI application with its own SQLite
database and systemd account. It is bound only to 127.0.0.1:8796 and exposed
through a dedicated HTTPS `/wenxianqiao-license/` Nginx location. It does not
receive DOI, PDF, Zotero, or research-site account data. Back up
`/var/lib/wenxianqiao-invite/invitations.sqlite` together with the two root-owned
files in `/etc/wenxianqiao-invite/`; restoring the database without the signing
secret invalidates all activations. Revoke a code from the Mac admin dialog; a
connected client stops no later than its next online check. Code binding is to
an installation identifier, not hardware attestation. A determined adversary
can patch a local executable or clone its private credential; online invitation
control is not absolute anti-tamper protection.

The build57 candidate passed GitHub's Windows 2022 native installer, engine,
GUI-layout, upgrade and uninstall checks using synthetic data. This is not a
stable dual-platform release: a user-device UI review, isolated Zotero test,
and long-running soak remain deferred. The invitation service is independent
of the existing `aidoc-magic.cn` application and must not alter its root proxy.

## Sidebar and brand refinement (2026-10-02, build56 local candidate)

Light mode uses a warm light sidebar with dark text and a pale amber selection;
dark mode retains the deep brown sidebar. Both read the shared semantic palettes
and support system/light/dark appearance, preserving saved preferences. Surplus
height is spread across functional groups, not placed in one bottom spacer.
Controls remain reachable without sidebar scrolling at the common minimum size.
The open book shaped like a bridge is the brand invariant. Both platforms use
`desktop/assets/BookBridgeWarm.png` for sidebar and installed application icons.

Remove the helping table's acceptance column: the current readback verifies
upload attribution, not a reliable live acceptance outcome. Do not label an
unrelated/unuploaded paper as pending adoption. Retain the ledger and upload
statistics, uncertain-upload recovery, and the separate personal-request flow's
verified Zotero import followed by website acceptance. No new polling is added.
This visual iteration does not authorize replacing the running app or publishing.

Confirmed helping uploads have click-through warm confetti across the complete
helping-records area (96 paper pieces, 5 seconds, 30 fps; no sound or flashing).
This supersedes build55's small top-right burst per the user's visual feedback.
The animation resizes with the records area, does not extend into the sidebar,
header/search/statistics or logs, and stops when the helping page is hidden.
The header status is plain text without a colored background or badge frame.
The native SwiftUI/Qt renderers share these parameters, inspired by
https://github.com/catdad/canvas-confetti (no webview or JS dependency).
Only a new upload acknowledgement or a tracked uncertain upload newly confirmed
by readback triggers it. Snapshot/history loads, repeated confirmations, PDF
downloads, personal requests, and unconfirmed uploads never celebrate. De-dup
memory is account-scoped and bounded to 16,384 entries. Honor OS reduced-motion
and the Windows UI's reduced-motion preference; disabled events are not replayed.
Animation clocks stop when idle and bursts are bounded to three; no network,
ledger writes, points assumptions or scheduling changes accompany the effect.

## Confirmed dual-platform direction (2026-10-02)

For the 0.4.0 synchronization candidate, the shared product contract supersedes
the historical Windows-only design choices below. The user selected the Mac
interaction model: provider configuration opens a modal without replacing the
workbench; personal literature tasks and title results use cards, with actions
bound to each task, and a segmented local/Zotero destination selector.
Warm colors, auto-checkin enabled, batch budget 200 and per-paper cap 120 are
shared defaults; upgrades preserve saved choices. An upload authorization is
still not a saved default. The new layout does not change retrieval or quotas.

This iteration explicitly defers long-running acceptance and native Zotero
tests at the user's request. They remain untested, not waived passes. Modal/card
regressions and bounded offline native build/install checks continue. No main
merge, Release or replacement of the user's installed app is authorized.

## Register

product

## Users

Chinese-speaking researchers who want to sign in, start a bounded literature-helping
run and inspect results without operating a terminal or sharing browser tabs.
Initial target: this user's Apple Silicon Mac. A separate Windows 11 x64 Qt preview
is implemented under desktop/windows, using the same engine. Windows-native build,
DPAPI/ACL and live-site/Zotero acceptance are required before a stable Windows release.
Do not replace or stop the installed Mac version when preparing Windows artifacts.

## Product Purpose

An independently executable desktop app around the helping engine, with optional
personal Zotero import and no AI dependency. User controls credentials, upload authority, duration
and count. Accurate state and safe stopping matter more than promising earnings.
The DOI-download workbench saves verified PDFs to a user-chosen local
directory OR imports into a selected personal Zotero collection, without an AbleSci login or any upload. Its worker and records are
isolated from helping; both surfaces share in-memory provider configuration.
Both workbenches occupy the same main window with a persistent non-scrolling
sidebar. Navigation changes only the right pane, preserving engine and form state.
Distribute surplus sidebar height between groups and navigation controls rather
than accumulating a large bottom gap; keep all controls reachable at minimum size.
The request workbench optionally escalates missing PDFs to an explicitly budgeted
AbleSci request using the main engine's authenticated session. Paid requesting and
helping are serialized; free-only downloads retain their independent worker.
Expose polling, retained original requests, point reservations and stop controls.
Never label a local fixture test as verified live paid-request completion.

### 在桌面端自动求助和入库

在「求助工作台」输入 DOI，选择 Zotero 分类，按需打开「启用科研通求助」，点击「加入检索队列」。保持文献桥在后台运行、Zotero 已打开且扩展已连接。AI 连接可以关闭。队列先检查原条目的可读 PDF，再对缺件检索免费全文。启用求助后，应用核对本账号已有原帖，按保存的预算为仍无全文且无原帖的新任务发帖。应助尚未到达时任务保留，应用重新启动并恢复账号后继续跟进。文件进入私有暂存区，核验后挂到 Zotero 原条目并回读附件。

已在科研通发过求助时，也可直接在同一输入框粘贴本人原帖链接，可逐行粘贴多条。文献桥从已登录账号读取原帖的 DOI，核对发帖人，为该原帖建立只领取的任务。此方式保留原悬赏，由求助者决定网站采纳。若工具提示需登录、验证身份或核对多个附件，请查看该任务的状态。

桌面端首次选择仅免费检索时，如仍缺全文，可打开「启用科研通求助」并再次将该 DOI 加入队列。对从未发帖或产生费用记录的任务，应用复用原任务和 Zotero 条目，按这次提交的预算继续查找原帖或求助。

Resubmitting a free-only miss through MCP with assistance enabled checks the signed-in user's
existing posts for that DOI. A single-DOI MCP submission can specify the original
`request_id`. The engine checks the post's owner and DOI before binding it to the
task. This recovery can receive an existing answer without posting again or
accepting the file on the website. For files requiring the official download page,
the app uses installed Edge or Chrome in a temporary background context and stages
the result privately. An authentication challenge pauses collection.

Version 0.2.2 accepts up to thirty DOI inputs (an app queue limit, NOT a verified
AbleSci native batch-post limit), two free lookup
slots, serialized website steps at helping safe checkpoints, metadata-first Zotero
fallback after five minutes, ten-minute late-file checks and restart reconciliation.
During the initial wait, target three seconds between completed checks; slow site
requests remain serial and rate-limit/network failures retain backoff. No catch-up bursts.
The personal workbench keeps submit/budget summary and task list outside the bounded
form scroller, with optional settings and an inline top-right AI switch. Sidebar can be resized/collapsed;
helping logs start collapsed and their upper edge resizes the panel when expanded.
Paid batch admission and every new post require balance >1000 plus per-item/batch
budgets. Default is free lookup with AbleSci fallback enabled, not paid-first lookup.
A separately installed, loopback-authenticated Zotero extension provides stable
existing-item attachment writes; the app never writes Zotero's database directly.
An opt-in local stdio MCP adapter exposes narrow tools to the running app. Only the
GUI can enable the connection. It shares current request-workbench settings and per-paper/
per-batch caps, without a second AI currency or allowance. Model arguments may only lower
those limits. Minimum-site-reward adaptation defaults on but never exceeds caps; one
disclosure contains both download results and logs. No public listener is opened.

## Brand Personality

Clear, restrained, reliable. Confirmed by the user on 2026-09-09.

## Anti-references

No marketing dashboard, flashy animation, browser-tab dependency, mandatory terminal
setup or unexplained counters. Never conflate uploaded, accepted and earned points.

## Design Principles

- Windows 0.3.4 shows confirmed local account upload totals separately from this
  run's submission attempts. Neither is acceptance or earned points. Use engine
  ledger counts, never the limited visible rows or incrementing UI events; unknown
  counts stay unknown. Sign-out/account transitions clear presentation statistics.
- Windows sidebar has no scrolling container. Compact two-column duration/cap and
  start/stop rows keep authorization, navigation and diagnostics fully visible at
  860×620 logical pixels; verify all control rectangles at native Windows scaling.
- Operational states and normal logs use concise Chinese, preserving original
  paper titles/DOIs. Unknown codes say a review is needed, never imply success.
  Bounded optional technical details retain diagnostic codes without new writes,
  network calls, authorization changes or lowered PDF/license checks.
- The sidebar footer displays the running bundle version and build number. It is
  selectable native caption text, not a network update check or a "latest" badge.
- The observed unrelated journal page can be reread twice within the same GET
  operation, at 3-second intervals, without repeating lookup or POST. Authentication,
  rate limits, unknown structures and identity conflicts remain strict; do not
  present bounded client recovery as fixing the remote website.

- Since 0.2.9, loopback MCP defaults on; a user's off preference persists. Login
  restores the preferred connection with current shared budgets, never starts helping.
  External clients still require configuration and an explicit destination collection.
- Sidebar toggle lives at the trailing edge of the sidebar brand row. When hidden,
  a compact top navigation row exposes restore, both workbenches and provider
  configuration directly, without an overflow menu. Helping state, elapsed time
  and wrapped, readable notices share the upper-right header area.
- New requests start at 10 points, with a 120-point per-paper maximum including
  fast-download reservations. Only explicit site minimum prompts can raise rewards;
  legacy lower caps and the independent batch total remain unchanged.
  Missing-PDF is an overlapping filter, including closed requests without attachments.
- Bibliographic repair uses one background metadata lookup, then fill-only updates
  to the original item/collection with extension capability checking. It never
  overwrites populated user fields, reimports PDFs or changes request budgets.

- Task filters use full account-scoped history and counts, with 100-row pages.
  Pending acceptance is not completed; a verified import remains intact if website
  confirmation needs review or the user stops tracking. Filtering never changes
  background polling, acceptance authority, budgets or task state.

- Contact email is required for GUI helping and DOI requests; API keys are optional.
- One account for both workbenches. Opt-in remembered credentials use device-local
  AES-GCM files and a local key (0700/0600); no Keychain dependency. This does not
  defend against same-user programs or copied directories; never restarts upload authority.
- Account balance and pending rewards are separate; unknown stays unknown, updates
  are bounded polling and estimated total is not guaranteed income.

- One visible primary task and a persistent stop control while work is active.
- Explain state, limits and recovery actions where the user needs them.
- No secret logging, silent upload authorization or automatic restart after ambiguity.
- Native Mac forms and keyboard affordances over decorative web components.
- Status filtering uses an account-scoped in-memory presentation snapshot, outside
  the website queue. It never starts downloads, reads SQLite on the input thread,
  or mutates tasks. UI pipe writes are ordered on a background queue.
- Shutdown cancels OA/metadata reads immediately, then waits for serialized write
  receipts and journals. Never force-kill a paid operation merely to close faster.
- No fixed publisher tiers or publisher leaderboard logs. Sample-shrunk retrieval
  history contributes at most ±5 score points; direct PDFs, age and exploration
  keep priority. Uncertain upload records are never deleted to free the queue.
  Automatic readback starts after discovery, skips confirmed uploads, and persists
  a 5-minute cooldown (30 minutes after repeated unresolved attempts). This is
  separate from the personal-request retry clock. Manual readback remains available.

## Accessibility & Inclusion

For Windows 0.3.2 the user explicitly requested more color and light motion (2026-10-01).
On 2026-10-01 the user replaced violet with a warm, technical direction for Windows:
graphite navigation, warm-white workspace and amber primary actions. Use one OKLCH
token palette (converted to sRGB for Qt), labeled semantic status chips and selected
navigation. Keep the Windows geometric book icon consistent without changing Mac assets.
Allow 180ms heading transitions only, honor Windows animation settings and a saved
reduce-motion checkbox. Do not animate task/log rows or delay operational controls.
This refines the older no-animation preference for Windows only; Mac is unchanged.

User confirmed keyboard operation, clear contrast and reduced motion. Use native
semantic controls, text labels alongside status color, scalable layouts and no
decorative animation. Accessibility verification is scoped to tested states.
