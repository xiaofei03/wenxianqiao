# 安装版 build60 共享引擎行为恢复

2026-11-12。未找回安装版标记的完整源码提交 `abd5571916e80c3a593f13d2c83942a175fa42bf`。本记录不把反汇编检查冒充原源码恢复，也不证明 Swift 二进制与候选源码逐项相同。

对安装包中的自有 PyInstaller CArchive/PYZ 进行只读解析，未执行其中代码、未接触账户数据。与 `d254cf209d98f4a2c6c03535edf4ca530186b706` 编译结果比较，三个差异模块均无函数增删，差异局限于以下函数：

- `app_presentation.format_log`：技术明细白名单保留 `failure` 分类。
- `assist_bot.Site.call`：捕获原生 TLS、连接和 DNS 异常。证书验证错误以 `site_tls_certificate_error` 停止；TLS 连接错误使用安全的结构化诊断，不打印错误正文或凭据，不重放 POST，不关闭证书验证。
- `desktop_worker.DesktopWorker.run`：临时读取失败采用 15、30、60、120 秒封顶退避，继续到原授权期限；不再因第 3 次读取失败自行结束。不确定写入、用户停止及关闭仍阻断恢复。

已将这三个函数的最小差异移植到现有修复源码，保留 DOI/链接、CSRF、标题清理和本地保存回退修改。重新用 Python 3.12 编译，三函数分别与安装版 codeobject 的标准化表示**完全相等**：比较 `co_code`、递归常量及子函数、names、局部变量、闭包、参数数量和 flags；忽略文件名、行号和行号表。没有根据推测重写完整模块。

安装包明文合同还增加 `site_transport_failure` 阶段文案和 `site_tls_certificate_error` 原因文案，两项已保留在共用合同，两端共用读取。产品版本由本轮构建统一维护。

验证命令（隔离构建 Python，未联网、未使用真实账户）：

`PYTHONPATH=scripts _work/repair_install_20261112/build-venv/bin/python -m unittest test_transport_diagnostics test_tls_runtime test_desktop_worker test_product_contract -v`

结果：45 项通过，退出码 0。新增用例覆盖直接/包装证书错误 fail-closed、TLS POST 不重放及不泄露正文、连接/DNS 分类、中文简报与技术明细；更新已有恢复测试，验证 6 次网络失败后仍可续跑、退避封顶 120 秒，而不确定写入仍在首次失败停止。已有手动停止、期限/上传上限与会话恢复用例继续通过。

本记录仅为共享引擎恢复及源码回归证据，不替代本轮待构建安装包的原生启动、设置保留、安装验收或 Windows 原生验收；未声明双平台正式同步发布通过。
