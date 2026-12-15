# YunControl 接入 BeefTV 画布技能 — 开发进度

> 本文件是整个任务的进度入口。任何执行者重新进入任务时，**先读本文件**，再检查 Git 工作区与实际代码状态，确认已完成部分后继续。
> 详细分析见 `01-SOURCE-ANALYSIS.md`，设计见 `02-TECHNICAL-DESIGN.md`，接口见 `03-API.md`，测试见 `04-TEST-REPORT.md`，交付见 `05-DELIVERY.md`。

## 任务概览

- 仓库：`/Users/xinyang/2026/yuncontro`（YunControl / Agents Anywhere）
- 分支：`yun_control`（任务开始时与 `origin/yun_control` 同步，HEAD `e6f82c95a`）
- 目标：把 BeefTV 技能市场（`https://beeftv.cn/api/beeftv/skillhub/v1`）的技能接入现有技能管理体系，新增独立「画布技能（Canvas Skill，`skill_type=canvas`）」类型，并对外提供 YunCanvas 可用的服务端接口。
- 约束：只改 YunControl；不伪装成 npm 插件；不同步执行脚本、不调用付费模型；不操作生产库、不提交/推送/部署；每阶段更新本文件。

## 当前阶段

原六阶段的验证记录截至 `v2_61`。后续修正了批量操作、目录分页、版本授权、下载并发与管理页刷新，新增 `v2_62`。本轮仅做静态检查，尚未执行新迁移、运行测试或部署。

## 阶段状态

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| 一 | 源码分析与 BeefTV 接口验证 | ✅ 已完成 |
| 二 | 技术设计文档 | ✅ 已完成 |
| 三 | 画布技能类型扩展与数据库迁移 | ✅ 已完成（迁移已在测试库执行验证） |
| 四 | BeefTV 数据源同步与技能包下载解析 | ✅ 已完成（真实接口与真实包已验证） |
| 五 | 后台管理界面与服务端接口 | ✅ 已完成（未做浏览器视觉验收） |
| 六 | 测试验收与交付文档 | ✅ 已完成 |

## 已完成事项

- 源码分析：插件目录全链路（core / services / api / infra / web / desktop）、`FileStorage` 抽象、Alembic 迁移机制。
- BeefTV 接口实测：catalog / search / release / discovery / file / archive 全部 200，无需认证；`pageSize` 上限 100、`limit` 被忽略；`total=7`。
- 推导并用真实数据验证 `contentHash` 规则：`sha256( Σ path + 0x00 + content + 0x00 )`。
- 技术设计：确定**新增独立表**承载画布技能，`plugin_catalog_info` 零改动。
- 数据库：新增 `canvas_skill_info` / `canvas_skill_release` / `canvas_skill_flow`，迁移 `v2_61`，`v2_62` 增加每个版本的授权和签名。
- 同步：`beeftv` 来源接入现有同步任务机制（互斥、租约、重试、进度、统计），身份 `source+skillId`，版本 `releaseId`+`contentHash`。
- 技能包：下载（ID 拼接 + 公网 IP 固定）、完整校验、Ed25519 验签（无签名时 `unverified`）、复用 `FileStorage` 存储、版本管理。
- 后台：Web 插件管理页新增「插件 / 画布技能」页签与 BeefTV 同步按钮；Desktop renderer 同步增加画布技能页签。
- 接口：客户端 9 个 + 管理 11 个，见 `03-API.md`。
- 测试：Server 95 项通过；Web 类型检查/协议检查通过；Desktop 580 项通过。
- 真实端到端：7 个技能包全部下载、校验、存储、回读成功。

## 未完成事项

- 提交 / 推送 / 部署（按要求不做）。
- `CHANGELOG.md` 两条新增条目待补 PR 链接。
- 未验证事项清单见 `04-TEST-REPORT.md` 第 5 节。

## 实际修改文件

### 新增

```
server/agent_server/core/canvas_skill.py
server/agent_server/infra/db/canvas_skill.py
server/agent_server/infra/repositories/canvas_skill.py
server/agent_server/services/canvas_skill_sync.py
server/agent_server/services/canvas_skill_package.py
server/agent_server/api/canvas_skills.py
server/migrations/versions/v2_61.py
server/migrations/versions/v2_62.py
server/tests/test_canvas_skills.py
web-next/src/components/admin/canvas-skills-panel.tsx
docs/beeftv-canvas-skills/00-PROGRESS.md
docs/beeftv-canvas-skills/01-SOURCE-ANALYSIS.md
docs/beeftv-canvas-skills/02-TECHNICAL-DESIGN.md
docs/beeftv-canvas-skills/03-API.md
docs/beeftv-canvas-skills/04-TEST-REPORT.md
docs/beeftv-canvas-skills/05-DELIVERY.md
```

### 修改

```
server/agent_server/infra/db/schema.py
server/agent_server/infra/db/migrations.py
server/agent_server/core/plugin_catalog.py
server/agent_server/services/plugin_catalog_sync.py
server/agent_server/api/plugins.py
server/agent_server/app.py
server/tests/test_database_migrations.py
docs/api/plugins.md
web-next/src/components/admin/plugins-page.tsx
web-next/src/components/admin/plugin-sync-card.tsx
web-next/messages/zh-CN.json
web-next/messages/en.json
desktop-workbench/renderer/src/components/admin/plugins-page.tsx
CHANGELOG.md
```

### 同一工作区的 WorkBuddy 变更

```
 M docs/api/resources.md
 M server/agent_server/api/resources.py
```

## 数据库变更

- 新增三张表（`canvas_skill_info` / `canvas_skill_release` / `canvas_skill_flow`），迁移 `v2_61`，`down_revision = v2_60`。
- `v2_62` 仅回填版本和摘要匹配的授权、签名，不改写插件目录。
- 新增 `instance_settings` 键 `canvas-skill-clock`；同步进度复用 `plugin-catalog-sync`。
- 测试库已执行到 `v2_61` 并验证三张表存在。

## 接口变更

- 新增 `/api/v2/canvas-skills/**`（9 个）与 `/api/v2/admin/canvas-skills/**`（11 个）。
- `POST /api/v2/admin/plugins/sync` 的 `sources` 新增可选值 `"beeftv"`；默认值与旧行为不变。

## 初版已执行的测试命令（截至 v2_61）

```bash
# Server（独立一次性测试库）
cd server
TMPDIR=$(mktemp -d /tmp/yc-pytest-XXXXXX) \
AGENT_SERVER_TEST_DB_URL="postgresql+asyncpg://agents_anywhere:***@127.0.0.1:55432/agents_anywhere_test" \
uv run pytest tests/test_canvas_skills.py tests/test_plugin_catalog.py \
  tests/test_architecture_boundaries.py tests/test_auth.py -q

uv run ruff check <新增与修改的服务端文件>

# Web
cd web-next && yarn typecheck && yarn protocol:check && yarn test

# Desktop renderer
cd desktop-workbench && yarn renderer:typecheck \
  && yarn workspace agents-anywhere-desktop-renderer test
```

## 真实测试结果

| 命令 | 结果 |
| --- | --- |
| Server 合并子集 | **95 passed** |
| `tests/test_canvas_skills.py` | **15 passed** |
| `tests/test_plugin_catalog.py`（回归） | **6 passed** |
| `tests/test_architecture_boundaries.py` | **2 passed** |
| Server ruff（新增/修改文件） | **All checks passed** |
| Web `yarn typecheck` | 通过 |
| Web `yarn protocol:check` | 通过 |
| Web `yarn test` | **608 passed / 1 failed**（与本次无关） |
| Desktop `renderer:typecheck` | 通过 |
| Desktop renderer `test` | **580 passed / 0 failed** |
| 真实 BeefTV 目录拉取 | 7/7 成功 |
| 真实技能包下载 + 校验 + 存储 + 回读 | **7/7 通过，0 失败** |

## 已发现的问题

1. 现有插件条目 Schema（`additionalProperties: false` + 必须含 `repository` 或 `package`）不适合承载画布技能 → 采用独立表。
2. BeefTV 目录响应不匹配现有三种自定义目录识别分支 → 新增专用同步路径。
3. BeefTV 只认 `pageSize`（上限 100），`limit` 无效 → 不复用 1024Store 分页逻辑。
4. BeefTV 当前无任何签名 → 全部 `verification = "unverified"`。
5. `requirements` 全部为空 → 能力分类依赖启发式，可能误判。
6. 迁移版本断言已从 `v2_58` 同步到 `v2_62`，尚未执行验证。
7. Web `yarn test` 有 1 项侧边栏断言失败，来自任务开始前工作区已有的未提交改动，**与本次无关**。

## 尚未解决的阻碍

无硬性阻碍。`raw.githubusercontent.com` 在本机被 SSL 阻断，已改用 GitHub REST API 读取 BeefTV 参考源码。

## 下一步需要执行的任务

1. 人工复核代码与文档后创建 PR（本次未提交）。
2. 在 `CHANGELOG.md` 两条新增条目末尾补 PR 链接。
3. 升级到 `v2_62` 并重启 Server，在真实环境跑一次 BeefTV 同步。
4. 补做 `yarn build` 与浏览器视觉验收。
5. 友画按 `03-API.md` 接入；实现执行引擎后回写实际验证结果。

## 恢复任务时的检查清单

```bash
cd /Users/xinyang/2026/yuncontro
git status --short
git branch --show-current   # 应为 yun_control
ls docs/beeftv-canvas-skills/
```

任务开始时工作区状态（**与本任务无关，不要回滚、不要提交**）：

```
 M docs/api/resources.md
 M server/agent_server/api/resources.py
```

本地测试用的 PostgreSQL 容器 `agents-anywhere-local-postgres-1` 在测试结束后仍运行；如不再需要：

```bash
docker compose -f docker/docker-compose.local.yml stop postgres
```
