# 文献桥 Windows 0.3.1

独立 Windows 界面，共用 0.2.26 检索引擎。目标 Windows 11 x64；Windows 10、ARM、
长期无人值守以及网站真实写入尚未在 Windows 实机验收。Mac 安装与用户数据不变。

## 普通用户：图形化安装

发布端在 Windows 完成构建与验收后，交付单个
`Wenxianqiao-0.3.1-windows-x64-Setup.exe`。
普通用户双击它，按向导选择安装目录，选择是否创建桌面快捷方式，完成后可直接启动。
不需要 Python、Inno Setup、CMD 或手动解压运行时。向导使用标准英文页面，
应用名称及快捷方式/启动选项附中文；文献桥应用本身为中文界面。

- 无须提前创建 `D:\Apps\WenxianqiaoBuild`；它不是安装依赖。
- 有 D 盘时默认建议 `D:\Apps\Wenxianqiao`，否则建议当前用户的
  `%LOCALAPPDATA%\Programs\Wenxianqiao`。可以浏览改到其他有写入权限的独立文件夹。
- 升级默认沿用原目录，仍显示目录选择页。正在运行时要求用户正常退出，
  不强杀界面或后台。升级覆盖安装程序管理的应用文件，不删除未知文件或个人任务。
- 当前用户安装，不请求管理员权限、不安装服务、不修改 PATH。
- 卸载只移除安装程序管理的文件和快捷方式，保留本机账号配置、任务与 Zotero 数据。
  如需换安装目录，建议先卸载旧程序再安装，避免留下两个应用副本。

**交付状态：macOS 上只能准备源码和打包方案，不能把源码 ZIP 当成上述 Setup.exe。
必须在 Windows x64 构建和实际安装验收后，才可分发可运行安装程序。**

本版通过仓库的 Windows 原生构建流程生成上述 EXE；使用者无需构建。
更新包括最新 OpenAlex 候选复用、同论文并发查询合并、Semantic Scholar 限流退避、
arXiv 身份核验、网站上传地址兼容及中文日志摘要。PDF/许可核验及积分预算不降低。
侧栏显示 Windows 版本与共享引擎版本；该标识不是联网更新检查。
题名检索结果只追加 DOI，按 DOI 去重；选中多篇后再手动加入队列，不自动发帖。

## 开发端：只需构建一次

以下步骤只供开发/打包电脑，不是普通用户的安装步骤。

1. Windows 安装 Python 3.12 **64 位**（含 Python Launcher）及 Inno Setup **6.3+**。
   建议开发工具安装到 D 盘分类目录；自定义 Inno 路径通过 `--iscc` 指定。
2. 解压完整源码包，双击 `desktop/windows/BUILD.cmd`，或由开发代理调用 build.py。
3. 构建目录自动建立在源码包的 `_work/windows-build`，不依赖 D 盘；
   开发者可用 `--output-root` 指定其他位置。联网安装锁定依赖到隔离构建环境。
4. 冻结 EXE，运行隔离后台与界面自检，通过后用 Inno Setup 编译 `*-Setup.exe`。
   输出同时保留便携 ZIP 和 SHA256；失败不会宣称成功，也不会改动已安装应用。
5. 使用不同 Windows 用户测试选择中文路径安装、启动、升级、卸载和数据保留，
   然后只把 `*-Setup.exe` 交给普通用户。便携 ZIP 不可只取出其中 EXE。

找不到编译器时，在构建电脑指定 `--iscc "D:\开发工具\Inno Setup 6\ISCC.exe"`；
只有显式指定 `--portable-only` 才跳过图形安装包。不会悄悄降级为源码或便携包。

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
- 可按题名检索，核对作者、年份与版本后添加 DOI；每批仍最多 30 篇。
- 首次打开请填写联系邮箱和所需的 API key。支持 OpenAlex、Elsevier、CORE、Semantic Scholar，配额和冷却沿用共享引擎。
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
   Setup 需另测：无 D 盘、首次安装、变更目录、运行中升级阻止、正常退出后升级、
   开始菜单/可选桌面快捷方式、无管理员权限、卸载保留账号任务。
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
- [Inno Setup 目录选择](https://jrsoftware.org/ishelp/topic_setup_disabledirpage.htm)
- [Inno Setup 运行检测](https://jrsoftware.org/ishelp/topic_setup_appmutex.htm)
