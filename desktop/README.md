# 文献桥 for macOS

## 使用方法

### 页码与文章编号准确映射（0.2.10，连接器0.2.4）

传统page/page_range映射到Zotero页码；来源明确提供article-number时，存为
“其他”栏的 `Number: 113160`。本机Zotero9没有独立articleNumber字段，
“条文序号”实际是section，不能误用。Number对应CSL number；已用本机Zotero
自带引擎和APA/IEEE样式离线验证Article 113160 / Art. no. 113160。
不会把PDF页数当期刊页码，也不会按数字位数或DOI后缀猜测文章编号。
如果来源page与明确article-number完全相同，二者不重复写入；若同时有真实页码
范围和文章编号，分别保存。没有明确编号字段时仍保留来源页码，不擅自分类。

安装新版应用及连接器后，已完成上一版资料补全的任务会进行一次新版映射检查。
仅当新查Crossref明确给出文章编号、旧页码与其完全一致时，将旧值迁移到Number；
若有真实页码则补入，否则页码留空。保留Extra其他行和已有不同页码；Number声明
冲突或重复时保留并提示核对。写后回读DOI、分类、页码及Number，保存小型迁移回执，
不重建条目、不重下PDF、不改变任务状态或预算。旧连接器会提示升级。
该修复在登录及原有后台维护条件满足时进行；打包测试不修改当前文库。

### 资料完整性与默认AI连接（0.2.9）

收起侧栏按钮移到工作台标题旁，不再占用单独的工具栏。侧栏收起后仍可从标题旁菜单
切换工作台。文献任务增加“缺少PDF”筛选，包含已关闭/需处理但无附件的记录，数量
与“待全文”不相同。已关闭条目可手动重新核对原帖，不自动新发帖。

AI本机MCP默认开启，登录后恢复连接，用户手动关闭会记住偏好。仍需客户端先配置
本地MCP并指定Zotero分类；不自动连接ChatGPT网页，不开放公网、不自动启动应助。
请求仍受联系邮箱、登录、单篇/整批预算约束，不新增独立AI积分。

元数据保留卷、期、页码/文章编号、作者、日期、来源类型。包内Zotero连接器更新至
0.2.2，修复空作者数组兜底并识别工作论文/预印本。已有条目仅补空字段；旧通用类型
只在标题一致且期刊字段全空时更正，不覆盖已有非空书目信息或重建条目。
需要安装包内新版wenxianqiao-zotero.xpi；旧插件不能完成这些修复，任务会明确提示。
安装新版应用及连接器后，保持登录、邮箱配置和Zotero连接，后台每次只安排一个元数据
查询，按既有任务item key及分类补全；保留PDF验证时的元数据和预算，失败最长5分钟
后重试。不需要重新下载PDF。应用不擅自安装连接器，也不会重启Zotero。

### 文献任务状态筛选（0.2.8）

标题旁可选择全部、处理中、待全文、待采纳、已完成、需处理、已停止、已关闭。
数量按当前账号全部任务统计，每页最多100条，可翻页查看历史。切换筛选不会停止
后台跟踪、触发重试、重复发帖或导入。PDF已导入但网站尚未确认的任务显示“待采纳”，
不与完整结束的任务混淆。重新登录后仍按下方核验规则恢复本软件任务库中的跟踪与采纳，
不会扫描并自动采纳整个账号的历史求助。Zotero需打开并保持连接；需人工核对、已停止
的任务不会盲目重试确认。

### 登录恢复与原帖自动确认（0.2.7）

登录成功后立即安排核对本账号的待跟踪原帖，清除旧登录失败提示，不重发求助。
可重试故障按1、2、4、5分钟退避，最长5分钟；核查成功后重置连续失败次数。
正常无人应助时仍为前5分钟每3秒检查、之后每10分钟检查；网站操作串行执行。

核验PDF并导入指定Zotero分类后，程序重新验证真实托管附件、哈希与原帖文件编号，
再自动采纳该文件。只保存到本地、仅有元数据、文件无法对应或验证失败均不自动采纳。
升级后也会核查应用内已完成且有完整附件/原帖记录的历史任务，不扫描采纳整个网站历史。
用户可在“等待网站确认”条目点击停止跟踪，仅停止自动确认，不删除已导入PDF。
确认POST回执不明时只重查原帖，绝不盲目重发；额外网站提示需要人工核对。
页面回读同时确认该文件“已采纳”和原帖“已完结”，才显示“网站已确认”。
PDF导入与网站确认分别记录，确认失败不阻塞其他任务、不重复下载或创建Zotero条目。
确认成功后，原先因待采纳门槛受阻的已授权求助可继续，原预算及防重复回执保留。

### 共用求助设置与简化界面（0.2.5）

删除独立的“AI积分授权”及大弹窗。右上角保留本次运行的AI连接开关和复制MCP配置。
开启后，AI提交使用求助工作台当前的科研通开关、悬赏、单篇/整批上限、等待时间、
高速下载及最低悬赏自适应。修改表单同步到后台；无效编辑会关闭AI连接，防止沿用旧限额。
旧MCP客户端可传更低的预算，不能提高GUI限额或在GUI关闭科研通求助时开启收费求助。
上限按每次提交的批次计算，与手动提交一致，不是跨批次永久总预算或另一种积分。
已有任务保留提交时的预算、账本和去重规则；关闭连接不撤回已批准任务。

“允许按网站最低要求提高悬赏”默认开启，用户可关闭；仍只处理明确最低金额提醒，
不超单篇/整批累计上限，未知提示不自动提交。结果与日志只保留一个折叠开关。

### 本机保存账号与配置（0.2.4，优先于以下历史说明）

不再调用macOS钥匙串。勾选“记住登录”后，成功登录时保存账号、密码和会话；
勾选“记住配置”并应用，保存联系邮箱与可选API key。两个工作台共用配置。
重启先验证会话，明确失效后最多用保存密码登录一次。验证码、未知页面、网络错误
不触发循环重试；仍可能需要用户重新登录。恢复登录不自动开始应助上传。

保存目录为 `~/Library/Application Support/AbleSci Helper/Local Credentials/`，
目录权限0700，文件0600。凭据使用AES-GCM认证加密；device.key也保存在此目录。
**这只是本机便利存储，不防御同一用户权限的恶意程序、管理员或被复制的完整目录。**
目录标记为排除系统备份（第三方备份仍可能复制）。凭据不会被应用发送到代码仓库、
遥测或额外云端；正常登录/API请求仍会把必要凭据发往对应服务商。
不要分享这个目录。取消记住并应用/退出登录可清除相应本地保存文件，任务账本不受影响。

不自动读取、迁移或删除旧钥匙串条目。升级后需首次重新填写一次；旧钥匙串项目可由
用户自行在系统工具中管理。未勾选时仅在当前进程使用；错误信息和日志不包含凭据。

### 网站最低悬赏自适应（0.1.23）

求助新增默认关闭的“允许按网站最低要求提高悬赏”，仅本会话有效。
只识别code=2且明确最低积分提醒、point与提示金额一致的返回；不按出版社硬编码。
开启后最多提价一次并重新预检查，只有code=0才正式发帖。其他确认、重复、未知
提示不自动提交。调整金额及最多2分高速费用计入本篇累计上限，余额不足/超预算不发帖。
账本在发帖前按实际悬赏记录预留，回执不明不重发，不重置累计预算。
2026-09-10只读核查网站提交JS；DOI 10.1257/mic.20200309 预检查10分返回最低30分，
30分返回code=0。未调用正式发帖接口，无积分支出；端到端发帖仍为本地构造测试。
本版只发布安装ZIP，不停止或替换当前应用。

### 记住渠道配置（0.1.22）

免费渠道弹窗新增默认关闭的“记住配置”。勾选后保存邮箱及两个可选API key到本机
macOS钥匙串独立项目，不与登录会话混存，不写入明文配置或日志。只有偏好布尔值
进入UserDefaults。重启读取一次，两个后台各自在idle确认后应用，登录恢复先完成。
取消勾选并应用移除本应用保存的渠道配置；单纯取消弹窗不修改配置。
同一会话保留安全输入框中的密钥，重开配置不因空白字段意外清空原值。
钥匙串保存/移除失败明确提示并不发送新配置；读取失败打开配置弹窗，不自动开始任务。
API key仍可不填，邮箱必填；恢复配置不意味着恢复上传授权。钥匙串可能要求系统确认。

### 工作台隔离与余额刷新（0.1.21）

求助表单、状态、日志及停止操作独立于应助；勾选求助不会禁用输入或展示应助日志。
仅免费检索仍用独立进程并行。启用科研通求助时，命令进入容量1的交接队列，
应助在维护安全节点暂停，完成求助后恢复原队列、原截止时间及剩余上传额度。
整个求助（含免费查找与等待）暂时独占账号线程，并非网站请求级交错调度；
已在执行的全文子进程可有界收尾。当前上传不被抢占，交接可能延迟。
停止求助不停止应助；交接期间停止应助会禁止之后恢复，不中断正在执行的求助。
退出整个应用停止两者。此方案不表示网站已明确允许并行请求，站点限速不变。
现有积分成功读取完成后5秒再检查，失败退避60秒；网站线程忙时延后。
求助占用期间也会延后余额检查，因此不是实时推送或严格5秒刷新。
待审核积分原有间隔不变。无额外日志文件，界面日志仍有300条上限。

### 新帖快速队列与出版社统计（0.1.20）

程序首次发现后60秒仍未处理的新请求降为旧请求，重复列表扫描不重置年龄。
3路检索中旧请求最多占2路，给新请求保留容量；不抢占已在处理的新请求。
新队列优先明确PDF链接提示、样本支持的高获取率、平均较短检索时间和较新发现；
每5次保留一次最早旧请求处理机会，低成功率和未知来源不会被永久排除。
发帖时间未可靠解析，发现延迟明确为未知；记录发现后的排队、详情读取、检索、
上传各阶段，未上传记为未执行而不是零耗时。已在执行的站点请求仍不能被抢占。
出版社指标依据实际开始全文检索的结果，按DOI去重，最近2000条观察，120秒刷新。
分别记录PDF成功率和确认上传数，不把上传当采纳；跳过、非论文及许可未进入检索
不当作获取失败。名称来自网站publisher_hint，仅大小写/空白规范化，不猜测合并。
样本至少30且95% Wilson下界>=90%才标高把握，仅作调度信号，不是单篇成功保证。
低于10样本按未知权重；平均检索耗时用于同级排序。摘要每2分钟至多10个出版社。
统计表有2000条上限，不删除原始上传账本。当前为本地回归版，实站抢到率待验证。

### 多源检索与轻量证据（0.1.19）

应助子进程并行查询Crossref、DataCite、OpenAlex，按Crossref/DataCite注册元数据
优先于OpenAlex聚合记录选取；DOI必须匹配，题名/类型冲突保留提示，不按多数票拼接。
DataCite确认Dataset/Software等非论文类型时单独显示，不进入论文PDF检索。
普通缓存调用保留Crossref→DataCite→OpenAlex兜底；并行入口由应助子进程启用。
Unpaywall、OpenAlex、出版商页面元数据及新增Semantic Scholar同时发现全文地址；
已知出版商/Elsevier API地址同时开始下载。每篇最多2路下载、6个去重地址，
采用先完成核验的文件；已发出的请求有界收尾，不保证立即中断网络读取。
每轮最多3篇检索，其中最多1篇75秒慢查；其余25秒。仅已有分片进展或PDF地址
读取超时进入慢查一次，403/无候选不自动延长。慢查仍受用户总时长限制。
渠道摘要保留候选数、HTTP状态、失败类别及核验原因，不含URL、密钥、响应正文；
记录至小型覆盖文件与账本，既有日志轮转不变。短暂缓存仍按0.1.18上限清理。
本版仅本地构造数据与打包回归，真实渠道命中率、限流和全天稳定性未验证。

### 有界续传（0.1.18）

桌面应助将部分下载的私有目录暂存在本轮调度器中，下次处理同一请求复用分片。
至少冷却120秒，连续部分下载最多3次，达到上限后不再自动调度该请求。
只保留少量分片计数和尝试次数，不保存全文源事件列表。保留原有对象ETag、
分片哈希和最终PDF核验，不拼接不同版本的字节。
待续传缓存最多200MiB/20项，闲置30分钟过期；不含最多3路活动下载的临时空间。
完成、请求失效、正常结束或异常退出任务时清理本轮缓存；进程强杀/断电仍可能残留。
缓存不跨应用重启持久保留，重启后旧的部分下载记录只能重新尝试；不宣称跨重启续传。
采用固定25秒检索窗口，未实现按下载进度动态延长。上传回执核对仍只读、不重传。
这段说明优先于下方历史版本的“每篇结束立即清理所有分片”。

### 备注与失效请求（0.1.17）

普通礼貌、下载正文请求不再因存在备注就拦截；覆盖中英文致谢、需要全文、
求完整PDF、麻烦下载等组合。补充材料、指定版本、禁止应助分别标记；未能识别
的实质备注仍待核对，不把任意文字都解释为普通正文请求。
非求助中状态仅依据页面明确标签细分已关闭、已有应助；证据不足显示状态未细分。
信息缺失、自身求助也单独显示；旧记录不伪造事后原因。
处理前再次检查账本，失效条目从新旧队列移除；上传前复查也保存具体跳过原因。
原有终态账本去重仍保留，不能保证排除网络读取之后别人刚刚应助的竞争窗口。
CC BY-NC附加条件的测试确认：默认核查时保留条件提示；用户确认开启许可未核查
模式后跳过该许可分支，仍不把它记录为已获许可。PDF身份与完整性核验不变。
仅构造页面与本地回归测试，不代表真实成功率提升；此安装包不自动替换运行程序。

### 许可风险主动确认（0.1.16，替代0.1.15默认跳过）

左侧本轮任务增加“允许上传未核查许可文件”，默认关闭且不持久化。尝试勾选时
弹出风险说明，确认之前保持关闭；取消不启用，明确确认后仅本次应用会话生效。
任务运行期间不能更改；下次启动应助把实际开关状态发送给后台。关闭时恢复原许可
核查，开启时跳过许可查询，但不伪造许可证据。文献元数据与PDF身份核验不跳过。
确认只改变配置，不自动开始上传。原有次数、查重和文件完整性限制不变。

### 用户要求的许可未核查测试版（0.1.15）

本版GUI点击启动应助时显式发送unverified_sharing=true：跳过许可元数据、补充许可
查询及PDF许可匹配，直接查找全文。许可字段保持空，记录license_status=not_checked
及sharing_policy=user_requested_unverified，不把缺失证据写成许可已确认。
CLI与后台协议未传此参数时仍走原核验模式。UI明确显示测试模式，不自动运行任务。
PDF身份、完整性、大小、字节哈希、重复与未知上传隔离、预算及访问控制不变。
元数据查询失败仍无法核验文献身份，不能直接上传。此改动不提供任何分享授权，
也不证明站点会采纳文件。局部测试验证分支行为，不代表真实上传率或积分收益提升。
以本节为准，下方历史版本的“只上传已核实许可文件”不适用于该测试版GUI。

### 侧栏间距（0.1.14）

侧栏按品牌、账号、任务、工作台导航、设置分组；组内8–12点，组间16–32点。
不再在两个工作台按钮之间插入可伸缩空白，分隔线上下等距。仅更新布局，
账户、下载、上传和签到逻辑未改动。发布为独立安装ZIP，未经确认不替换运行版本。

### 图标与账户核查（0.1.13）

使用用户选定的C方案图标，窗口侧栏与应用图标一致。侧栏移除重复说明，必要信息
保留在悬停提示；退出登录与记住登录同排。无法确认待审核金额时隐藏待审核及预计
总额，不把未知当成零。实站应助列表只有文件状态，没有逐项奖励，暂不承诺这两项。

2026-09-10实站只读核查：签到后首页移除按钮，仅显示连续签到天数；积分明细存在
当天10:03:01的+10签到记录。首页状态不明确时新增最多5页积分明细核对，仅接受
当天、说明精确为签到、非负积分的记录；沿实际同站分页链接读取，不重复提交签到。
按钮消失或连续天数本身不作为成功证据。下方0.1.12文字保留为历史说明。

### 单窗口工作台（0.1.12）

应用显示名改为“文献桥”，账户区标题为“科研通账号”；内部bundle ID、可执行文件名
及数据目录沿用AbleSci Helper，保持历史记录与钥匙串身份兼容。

联系邮箱是GUI启动应助/求助的必填项，两个API key选填。配置发送给两个后台，
账户仅主后台持有，求助使用同一账号。配置暂不跨应用重启保存。
“记住登录”默认关闭；开启后仅将本应用HTTP会话保存到macOS钥匙串，不保存密码，
不读取浏览器cookie。启动后只验证保存会话，不自动启动上传。退出登录/取消勾选
移除钥匙串中的本应用会话。系统可能要求钥匙串访问许可；失败时需重新登录。
会话有效期由网站决定，不保证永久登录；当前版本尚未完成真实账号跨重启验证。

账号区显示现有积分、待审核积分和两者相加的预计总积分，悬停查看更新时间。
余额使用已观察到的point-has字段，每60秒最多读取一次；待审核扫描至少间隔5分钟，
分页每15秒最多一页，上限20页。所有账户请求串行，繁忙/休眠会延迟，不是实时推送。
待审核仅接收明确账户表格中的状态和奖励，去重且扫描完整才发布总额；不以本地
上传数推算余额。页面未识别/扫描不完整显示暂未获取或保留旧值并标注更新失败。
待审核解析目前只通过构造页面测试，真实账号表格结构尚未核实，可能暂未获取；
不得将这项能力描述为实站验证完成。待审核和预计总额不是网站保证到账的奖励。

左侧新增“应助工作台”，与“求助工作台”切换同一窗口右侧内容，不再打开第二窗口。
可使用Command+1/2切换；当前工作台有选中标记。侧栏始终保留账号、签到、任务上限、
启动/停止与渠道配置，剩余高度分配到各组及导航按钮间，不再集中于左下方。
切换不启动、停止或重建后台进程；DOI、路径、预算、处理记录及日志保留。
侧栏“外观”可选跟随系统、浅色、深色；偏好保存在本机，重开应用继续使用。
求助内容较长时仅右侧滚动。关闭主窗口仍安全停止两个后台。
下文“独立下载窗口”是旧版界面描述，独立后台与会话/预算规则不变。

### 持续补位（0.1.11，替代固定批次）

默认3路全文检索，完成一篇即从4新:1旧队列补入下一篇，不等其他检索任务结束。
补位在已完成文件的上传前执行，因此可与单路上传重叠。科研通页面读取、
上传与账户会话仍由唯一线程串行访问，至少3秒间隔；网站请求阻塞期间无法即时补位。
队列为空、同DOI正在处理、限额/时长耗尽或停止时不强行填满3路。
签到与旧帖扫描/核对也在持续流水线中按期检查，不必等整轮结束。
每篇临时目录在处理后清理；同时最多3个待处理检索结果加1个正在处理的结果，
不会把已完成任务的清理回调积攒到整轮结束。异常时先停止并回收子进程再清理。
原有日志/队列/缓存限额、PDF核验、上传隔离和累计次数限制保持不变。
3路包含各全文源内部请求，不能解释为全程序只有3条HTTP连接；API限流仍可能发生。
本地受控计时仅比较流水线调度，不代表真实网站上传吞吐量。

### 轻量调度（0.1.10）

新帖队列最多200条，旧帖最多100条；按4新:1旧分配处理机会，另一队列为空时补位。
最新列表最短30秒检查一次，等待PDF子进程期间也检查，而非等整个批次结束。
所有网站会话访问仍由同一线程串行、至少3秒间隔，不在上传中途抢占网络写入。
因此不是独立高频抢帖线程，也不能保证固定30秒刷新；站点读取/上传可能造成延迟。
每120秒最多沿网站实际公布的“下一页”检查一页旧帖，单轮游标最多到第50页，
没有下一页链接则不猜URL；游标在本轮保留，重启重新开始。保存的可恢复任务也进入旧队列。
同DOI失败结果在内存复用：网络/超时5分钟，未找到PDF6小时，最多512条。
已处理请求仍使用账本冷却/隔离规则；不会缓存“允许上传”的结论或放宽核验。

每批应助使用私有临时目录，子进程退出后正常结束、失败或安全停止都会清理其中
PDF、分片和元数据。确认上传的PDF仍立即清理；其余最迟批次结束清理，批次最多2篇。
批次从6篇缩至2篇，保持两路查找并发，让新任务更快进入下一批，也降低临时磁盘峰值。
不清理用户指定下载目录、历史缓存、账本或其他程序的文件；硬退出/断电可能留下
孤立临时目录，需另行列清单清理，不能宣称任何情况下零残留。
牺牲跨批PDF/元数据磁盘缓存以减小占用。日志沿用2MiB当前+2MiB轮转段，UI最多300条。
队列及失败缓存有硬上限；新写入账本不再重复保存完整出版商元数据/查找日志，
同状态的重复核对不再增加事件。必要的请求身份和上传尝试记录仍随使用缓慢增长，
不能删除它们来规避查重或次数预算，因此总磁盘占用不是严格恒定。

以上为本地模拟与打包测试，未进行本版真实上传或24小时持续运行测试。

### 侧栏简化（0.1.9）

侧栏不再滚动；移除“允许本轮自动上传”和“打开数据与日志文件夹”。
点击“启动应助”即授权本轮在填写的时长、次数内上传，登录或打开应用不会启动应助。
后台 CLI 仍支持仅核验；此版本 GUI 的启动按钮不再提供仅核验模式。
下文旧版本的勾选上传说明仅描述历史行为，以本节为准。

### 求助工作台（0.1.8）

左侧“求助工作台…”输入单篇 DOI 和目标文件夹。默认不启用科研通求助，仍可不登录
直接检索免费/已授权全文。勾选后使用主窗口已登录账号，免费检索未取得文件时，
检查自己的历史求助、执行网站预检查、发布普通期刊正文求助、每15秒检查应助。
发现唯一附件后申请下载令牌，流式下载并核验 PDF，成功才原子保存到指定路径。
文件名来自 DOI，不使用站点附件名，不覆盖用户文件，不导入 Zotero。

默认悬赏10、单篇累计上限50、等待5分钟，均可手动填写；高速默认开启，最多2积分
计入上限。点击开始是本篇授权，不是日常自动发帖授权。网站最低价高于填写悬赏时
需要用户修改或处理确认，不自动加价。高速按最多2分保守预留；即使账号享受免费
高速也不把预留显示为“实际扣分”。同一文件已预留费用不会因正常重试再次累计。
当前页面说明 >=500积分可免高速费用，批量求助需1000以上；本功能为逐篇求助，
不以积分余额推断能绕过网站限制，实际仍由网站预检查决定。

等待超时/关闭窗口只停止本地工作，不撤帖、不退款；重新输入同一DOI并开启求助
会检查原帖，不重新发布。当前一次一篇，不是永久后台监控。原帖存在时优先恢复它，
不会重新耗时检索免费源。网络/发帖回执未知、扣分未知、登录失效、多个附件、文件
身份不一致等需要复核。不会自动采纳、驳回或处理其他旧求助。

求助与应助共用一个内存会话，由同一工作线程串行执行。应助运行时可以使用免费
独立下载窗口，但启用科研通求助必须等应助结束或手动安全停止。密码/cookie不跨
进程导出，不需要浏览器标签页、AI或第二次登录。既有会话签到在本次下载结束后
恢复调度。文件接收另有15分钟上限/25秒单次网络超时，不占5分钟应助等待窗口。
私人临时PDF在正常结束后清理，仅保留指定目录成品和账户下极小的求助/预算SQLite。
硬退出可能留下临时目录，不宣称崩溃后零残留。

0.1.8 当前为实现与本地测试版：站点表单/脚本协议已只读核对，但未进行真实账号
新发帖、付费令牌、下载到本地的完整联调；需针对用户确实需要的论文另行授权测试。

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

这是 Apple Silicon Mac 0.1.8 测试版（最低 macOS 14，本次实测 macOS 26）。自动重试只用于部分临时读取故障；验证码、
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
# 0.1.24 Zotero destination

The request workbench now chooses one output: local directory OR Zotero. It probes
the running local Zotero API/Connector, shows its version, locates the app through
Launch Services, and lists personal-library collections with hierarchical names.
No API key, AI, browser tab, external plugin, database write or profile edit is needed.
Zotero must be open with its local API enabled. Group libraries are not yet supported.

Before lookup/paid requesting, revalidate the selected connector ID and API key.
New items are saved through an owned connector session, moved to the chosen
collection, then given the already-verified PDF via the binary attachment endpoint.
Verify actual collection membership, managed link mode, local attachment existence,
PDF identity/readability and exact SHA-256 before clearing app-owned staging files.
Existing matching records with a valid managed attachment in the selected collection
are reused. Existing records missing attachments or outside that collection require
manual completion rather than duplicate creation. This is an explicit connector limit.

Ambiguous writes are never blindly repeated. Failed imports retain a private PDF and
tiny receipt, expose a recovery-folder button, and reuse the file on retry. New recovery
transactions stop once retained files exceed 256 MiB; completed staging is cleaned.
This threshold is an admission gate, not a hard byte quota. User downloads and Zotero
managed files are never cleanup targets. Settings are per-session; no auto-import on launch.
# 0.2.0 待安装测试版：持久任务、批量补缺与本地 MCP

本节优先于后面的旧版本说明。本版只生成独立安装包，不自动替换运行中的旧版本。

## 求助任务

- 每次输入 1–30 个 DOI（软件队列上限，并非网站原生批量发帖上限），重复 DOI 自动合并；同账号、同 DOI 的任务复用，不自动改目标。
- 科研通补缺默认勾选，仍先检索免费来源；免费检索最多两路并行。仅对缺失全文发帖。
- 单篇和整批预算独立，未知回执仍保守占用预算。批量付费提交需要实时余额严格 >1000；
  每篇新发帖再次核查门槛。不是原生网站批量接口，而是自动排队逐篇提交，遵守站点节奏。
- 前 5 分钟目标每 3 秒检查（可调整首次等待分钟）；从上次请求完成后计时，不重叠，限流和网络错误继续退避；之后每 10 分钟检查。网站操作与应助
  在同一账号的安全节点串行，等待本身不占住应助。网络耗时/安全交接可能延迟检查。
- 选择 Zotero 时，等待到期把核实元数据导入所选分类，后补 PDF 挂回同一条目。
  登录、目标或元数据无法核实时明确报错，不捏造条目、不自动换文库。
- 待完成任务、原帖编号、预算、Zotero library/collection/item 身份写入轻量 SQLite；
  重启后有登录/渠道配置时恢复，分批检查。应用关闭、睡眠或断网时不能继续本机轮询。
- 明确关闭的求助停止跟踪；回执未知需要核对，不自动重发或再次付费。可手动“重新核对”，
  但不会重置预算/原帖回执。取消只停止本地跟踪，不撤帖、退款或删除 Zotero 条目。
- 只显示最近/活动 100 条；最多 1000 活动任务、10000 条身份记录，不能无限增长。
  完成后核验托管附件和字节哈希再清理本任务临时文件；导入失败保留恢复文件。
  256 MiB 是新下载准入门槛，并非硬字节配额（已有并行下载仍可能暂时超出）。

## Zotero 连接器（新增依赖）

跨重启补附件不能依赖临时 Connector 会话。因此新增小型文献桥 Zotero 扩展，
安装文件随应用打包。点击“显示 Zotero 连接器安装文件”，在 Zotero 插件管理中
从文件安装 `wenxianqiao-zotero.xpi`，再刷新分类。**当前版本开发不会安装或更改
用户正在运行的 Zotero。** 扩展针对 Zotero 7–9 API 编写，实机兼容性需安装后验证。

仅个人文库，基于 DOI 查重并保存 item key，给既有缺附件条目补 PDF；禁止写入
Zotero 数据库文件。通过本机端口、0600 配对 token 和严格操作白名单通信，拒绝
浏览器 Origin。附件只允许来自应用私有 library-staging，检查路径/哈希，不提供
远程下载、任意 JS 执行或删除接口。不同 Zotero 数据目录不自动复用旧任务绑定。

## AI 连接

应用“AI 连接（MCP）”默认关闭，只能在 GUI 中开启并设置本次运行的积分授权，
0 分仅允许免费渠道。付费任务按整批预算保守预占 AI 授权；重试不会自动释放额度。
退出/换账号撤销新任务授权，已经批准的持久任务仍按原预算恢复。

仅本机 Unix socket，权限 0600，不开放 TCP、公网、账号/密码或任意命令执行。
工具：status、list_collections、submit_dois、list_tasks、cancel_task。
复制按钮提供常见客户端 JSON 配置；Codex 可在 MCP 配置中指定：

```toml
[mcp_servers.wenxianqiao]
command = "/Users/xiaofei/Applications/文献桥.app/Contents/Resources/engine/helper-engine"
args = ["mcp"]
```

路径须对应安装后的新版。应用保持运行并开启 AI 连接，选择分类以 key 为准。
MCP 返回任务 ID 不代表 PDF 已导入，应调用 list_tasks 核对状态。
**ChatGPT 网页端的公网/OAuth或安全隧道部署不在此包中自动配置**，需另行接入与授权；
不能把本地 MCP 自检称作 ChatGPT 实际联通测试。

本版验证区分 Python 本地回归、模拟站点批量/恢复、Zotero JS 契约测试、打包引擎/UI
测试与真实平台联调。未进行真实发帖、扣积分、安装 Zotero 扩展或向用户文库写入。
