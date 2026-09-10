# AbleSci Helper for macOS

## 使用方法

### 自动签到（0.1.7）

“自动签到”默认勾选，登录后检查今日状态，未签到才提交。应用持续运行且已登录时，
每天北京时间08:00检查；休眠后恢复时补查，应助运行时在批次间检查，可能稍晚。
关闭开关阻止后续自动提交，但无法撤回已经发出的请求。退出软件不会继续签到。
网站登录过期/验证/页面变化会显示检查失败，不会绕过验证或停止其他任务来重登。
签到失败当天不循环重试；重新登录可再次读取状态，但已提交而回执不明的当天
禁止重发。账户目录只保存一份极小的日期/状态记录，不保存密码和签到响应正文。
不依赖Chrome、AI或系统定时服务。既有项目每日10:00签到任务未修改。

1. 双击“科研通助手”，在应用内填写账号和密码并登录，无需终端或 Chrome。
2. 可选填入 OpenAlex / Elsevier API key 和联系邮箱，仅用于当前会话。
3. 直接输入本轮分钟数与新增上传上限。默认15分钟、30次，“仅核验”；勾选自动上传后才会应助。
4. 在右侧查看处理记录和实时日志。“安全停止”会保存状态并结束后台任务。
5. 关闭窗口也会安全停止。密码和网站会话不持久保存，重新打开需要重新登录。

这是 Apple Silicon Mac 0.1.4 测试版（最低 macOS 14，本次实测 macOS 26）。自动重试只用于部分临时读取故障；验证码、
登录失效、连续服务故障会暂停；单篇上传结果不明则跳过该篇，继续其他论文。不能保证24小时无故障或获得积分。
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

## 按 DOI 下载到本地（0.1.4）

点击左侧“按 DOI 下载…”打开独立窗口，不需要登录科研通。输入一篇论文的 DOI
或 doi.org 链接，选择保存文件夹，也可输入现有绝对路径，然后点击“检索并下载”。
成功后显示题名、页数、核验结论、耗时与路径，可直接在 Finder 中定位。

只尝试公开出版商链接、已授权 Elsevier API、Unpaywall、OpenAlex及发现的公开
仓储全文；不发布求助、不花积分、不上传，也不自动导入 Zotero。个人下载不使用
应助的再分发许可门槛，仍核验 DOI/题名/作者、PDF 可读性和基本完整性；无法访问
的全文不会绕过访问控制。不能保证任意 DOI 均成功，Crossref 未识别也可能失败。
检索子进程最多90秒，可取消；身份核验与保存还有少量后处理耗时。

个人下载与应助使用两个独立后台进程，停止或关闭下载窗口不终止应助。退出整个
应用会等待两个后台安全停止。渠道配置仅内存共享，任务运行期间不可更改；退出
后密钥不保留。缓存位于应用数据目录的 Personal Downloads，与应助账本隔离。
目前一次处理一个 DOI；文件名按 DOI 生成。相同内容复用，不同内容编号另存，
原子保存不覆盖已有文件。保存失败的独有隐藏 .partial 文件保留供恢复；不会报成功。

## Helping operation

Open the app, enter AbleSci credentials in its secure form, then sign in. Password
and cookies remain in the backend process memory and expire on app exit. Nothing is
read from Chrome. Verification challenges require stopping and manual resolution;
the app never solves/bypasses a challenge. The site may reject non-browser login.

Default run only finds and verifies redistributable PDFs. Check the explicit upload
authorization control to upload. Type a per-run cap (integer 1–10000) and duration
(positive minutes, ≤10080 = seven days). Invalid/blank fields disable Start without
changing their values. These ceilings are input limits, not tested uptime promises.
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
backoffs. POST never repeats automatically. Auth/schema/challenge failures
pause for review. Individual ambiguous writes are isolated and do not block other work.
No infinite automatic relaunch. Three failed read cycles stop for user action.

## 上传结果核对与单篇隔离（0.1.2）

文件传输回执异常时自动进行一次只读核对，不会重传。确认为本账号、同一DOI、
同一文件的上传记录才补记成功。如果网站明确禁止继续上传，且显示他人上传、
没有本账号上传事件，则保留“他人已应助，本次未确认”，永久排除该请求，
不计为成功、不返还本轮已消耗次数；当前授权轮次可以继续处理其他论文。
仅仅看到求助关闭、或缺少足够证据，不补记成功；改为“已跳过，待核实”，
排除该篇并继续其他论文。未知上传仍占用本轮限额，避免意外超出授权。

“核实待确认上传”按钮只查询最多3条待核实记录，不上传、不开始新任务。
启动时旧的待核实写入会转入隔离状态，不阻止新的任务；每5分钟最多只读核对3条。
手动核对后依然未知也可启动其他论文；不得清空账本或重新上传这些文件。
日志保存脱敏HTTP状态码、回执业务码、异常类型及阶段，不保存响应正文或密钥。

处理记录显示累计已上传和本轮尝试次数，可按题名/DOI/编号搜索最近100条。
日志采用13pt正文字体、独立时间列；默认隐藏请求/响应明细，可显示网络明细，
也可关闭自动跟随便于阅读。筛选只影响显示，不改变磁盘日志或运行行为。

Local tests include unknown-first/success-next, conservative cap accounting,
restart isolation, exact-identity readback and a virtual-clock seven-day duration
boundary. Simulated time is not real unattended uptime or a live-site success rate.

## 许可原因与查找效率（0.1.3）

不再把所有许可查询结果统称“未确认分享许可”。新记录区分：未找到许可信息、
许可有附加条件（NC/ND等）、仅发现出版商条款待核对、许可版本不符、生效日期
不完整、尚未生效、信息异常及查询失败。鼠标停留处理状态可查看原因，日志也
显示具体解释。缺少信息不等于“无许可”，有条件许可也不等于“禁止分享”。
旧账本缺少原因的记录显示“旧记录缺少许可原因”，不伪造追溯判断。
已验证有效VOR许可、PDF身份/文件许可与版本后才能上传；非营利动机不替代许可证据。

Crossref元数据按DOI缓存24小时，过期、损坏、DOI不符、未来时间戳重新获取；
查询失败不缓存，生效日期每次重新判断。当前列表仍有未处理候选时，批次间
等待3秒而非30秒；无积压仍等30秒，站点请求最小3秒间隔与两路查找并发不变。
仅当PDF字节哈希不变时复用获取阶段核验结果，上传前仍独立完整复核。
日志耗时显示两位小数并标注“秒”。本地回归证明逻辑行为，不代表真实下载速度。

The old five-hour test has ended; app launch does not reuse its upload authorization.
Real account/site end-to-end and long-duration stability must be reported separately
from local fixture tests. Successful upload acknowledgement is not acceptance/payment.
