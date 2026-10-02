# 首次对齐差异台账

检查日期：2026-10-02。状态：**阻断首次“双平台一致版”发布**。
这是源码审阅结果，不是两端实机验收报告。本次只建立规则，不修改运行行为。

| ID | 源码证据 | 当前差异 | 关闭条件 |
|---|---|---|---|
| G01 | `desktop/HelperApp.swift` 的 autoCheckin；`desktop/windows/app.py` 的 login / restore | Mac 默认开启并提供签到操作；Windows 登录发送 auto_checkin=False | 共同规格明确同一个默认值、界面开关与调度；两端测试实际命令 |
| G02 | Swift 的 batchCap；Qt 的 batch_cap | 默认整批预算分别为200、500 | 明确共同默认值；新装一致；升级保留用户原预算，绝不静默提高 |
| G03 | Swift .frame(minWidth/minHeight)；Qt setMinimumSize | 最小客户区分别880×660、860×620 | 同一最小尺寸与断点；两端原生缩放验收全部功能可达 |
| G04 | `PRODUCT.md` 的 Windows-only 品牌/动效约定；`desktop/windows/theme.py` | Windows 暖色主题、图标和动效没有同步到 Mac 的共同规范 | 冻结共同设计 token、图标母本、应用内布局和动效；双方截图审阅 |
| G05 | `desktop/build.py` 的 Info.plist；Windows app.py/build.py 常量 | Mac产品版本0.2.26，Windows产品版本0.3.4，Windows另标引擎0.2.27 | 下一次同步版确定新共同产品/引擎/协议版本，并从最终包中回读 |
| G06 | 交付仓库 windows.yml、windows-render-check.yml | 已有Windows原生检查，但没有覆盖双方同一源码/规格的完整同步发布门禁 | 接入双端证据聚合与发布依赖，验证失败确实阻止发布 |
| G07 | 既有自检和历史QA记录 | 历史检查不能证明当前两个最终安装包在同一规格下完全对齐 | 为新候选重新采集全部证据；不能复制旧 pass |

共同默认值与设计值未在本次擅自选择。第一次同步更新先确定共同规格，再关闭上表。
不能通过删除行来关闭问题：在相应行补充实现 commit、两端用例、证据路径和结论，
在发布报告 cross_platform_review 中逐项回指；原记录由 Git 保留。

后续发现新增功能遗漏、漏译或布局差异，加入同一台账。功能/UI差异不是原生系统例外。
