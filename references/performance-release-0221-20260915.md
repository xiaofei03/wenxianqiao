# 文献桥 0.2.21（构建46）效率改进审计

日期：2026-09-15。基线：b5f3c31 / 0.2.20（构建45）。

## 范围与边界

实现跨检索进程API故障退避、合格PDF快速复核的临近时隙预留、HTML错误响应早停、
已发现候选的证据排序、CORE身份拒绝原因计数、复用PDF统计修正。
补充畸形候选URL隔离与停止后避免零超时空转。
不缩短科研通整体请求间隔、不扩大上传权限、不重发结果不明的POST、不改变PDF核验门槛。
没有实际站点上传、发帖、积分支出，也没有安装或中断用户当前运行版本。

## 验证

- 525项离线单元/回归测试通过，12.553秒，0失败、0错误。
- 最终构建自检：10次实际打包引擎启动、30个离屏界面场景全部通过。
- 本地引擎自检中位数0.430秒，仅用于启动/协议验证，不是实站全文检索速度。
- 合成PDF缓存到本地目的地的协议测试通过；没有真实Zotero库或账号数据写入。
- 日志测试凭据不泄漏检查通过。查看running/ui.png确认左下角v0.2.21 / 构建46。
- ZIP CRC、Info.plist、解压后deep/strict代码签名和引擎/UI哈希一致性通过。

## 可重复的离线对照（不是命中率预测）

运行：`_work/desktop-venv/bin/python3 desktop/performance_benchmark.py --baseline b5f3c31 --output _work/performance-0221-tests/benchmark.json`

| 固定夹具 | 基线 | 新版 |
|---|---:|---:|
| 47个任务每12秒到达、单渠道每次超时8秒：实际模拟请求数 | 47 | 6 |
| 同场景累计模拟socket占用秒数 | 376 | 48 |
| HTML冒充PDF：读取字节数 | 1,048,597 | 65,536 |
| 首次14.54秒后复用PDF：最终统计均值 | 错误的0秒 | 14.54秒 |

累计socket时间不是整轮墙钟时间：其他渠道并行、早返回、页面时延、论文样本及竞争情况均影响实站结果。
CORE新增诊断不代表已经修复数据缺失，也没有放宽DOI/题名匹配。安装后仍需同口径真实日志评估。

## 产物

- 最终构建：`_work/desktop-build/20260915-171039/文献桥.app`
- 安装ZIP：`/Users/xiaofei/Downloads/Wenxianqiao-0.2.21-macos-arm64.zip`
- ZIP大小：13,443,462字节。
- ZIP SHA256：`def9d9c2f0aa3f052523dc6baaf1a9ba93fbbf259d29645c302f8280d0c39842`
- 引擎 SHA256：`30b8abe1bff95e66274c170297dd075b33272c6ef850088100a134ddc3fd6112`
- UI SHA256：`7953c1de087997e631a888c58f42b92d980faafbcd14ac43f2b2bd8cb351afd0`
- 回归报告：`_work/performance-0221-tests/report.json`、`unittest.log`。
- 最终打包自检：`_work/performance-0221-final-smoke/report.json`。
- 最终解压验签副本：`_work/performance-0221-final-extracted/文献桥.app`。

唯一移动的是本次更早的测试ZIP：在列出路径、数量、大小、原因后，移动到
`_work/trash_pending_delete/performance-0221-preship/Wenxianqiao-0.2.21-initial-test.zip`，可恢复，未永久删除。
其他测试构建/过程材料仍在_work，未擅自清理。用户已安装0.2.20的进程和二进制哈希保持不变。
