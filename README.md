# 文献桥 · BookBridge

**让文献从检索结果，走进自己的文库。**

将文献检索、全文获取、PDF 核验与 Zotero 分类导入串成一条桌面工作流。

![文献桥：检索、核验与归档的工作流](docs/showcase/overview.png)

*检索、核验与归档的工作流。*

## 主要能力

| 能力 | 当前实现 |
| --- | --- |
| 多渠道检索与获取 | 组合开放全文候选与有预算约束的求助渠道，保留来源和许可核验。 |
| 文件核验与文库归档 | 核对 PDF 身份与可读性，再按目标分类导入 Zotero，减少重复整理。 |
| Mac 与 Windows 客户端 | 共享 Python 检索引擎，分别连接 SwiftUI 和 Qt 桌面界面。 |

## 工程结构

- **共享引擎，原生界面**：把检索与任务逻辑同界面分离，兼顾双平台体验和复用。
- **处理真实网络的不确定性**：对重复查询、限流与失败进行合并、退避和恢复，并为请求保留预算边界。

**技术栈**：Python · SwiftUI · Qt · Zotero。

实现入口：[共享引擎](scripts) · [桌面客户端](desktop) · [Zotero 连接器](zotero-extension)

当前 macOS / Windows 客户端与验收状态见 [差异台账](desktop/parity/CURRENT-GAPS.md)。

---

## 安装、使用与维护

# 文献桥 · macOS 与 Windows

中文桌面文献工具：开放渠道检索、受预算限制的科研通求助、PDF核验及Zotero分类导入。
Windows 使用独立 Qt 界面，沿用共享检索引擎。首次使用须自行配置和登录；
仓库和安装包不包含真实账号、API key、登录会话、论文或任务库。

## macOS 0.2.26（构建 51）

本次同步共享引擎及原生 SwiftUI 客户端。复用 OpenAlex 书目中的全文候选，
合并重复查询，按 Semantic Scholar 限流结果动态退避；保留文件身份、可读性、许可核验及请求限额。
不把局部 CPU 改善等同于整体下载翻倍，也不保证每篇论文可获取全文。

Apple Silicon、macOS 14 及以上；当前为 ad-hoc 签名，尚未公证。
已完成 591 项 Python 回归、10 项 macOS 打包引擎检查及 33 个 macOS 离屏界面场景。
构建说明见 [macOS 文档](desktop/README.md)。源码推送不代表 GitHub Release 已上传安装包。
安装后用户自行配置账号及渠道，打开程序不自动启动新的应助上传轮次。

## Windows 安装包

本仓库的 Windows 云构建生成 `Wenxianqiao-0.3.1-windows-x64-Setup.exe`。
普通用户双击 Setup，选择可写安装路径并完成向导，不需要 Python 或 CMD。
有 D 盘时建议 D:\Apps\Wenxianqiao；没有 D 盘也能选择其他位置。
程序安装目录和本机账号/任务数据分离，卸载保留用户数据。

只有成功完成原生构建及安装验收后才交付 EXE；可从 Actions 对应成功运行的
`Windows-Setup` 工件下载，不要使用失败作业的中间文件。
包含共享引擎 0.2.26、题名检索和侧栏版本标识；Mac 安装和任务数据不变。
0.3.1 已通过原生 Windows 安装、启动、覆盖安装、卸载及数据保留检查，
文件哈希与验收边界见 [0.3.1 验收](docs/windows-031-validation.md)。
历史版本记录见 [preview2 验收](docs/windows-preview2-validation.md)。
源码 ZIP、BUILD.cmd 和 installer.iss 均不是可直接安装的软件。
目标 Windows 11 x64；云端自动检查不能代替真实科研通账号及 Zotero 安装的端到端验收。
当前未进行商业代码签名，不要为了安装而关闭 Windows 安全功能。

## 开发与构建

- `.github/workflows/windows.yml`：手动触发原生 Windows 构建、离线测试、安装/升级/卸载检查。
- `desktop/windows/`：界面、PyInstaller 打包、Inno Setup 图形安装向导。
- `scripts/`：共享引擎及离线回归测试。
- `zotero-extension/`：Zotero 本机连接器；安装扩展不会自动操作文库。
- [详细说明](desktop/windows/README.md)：配置、安全边界与实机验收清单。

GitHub Actions 仅手动运行，不自动重复构建；单次 Windows 作业最多30分钟。
工件保留14天。真实账号/API key无需也不得配置到 Actions secrets。
