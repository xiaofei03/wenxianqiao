# 构建55：侧栏、统一书桥图标与上传成功动效

日期：2026-10-02。状态：**本机开发候选；不是完整双原生验收或正式发布**。

## 用户要求与实现

- 浅色侧栏采用浅暖米色、深色文字；深色保留深棕。功能组分配剩余高度，
  最小客户区1024×760不要求滚动侧栏，较高窗口不再留下整块底部空白。
- 共用 `desktop/assets/BookBridgeWarm.png`：原张开书页形成桥拱的形状保留，
  改为暖橙/象牙白。Mac侧栏和ICNS、Windows侧栏和ICO使用同一个母本。
- 当前网站回读只能确认上传归属，不能可靠地实时确认采纳。按用户允许的
  备选方案，删除应助表格“采纳”列；不删除账本、累计上传或个人求助采纳流程。
- 每个新确认上传触发一次暖色纸屑：18片、900毫秒、局部280×120、30fps。
  无声音、闪光、全屏遮罩；透传点击。只影响绘制，不发请求或引擎命令。
  历史快照、重复回执、单纯PDF核验、个人下载与未确认上传不触发。
  被跟踪的待确认上传在回读确认后补一次。系统减少动效时不触发，不事后补播。
- 双端参数来源相同；原生SwiftUI/Qt实现，参考
  [canvas-confetti](https://github.com/catdad/canvas-confetti)，未嵌入网页或该库代码。

## 已执行的本机检查

- Mac arm64 实际冻结应用：43个合成界面场景全通过；包含浅/深色、紧凑/高窗口、
  侧栏几何与成功反馈截图。10轮隔离引擎检查全通过；真实上传次数0。
- Qt源码界面/安装器相关检查：72项全通过；运行于Mac，不冒充Windows原生测试。
- 产品共同契约：8项全通过；发布规则校验器：43项全通过。
- `--check-policy`通过，只证明规则有效，不等于验收门禁通过。
- Mac包代码签名验证通过（本机ad-hoc签名，非Apple公证）。冻结引擎TLS探针：
  系统CA128张，证书校验和域名校验均开启。
- Mac浅/深色截图与Qt浅/深色截图人工查看；小范围撒花可见，不遮挡论文行。
  登录态侧栏的原生控件排布仍有旧差异，不能声称两端UI完全一致。

本轮证据目录（仓库根相对路径）：

- `_work/sidebar-confetti55-mac-smoke/report.json`
- `_work/sidebar-confetti55-mac-smoke/theme-celebration-light/ui.png`
- `_work/sidebar-confetti55-mac-smoke/theme-celebration-dark/ui.png`
- `_work/sidebar-confetti55-qt-all.log`
- `_work/confetti55-qt-preview/layout-report.json`
- `_work/confetti55-qt-preview/celebration-light.png`
- `_work/sidebar-confetti55-policy-tests.log`

## 交付边界

产品0.4.0 / 引擎0.2.29 / 构建55；基于 `2c241dc` 上的未提交工作区构建，
包中 `build_identity.json` 明确记录 `source_dirty=true`，不伪装成干净发布产物。
Mac候选：`_work/desktop-build/20261002-195649/文献桥.app`。

交付压缩包：
`/Users/xiaofei/Documents/Codex/projects/文献桥/outputs/build55/Wenxianqiao-0.4.0-build55-macOS-arm64-candidate.zip`

大小14,720,210字节；SHA-256：
`5c95c51bf367f9087be0fd2f72671ac273684dc3f2807ff003dc00b759667964`。

没有推送GitHub、生成本轮Windows EXE、发布Release、安装替换、停止现有程序、
删除安装包、访问真实账号、花费积分、写入Zotero或改动论文文件。
当前安装仍为构建54。Windows原生产物及其截图未测；完整双平台门禁仍阻断。
长运行与Zotero验收依用户要求暂缓。G04/G07不得仅凭上述本机测试关闭。
