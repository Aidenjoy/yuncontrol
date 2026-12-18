# 05 — 交付说明

记录时间：2026-12-15。**未提交、未推送、未部署。**

---

## 1. 实现的功能清单

### 1.1 画布技能类型（独立业务类型）

- 新增类型标识 `canvas`（中文「画布技能」，英文「Canvas Skill」），存储在 `canvas_skill_info.skill_type`，并有 DB CHECK 约束强制。
- **独立表承载**：`canvas_skill_info` / `canvas_skill_release` / `canvas_skill_flow`。`plugin_catalog_info` **零改动**，原有插件数据不需要重新分类。
- 支持按**类型 / 来源 / 名称 / 分类 / 上下架状态**组合查询。
- 画布技能与插件安装机制完全隔离：不出现在 `/api/v2/plugins/**`，旧客户端不可能把它们当作 npm 插件安装。

### 1.2 BeefTV 数据源同步

- 来源标识 `beeftv`；同步弹窗新增「BeefTV 技能市场」快捷选项，与 1024Store / dshfind 并列。
- 复用现有同步任务机制：任务互斥（运行中 409）、租约与中断恢复、45s 超时、3 次重试、64 MiB 响应上限、批量入库（≤200）、失败记录、进度统计（新增/更新/未变/跳过/失败）。
- 稳定身份 `source + skillId`；通过 `releaseId` + `contentHash` 判断版本与内容变化；新版本追加版本行，**不覆盖旧版本**。
- 首次同步默认未上架；重复同步不重复创建；更新不改上下架状态；管理员删除的技能不自动恢复；上游消失不删本地数据；上游异常不影响已保存数据；保留原始来源与作者；不覆盖管理员维护的字段；**旧同步请求默认行为不变**。
- 目录同步**只写元数据，不下载任何文件**。

### 1.3 技能包下载与解析

- 管理员可对单个或批量技能执行下载、重新下载、更新版本；下载与目录同步解耦。
- 下载地址由**已校验的 ID 拼接**，不使用上游 `downloadUrl` 直接请求（消除 SSRF 面）；仍走 `pin_public_https` 固定公网 IP，不跟随重定向、不用环境代理。
- 完整校验：字节数、SHA256、ZIP 条目数、逐文件大小与 SHA256、条目名必须在清单中、非目录 / 非符号链接 / 非加密、解压总量上限、`SKILL.md` 存在且为合法 UTF-8、`ContentDigest` == `contentHash`、Front Matter 解析。
- 解析 `SKILL.md` 的 YAML Front Matter 与 Markdown 正文（**正文原样保留，不改写任何工具调用指令**）；保留 `references/`、`scripts/`、`assets/` 完整目录结构。
- 复用现有 `FileStorage`（local / S3），只存已校验的整包 ZIP；**从不按 ZIP 条目名落盘**。
- 失败一律记录 `packageStatus='failed'` + `packageError`，不伪造成功；缺少可信签名时 `verification='unverified'`。

### 1.4 后台管理界面

- 在现有插件管理页面内扩展，**未新增管理页面**：新增「插件 / 画布技能」类型页签。
- 画布技能列表展示：名称、简介、类型、分类、来源、作者、当前版本、技能包状态、上下架状态、更新时间、操作入口。
- 详情抽屉：完整说明、`SKILL.md`、文件目录、附属文件、版本列表、原始来源、作者与授权、所需画布能力、兼容性状态、下载及校验状态、原始来源元数据。
- 操作：单个/批量上下架、搜索与筛选、查看详情、下载技能包、批量下载、更新版本、删除、查看同步进度与失败原因。
- 复用现有权限、主题与国际化体系（新增 `canvasSkill` 命名空间，中英双语）。
- Desktop renderer 的插件管理页同步增加画布技能页签与基本操作。

### 1.5 服务端接口

- 客户端 9 个接口 + 管理 11 个接口，详见 `03-API.md`。
- 已上架列表免登录，详情及下载等其他客户端接口需登录，管理接口仍要求管理员权限。未上架或已删除的技能不可见，未校验或授权不明的包不分发，服务端存储密钥与内部路径不对外公开。

### 1.6 兼容性模型

- 七类能力分类：`prompt` / `image` / `video` / `director` / `canvas-node` / `timeline` / `external-tool`。
- 独立保存依赖能力与兼容性，区分上游兼容性与友画适配状态。
- **任何技能都不会被标记为「完全兼容友画」**；未经实际执行验证一律 `unverified`，依赖 BeefTV 专有能力或外部工具的标为 `needs-adaptation`。

---

## 2. BeefTV 实际接口及数据结构

Base URL：`https://beeftv.cn/api/beeftv/skillhub/v1`（`beeftv.app` 同源同数据），**无需认证**。

| 接口 | 关键点 |
| --- | --- |
| `GET /catalog?page&pageSize` | `{"success":true,"data":{items,page,pageSize,total}}`；**`pageSize` 上限 100**，`limit` 被忽略 |
| `GET /search?q&page&pageSize&target&capability` | 精简条目 + `compatibility` + `verification` |
| `GET /skills/{skillId}/releases/{releaseId}` | 完整 release |
| `GET /skills/{skillId}/releases/{releaseId}/discovery?target&capability` | `release` + `compatibility` + `verification` |
| `GET /skills/{skillId}/releases/{releaseId}/file?path=` | 单文件原始字节，`ETag` = 文件 sha256 |
| `GET /skills/{skillId}/releases/{releaseId}/archive` | ZIP，`ETag` = `archiveSha256` |

- 技能身份：`skillId`；版本身份：`releaseId` + `versionLabel`；内容身份：`contentHash`（整包）+ `archiveSha256`（压缩包）。
- `contentHash` 规则（已用真实数据验证）：`sha256( Σ path + 0x00 + content + 0x00 )`，路径按字节序排序。
- 签名：Ed25519 `attestation{algorithm,keyId,payload,signature}`，公钥需独立下发。**当前线上 7 个技能均无签名。**
- 目录当前只返回每个技能的最新 release；官网 `/skills` 是 SPA，与 API 目录同源，不存在缺口。

完整分析见 `01-SOURCE-ANALYSIS.md`。

---

## 3. 实际同步技能数量

- 上游目录当前 **`total = 7`**，全部通过规范化并可下载校验。
- **未在真实数据库上执行一次完整的 BeefTV 同步任务**（写库路径由 `MockTransport` 覆盖，真实 HTTP 目录拉取单独验证）。

---

## 4. 技能包下载与校验结果

真实下载 + 完整校验 + 存储 + 回读：**7/7 通过，0 失败**。

| skillId | 包大小 | SKILL.md 大小 | 签名 |
| --- | --- | --- | --- |
| `s_a400d1ee…` | 5,165 | 4,562 | unverified |
| `official-storyboard-text` | 1,046 | 1,352 | unverified |
| `official-interview-outline` | 1,044 | 1,325 | unverified |
| `official-material-inventory` | 1,031 | 1,385 | unverified |
| `novel-to-manju-agent` | 201,447 | 12,569 | unverified |
| `ai-drama-reference-art` | 3,098 | 5,345 | unverified |
| `seedance-clip-writer` | 100,475 | 13,231 | unverified |

恶意样本（路径穿越、符号链接、加密标志位、额外条目、摘要/大小/内容哈希不符）全部被拒绝。

---

## 5. 完整修改文件列表

### 新增

| 文件 | 说明 |
| --- | --- |
| `server/agent_server/core/canvas_skill.py` | 模型、上游规范化、路径安全、SKILL.md 解析、内容摘要、能力分类 |
| `server/agent_server/infra/db/canvas_skill.py` | 三张表定义 |
| `server/agent_server/infra/repositories/canvas_skill.py` | 列表/详情/汇总/变更/同步批次/版本/包状态 |
| `server/agent_server/services/canvas_skill_sync.py` | BeefTV 目录同步（复用现有传输与进度） |
| `server/agent_server/services/canvas_skill_package.py` | 下载、校验、验签、存储、回读 |
| `server/agent_server/api/canvas_skills.py` | 客户端 9 个 + 管理 11 个接口 |
| `server/migrations/versions/v2_61.py` | Alembic 迁移（只建新表） |
| `server/migrations/versions/v2_62.py` | 保存每个版本的授权和签名 |
| `server/tests/test_canvas_skills.py` | 15 项测试 |
| `web-next/src/components/admin/canvas-skills-panel.tsx` | 画布技能表格/详情/操作组件 |
| `docs/beeftv-canvas-skills/*.md` | 本套文档 |

### 修改

| 文件 | 改动 |
| --- | --- |
| `server/agent_server/infra/db/schema.py` | 注册三张新表 |
| `server/agent_server/infra/db/migrations.py` | 当前迁移为 `v2_62`，版本为 `2.62` |
| `server/agent_server/core/plugin_catalog.py` | 同步请求/进度的 `sources` 增加 `beeftv`（默认值不变） |
| `server/agent_server/services/plugin_catalog_sync.py` | `run()` 将 `beeftv` 分派给画布技能同步；新增可选 `canvas_sync` 参数 |
| `server/agent_server/api/plugins.py` | 同步接口装配画布技能同步组件 |
| `server/agent_server/app.py` | 注册两个新路由 |
| `server/tests/test_database_migrations.py` | 更新已有迁移版本断言 |
| `docs/api/plugins.md` | 说明 BeefTV 同步入口 |
| `web-next/src/components/admin/plugins-page.tsx` | 新增「插件 / 画布技能」类型页签 |
| `web-next/src/components/admin/plugin-sync-card.tsx` | 新增 BeefTV 快捷同步按钮 |
| `web-next/messages/zh-CN.json`、`messages/en.json` | 新增 `canvasSkill` 命名空间与同步按钮文案 |
| `desktop-workbench/renderer/src/components/admin/plugins-page.tsx` | 新增画布技能页签与基本操作 |
| `CHANGELOG.md` | 「升级须知」与「Web 与 Desktop 界面」各加一条 |

### 同一工作区的 WorkBuddy 变更

```
 M docs/api/resources.md
 M server/agent_server/api/resources.py
```

保留所有已上架资源可见的规则，同步更新了资源接口文档。

---

## 6. 数据库迁移说明

- 从 `v2_60` 依次升级至 `v2_61` 和 `v2_62`。已执行 `v2_61` 的部署只需继续升级。
- 执行方式（沿用现有机制，禁止重置数据库）：

  ```bash
  cd server
  uv run alembic upgrade head
  ```

- `v2_61` 新增三张画布技能表。`v2_62` 仅在技能、版本和摘要匹配时回填授权、签名。没有授权记录的历史版本保留元数据，客户端暂时无法下载。两次迁移都不修改插件目录。
- 写入沿用现有约定：非自增 bigint Snowflake ID、`create_time/update_time/create_by/update_by/deleted` 审计列、软删除、审计流水。
- 新增 `instance_settings` 键 `canvas-skill-clock`（行锁串行分配 ID），不影响 `plugin-catalog-clock`。
- 同步进度复用现有 `plugin-catalog-sync` 键。
- 回退到 `v2_61` 会删除版本授权和签名字段，继续回退到 `v2_60` 会删除三张画布技能表。

---

## 7. 后台操作说明

1. 将数据库升级到 `v2_62` 并重启 Server。
2. Web 后台进入「插件管理」。
3. 点击「同步目录」→ 在弹窗中点击 **「BeefTV 技能市场」**（只拉元数据，不下载技能包）。
4. 同步完成后切到 **「画布技能」** 页签。
5. 列表中可按分类、来源、名称、上下架状态筛选；勾选后可批量上架/下架/批量下载。
6. 点击技能名称打开详情：查看说明、`SKILL.md`、文件目录、版本列表、所需能力与兼容性、下载及校验状态。
7. 单个技能：操作菜单 →「下载技能包」/「重新下载」/「更新版本」/「删除技能」。
8. 上架后，YunCanvas 即可通过 `/api/v2/canvas-skills` 获取。

Desktop 端：进入「插件管理」→ 切换「画布技能」页签，可上下架、下载技能包、更新版本、删除。

可选环境变量：

| 变量 | 说明 |
| --- | --- |
| `AGENT_SERVER_BEEFTV_SKILLHUB_URL` | 覆盖技能市场地址；仅接受无凭据 HTTPS 443 |
| `AGENT_SERVER_BEEFTV_TRUSTED_KEYS` | `{keyId: base64公钥}`；未配置时所有技能保持 `unverified` |

---

## 8. 友画后续接入所需 API 文档

见 `03-API.md`。最小接入路径：

1. `GET /api/v2/canvas-skills` 拉已上架列表。
2. `GET /api/v2/canvas-skills/{id}` 取详情与版本。
3. `GET /api/v2/canvas-skills/{id}/releases/{releaseId}/skill-md` 取 `SKILL.md`。
4. `GET /api/v2/canvas-skills/{id}/releases/{releaseId}/files` 取文件清单。
5. `GET /api/v2/canvas-skills/{id}/releases/{releaseId}/archive` 下载完整包。
6. `GET /api/v2/canvas-skills/{id}/updates?knownReleaseId=…` 检查更新（不触网）。
7. `GET /api/v2/canvas-skills/{id}/compatibility` 判断所需能力与适配状态。

---

## 9. 初版测试结果及未验证事项

以下为 `v2_61` 阶段的历史记录，未覆盖后续修正和 `v2_62` 迁移。

- Server：画布技能 15 项、插件目录回归 6 项、架构边界 2 项、认证 72 项，合计 **95 passed**。
- Server lint：新增/修改文件 **All checks passed**。
- Web：`yarn typecheck`、`yarn protocol:check` 通过；`yarn test` **608 passed / 1 failed**（失败项为侧边栏「专家·技能·连接器」断言，**与本次改动无关**，来自任务开始前工作区已有的未提交改动）。
- Desktop renderer：类型检查通过，**580 passed / 0 failed**。
- 真实 BeefTV：目录 7 条全部拉取成功；7 个技能包全部下载、校验、存储、回读成功。

未验证事项见 `04-TEST-REPORT.md` 第 5 节（未执行 `yarn build`、未做浏览器视觉验收、未在真实库跑完整同步任务、未验证 S3、未验证有签名分支、未验证公网域名/TLS、未覆盖 Android/iOS 等）。

---

## 10. 当前遗留问题与后续建议

### 遗留问题

1. **上游没有签名**：7 个技能全部 `verification = "unverified"`。在 BeefTV 下发 `attestation` 与公钥之前，无法提供签名验证。
2. **签名验证只做身份字段比对**：`verify_attestation()` 校验 Ed25519 签名 + `skillId/releaseId/contentHash/archiveSha256` 一致，未做与上游 `reflect.DeepEqual` 等价的全结构比对（上游当前无签名，无法用真实数据校准）。
3. **`requirements` 全为空**：上游 7 个技能都没有声明能力要求，能力分类完全依赖名称/简介/标签的启发式，可能误判。
4. **压缩包上限收紧到 32 MiB**（上游允许 100 MiB）。当前最大包 201 KB，暂无影响；如未来出现超大技能包需要调整。
5. 迁移版本断言已同步到 `v2_62`，尚未执行验证。
6. **Web `yarn test` 存在 1 项与本次无关的失败**，需要资源同步功能的负责人处理。
7. 画布技能目前只实现了管理、存储与分发，**没有执行引擎**；友画需要自行实现技能执行。

### 后续建议

1. 友画接入时，**先按 `compatibility.yuncanvas.status` 过滤**：`unverified` 的技能需要人工验证后再开放，`needs-adaptation` 的需要先适配。
2. 友画实现执行引擎后，回写实际验证结果，把 `yuncanvas.status` 从 `unverified` 升级为真实结论（需要新增写接口）。
3. 与 BeefTV 确认是否能提供 `attestation` 与公钥下发方式，以便启用签名验证。
4. 与 BeefTV 确认 `requirements` 字段是否会填充；若会，可显著提升能力分类准确度。
5. 考虑为批量下载增加并发上限与进度展示（当前为顺序执行）。
6. Android / iOS 如需画布技能能力，需要单独排期（本次只改 YunControl）。
7. 提交 PR 时，请在 `CHANGELOG.md` 的两条新增条目末尾补上 PR 链接（当前未提交，无 PR 号）。
