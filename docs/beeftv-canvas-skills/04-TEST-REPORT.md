# 04 — 测试报告（v2_61 初版）

> 这些结果不覆盖后续代码修正和 `v2_62` 迁移。后续仅做了静态检查。

记录时间：2026-12-15。所有测试均在**独立测试环境**执行，未使用 `.env` 中可能连接生产环境的数据库、Redis、对象存储或模型密钥。

---

## 1. 测试环境

| 项 | 值 |
| --- | --- |
| 数据库 | 本地一次性容器 `agents-anywhere-local-postgres-1`（`docker/docker-compose.local.yml`），库名 `agents_anywhere_test`（含 `test`） |
| 连接串 | `postgresql+asyncpg://agents_anywhere:***@127.0.0.1:55432/agents_anywhere_test` |
| 对象存储 | 测试中未写入真实对象存储；端到端验证使用临时目录的 `LocalFileStorage` |
| 模型 | **未调用任何模型接口** |
| 第三方脚本 | **未安装、未执行任何技能脚本** |
| Git | 未提交、未推送、未部署 |

迁移确认：测试库 `alembic_version = v2_61`，`\dt canvas_skill*` 返回 `canvas_skill_info` / `canvas_skill_release` / `canvas_skill_flow` 三张表。

---

## 2. 已执行的测试命令与真实结果

### 2.1 Server（新增画布技能测试）

```bash
cd server
TMPDIR=$(mktemp -d /tmp/yc-pytest-XXXXXX) \
AGENT_SERVER_TEST_DB_URL="postgresql+asyncpg://agents_anywhere:***@127.0.0.1:55432/agents_anywhere_test" \
uv run pytest tests/test_canvas_skills.py -q
```

结果：**15 passed**。

覆盖：

- 规范化：真实形状的 release 通过；10 类恶意/畸形输入被拒绝（路径穿越、`.env`、`node_modules`、错误摘要、`archiveBytes=0`、超大包、非法 ID、空名称、控制字符）。
- 上游外域 `downloadUrl` 被丢弃（不请求），身份仍保留。
- 路径安全矩阵：15 条恶意路径全部拒绝，4 条正常路径放行。
- 压缩包校验：正常包通过；额外条目、符号链接、空包、摘要/大小/内容哈希不符、**手工构造的加密标志位**全部被拒。
- `SKILL.md` Front Matter 解析；未闭合 Front Matter 被拒。
- 同步（`MockTransport`，不触网）：首次 `created=1`；重复同步 `unchanged=1` 且**不产生重复记录**；新 release `updated=1` 且版本行从 1 增至 2；新技能默认 `draft`；`skill_type='canvas'`。
- 已删除技能再次同步：`created=0, skipped=1`，**不自动恢复**。
- 权限与可见性：未登录/普通用户访问管理接口 401/403；客户端接口未登录 401；`draft` 对客户端不可见（列表 0、详情 404）；上架后可见；未校验包 409；**画布技能不出现在 `/api/v2/plugins/search`**；删除后客户端不可见。
- 批量上下架原子性：3 条成功；含未知 ID 时整批回滚且状态不变。

### 2.2 Server（回归）

```bash
uv run pytest tests/test_plugin_catalog.py tests/test_architecture_boundaries.py -q
```

结果：**8 passed**（插件目录 6 项 + 架构边界 2 项）。原有 1024Store / dshfind 同步、上下架、公共目录协议、导入原子性、并发幂等、旧游标、协议校验均未受影响。

### 2.3 Server（合并子集）

```bash
uv run pytest tests/test_canvas_skills.py tests/test_plugin_catalog.py \
  tests/test_architecture_boundaries.py tests/test_auth.py -q
```

结果：**95 passed**。

### 2.4 Server lint

```bash
uv run ruff check agent_server/core/canvas_skill.py \
  agent_server/infra/db/canvas_skill.py \
  agent_server/infra/repositories/canvas_skill.py \
  agent_server/services/canvas_skill_sync.py \
  agent_server/services/canvas_skill_package.py \
  agent_server/api/canvas_skills.py agent_server/api/plugins.py \
  agent_server/services/plugin_catalog_sync.py agent_server/core/plugin_catalog.py \
  migrations/versions/v2_61.py tests/test_canvas_skills.py
```

结果：**All checks passed**。

### 2.5 Web

```bash
cd web-next
yarn typecheck        # Done in 5.25s
yarn protocol:check   # Done in 0.54s
yarn test
```

结果：`yarn typecheck`、`yarn protocol:check` 通过。`yarn test` **608 passed / 1 failed**。

失败项：

```
not ok 14 - the administration sidebar lists both groups and navigates by section
  location: web-next/test/admin-pages.test.mjs:180
  + '专家·技能·连接器'
```

**该失败与本次改动无关。** `web-next/src/components/admin/admin-sidebar.tsx` 与 `web-next/test/admin-pages.test.mjs` 均不在本次修改文件列表中；侧边栏「专家·技能·连接器」条目来自任务开始前工作区里已存在的未提交改动（`server/agent_server/api/resources.py`、`docs/api/resources.md`）。本次未触碰、未回滚这些文件。

### 2.6 Desktop renderer

```bash
cd desktop-workbench
yarn renderer:typecheck   # Done in 10.52s
yarn workspace agents-anywhere-desktop-renderer test
```

结果：类型检查通过；**580 passed / 0 failed**。

---

## 3. 真实 BeefTV 接口与真实技能包验证

以下均为**真实网络请求**，只访问公开只读接口，未调用付费模型。

### 3.1 接口可用性

| 接口 | 结果 |
| --- | --- |
| `GET /catalog?page=1&pageSize=100` | 200，`total=7`，7 条 |
| `GET /catalog?page=1&pageSize=1000` | 200，`pageSize` 被钳制为 100 |
| `GET /catalog?page=1&limit=200` | 200，`limit` 被忽略，`pageSize=20` |
| `GET /search?q=…` | 200，7 条，`verification=unverified` |
| `GET /skills/{id}/releases/{rid}` | 200 |
| `GET /skills/{id}/releases/{rid}/discovery` | 200，无 `attestation`/`signature`/`review` |
| `GET /skills/{id}/releases/{rid}/file?path=SKILL.md` | 200，`ETag` = 文件 sha256 |
| `GET /skills/{id}/releases/{rid}/archive` | 200，`application/zip`，`ETag` = `archiveSha256` |
| `https://beeftv.app/api/beeftv/skillhub/v1/catalog` | 200，与 `beeftv.cn` 同源同数据 |

全部**无需认证**。

### 3.2 规范化（真实 7 条上游数据）

`normalize_beeftv_release()` 对全部 7 条真实 release 通过：

| skillId | 版本 | 分类 | YunCanvas 状态 |
| --- | --- | --- | --- |
| `s_a400d1ee…` | 1.0.2 | `external-tool` | `needs-adaptation` |
| `official-storyboard-text` | 1.0.0 | `director` | `unverified` |
| `official-interview-outline` | 1.0.0 | `director` | `unverified` |
| `official-material-inventory` | 1.0.0 | `prompt` | `unverified` |
| `novel-to-manju-agent` | 1.1.0 | `director` | `unverified` |
| `ai-drama-reference-art` | 1.0.0 | `image` | `unverified` |
| `seedance-clip-writer` | 9.3.0 | `video` | `unverified` |

**没有任何技能被标记为完全兼容友画。**

### 3.3 真实技能包下载 + 完整校验 + 存储 + 回读

通过 `CanvasSkillPackageService.download()`（真实 `pin_public_https` + 真实 `LocalFileStorage`）：

```
OK   s_a400d1ee6a5b5442598daa79   bytes=   5165 md=  4562 ver=unverified
OK   official-storyboard-text     bytes=   1046 md=  1352 ver=unverified
OK   official-interview-outline   bytes=   1044 md=  1325 ver=unverified
OK   official-material-inventor   bytes=   1031 md=  1385 ver=unverified
OK   novel-to-manju-agent         bytes= 201447 md= 12569 ver=unverified
OK   ai-drama-reference-art       bytes=   3098 md=  5345 ver=unverified
OK   seedance-clip-writer         bytes= 100475 md= 13231 ver=unverified

verified=7 failed=0
```

每一项都通过了：字节数 == `archiveBytes`、`sha256 == archiveSha256`、ZIP 条目数 == 清单数、逐文件大小与 sha256、条目名必须在清单中、非目录/非符号链接/非加密、解压总量上限、`SKILL.md` 存在且为合法 UTF-8、`ContentDigest` == `contentHash`、Front Matter 解析。

**7 个包全部 `verification = "unverified"`** —— 上游没有 `attestation`，按要求未标记为已验证。

`contentHash` 规则经真实数据验证：`sha256( Σ path + 0x00 + content + 0x00 )`（路径字节序）。

---

## 4. 验收项对照

| # | 验收项 | 结果 |
| --- | --- | --- |
| 1 | 原有技能管理功能不受影响 | ✅ 插件目录 6 项回归通过；公共目录协议未改 |
| 2 | 原有 1024Store、dshfind 同步不受影响 | ✅ 未改动其代码路径；默认 `sources` 仍为两者 |
| 3 | BeefTV 目录能够真实拉取 | ✅ 真实请求全部 200，`total=7` |
| 4 | 多页技能能够完整同步 | ⚠️ 仅有单页实测记录。现有 Mock 的 `total=1`，未覆盖多页和中途截断 |
| 5 | 画布技能类型正确 | ✅ `skill_type='canvas'`，DB CHECK 约束强制 |
| 6 | 重复同步不产生重复记录 | ✅ `unchanged=1`，记录数仍为 1 |
| 7 | 技能更新正确识别版本 | ✅ 新 `releaseId` → `updated=1`，版本行 1→2 |
| 8 | 下载及文件完整性校验正确 | ✅ 真实 7 包全部通过 |
| 9 | 恶意压缩包和非法 URL 被拒绝 | ✅ 路径穿越/符号链接/加密/额外条目/摘要不符全部拒绝；外域 `downloadUrl` 被丢弃 |
| 10 | 上下架及权限控制正确 | ✅ 401/403/404/409 边界全部覆盖 |
| 11 | 普通客户端无法获取未上架技能 | ✅ 列表 0、详情 404 |
| 12 | 原有客户端不会将画布技能当作 npm 插件安装 | ✅ 画布技能不在 `plugin_catalog_info`，`/api/v2/plugins/search` 返回空 |
| 13 | 后台搜索、筛选、分页、同步进度显示正常 | ⚠️ 类型检查通过、组件已实现，**未做浏览器视觉验收** |
| 14 | 上游不可用时已同步数据仍可正常查询 | ✅ 查询接口不请求上游；`/updates` 明确不触网 |
| 15 | 新增数据库迁移不破坏历史数据 | ✅ 只建新表；`plugin_catalog_info` 零改动；测试库迁移到 `v2_61` 成功 |
| 16 | 前端类型检查、构建及相关后端测试通过 | ✅ 类型检查/协议检查/后端测试通过；⚠️ **未执行 `yarn build`** |

---

## 5. 未验证事项（如实记录）

1. **未执行 `yarn build`**（Web 与 Desktop renderer 均只做了类型检查和单元测试）。
2. **未做浏览器视觉验收**：画布技能页签、详情抽屉、BeefTV 同步按钮未在真实浏览器中目视确认。
3. **未在真实数据库上跑完整的 BeefTV 同步任务**：写库路径通过 `MockTransport` 验证；真实 HTTP 目录拉取单独验证（§3.1），但未把两者串成一次真实任务。
4. **未验证真实对象存储（S3）**：端到端下载使用临时目录的 `LocalFileStorage`。
5. **未验证签名验证链路**：上游当前无 `attestation`，`verify_attestation()` 的「有签名」分支未被真实数据触发；无签名时返回 `unverified` 已验证。
6. **未验证加密 ZIP 的真实解密场景**：加密标志位拦截已用手工构造的字节验证（§2.1），未使用真实加密包。
7. **未验证公网域名 / TLS 证书 / 反向代理**下的客户端访问。
8. **未验证移动端**：Android / iOS 未包含画布技能能力（本次只改 YunControl）。
9. **未验证批量下载的并发与超时行为**：仅实现顺序执行，未做压测。
10. **未验证 `bulk-download` 与目录同步同时进行时的资源竞争**。
11. `tests/test_database_migrations.py:1031` 仍断言 `CURRENT_SCHEMA_REVISION == "v2_58"`，与 `migrations.py` 的 `v2_61` 不一致 —— **任务开始前即已存在的问题**（当时为 `v2_60`），本次未修改该测试。

## 6. 已知环境问题

在默认临时目录下运行 pytest 会因沙箱 `mkdir` 垫片报 `FileExistsError`（`pytest-of-*` 目录已存在时 `exist_ok=True` 未生效）。使用全新 `TMPDIR`（`mktemp -d`）后正常。这是运行环境问题，与代码无关。

本地测试用的 PostgreSQL 容器 `agents-anywhere-local-postgres-1` 在测试结束后仍处于运行状态；如不再需要可执行
`docker compose -f docker/docker-compose.local.yml stop postgres`。
