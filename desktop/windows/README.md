# 文献桥 Windows 0.3.0-preview1

独立 Windows 界面，共用 0.2.14 检索引擎。目标 Windows 11 x64；Windows 10、ARM、
长期无人值守以及网站真实写入尚未在 Windows 实机验收。Mac 安装与用户数据不变。

## 先在 Windows 构建

当前提供的是源码构建包，不是假装成 EXE 的 Mac 安装包。

1. Windows 安装 Python 3.12 **64 位**，保留 Python Launcher。
2. 解压整个包（不要只取 app.py），双击 `desktop/windows/BUILD.cmd`。
3. 脚本在 `D:\Apps\WenxianqiaoBuild` 建立独立构建环境，联网下载锁定依赖。
   无 D 盘时可自行指定输出目录运行 `py -3.12 desktop/windows/build.py --bootstrap --output-root 路径`。
4. 完成后，时间戳目录中 `dist/Wenxianqiao/Wenxianqiao.exe` 是可运行应用；
   `Wenxianqiao-0.3.0-preview1-windows-x64.zip` 是包含运行时的便携安装包。
5. 可将完整 `Wenxianqiao` 目录解压到 `D:\Apps\Wenxianqiao` 后启动，不要只移动 EXE。
   不要求管理员权限、不安装服务、不修改 PATH、不覆盖其他版本、不删除旧文件。

构建脚本只有原生 Windows x64 才会生成 EXE，自动运行隔离后台和界面自检。
构建失败请保留控制台内容、`smoke/report.json`（若存在）；不要发送 credentials/token 文件。
当前包未购买代码签名证书。若 Windows 报告安全风险，应先核对来源和哈希，
不要关闭系统安全功能；企业环境可能需要管理员批准。

## 功能与使用

- 应助与求助使用同一账号引擎，网站写入仍在安全节点串行协调。
  界面通过异步管道通信，日志最多300条、表格每页100条；侧栏可拖动和收起。
- 批量最多30个 DOI，先查免费渠道。科研通默认悬赏10，单篇最高120，
  本批默认500（可调）；高速下载和最低悬赏自适应默认开启。预算包含高速费用。
  高于预算、未知回执、验证码均不绕过。批量付费要求网站余额大于1000。
- PDF 保存到本地或导入 Zotero 二选一。界面刷新分类后须明确选择，不猜分类。
- 首次打开请填写联系邮箱和所需的 API key。CORE 独立为第四配置项，配额和冷却沿用现有引擎。
- AI 本机连接默认开启，但须完成登录、邮箱配置和客户端 MCP 配置。复制按钮不包含密钥。
  仅5个白名单工具；使用当前窗口预算。不代表已连接 ChatGPT 网页。
- 退出先发送安全停止并关闭管道输入，等待当前操作收尾。不会在不明写入时强杀或自动重发。
  任务可跨重启恢复；仅启动或登录不自动开始应助，也不执行自动签到。

## Zotero

先启动 Windows 版文献桥一次，使本机数据目录建立私有权限。打开 Zotero，启用本地 API，
从插件管理的“从文件安装”选择包内 `wenxianqiao-zotero.xpi`（0.2.5）。
然后在文献桥求助工作台选择“导入 Zotero”、刷新分类并选择目标。
支持个人文库，Windows 原生路径；不直接编辑 Zotero 数据库。
下载、身份验证、托管附件回读、原条目补 PDF、防重复和自动采纳规则与共享引擎一致。
安装扩展本身不导入论文、不采纳网站附件。不要把 Mac 的绝对路径任务库直接复制过来。

## 本地安全与数据

数据在 `%LOCALAPPDATA%\AbleSci Helper`，不写入应用安装目录。
Windows 使用 DPAPI 当前用户加密及仅本人/SYSTEM/管理员访问的 ACL；
不需要钥匙串弹窗，不能保证防御同一用户权限恶意程序或管理员。
凭据用于实际网站/API通信，不上传至第三方遥测或代码仓库。取消记住会清空对应保存项。
Mac 数据目录、密钥格式、MCP Unix socket 保持不变，不自动迁移密码或授权。

Windows MCP 使用随机端口的 127.0.0.1 私有 JSON 通道和随机鉴权令牌，
端口/令牌描述文件受 DPAPI 与 ACL 保护。不是 HTTP，不监听公网，不接受浏览器请求或任意代码。
TCP监听方式与Mac的Unix socket不同，请在Windows验收中核对防火墙和多实例行为。

## Windows 验收清单

自动自检只使用临时目录/模拟数据，无科研通发帖、扣分或真实 Zotero 写入。
在正式批量使用前，请依次验收：

1. 启动、自检通过；重复启动被阻止；中文目录正常。
2. 保存配置与登录后重启，可恢复；验证码出现时不会无限重登。
3. 免费 DOI 下载到中文路径，不覆盖已有 PDF；关闭时不会遗留后台。
4. 新建 Zotero 测试分类，导入一篇已知开放论文，回读元数据及 PDF，重试不重复。
5. 低预算单篇科研通求助，检查账本、超预算拒绝、挂起恢复和采纳后回读。
6. 开启应助同时操作求助筛选、日志和安全停止，验证界面响应。
7. MCP 未授权/错误令牌拒绝；正确本机客户端只能在当前窗口预算内排队。

没有完成实机验收前，不应将此预览版描述为成熟的 Windows 正式版。

## 依赖与参考

Qt/PySide6 使用其开源许可，分发保留可替换的动态库、许可证及源码构建包；
应用不禁止为修改Qt而进行调试/逆向工程。商用发布前仍需完整开源许可合规审查。

- [微软 DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)
- [PyInstaller 平台构建要求](https://pyinstaller.org/en/stable/operating-mode.html)
- [Qt QProcess 异步进程](https://doc.qt.io/qtforpython-6/PySide6/QtCore/QProcess.html)
