# 02 — 技术设计

> 基于 `01-SOURCE-ANALYSIS.md` 的结论。原则：复用现有同步/权限/存储/审计机制，不改公共插件目录协议，不重建管理后台。

---

## 1. 核心决策

### 1.1 画布技能放哪里？

**结论：新增独立表，不写进 `plugin_catalog_info`。**

理由（均为实测结论，不是推测）：

1. `catalog-provider-page.schema.json` 的 `item` 是 `additionalProperties: false`，且 `anyOf` 强制要求 `repository` 或 `package`。画布技能两者都没有 → 无法通过现有 `PluginWrite` 校验。
2. 公共目录 `GET /api/v2/plugins/v1/plugins` 返回所有 `published` 的 `plugin_catalog_info` 记录。若画布技能写入该表并上架，旧客户端会把它当作可安装插件 → 违反「不能让旧客户端误将画布技能识别为可安装的 npm 插件」。
3. 画布技能需要**多版本 + 技能包存储 + 下载校验状态**，现有单表 + 单 JSONB 无法合理承载。

因此：新增 `canvas_skill_info` / `canvas_skill_release` / `canvas_skill_flow` 三张表，**`plugin_catalog_info` 零改动**，公共插件目录协议零风险。历史插件数据不需要重新分类。

### 1.2 复用什么

| 现有能力 | 复用方式 |
| --- | --- |
| 同步任务互斥 / 租约 / 中断恢复 / 进度统计 | 直接复用 `instance_settings['plugin-catalog-sync']` 与 `PluginSyncState`，`sources` 增加 `"beeftv"` |
| `PluginCatalogSync._json()`（超时、3 次重试、64 MiB 上限） | 以 `fetch` 可调用对象注入 `CanvasSkillSync`，**零重复实现** |
| `_integer` / `_expect` / `_timestamp` 校验工具 | 同样以注入方式复用 |
| `pin_public_https`（公网 HTTPS + DNS 固定） | 技能包下载复用 |
| `require_admin` / `current_user` | 管理接口 / 客户端接口分别复用 |
| `FileStorage`（local / s3） | 存储已校验的技能包 ZIP |
| Snowflake ID + `instance_settings` 行锁 | 新表沿用同一生成算法与 `plugin-catalog-clock` 之外的独立时钟键 `canvas-skill-clock` |
| 软删除 + 审计流水 | 新表沿用 `create_time/update_time/create_by/update_by/deleted` 列约定 |

### 1.3 不做什么

- 不下载/执行任何第三方脚本；不调用付费模型。
- 不把 BeefTV 技能伪装成 npm 插件；不写 `plugin_catalog_info`。
- 不批量替换或篡改 SKILL.md 中的工具调用指令。
- 不把未经实际执行验证的技能标记为「完全兼容友画」。
- 不修改 YunCanvas / YunWork / UToken。

---

## 2. 数据模型

### 2.1 `canvas_skill_info`（技能主记录）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `id` | BIGINT PK | Snowflake，非自增 |
| `skill_key` | VARCHAR(160) UNIQUE | 稳定身份 `beeftv:{source_id}` |
| `skill_type` | VARCHAR(16) | 固定 `canvas`（画布技能） |
| `source` | VARCHAR(32) | `beeftv` |
| `source_id` | VARCHAR(160) | 上游 `skillId` |
| `release_id` | VARCHAR(160) | 当前指向的 `releaseId` |
| `name` | VARCHAR(200) | |
| `description` | TEXT | |
| `version` | VARCHAR(64) | 当前 `versionLabel` |
| `author` | VARCHAR(200) | |
| `license` | VARCHAR(120) | |
| `category` | VARCHAR(64) | 内部技能分类（见 §6） |
| `tags` | JSONB | `string[]` |
| `requirements` | JSONB | `string[]`，上游能力要求 |
| `requirement_notes` | TEXT | |
| `source_url` | VARCHAR(2048) | 原始来源，仅作展示，**从不请求** |
| `download_url` | VARCHAR(2048) | 上游相对下载地址，仅作展示，**从不直接请求** |
| `archive_sha256` | VARCHAR(64) | 当前版本压缩包摘要 |
| `archive_bytes` | BIGINT | |
| `content_hash` | VARCHAR(64) | 当前版本内容摘要 |
| `file_manifest` | JSONB | `[{path, sha256, size, mimeType}]` |
| `compatibility` | JSONB | 见 §6 |
| `raw_metadata` | JSONB | 上游原始 release（惰性数据） |
| `verification` | VARCHAR(24) | `unverified` / `verified` |
| `status` | VARCHAR(16) | `draft` / `published` |
| `package_status` | VARCHAR(24) | `pending` / `downloading` / `verified` / `failed` |
| `package_error` | TEXT | 失败原因（明确状态，不伪造成功） |
| 审计列 | | `create_time/update_time/create_by/update_by/deleted` |

约束与索引：

- `UNIQUE (skill_key)`
- `CHECK status IN ('draft','published')`、`CHECK deleted IN (0,1)`、`CHECK skill_type = 'canvas'`
- `INDEX (skill_type, status, deleted)`、`INDEX (source, source_id)`、`INDEX (category)`

### 2.2 `canvas_skill_release`（版本记录）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `id` | BIGINT PK | Snowflake |
| `canvas_skill_info_id` | BIGINT | |
| `release_id` | VARCHAR(160) | |
| `license` | VARCHAR(120) | 此版本的授权，缺失时不分发 |
| `attestation` | JSONB | 此版本的签名，允许为空 |
| `version` | VARCHAR(64) | |
| `content_hash` / `archive_sha256` / `archive_bytes` | | 该版本摘要 |
| `file_manifest` | JSONB | |
| `download_url` | VARCHAR(2048) | |
| `published_at` | VARCHAR(80) | 上游发布时间 |
| `skill_name` / `skill_description` / `skill_version` | | 从 SKILL.md Front Matter 解析 |
| `skill_frontmatter` | JSONB | 解析后的 Front Matter 键值 |
| `package_status` | VARCHAR(24) | |
| `package_error` | TEXT | |
| `storage_file_id` | VARCHAR(160) | `FileStorage` 内部 id，**不向客户端暴露** |
| `verification` | VARCHAR(24) | |
| `verified_at` | TIMESTAMPTZ | |
| 审计列 | | |

- `UNIQUE (canvas_skill_info_id, release_id)` —— **旧版本不被新版本覆盖**，每次上游新 release 追加一行。
- `INDEX (canvas_skill_info_id)`

### 2.3 `canvas_skill_flow`（审计流水）

与 `plugin_catalog_flow` 同构，记录操作和当时的上下架状态。操作包括 `sync`、`edit`、`publish`、`unpublish`、`delete`、`download_start`、`download_verified` 和 `download_failed`。

### 2.4 迁移

`v2_61` 创建三张画布技能表，`v2_62` 为版本表增加授权和签名。仅当技能、版本、内容摘要、压缩包摘要、大小与文件清单均匹配时，才从主记录回填。插件目录不受影响。

---

## 3. BeefTV 数据源同步

### 3.1 请求层

- 来源标识：`beeftv`
- Base URL 常量：`https://beeftv.cn/api/beeftv/skillhub/v1`（可用环境变量 `AGENT_SERVER_BEEFTV_SKILLHUB_URL` 覆盖，仅允许 HTTPS 443、无凭据）
- 目录分页：`GET /catalog?page=N&pageSize=100`（**用 `pageSize`，不用 `limit`**）
- 复用 `PluginCatalogSync._json()`：45s 超时、3 次重试、64 MiB 响应上限

### 3.2 同步流程

1. 管理员选择 BeefTV 来源 → `POST /api/v2/admin/plugins/sync {"sources":["beeftv"]}`
2. `repo.claim_sync(["beeftv"])` 抢占租约（运行中重复触发 → 409）
3. `sync_progress(job_id, source="beeftv")`
4. 第 1 页：校验 `total`（0–100000 整数）、`page`、`pageSize`；`sync_progress(total_delta=total)`
5. 后续请求沿用首页实际返回的页长，逐页检查页码、总数、页长和条数。提前返回空页或截断页时报告失败。
6. 同一任务按技能身份保留第一条有效记录，重复项计入跳过。每页最多写入 100 条。
7. 上游异常：写 `errors`，不影响已提交批次

### 3.3 身份与版本判定

- 稳定身份：`skill_key = "beeftv:" + skillId`（`source + skillId`）
- 新的 `releaseId` 追加版本，已知版本复用其校验状态。同一标识的摘要、包大小或文件清单冲突时保留原记录并计入失败。
- 元数据与当前版本状态均未变时计入 `unchanged`。仅授权改变时更新该版本的授权，签名变化后需重新下载验签。
- 已存在且 `deleted = 1` → `skipped`，**不自动恢复**
- 上游技能消失 → **不删除本地数据**
- 上游服务异常 → **不影响已保存技能**
- 新技能默认 `status = 'draft'`；更新**不改变已有上下架状态**
- 保留管理员编辑过的名称、简介、分类和上下架状态。主记录的下载状态始终跟随当前版本。

### 3.4 统计

复用 `PluginSyncState` 的 `total / processed / created / updated / unchanged / skipped / failed / errors`。

---

## 4. 技能包下载与解析

### 4.1 解耦

目录同步只写元数据。单个下载在请求内完成，批量下载按提交时选中的版本在后台顺序执行。每个版本同时只允许一个有效下载任务，超过 5 分钟可重新领取。过期结果不会覆盖新任务。

### 4.2 下载

- 地址由**已校验的 ID 拼接**：`{base}/skills/{skillId}/releases/{releaseId}/archive`。**不使用上游返回的 `downloadUrl` 直接请求**，从根上消除 SSRF 面。
- 仍对 base URL 执行 `pin_public_https`（公网 IP + DNS 固定），不跟随重定向、不用环境代理。
- 流式读取，硬上限 `MAX_ARCHIVE_BYTES = 32 MiB`（比上游 100 MiB 更严格；当前最大技能包 201 KB）。
- 每次请求最长 60 秒，临时错误最多尝试 3 次。

### 4.3 校验（全部通过才算 `verified`）

1. 字节数 == `archive_bytes`；`sha256 == archive_sha256`
2. ZIP 可解析，条目数与清单一致，仅接受未压缩或 Deflate 压缩的普通文件
3. 每个条目：名字必须在清单中、未重复；`zipinfo.is_dir()` 为假；**拒绝符号链接**（`external_attr >> 16` 的 `S_IFMT == S_IFLNK`）；**拒绝加密条目**（`flag_bits & 0x1`）；`file_size == 清单 size`
4. 逐条读取（带上限），`sha256 == 清单 sha256`；累计解压大小 ≤ `MAX_PACKAGE_BYTES = 64 MiB`（**压缩炸弹防护**：先看 `file_size` 再读，读时再限流）
5. 清单路径本身先过 `safe_package_path()`（拒绝 `..`、绝对路径、`\`、`:`、NUL、`.` 开头分段、`__MACOSX`、Windows 保留设备名、`node_modules`、`.env*`、`credentials.json`、`tokens.json`、`secrets.json`、`auth.json`、`*private_key*`、`id_rsa`、`id_ed25519`、`*.pem`、`*.key`）→ **Zip Slip 防护**
6. 必须存在 `SKILL.md` 且为合法 UTF-8
7. 重算 `ContentDigest`（`sha256( Σ path + 0x00 + content + 0x00 )`，按路径字节序）必须 == `content_hash`
8. 解析 SKILL.md Front Matter（**手写解析，不引入 PyYAML**）：必须闭合；`name` ≤ 80 runes、`description` ≤ 1024 runes 且非空

**从不把 ZIP 条目按名字写到磁盘** —— 只把整包 ZIP 存进 `FileStorage`，因此 Zip Slip 没有落盘路径。读取单文件时在内存中按清单定位并重新校验。

### 4.4 签名

- 服务端使用 `AGENT_SERVER_BEEFTV_TRUSTED_KEYS` 中与该版本 `keyId` 匹配的 Ed25519 公钥验签，核对载荷的 `skillId`、`releaseId`、`contentHash` 和 `archiveSha256` 后才设置 `verification = "verified"`。
- **当前线上 7 个技能均无 `attestation` → 一律 `verification = "unverified"`**，绝不标记为已验证。

### 4.5 存储

`FileStorage.write(session_id="canvas-skill", file_id=f"r{release_row_id}", data, metadata)`。
`storage_file_id` 只在服务端内部使用，**不向客户端暴露**；客户端只拿到受控下载接口。

### 4.6 分发限制

| 条件 | 行为 |
| --- | --- |
| `status != published` | 普通客户端不可见 |
| `deleted = 1` | 普通客户端不可见 |
| `package_status != verified` | 不提供完整包下载（接口 409） |
| `license` 为空或非明确授权 | 不对外分发完整内容（接口 409） |
| 缺少可信签名 | 可以分发，但 `verification = "unverified"` 如实标注 |

---

## 5. 后台管理界面

**不新增管理页面**，在现有 `plugins-page.tsx` 内扩展：

- 顶部新增「类型」切换：`插件` / `画布技能`。切到画布技能时同一区域渲染画布技能表格（列：名称、简介、类型、分类、来源、作者、当前版本、技能包状态、上下架状态、更新时间、操作）。
- 同步卡片新增 **BeefTV** 快捷按钮（与 1024Store / dshfind 并列），点击直接 `POST /admin/plugins/sync {"sources":["beeftv"]}`。
- 详情抽屉：完整说明、SKILL.md 内容、文件目录、附属文件、版本列表、原始来源、作者与授权、所需画布能力、兼容性状态、下载及校验状态。
- 操作：单个/批量上下架、搜索与筛选、查看详情、下载技能包、更新版本、删除、查看同步进度与失败原因。
- 复用现有 i18n（`messages/zh-CN.json` / `messages/en.json` 新增 `canvasSkill` 命名空间）与主题体系。
- Desktop renderer 的 `plugins-page.tsx` 同步增加画布技能页签与基本操作，避免两端管理能力不一致。

---

## 6. 兼容性与能力依赖模型

`compatibility` JSONB 结构：

```json
{
  "upstream": { "status": "supported", "reasons": [] },
  "capabilityCategory": "prompt",
  "requiredCapabilities": ["beeftv.canvas"],
  "externalDependencies": ["multimodal-model", "media-tools"],
  "yuncanvas": {
    "status": "unverified",
    "reasons": ["尚未在友画中实际执行验证"]
  }
}
```

### 6.1 `capabilityCategory` 取值（任务要求的七类）

| 值 | 含义 |
| --- | --- |
| `prompt` | 通用创作提示词类 |
| `image` | 图片生成类 |
| `video` | 视频生成类 |
| `director` | 导演及分镜类 |
| `canvas-node` | 画布节点操作类 |
| `timeline` | 视频剪辑及时间线类 |
| `external-tool` | 依赖第三方工具的技能 |

分类规则（**仅基于上游元数据的启发式，不改写 SKILL.md**）：

1. `requirements` 含 `beeftv.canvas` → `canvas-node`
2. `tags` 含 `video_generation`，或名称/简介含 `视频提示词` / `Seedance` / `视频生成` → `video`
3. `tags` 含 `character_design`，或名称/简介含 `参考图` / `图片生成` → `image`
4. 名称/简介含 `剪辑` / `时间线` / `时间轴` → `timeline`
5. 名称/简介含 `分镜` / `导演` / `大纲` / `提纲` / `剧本` / `分集` → `director`
6. `requirementNotes` 或简介含 `多模态` / `媒体工具` / `渲染` / `编辑工具` → 追加 `externalDependencies`
7. 其余 → `prompt`

### 6.2 `yuncanvas.status`

| 值 | 含义 |
| --- | --- |
| `unverified` | **默认值**。未在友画中实际执行验证 |
| `needs-adaptation` | 依赖 BeefTV 专有 MCP / 画布节点工具 / 模型配置 / 外部服务，需要适配 |
| `incompatible` | 明确无法在友画运行 |

**任何情况下都不会输出「完全兼容」** —— 本次只负责管理、存储、分发，不实现友画执行引擎。

---

## 7. 服务端接口

详见 `03-API.md`。路径前缀 `/api/v2`。

- 客户端（需登录，`current_user`）：`GET /canvas-skills`、`/canvas-skills/{id}`、`/{id}/releases`、`/{id}/releases/{releaseId}/skill-md`、`/{id}/releases/{releaseId}/files`、`/{id}/releases/{releaseId}/archive`、`/{id}/updates`、`/{id}/compatibility`
- 管理（需管理员，`require_admin`）：列表、汇总、详情、上下架、批量上下架、删除、下载、批量下载、更新版本

原有 `/api/v2/plugins/**` 路径、参数、返回格式**完全不变**。

---

## 8. 安全清单

| 风险 | 措施 |
| --- | --- |
| SSRF | 下载地址由校验过的 ID 拼接；base URL 走 `pin_public_https`；不使用上游 `downloadUrl`/`sourceUrl` 发起请求；不跟随重定向；`trust_env=False` |
| Zip Slip | 清单路径过 `safe_package_path()`；ZIP 条目名必须命中清单；**从不按条目名落盘** |
| 压缩炸弹 | 先校验 `file_size`；读取时按剩余额度限流；整包 ≤ 32 MiB、解压合计 ≤ 64 MiB |
| 危险符号链接 | 拒绝 `S_IFLNK` 条目与目录条目 |
| 加密条目 | 拒绝 `flag_bits & 0x1` |
| 自动执行脚本 | 无任何执行路径；`scripts/` 只作为惰性数据保存与展示 |
| 泄露环境变量/密钥 | 不读取、不传递；拒绝含 `btvpub_*` / `PRIVATE KEY` 字面量的文件 |
| 伪造校验成功 | 失败一律写 `package_status='failed'` + `package_error`；缺少签名时 `verification='unverified'` |
| 未授权再分发 | `license` 不明确或未通过校验时不提供完整包 |
| 内部路径泄露 | 响应中不含 `storage_file_id`、磁盘路径、存储密钥 |
| 旧客户端误装 | 画布技能不在 `plugin_catalog_info`，公共插件目录零变化 |

---

## 9. 代码结构

```
server/agent_server/
├── core/canvas_skill.py                     # 模型、校验、上游规范化、SKILL.md 解析
├── infra/db/canvas_skill.py                 # 三张表定义
├── infra/db/schema.py                       # 注册新表
├── infra/repositories/canvas_skill.py       # 列表/变更/同步批次/版本/存储引用
├── services/canvas_skill_sync.py            # BeefTV 目录同步（复用 _json/_integer/_expect）
├── services/canvas_skill_package.py         # 下载、校验、验签、存储
├── api/canvas_skills.py                     # 客户端 + 管理路由
├── api/plugins.py                           # 同步接口接受 beeftv 来源
├── core/plugin_catalog.py                   # sources 增加 "beeftv"
└── app.py                                   # 注册路由
server/migrations/versions/v2_61.py
server/migrations/versions/v2_62.py
web-next/src/components/admin/
├── plugins-page.tsx                         # 类型切换
├── plugin-sync-card.tsx                     # BeefTV 快捷按钮
└── canvas-skills-panel.tsx                  # 画布技能表格/详情/操作（新增组件，非新页面）
desktop-workbench/renderer/src/components/admin/plugins-page.tsx
```

分层遵守现有约束：`core` 不导入 `api`/`infra`/`services`/FastAPI；`services` 不导入 `agent_server.api` / `agent_server.infra.repositories.facade` / FastAPI。
