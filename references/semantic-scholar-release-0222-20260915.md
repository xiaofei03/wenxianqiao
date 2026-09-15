# Semantic Scholar 密钥接入审计 — 0.2.22 / 构建47

日期：2026-09-15。基线：c11ce52（0.2.21效率优化）。

## 官方调用依据

- https://api.semanticscholar.org/api-docs/graph
- https://api.semanticscholar.org/graph/v1/swagger.json
- https://webflow.semanticscholar.org/product/api/tutorial

使用官方HTTPS Graph API的DOI查询与x-api-key头；升级原匿名渠道而非重复添加。
用户邮件授权所有端点合计1请求/秒，应用留出余量采用同一密钥至少2秒、1在途请求。
密钥仅存本机现有加密providers配置，逐字段合并，读回验证旧字段未改；未传给当前进程。
截图OCR仅在内存传递给指定官方认证请求，不写入测试报告、源码或安装包。

## 真实只读样本测试

第一轮按1.3秒起始间隔依次测试以下6个DOI：
10.1371/journal.pone.0312438、10.3390/jcm13051406、10.1371/journal.pone.0196286、
10.33225/jbse/21.20.407、10.1115/1.4050920、10.1257/mic.20200309。

- 6次带密钥GET均200，0.806–1.030秒，中位数0.973秒。
- 5条有openAccessPdf URL，但2条只是doi.org落地页，不能算已取得PDF。
- 1次匿名对照也200（1.064秒），不足以证明密钥带来显著加速。
- 第二轮实际引擎的3次GET为200、200、429；429后立即停止API请求，无连续重试。
  这也是最终配置扩大到2秒间隔并保留共享冷却的原因，最终2秒配置未做实网压力测试。
- MDPI候选PDF返回403，没有绕过访问限制。
- PLOS .0196286实际下载759,289字节，1.992秒；15页。
  独立Crossref元数据补齐第一作者后，DOI、题名、第一作者和可读性核验为verified。
  SHA256：c9ad85d57adf183c686589fcdf76305eeb907d86cfdbd4c3092c99dd7a2a32d5。
  这是自动身份/可读性核验，不是逐页人工完整性认证，也不替代再分发许可。

样本只有6个不同DOI，不能据此预测整体命中率，也不能宣称不会再有429。
实际网站上传、求助发帖、Zotero库写入、积分支出均为0。
原始公开结果与隔离探针位于_work/s2-evaluation，凭据不在报告中。

## 回归及产物

- 537项Python回归测试通过，12.223秒，0失败/错误。
- 10次打包引擎与30个离屏UI场景全部通过；配置保存/恢复/工作台同步兼容性通过。
- 本地引擎自检中位数0.429秒，不代表实站检索速度；日志测试凭据检查通过。
- 配置视图视觉检查：第五个输入框和保存按钮完整可见，无裁切。
- Windows安装器源契约10项测试通过；配置字段代码已同步。此环境无PySide6，
  未执行Windows UI测试或构建Windows EXE，不把macOS测试当作Windows验收。
- ZIP CRC、Info.plist版本、解压后deep/strict签名、UI与引擎哈希一致性通过。
- 安装包：/Users/xiaofei/Downloads/Wenxianqiao-0.2.22-macos-arm64.zip
- 大小：13,450,403字节。
- ZIP SHA256：2b17a7e7fba2705fc6200f5be74448143f2b17bd40310683be8622b158a4b919。
- 构建：_work/desktop-build/20260915-173029/文献桥.app。
- 验收：_work/s2-0222-smoke/report.json；_work/s2-evaluation/test-report.json。

保留原0.2.20运行进程，未安装、停止或重启。未删除旧安装包或过程文件。
API访问凭据不包含在包内；上游候选仍执行既有身份/许可/上传前复核。
