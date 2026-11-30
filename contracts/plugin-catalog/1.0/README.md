# 插件目录 1.0：HTTP tarball 元数据

HTTP 下载复用 npm 包身份，不使用独立的 `download` 对象：

```json
{
  "id": "dsh-store-pricing",
  "name": "dsh-store-pricing",
  "displayName": "调价助手",
  "summary": "调价助手",
  "latestVersion": "0.1.0",
  "package": {
    "registry": "npm",
    "name": "dsh-store-pricing",
    "tarballUrl": "https://rental-machine.oss-cn-beijing.aliyuncs.com/yunres/dsh-store-pricing-0.1.0.tgz"
  }
}
```

- `package.registry` 固定为 `npm`，`package.name` 必填；可选 `package.tarballUrl` 指定 HTTP/HTTPS 文件下载地址。不填时沿用原 npm 包身份。
- 地址长度不超过 4096，必须是完整 HTTP 或 HTTPS 地址，不接受凭据、片段、空白、反斜杠和非法端口。允许查询参数及非默认端口。
- `package` 与 `repository` 至少提供一个。管理 API 原样保存资料，复用原有 JSONB 字段及上下架规则，不下载、不解析压缩包、不安装插件。
- `/api/v2/plugins/search` 和 `/api/v2/plugins/v1/plugins` 的 `includeDownloads` 均默认 true。false 会从结果与总数排除含 `package.tarballUrl` 的条目。两者均返回 `schemaVersion=1.0.0`。
- 过滤在数据库分页与计数前进行，游标绑定该参数。两种模式都只返回已上架且未删除条目。
- Web 表单在 npm 包配置中填写 tarballUrl；Desktop 管理页可通过既有 JSON 编辑录入。安装器必须显式支持 tarballUrl，本次不新增各端的下载或安装执行能力。

可执行 Schema 位于 `server/agent_server/core/plugin_schemas/catalog-provider-page.schema.json`，Web 副本位于 `web-next/src/features/plugin-catalog/catalog.schema.json`。
