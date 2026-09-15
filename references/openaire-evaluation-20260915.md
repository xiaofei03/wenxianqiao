# OpenAIRE 渠道可行性测试（2026-09-15）

## 结论

有仓储发现价值，但本轮尚不足以支持加入默认快速检索链。
建议作为候补渠道继续验证：服务凭据认证已在用户补充复制文本后通过，再修复下述DOI标点误判，
以真实失败样本测量“额外通过核验的PDF数量”，而不是比较返回链接数量。
本次只做评估；OpenAIRE未加入正式程序，未保存其Client Secret或令牌。

## 官方文档核对

- 入口：https://graph.openaire.eu/docs/apis/home/
- 调用与认证：https://graph.openaire.eu/docs/apis/authentication/
- 额度与署名：https://graph.openaire.eu/docs/apis/terms/
- 检索：https://graph.openaire.eu/docs/apis/graph-api/research-products/
- DOI过滤：https://graph.openaire.eu/docs/apis/graph-api/research-products/filtering/
- 数据模型：https://graph.openaire.eu/docs/data-model/entities/research-product/

Graph API返回研究成果元数据和instances中的urls，而非统一代理下载PDF。
服务认证为向https://aai.openaire.eu/oidc/token POST grant_type=client_credentials，
以Client Secret Basic取得令牌，再用Bearer访问https://api.openaire.eu/graph/。
官方给出的额度是认证请求最多7200次/小时，匿名最多60次/小时；
小时额度不能当作允许瞬间突发，集成时仍需要全局限速及Retry-After冷却。
Graph记录采用需署名OpenAIRE的CC-BY许可；不能把记录许可当作所链接PDF的再分发许可。

## 首次截图认证结果与边界

从用户截图在内存识别凭据，按官方Basic方式尝试一次令牌请求，返回401。
未连续重试，未试猜测变体，未将秘密放在URL、源码或报告中。
长Secret的截图识别误差与服务凭据/生效状态尚无法区分，已请用户提供准确复制文本。
本节为首次测试历史；认证已在下面的补测中通过。下方“同组及扩展样本”表仍为匿名查询，
不能以其预测带令牌性能。

## 用户提供复制文本后的认证补测

用户补充Client Secret后，通过关闭终端回显的标准输入注入进程内存；
将消息中的Markdown转义下划线按实际下划线处理，不保留反斜杠。
没有将秘密写入源码、配置或报告，也没有重复猜测凭据。

- 官方Basic令牌请求成功：HTTP200，2.214秒，expires_in=3599秒。
- 同组10个DOI带Bearer令牌查询：10次HTTP200，0次429；请求起始间隔至少2秒。
- 9篇精确DOI记录、6篇带OPEN实例链接，与匿名测试相同。
- 保留的公开候选URL集合逐篇比较完全相同，因此未重复下载此前已经测过的地址。
- 单次查询1.254–5.176秒，中位数2.157秒；上一轮匿名中位数1.463秒。
  两轮不是随机交错的受控实验，网络与服务端负载不同，不能推断认证导致变慢或变快。
- 这证明服务凭据及令牌查询可用，不代表7200次/小时额度已做压力验证。
- 没有新增PDF收益证据；仍建议候补定位，不前置到默认快速通道。

补测结果：_work/openaire-evaluation/authenticated-report.json、authenticated-public-records.json。
访问令牌与Client Secret仅在测试进程内存使用，进程已退出；未加入正式配置或安装包。

## 同组及扩展样本

采用pid精确查询，每次pageSize=3、请求起始间隔至少2秒，共10次匿名GET。
10次HTTP200，9篇返回DOI精确匹配记录，6篇含OPEN实例的链接。
单次1.195–4.344秒，中位数1.463秒。没有429；样本太小，不能推断长期稳定性。

| DOI | 精确记录 | OPEN实例链接（非PDF成功数） |
|---|---:|---:|
| 10.1371/journal.pone.0312438 | 1 | 8 |
| 10.3390/jcm13051406 | 1 | 3 |
| 10.1371/journal.pone.0196286 | 1 | 5 |
| 10.33225/jbse/21.20.407 | 1 | 2 |
| 10.1115/1.4050920 | 1 | 0 |
| 10.1257/mic.20200309 | 1 | 5 |
| 10.3386/w34608 | 1 | 0 |
| 10.1257/jep.20261506 | 0 | 0 |
| 10.48550/arXiv.2504.15440 | 1 | 1 |
| 10.2139/ssrn.6581819 | 1 | 0 |

公开结果保存时过滤了带查询参数/用户信息的URL，因此表中不是全部原始URL数量。
存在重复URL、doi.org落地页、重复doi.org前缀及仅摘要/目录页面。
应先按实例访问权限、版本、URL类型筛选，不能仅凭成果级bestAccessRight确认每个链接可下载。

## 文件实测

1. .0312438：OpenAIRE额外找到eScholarship直接PDF地址，但GET返回403，1.043秒。
2. jbse/21.20.407：额外找到OAJI PDF。优先HTTPS同址GET返回502，2.570秒；
   另对API所列原始HTTP地址做一次对照，仍为服务端错误，2.321秒。无无限重试。
3. mic.20200309：HAL下载成功，794,307字节，48页，2.916秒。
   HAL也在此前Semantic Scholar结果中，因此不是本轮证实的独有新增来源。
   SHA256：04accf2539d522a49ddf63c7f0344a2c6098949c187185a7dae076b2c9c5b4b8。

HAL文件通过可读性、题名及第一作者匹配，但现有校验器误报opening_doi_conflicts：
封面原文为⟨10.1257/mic.20200309⟩，正则提取结果保留了尾部U+27E9闭合尖括号。
隔离检查确认去掉该排版分隔符后与目标DOI完全相同；这是本地解析问题，不能归咎于API。
本次没有改动正式校验器或将needs_review改写为verified，故当前自动验收仍是0份。
文件封面关联正式期刊DOI，正文日期为January 22, 2022；不能只凭同DOI声称它就是
出版商正式排版版。作者稿/正式版与再分发许可仍需分别核验。

## 接入建议

- 认证成功后按expires_in缓存令牌、提前续期，跨进程单飞更新，不为每篇重新换令牌。
- 同一服务共享请求额度与短时冷却；401提示修复凭据，429让出执行机会。
- 优先利用额外仓储PDF/PMCID线索，排除已经尝试过的同一文件与重复落地页。
- 设有界候补时间，先让出版商直链等快速渠道执行，不串行增加每篇等待。
- 单独修复DOI排版分隔符识别并保留真实DOI冲突拒绝测试，不降低身份核验门槛。
- 安装前以失败任务集合做更多对照；本轮没有证明额外的合格全文收益。

## 可追溯材料与系统状态

探针及结果：_work/openaire-evaluation/{probe.py,report.json,public-records.json,
pdf_probe.py,pdf-report.json,http-control-report.json}。凭据只在进程内存中使用。
本轮无科研通发帖、上传、积分支出、Zotero写入或运行中软件配置变更。
现有0.2.20进程及应用二进制保持不变。
之前请求的Semantic Scholar集成已在49e7ce0完成，0.2.22安装包已通过验收；
本次OpenAIRE测试没有改动该安装包。
