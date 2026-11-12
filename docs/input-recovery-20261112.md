# 论文链接输入与本地保存恢复修复

2026-11-12。本轮为本地源码补丁，未发布、安装或替换正在使用的应用。

## 修改

- 队列逐条处理输入：识别裸 DOI、doi.org 链接、路径中含 DOI 的出版商链接，以及固定 SSRN 域名的摘要编号。普通网页返回具体未加入原因，不使同批其余有效 DOI 一起失败。保留 30 条上限及原有预算、登录、查重和采纳规则。
- HTTPS PDF 直链只作无凭据的公开读取。PDF 开篇须有唯一 DOI，独立元数据及既有身份、可读性和篇幅核验通过后，才能进入原有交付流程。无 DOI、身份不符或读取失败分别提示；不将任意网页或未知 PDF 当作成功下载。
- 缺文献桥 Zotero 扩展时，两端显示明确的“改为保存到本地”操作。只有点击后才切换目标，保留原输入和费用选项，仍需检查目录并再次提交。不会虚报导入、自动安装扩展或确认旧附件。
- 规范化 Crossref 标题中的行内 HTML/JATS，例如 `<scp>AI</scp> washing` 转为 `AI washing`。旧元数据缓存及持久化任务回读同样处理，不重置任务状态、积分预留或网站回执。
- 科研通求助表单同时支持服务器返回的隐藏 CSRF 字段和同一授权页面 head 中唯一的 `csrf-param=_csrf` / `csrf-token` 对。缺失或歧义仍阻断；不生成令牌，不绕过登录或验证码。不提交无名/禁用字段。

## 真实表单观察

只读同源 GET `/assist/create` 返回 200、无 challenge，存在一个正常退出链接。原始响应有一个 `assist-create-form`，action 正确；CSRF 信息在 head，表单中只有无名空 hidden。浏览器执行 Yii 脚本后才生成带 `_csrf` 的 hidden。这解释了浏览器表单正常而旧 HTTP 解析失败的差异。

现有 action-url、point-has、关闭日期脚本及 Assist 字段仍符合原有契约。本轮仅记录字段名、存在性及数量，未记录真实令牌、cookie 或账户信息，未执行真实发帖、扣分、采纳或 Zotero 写入。“已有上传待处理”的网站提示仍优先返回 `request_pending_acceptance`，不误归类为 CSRF，也不自动确认未核验文件。

## 基线与交付限制

- 源码基于远端 `codex/ui-contrast-build58-20261003` 的 `d254cf209d98f4a2c6c03535edf4ca530186b706`，产品 0.5.2/build59。保留该分支的邀请码、浅深主题及动画等功能。没有从停留于 0.4.0 的 main 重建应用。
- 本机运行的 0.5.3/build60 记录来源为 `abd5571916e80c3a593f13d2c83942a175fa42bf`。该提交不在已取得的远端历史中，按 SHA fetch 返回 not our ref；安装包也没有 `.py` 源码原件。
- 与安装包的引擎 manifest 比对，差异仅在 `app_presentation.py`、`assist_bot.py`、`desktop_worker.py` 和 `product_contract.json`。本轮修改的 `paper_core.py`、`request_download.py`、`library_tasks.py` 原始版本均与安装包 hash 一致。但缺少这四项 build60 源码，不能声称完整保留 build60，更不能把本补丁直接标成已安装修复版。
- 交付本地 Git commit 和可审查补丁。未提高权限或预算，未修改用户设置/身份认证，未停止或覆盖现有应用，未推送或发布正式安装包。

## 验证

使用已存在的 Codex Python 3.12 环境；未安装额外依赖。测试全部使用脱敏夹具与隔离临时目录。

1. `PYTHONPATH=scripts python -m unittest test_request_inputs test_paper_core test_library_tasks test_request_download test_personal_download test_request_handoff test_library_mcp -v`：138 项通过。
2. `PYTHONPATH=scripts python -m unittest test_desktop_worker test_worker_protocol test_windows_port test_core_integration -v`：54 项通过。
3. `python -m unittest discover -s scripts -p test_product_contract.py -v`：9 项通过。Windows 源码适配的 7 项包含在前述 54 项中，不重复累计。
4. `python scripts/check_release_parity.py --check-policy`：通过。新增 labels 在产品契约、policy 和 product-spec 三处一致，版本、默认预算、邀请码及设计 token 未变化。
5. 最后一次表单字段过滤修正后，39 项 `test_request_download` 重新通过。`git diff --check` 通过。

上述为 201 项不同的源码/离线测试，不代表原生安装验收。Qt UI 行为测试因本机没有 PySide6 未运行。Swift 纯 typecheck 已尝试，但本机 CLT Swift 6.4 / MacOSX27 SDK 缺少 `SwiftUIMacros.StateMacro` 插件，编译失败，未记为通过。没有为“变绿”修改 SDK、删测试或降低断言。

因此本次不提供可替换已安装 build60 的完整应用，不声称双端同步发布通过。取得完整 build60 源码并合入本补丁后，应重新执行原生构建、对应 UI 行为和安装验收，再由用户切换应用；现有程序及其任务、文库保持原状。
