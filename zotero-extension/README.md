# 文献桥本地连接器

连接器随文献桥安装包手动更新，目前没有在线自动更新服务。
Zotero 9 安装器强制要求 `applications.zotero.update_url` 非空。
因此暂用保留的 `.invalid` 域声明禁用远程更新，**不是可用的更新服务**；
不会把更新请求发送给第三方实际站点。不要改成没有控制权的真实域名。
发布可信的 HTTPS 更新服务后，再替换声明并测试更新签名和版本链。

构建入口 `desktop/build_extension.py` 在生成 XPI 前检查 Zotero 必需字段。
安装成功后仍须对真实 Zotero 执行 probe/查重/附件入库测试；mock 通过不等于可安装。
