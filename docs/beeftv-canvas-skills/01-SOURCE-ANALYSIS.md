# 01 — 源码分析与 BeefTV 接口验证

记录时间：2026-12-15。全部结论基于**本地实际代码**与**真实接口请求**，未编造字段、数量或结果。

---

## 1. YunControl 现有技能/插件管理体系

### 1.1 分类方式

当前**没有**「技能 / 专家 / 连接器」的统一分类字段。`plugin_catalog_info` 只按「插件目录条目」管理，分类维度有三个：

| 维度 | 存储位置 | 说明 |
| --- | --- | --- |
| 目录分类 | `item.categories`（JSONB 数组） | 形如 `tools`，正则 `^[a-z0-9][a-z0-9._:-]*$` |
| 来源 | `item._origins`（JSONB 对象，键=来源） | `1024store` / `dshfind` / `custom:<url-sha256>`，无来源即 `manual` |
| 上下架 | `status` 列 | `draft` / `published`，另有 `deleted` 软删除 |

专家、连接器、资源走各自独立的路由与表（`agents`、`connectors`、`resources`），**不在插件目录内**。

### 1.2 数据库结构

`server/agent_server/infra/db/plugin_catalog.py`：

```
plugin_catalog_info
  id            BIGINT PK（非自增，Snowflake：时间戳<<22 | 序列）
  plugin_key    VARCHAR(160)  UNIQUE   -- 目录条目 id，如 "github:owner/repo"
  item          JSONB NOT NULL         -- 标准目录条目 + "_origins"
  status        VARCHAR(16)  'draft'|'published'
  create_time / update_time / create_by / update_by / deleted SMALLINT
  CHECK status IN ('draft','published')；CHECK deleted IN (0,1)
  INDEX uk_plugin_catalog_info_plugin_key UNIQUE(plugin_key)
  INDEX idx_plugin_catalog_info_status(status, deleted)

plugin_catalog_flow
  id BIGINT PK, plugin_catalog_info_id BIGINT, action VARCHAR(24), status VARCHAR(16), 审计列
```

- ID 分配：`instance_settings` 中 `plugin-catalog-clock` 行锁 + Snowflake 布局，跨进程幂等（`repositories/plugin_catalog.py:152`）。
- 同步进度：`instance_settings` 中 `plugin-catalog-sync`（`PluginSyncState` JSON），带 600 秒租约，进程中断后自动变 `failed` 可重试（`repositories/plugin_catalog.py:279-357`）。
- 迁移：`server/migrations/versions/`，当前 `CURRENT_SCHEMA_REVISION = "v2_60"`（`infra/db/migrations.py:24`）。

### 1.3 同步逻辑

`PluginCatalogSync`（`services/plugin_catalog_sync.py`）：

- `_json()`：流式读取，响应上限 64 MiB，`asyncio.timeout(45)`，对 `httpx.TransportError` / `TimeoutError` / 429,500,502,503,504 最多重试 3 次（退避 0.25s×n）。
- `_source()`：1024Store 按 `page`+`limit=200` 遍历并校验 `total`/`totalPages`/`generatedAt` 快照一致；dshfind 一次取全量并校验 `data_version`（`sha256:<64hex>`）。
- `_custom()`：先探测格式 —— `manifestVersion=1.0.0`（标准源配置，要求同源 HTTPS GET）→ `plugins`+`totalPages`（1024Store）→ `data`+`data_version`（dshfind）→ 标准目录页（`schemaVersion/items/page` + `nextCursor`，最多 1000 页、10 万条）。
- `_ingest()`：每 200 条一批，逐条 `normalize_plugin`，单条异常只计 `failed` 不回滚整批。
- `run()`：仅在管理员 POST 后执行；单来源失败写 `errors` 不影响其他来源；`CancelledError` 写「服务停止，同步已中断，可重新触发」。
- SSRF 防护：自定义地址必须 HTTPS 443、无凭据/片段；`_public_request()` 调用 `pin_public_https(url)` 解析并**固定到检查过的公网 IP**，不跟随重定向、不用环境代理（`trust_env=False`）。

`PluginSyncRepository` 是 `Protocol`（`sync_progress` + `sync_batch`），HTTP worker 与仓储解耦。

### 1.4 安装与下载方式

**服务端只管元数据，不下载、不安装、不执行。**

- 公共目录 `GET /api/v2/plugins/v1/plugins`（别名 `/search`）只返回 `status='published' AND deleted=0` 的条目。
- 条目可带 `package: {registry:"npm", name, tarballUrl?}`；`tarballUrl` **仅作为元数据保存，从不请求**（`core/plugin_catalog.py:54-71` 注释明确）。
- 旧安装器传 `includeDownloads=false` 时，服务端排除含 `tarballUrl` 的条目，避免旧安装器忽略地址后误装同名 npm 包（`repositories/plugin_catalog.py:51-55`）。
- 实际安装、升级、启停、卸载由 YunWork 原有插件管理器处理。

### 1.5 公共目录协议与客户端兼容性约束

- 协议：YunWork `dsh-community-market` 的 `market.standard-http-v1`（`schemaVersion = "1.0.0"`）。
- Schema：`core/plugin_schemas/catalog-provider-page.schema.json`，**`item` 为 `additionalProperties: false`**，必填 `id/name/displayName/summary`，且 `anyOf` 要求**必须有 `repository` 或 `package`**。
- `id` 正则 `^[A-Za-z0-9][A-Za-z0-9._:/@+-]*$`。
- 响应：`{schemaVersion, revision, items, page:{total, nextCursor?}}`，`Cache-Control: no-store`；`revision` 来自 `plugin-catalog-clock`。
- 源配置 `GET /api/v2/plugins/config` 返回 `manifestVersion=1.0.0` + `transport.endpoint = <origin>/api/v2/plugins/v1/plugins`，要求 HTTPS 443（本地开发允许 localhost/回环/内网 HTTP）。

### 1.6 可直接复用 vs 需要扩展

| 能力 | 结论 |
| --- | --- |
| 同步任务互斥 / 租约 / 中断恢复 / 进度统计 | ✅ 直接复用（`instance_settings` 的 `plugin-catalog-sync` + `PluginSyncState`） |
| HTTP 超时 / 重试 / 响应大小上限 | ✅ 复用 `_json()` 的策略（需为 BeefTV 单独写请求路径，因分页参数不同） |
| SSRF 防护（公网 HTTPS 固定 IP） | ✅ 复用 `pin_public_https` |
| 管理员权限 `require_admin` | ✅ 直接复用 |
| 软删除 / 审计流水 / Snowflake ID / 上下架 | ✅ 复用同一套约定（新表沿用相同列与 ID 生成方式） |
| 文件/对象存储 | ✅ 复用 `infra/files` 的 `FileStorage`（local / s3） |
| `plugin_catalog_info.item` 承载画布技能 | ❌ **不可行**（Schema 封闭 + `anyOf` 要求 repository/package；且会出现在公共插件目录，被旧客户端当作 npm 插件） |
| 1024Store 分页逻辑（`page`+`limit=200`） | ❌ 不可复用（BeefTV 只认 `pageSize`，上限 100） |
| 自定义 URL 格式探测 | ❌ 不可复用（BeefTV 响应形状不匹配任一分支） |

---

## 2. BeefTV 接口实测

Base URL：`https://beeftv.cn/api/beeftv/skillhub/v1`（`beeftv.app` 提供同一套 API）。

### 2.1 认证

**无需认证。** 全部只读 GET 均返回 200，未携带任何 Header。参考源码 `client.go` 中 `Authorization: Bearer` 仅用于发布/草稿等写接口。

### 2.2 响应包装

统一 `{"success": true, "data": {...}}`；失败时 `success=false` 并带 `message` / `reason` / `error{code,message}`（见 `client.go` 的 `Decode()`）。

### 2.3 `GET /catalog`

参数：`page`（从 1 开始）、`pageSize`（**上限 100，超出被钳制为 100**；非法值回落到默认 20）、可选 `q`。
**`limit` 参数被完全忽略。**

实测：

| 请求 | 返回 pageSize | items |
| --- | --- | --- |
| `?page=1&limit=200` | 20 | 7 |
| `?page=1&pageSize=5` | 5 | 5 |
| `?page=1&pageSize=100` | 100 | 7 |
| `?page=1&pageSize=1000` | **100** | 7 |
| `?page=2&limit=5` | 20 | 0（total=7） |
| `?page=1&pageSize=0` / `pageSize=abc` | 20 | 7（回落默认） |

响应 `data`：`{ items: [...], page, pageSize, total }`。当前 **`total = 7`**。

`items[]` 字段（实测并集）：

```
skillId, releaseId, versionLabel, name, description, author, license,
sourceUrl, contentHash, archiveSha256, archiveBytes,
files[{path, sha256, size, mimeType}],
requirements[], requirementNotes, showcase[], minClientVersion,
tags[], aliases[], downloadUrl, publishedAt
```

`downloadUrl` 为**相对路径**，例如
`/api/beeftv/skillhub/v1/skills/official-storyboard-text/releases/official-storyboard-text-1.0.0/archive`。

### 2.4 `GET /search`

参数：`q`、`page`、`pageSize`、`target`、`capability`（可重复）。
返回 `data`：`{ items, total, page, pageSize, target }`。

`items[]` 是**精简结构**（无 files/hash）：

```
kind("skill"), skillId, releaseId, versionLabel, name, description,
author, license, sourceUrl, requirements, compatibility{status,reasons}, verification
```

实测 `target=beeftv&capability=beeftv.canvas`：7 条全部 `compatibility.status = "supported"`、`reasons = []`、`verification = "unverified"`。
不传 `target` 时默认 `target = "portable"`。

### 2.5 `GET /skills/{skillId}/releases/{releaseId}`

返回完整 release（字段同 catalog item）。实测 `official-storyboard-text` / `official-storyboard-text-1.0.0` 返回 200，结构与 catalog 一致。

### 2.6 `GET /skills/{skillId}/releases/{releaseId}/discovery`

参数：`target`、`capability`（可重复）。
返回 `data`：`{ release, compatibility{status,reasons}, verification }`。
实测 `seedance-clip-writer-9.3.0`：无 `attestation`、无 `signature`、无 `review`，`verification = "unverified"`。

### 2.7 `GET /skills/{skillId}/releases/{releaseId}/file?path=`

返回**单文件原始字节**（不是 JSON 分块）。响应头：

```
content-type: text/markdown; charset=utf-8
content-disposition: attachment; filename=SKILL.md
etag: "3736e0554bfbc50baf0decb6c9ec71d6f5ba8a654a963ab6725afe53faa51637"   # = 文件 sha256
x-content-type-options: nosniff
cache-control: private, no-store
```

参考源码 `discovery.go` 的 `File()` 说明：客户端会先取 release 清单，确认 `path` 在清单内，再校验长度与 sha256；`SafeFilePath()` 拒绝 `..`、`\`、`:`、NUL、绝对路径、`.` 开头分段、`__MACOSX`、Windows 保留设备名等。

### 2.8 `GET /skills/{skillId}/releases/{releaseId}/archive`

即 release 的 `downloadUrl`。返回 ZIP：

```
content-type: application/zip
content-disposition: attachment; filename=beeftv-official-storyboard-text-1.0.0.zip
etag: "75698c91553712084286041550836620af52b11c4588b6e9d79fc9bb417b5d44"  # = archiveSha256
content-length: 1046
```

**实测校验（`official-storyboard-text-1.0.0`）**：

| 项 | 期望 | 实测 | 结果 |
| --- | --- | --- | --- |
| 压缩包大小 | `archiveBytes = 1046` | 1046 | ✅ |
| 压缩包 SHA256 | `75698c91…5d44` | `75698c91…5d44` | ✅ |
| ZIP 条目数 | 1（清单 1 项） | 1（`SKILL.md`） | ✅ |
| 文件大小 | 1352 | 1352 | ✅ |
| 文件 SHA256 | `3736e055…1637` | 一致 | ✅ |
| `contentHash` | `643d730b…91dce` | 按下述规则重算一致 | ✅ |

### 2.9 SHA256 与 contentHash 规则

来自参考源码 `archive.go`（已用真实数据验证）：

```go
// 单文件
Digest(data) = hex(sha256(data))

// 整包
ContentDigest(files map[string][]byte):
    names = sorted(files.keys())          // 字节序排序
    h = sha256()
    for name in names:
        h.write(name); h.write(0x00); h.write(files[name]); h.write(0x00)
    return hex(h)
```

Python 复算（实测 MATCH）：

```python
h = hashlib.sha256()
for name in sorted(files):
    h.update(name.encode()); h.update(b"\x00")
    h.update(files[name]); h.update(b"\x00")
```

### 2.10 上游完整性校验规则（`archive.go: VerifyArchive`）

1. `len(raw) <= 100 MiB` 且 `len(raw) == archiveBytes` 且 `sha256(raw) == archiveSha256`
2. 清单非空；每个 `path` 必须通过 `DataFilePath()`（在 `SafeFilePath()` 基础上额外拒绝 `node_modules`、`.env*`、`credentials.json`、`tokens.json`、`secrets.json`、`auth.json`、`*private_key*`、`id_rsa`、`id_ed25519`、`*.pem`、`*.key`）；路径小写去重；`size >= 0`；累计不超过 200 MiB
3. ZIP 条目数 == 清单条目数
4. 每个条目：必须在清单中、未重复、`Mode().IsRegular()`（**拒绝符号链接/目录**）、`Flags & 1 == 0`（**拒绝加密条目**）、`UncompressedSize64 == file.Size`
5. 读取内容：长度 == `size`，`sha256 == file.SHA256`，不含 `btvpub_[A-Za-z0-9_-]{20,}` 或 `-----BEGIN … PRIVATE KEY-----` 等敏感字面量
6. 必须存在 `SKILL.md` 且为合法 UTF-8；`ContentDigest(files) == contentHash`
7. `SkillName(SKILL.md)`：解析 YAML Front Matter（`name` / `description` / `version` 或 `metadata.version`），名称 ≤ 80 runes、简介 ≤ 1024 runes 且非空，Front Matter 必须闭合

### 2.11 签名与可信验证（`trust.go`）

- 机制：Ed25519。release 可带 `attestation{algorithm:"Ed25519", keyId, payload, signature}`；`payload` 是「去掉 `attestation` 与 `compatibility` 后的 Release JSON」的 base64。
- 公钥来自环境变量 `BEEFTV_SKILLHUB_TRUSTED_KEYS`（`{keyId: base64公钥}`），**与目录分开下发**。
- 未配置公钥时：若 `BEEFTV_SKILLHUB_REQUIRE_SIGNATURE=true` 则报错，否则**直接放行**。
- **当前线上 7 个技能均无 `attestation`，`verification` 恒为 `"unverified"`。**
  → 本次实现必须：**缺少可信签名时不得标记为已验证**。

### 2.12 作者与授权协议

- `author`：自由文本（实测值：`BeefTV 官方`、`郑晨曦`、`lucky加一`）。
- `license`：实测 7 个技能全部为 `CC0-1.0`。
- `sourceUrl`：可能是 `https://beeftv.cn`、空字符串，或 `builtin://beeftv/skills/<id>`（内置技能）。
- 部分技能包内含 `licenses/` 目录与 `THIRD_PARTY_NOTICES.md`（如 `novel-to-manju-agent`）。

### 2.13 技能唯一标识与版本机制

- **技能身份**：`skillId`。实测两类：`s_<32hex>`（社区投稿）与语义化 ID（官方/内置，如 `official-storyboard-text`、`seedance-clip-writer`）。
  参考源码 `ResourceID = ^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$`。
- **版本身份**：`releaseId`（如 `r_<32hex>` 或 `<skillId>-<versionLabel>`）+ `versionLabel`。
- **内容身份**：`contentHash`（整包摘要）与 `archiveSha256`（压缩包摘要）。
- 目录每个技能**只返回当前最新 release**；历史版本可通过 `/skills/{id}/releases/{releaseId}` 精确访问（前提是服务端仍保留）。
- 参考实现（`market.go: InstallMarket`）用 `old.ContentHash == r.ContentHash && old.SourceCommit == r.ReleaseID` 判断「无需更新」。

### 2.14 官网目录与 API 目录是否一致

- `https://beeftv.app/skills` 是 SPA（`generator: new-api / QuantumNous`），页面本身不含技能数据。
- `https://beeftv.app/api/beeftv/skillhub/v1/catalog` 与 `beeftv.cn` 返回相同数据。
- BeefTV 桌面端会在服务端目录之上**合并本地内置 release**（`market.go: MarketCatalog`、`market_discovery.go: MarketSearch`）。实测这 3 个内置技能（`novel-to-manju-agent`、`ai-drama-reference-art`、`seedance-clip-writer`，`sourceUrl` 为 `builtin://…`）**已经出现在服务端 API 目录中**并带完整清单，因此 API 目录是超集，不存在「官网有、API 没有」的缺口。

### 2.15 当前目录全量（7 个技能，2026-12-15）

| skillId | 版本 | 名称 | 作者 | 包大小 | 文件数 |
| --- | --- | --- | --- | --- | --- |
| `s_a400d1ee6a5b5442598daa7981e8056f` | 1.0.2 | 短视频交付检查与定点返修 | 郑晨曦 | 5,165 | 3 |
| `official-storyboard-text` | 1.0.0 | 双镜头文字分镜 | BeefTV 官方 | 1,046 | 1 |
| `official-interview-outline` | 1.0.0 | 采访提纲 | BeefTV 官方 | 1,044 | 1 |
| `official-material-inventory` | 1.0.0 | 素材清单整理 | BeefTV 官方 | 1,031 | 1 |
| `novel-to-manju-agent` | 1.1.0 | 小说改编漫剧 Agent | lucky加一 | 201,447 | 55 |
| `ai-drama-reference-art` | 1.0.0 | AI短剧参考图提示词编写 | lucky加一 | 3,098 | 1 |
| `seedance-clip-writer` | 9.3.0 | Seedance 视频提示词编写 | lucky加一 | 100,475 | 10 |

`requirements` 全部为空；`requirementNotes` 仅 `s_a400d1ee…` 有值；`tags` 仅 3 个内置技能有值（`script_writing` / `character_design` / `video_generation` / `内置技能` / 作者名）。

### 2.16 上游能力依赖语义（`market.go`）

BeefTV 自身只认可四种 requirement：

```
beeftv.canvas, model.image, model.video, model.audio
```

其它 requirement 一律判 `unsupported`。`minClientVersion` 非空且高于客户端版本时同样判 `unsupported`。
`populateReleaseCompatibility()` 会把上游 `compatibility`、未满足的 `requirements`、`minClientVersion` 三者合并。

---

## 3. 参考源码获取说明

`raw.githubusercontent.com` 在本机被 SSL 阻断（`LibreSSL SSL_connect: SSL_ERROR_SYSCALL`）。已改用 GitHub REST API 读取（`api.github.com` 可访问，仓库 `glanderness/BeefTV`，默认分支 `main`）：

| 文件 | 行数 | 用途 |
| --- | --- | --- |
| `backend/internal/skillhub/client.go` | 294 | Base URL、传输约束、错误包装、归档大小上限 |
| `backend/internal/skillhub/discovery.go` | 172 | search / release / discovery / file 契约 |
| `backend/internal/skillhub/archive.go` | 360 | 路径安全、Front Matter 解析、`ContentDigest`、`VerifyArchive` |
| `backend/internal/skillhub/trust.go` | 54 | Ed25519 验签 |
| `backend/internal/skills/market.go` | 326 | 兼容性合并、安装与更新判定 |
| `backend/internal/skills/market_discovery.go` | 100 | 内置技能合并、requirement 校验 |

`plugins/beeftv-skills/` 未单独拉取（其内容已通过 API 目录中的 `builtin://` 条目体现，且包含 55 个文件的示例包体积较大）。
