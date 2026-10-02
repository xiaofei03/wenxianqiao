# 规则来源与取舍

2026-10-02 阅读以下开源技能正文及相关参考文件。仓库均标注 MIT；
本地规则为面向文献桥重新编写，不复制上游示例作为未经验证的执行脚本。
下面记录的是此次查阅时的仓库 HEAD；后续采用更新须重新审阅，不能远程自动执行。

| 来源 | 查阅位置 | 借鉴 / 不采用 |
|---|---|---|
| Cristhianzl/claude-skills-czl | [ensuring-cross-platform](https://github.com/Cristhianzl/claude-skills-czl/tree/15ff81ba3576100c9e9f7c1157b7cb9d8184f4df/configs/agnostic/skills/ensuring-cross-platform) | 采用路径/编码/子进程适配、原生多系统测试；不自动扩展Linux、Docker或未承诺架构 |
| sickn33/agentic-awesome-skills | [multi-platform-apps-multi-platform](https://github.com/sickn33/agentic-awesome-skills/tree/360097fe063a4133b5dbe3a62d175f5d71f6b488/skills/multi-platform-apps-multi-platform) | 采用共同规格、设计系统、功能对照；不采用“<5%功能差异”或强制代码复用比例，不假设示例子代理存在 |
| 同上 | [github-actions-templates](https://github.com/sickn33/agentic-awesome-skills/tree/360097fe063a4133b5dbe3a62d175f5d71f6b488/skills/github-actions-templates) | 采用测试/发布隔离、同commit产物、最低权限与失败拦截；不照搬Node模板，不认为写了YAML就已配置分支保护 |
| com55/pyside6-mcp | [pyside6-mcp](https://github.com/com55/pyside6-mcp/tree/6d3a4f25e1f98378204f1340f477f9dda8c89dfe/skills/pyside6-mcp) | 采用“截图+控件树+动作后核对”；工具可选、仅隔离开发环境；不把桥注入正式包，不把源码运行等同EXE验收 |

已读相关参考：ensuring-cross-platform 的 patterns、platform-specific-code、learnings/README；
github-actions-templates 的 implementation-playbook 和 common-workflows；
multi-platform 的 implementation-playbook；pyside6-mcp 的完整技能与 README（作者仅声明Windows已测）。

本地编写遵循 skill-creator 的项目定向触发、资源单一来源和实际脚本验证原则。
本次未安装上述第三方 skill/MCP，也未执行其中安装或调试注入指令。
