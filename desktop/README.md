# AbleSci Helper for macOS

## 使用方法

1. 双击“科研通助手”，在应用内填写账号和密码并登录，无需终端或 Chrome。
2. 可选填入 OpenAlex / Elsevier API key 和联系邮箱，仅用于当前会话。
3. 选择本轮时长与新增上传上限。默认“仅核验”，勾选自动上传后才会应助。
4. 在右侧查看处理记录和实时日志。“安全停止”会保存状态并结束后台任务。
5. 关闭窗口也会安全停止。密码和网站会话不持久保存，重新打开需要重新登录。

这是 Apple Silicon Mac 0.1.1 测试版（最低 macOS 14，本次实测 macOS 26）。自动重试只用于部分临时读取故障；验证码、
登录失效、未知上传结果会暂停。不能保证 24 小时无故障或获得积分。
数据文件夹和此前命令行测试账本独立；不导入旧测试授权、不自动新增上传。
旧站点应助记录仍由网站状态复查排除，不应通过切换数据目录重做待核实上传。

Native SwiftUI interface + private pipe-connected Python engine. No AI SDK, Codex,
web server or Chrome dependency at runtime. Python and pypdf are bundled in the app.
The engine stays in `scripts/`; no runtime dependency on scansci-pdf or Zotero.

Build with `python3 desktop/build.py --python /path/to/build/venv/bin/python3`.
The build Python needs PyInstaller and requirements.txt. Swift command-line tools
are build-only dependencies. Output lives in `_work/desktop-build/`.

Initial distribution is an ad-hoc-signed Apple Silicon Mac app, not notarized.
Other operating systems, Intel Mac and public distribution are not verified.
No automatic updater or system background service is installed.

## Operation

Open the app, enter AbleSci credentials in its secure form, then sign in. Password
and cookies remain in the backend process memory and expire on app exit. Nothing is
read from Chrome. Verification challenges require stopping and manual resolution;
the app never solves/bypasses a challenge. The site may reject non-browser login.

Default run only finds and verifies redistributable PDFs. Check the explicit upload
authorization control to upload, choose a per-run cap (1–100) and duration (≤24 h).
Closing the window or choosing Quit requests a graceful stop first. An in-flight
network operation can take up to its bounded timeout to end. Never force quit just
to clear an uncertain upload: the ledger deliberately retains uncertainty.

Optional API keys are in-memory for the session only. OpenAlex, Elsevier API and
contact email can be supplied from Settings. No subscription PDF is redistributed
without separate verified licensing evidence. The source order and guards are in
`references/assist-bot.md`.

Data: `~/Library/Application Support/AbleSci Helper/`, separated by public account
ID. Logs rotate at 2 MiB with one earlier segment, UI retains 300 events, job list
shows latest 100. PDFs and ledger persist for duplicate guards and audit. Inspect
the folder before manual cleanup; app never deletes PDFs or ledger automatically.

Transient GET 502/503/504 and timeouts use bounded retries and up to two cycle
backoffs. POST never repeats automatically. Auth/schema/challenge/unknown write
pauses for review. Pending uncertain writes block further live starts on that ledger.
No infinite automatic relaunch. Three failed read cycles stop for user action.

## 上传结果核对（0.1.1）

文件传输回执异常时自动进行一次只读核对，不会重传。确认为本账号、同一DOI、
同一文件的上传记录才补记成功。如果网站明确禁止继续上传，且显示他人上传、
没有本账号上传事件，则保留“他人已应助，本次未确认”，永久排除该请求，
不计为成功、不返还本轮已消耗次数；当前授权轮次可以继续处理其他论文。
仅仅看到求助关闭、或缺少足够证据，仍然暂停。

“核实待确认上传”按钮只查询最多3条待核实记录，不上传、不开始新任务。
再次启动前也会优先核对旧的待核实记录。若依然无法核实，不清空账本绕过。
日志保存脱敏HTTP状态码、回执业务码、异常类型及阶段，不保存响应正文或密钥。

The old five-hour test has ended; app launch does not reuse its upload authorization.
Real account/site end-to-end and long-duration stability must be reported separately
from local fixture tests. Successful upload acknowledgement is not acceptance/payment.
