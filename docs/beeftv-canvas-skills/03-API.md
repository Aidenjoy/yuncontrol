# 03 — 画布技能 API 文档（供 YunCanvas 对接）

所有路径均在 `/api/v2` 下。画布技能**不在** `/api/v2/plugins/**` 中，YunCanvas 不需要也不应该访问 BeefTV。

---

## 1. 认证与可见性

| 接口组 | 前缀 | 认证 | 说明 |
| --- | --- | --- | --- |
| 客户端 | `GET /canvas-skills` 及其所有子路径 | 免登录，无需 `Authorization` | 仅限已上架技能，包含详情、版本、说明、文件和完整包下载 |
| 管理 | `/admin/canvas-skills` | `Authorization: Bearer <用户访问令牌>`，且必须 `role = admin` | 普通用户 403，未登录 401 |

第 3 节的 9 个 GET 接口均可直接访问，无需调用 `/api/v2/auth/me` 或兑换令牌。`/api/v2/auth/me` 仍需用户登录。

客户端接口的硬性保证：

- **未上架（`draft`）技能不可见** —— 列表不返回，详情/版本/文件/下载一律 404。
- **已删除（软删除）技能不可见** —— 同上。
- **未通过下载完整性校验的技能不分发** —— `packageStatus != "verified"` 时，文件清单、`SKILL.md`、单文件、完整包接口返回 **409**。
- **按请求的版本检查授权**。版本缺少 `license`，或值为 `none`、`unknown`、`noassertion`、`unlicensed` 时返回 409。旧数据仅在版本和摘要匹配时沿用当前记录的授权。
- 列表和详情沿用原有字段。未通过校验或缺少授权的版本返回空的 `fileManifest` 和 `downloadUrl`。客户端的 `rawMetadata` 为空对象，原始上游数据仅管理员可见。
- 响应中**不含**服务端存储密钥、内部文件路径或 `storageFileId`。
- 所有响应带 `Cache-Control: no-store`。

管理接口沿用现有管理员权限，不新增权限模型。

---

## 2. 数据模型

### 2.1 `CanvasSkill`（列表项 / 详情基础字段）

```json
{
  "id": "7234891234567890123",
  "skillKey": "beeftv:official-storyboard-text",
  "skillType": "canvas",
  "source": "beeftv",
  "sourceId": "official-storyboard-text",
  "releaseId": "official-storyboard-text-1.0.0",
  "name": "双镜头文字分镜",
  "description": "把创意整理成双镜头文字分镜，先确认故事和画面。",
  "version": "1.0.0",
  "author": "BeefTV 官方",
  "license": "CC0-1.0",
  "category": "director",
  "tags": ["script_writing"],
  "requirements": [],
  "requirementNotes": "",
  "sourceUrl": "https://beeftv.cn",
  "downloadUrl": "/api/beeftv/skillhub/v1/skills/.../archive",
  "archiveSha256": "75698c91…5d44",
  "archiveBytes": 1046,
  "contentHash": "643d730b…91dce",
  "fileManifest": [
    { "path": "SKILL.md", "sha256": "3736e055…1637", "size": 1352, "mimeType": "text/markdown; charset=utf-8" }
  ],
  "compatibility": {
    "upstream": { "status": "unverified", "reasons": [] },
    "capabilityCategory": "director",
    "requiredCapabilities": [],
    "externalDependencies": [],
    "yuncanvas": { "status": "unverified", "reasons": ["尚未在友画中实际执行验证"] }
  },
  "verification": "unverified",
  "status": "published",
  "packageStatus": "verified",
  "packageError": "",
  "createdAt": "2026-12-15T03:20:00+00:00",
  "updatedAt": "2026-12-15T03:20:00+00:00"
}
```

- `id` 为字符串（bigint 无损序列化）。
- `skillKey = "{source}:{sourceId}"` 是稳定身份；同一技能的新版本更新同一条记录。
- `category` 取值：`prompt` / `image` / `video` / `director` / `canvas-node` / `timeline` / `external-tool`。
- `compatibility.yuncanvas.status` 取值：`unverified`（默认）/ `needs-adaptation` / `incompatible`。
  **本系统不会输出「完全兼容」** —— 未在友画中实际执行验证的技能一律不是 `unverified` 以外的状态。
- `verification`：`unverified` / `verified`。上游没有可信签名时恒为 `unverified`。
- `packageStatus`：`pending` / `downloading` / `verified` / `failed`；管理员可在 `packageError` 查看失败原因，客户端该字段为空。

### 2.2 `CanvasSkillRelease`（版本项）

```json
{
  "id": "…",
  "releaseId": "official-storyboard-text-1.0.0",
  "version": "1.0.0",
  "contentHash": "…",
  "archiveSha256": "…",
  "archiveBytes": 1046,
  "fileManifest": [ … ],
  "downloadUrl": "…",
  "publishedAt": "2026-10-16T00:00:00Z",
  "skillName": "storyboard-text",
  "skillDescription": "…",
  "skillVersion": "",
  "packageStatus": "verified",
  "packageError": "",
  "verification": "unverified",
  "verifiedAt": "2026-12-15T03:21:00+00:00",
  "createdAt": "…",
  "updatedAt": "…"
}
```

旧版本不会被新版本覆盖；每次上游新 release 追加一行。

---

## 3. 客户端接口

### 3.1 获取已上架画布技能列表

```
GET /api/v2/canvas-skills
```

可分发版本的列表项包含上游 `downloadUrl` 和 `fileManifest`。请使用技能的 `id` 和对应的 `releaseId` 拼接第 3.7 节的下载路径，直接从本站获取 ZIP。

| 参数 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `q` | string(200) | `""` | 匹配名称、简介、作者、`skillKey`、标签 |
| `category` | string(64) | `""` | 精确匹配能力分类 |
| `source` | string(32) | `""` | 例如 `beeftv` |
| `limit` | int 1–100 | 50 | |
| `offset` | int 0–1000000 | 0 | |

响应 `200`：

```json
{ "items": [ CanvasSkill, … ], "total": 7 }
```

### 3.2 获取技能详情

```
GET /api/v2/canvas-skills/{id}
```

响应 `200` 为 `CanvasSkill` 加 `rawMetadata`（空对象）和 `releases`（版本列表）。未上架或已删除返回 `404`。

### 3.3 获取技能版本列表

```
GET /api/v2/canvas-skills/{id}/releases
```

响应 `200`：`{ "items": [CanvasSkillRelease, …], "total": n }`，按版本记录倒序。

### 3.4 获取指定版本的 SKILL.md

```
GET /api/v2/canvas-skills/{id}/releases/{releaseId}/skill-md
```

响应 `200`：

```json
{
  "releaseId": "official-storyboard-text-1.0.0",
  "version": "1.0.0",
  "path": "SKILL.md",
  "frontmatter": { "name": "storyboard-text", "description": "…" },
  "content": "---\nname: storyboard-text\n…"
}
```

`content` 是**原始正文，未做任何改写**。包未校验时返回 `409`。

### 3.5 获取指定版本的文件清单

```
GET /api/v2/canvas-skills/{id}/releases/{releaseId}/files
```

响应 `200`：`{ "releaseId": "…", "items": [ {path, sha256, size, mimeType}, … ] }`。包未校验时返回 `409`。

### 3.6 获取指定版本的单个文件

```
GET /api/v2/canvas-skills/{id}/releases/{releaseId}/files/{path}
```

`path` 为清单中的相对路径（例如 `references/review-checklist.md`）。响应为附件形式的原始字节，使用清单中的合法媒体类型，无效时回退到 `application/octet-stream`，带 `X-Content-Type-Options: nosniff`。
路径不在清单中返回 `404`；已存储包内该文件摘要复核失败返回 `409`。

### 3.7 下载完整技能包

```
GET /api/v2/canvas-skills/{id}/releases/{releaseId}/archive
```

响应 `200`：`application/zip`，`Content-Disposition: attachment; filename="canvas-skill-{releaseId}.zip"`。
包未校验、授权不明确、服务端文件缺失或存储内容与版本摘要不一致时返回 `409`。

### 3.8 查询技能更新状态

```
GET /api/v2/canvas-skills/{id}/updates?knownReleaseId={客户端已安装的 releaseId}
```

响应 `200`：

```json
{
  "skillId": "…",
  "currentReleaseId": "official-storyboard-text-1.0.0",
  "currentVersion": "1.0.0",
  "contentHash": "…",
  "packageStatus": "verified",
  "updated": true,
  "updatedAt": "…"
}
```

`updated` 只比较客户端已知版本与服务端当前版本，**不请求上游**，可安全轮询。

### 3.9 获取依赖能力与兼容性

```
GET /api/v2/canvas-skills/{id}/compatibility
```

响应 `200`：

```json
{
  "skillId": "…",
  "compatibility": { "capabilityCategory": "director", "requiredCapabilities": [], "externalDependencies": [], "yuncanvas": { "status": "unverified", "reasons": ["尚未在友画中实际执行验证"] } },
  "requirements": [],
  "requirementNotes": "",
  "license": "CC0-1.0"
}
```

---

## 4. 管理接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/admin/canvas-skills` | 列表；`q/category/source/status/limit/offset`，`status` 为 `draft`/`published` |
| GET | `/admin/canvas-skills/summary` | 全局未删除统计：`total/published/draft/verifiedPackages/categories/sources` |
| GET | `/admin/canvas-skills/{id}` | 详情（含 `rawMetadata` 与版本列表） |
| PUT | `/admin/canvas-skills/{id}` | 编辑管理员字段 `{"name","description","category"}`，不隐式上架 |
| PATCH | `/admin/canvas-skills/{id}` | `{"status":"published"}` 上架 / `{"status":"draft"}` 下架 |
| POST | `/admin/canvas-skills/bulk` | `{"ids":["1","2"],"status":"published"}`，1–100 个不重复 ID，任一不存在整批回滚 |
| DELETE | `/admin/canvas-skills/{id}` | 软删除，立即从客户端查询中移除 |
| POST | `/admin/canvas-skills/{id}/download` | 下载或重新下载技能包，可省略请求体或指定 `{"releaseId":"…"}`，缺省为当前版本。返回更新后的详情，同一版本正在下载时返回 409 |
| POST | `/admin/canvas-skills/bulk-download` | `{"ids":["1","2"]}`，1–100 个，返回 `202 {"queued": n}`，后台顺序执行，跳过已删除或正在下载的条目 |
| POST | `/admin/canvas-skills/{id}/update-version` | 重新读取上游目录并追加新版本。同一版本标识对应不同内容、包大小或文件清单时返回 409，读取上游失败时返回 502 |
| GET | `/admin/canvas-skills/{id}/releases/{releaseId}/skill-md` | 管理员查看 `SKILL.md`（未上架也可查看，但包必须已校验） |

### 4.1 触发 BeefTV 目录同步

复用现有插件同步接口，`sources` 新增 `beeftv`：

```
POST /api/v2/admin/plugins/sync
{ "sources": ["beeftv"] }
```

- 返回 `202` 与 `PluginSyncState`；任务运行中重复触发返回 `409`。
- 进度查询仍是 `GET /api/v2/admin/plugins/sync`，字段 `total/processed/created/updated/unchanged/skipped/failed/errors`。
- **旧请求行为不变**：`{}` 仍同步 `1024store` + `dshfind`；带 `url` 仍走自定义目录。
- 目录同步**只写元数据，不下载任何技能包**。
- 同一技能的 `releaseId` 已存在且内容或压缩包摘要发生变化时，保留原有版本并计入失败数。上游回到已记录的版本时，复用该版本的校验状态。

---

## 5. 兼容性约定

1. 画布技能**永远不出现在** `/api/v2/plugins/v1/plugins`、`/api/v2/plugins/search`、`/api/v2/plugins/config`。旧客户端不可能把它们识别为 npm 插件。
2. 原有插件接口的路径、参数、返回格式**完全不变**。
3. 新增字段均为增量；`CanvasSkill` 的未知字段应被客户端忽略。
4. `id` 始终以字符串返回，避免 JavaScript bigint 精度丢失。
