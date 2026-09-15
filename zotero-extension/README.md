# 文献桥本地连接器

0.2.4：元数据接口schema3；文章编号以Extra Number存储，绝不写入section。
页码只保存来源真实页码；相同page/article-number不重复写入。修复只迁移Crossref
明确编号且旧页码完全一致的情况，保留其他字段、Extra原文及不同页码。Number冲突
拒绝写入；返回页码迁移回执供客户端回读确认。详情见desktop/README.md的0.2.10。

0.2.3：添加紫色书桥与连接环图标（48/96/256px），保持0.2.2元数据修复接口不变。
图标由内置图像生成工具制作；构建器检查路径并包含manifest声明的PNG，防止漏包。

连接器随文献桥安装包手动更新，目前没有在线自动更新服务。
Zotero 9 安装器强制要求 `applications.zotero.update_url` 非空。
因此暂用保留的 `.invalid` 域声明禁用远程更新，**不是可用的更新服务**；
不会把更新请求发送给第三方实际站点。不要改成没有控制权的真实域名。
发布可信的 HTTPS 更新服务后，再替换声明并测试更新签名和版本链。

构建入口 `desktop/build_extension.py` 在生成 XPI 前检查 Zotero 必需字段。
安装成功后仍须对真实 Zotero 执行 probe/查重/附件入库测试；mock 通过不等于可安装。
