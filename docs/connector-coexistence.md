# DSH 与云大师独立 Connector

## 修改范围

1. `yunwork-new/yunwork-shell/scripts/prepare-yunwork-anywhere.mjs` 删除扩大 Bridge 目录条件的打包补丁，并核对随包 Connector 的目录实现与源码一致。
2. `yunwork-remote-control/scripts/bundle-connector.ts` 删除同类打包补丁；其受版本管理的 Connector 快照保留 `YUNWORK_HOME` 适配，但不再用进程品牌覆盖请求的 Runtime 类型。
3. 两个插件启动 Connector 时传入现有 `<stateRoot>/connector` 作为 `AA_CONNECTOR_SCOPE`。该作用域内分别维护所有权、ID 历史、Router、控制通道和日志，不迁移既有状态与绑定。
4. 取得作用域所有权后才发布 Bridge；竞争失败的子进程只返回原有 Control RPC 冲突。Bridge 发布端、读取端、监听端使用 Host 的独立目录；停止时按 instanceId 校验后注销。
5. 注册身份互斥阻止同一个服务器上的 connectorId 在多个作用域并发运行；原生资源互斥阻止两个 Connector 同时使用 Provider 已声明的同一原生目录或 endpoint，清理失败时保留互斥。
6. 产品插件重新登录时保留已有私有绑定，只使用自身的 ID 历史；未指定作用域的 CLI、Desktop 仍使用原有默认记录和共享注册表。

## Runtime 与目录兼容

- 云大师内置 Bridge 继续使用 `DSH_HOME` 指向 `.yunwork`，其 Runtime 类型为 `yunwork`。
- DSH 安装的 `@yundashi/dsh-remote-control@1.0.9` 默认 Runtime 类型同样是 `yunwork`；保留该语义，继续用 `YUNWORK_HOME` 指向其 `.dsh` 数据目录，不把旧会话改成另一个 Runtime 类型。
- 所有权作用域来自各自状态目录，不来自相同的 Runtime 类型字符串。两套 `yunwork` 适配器因此仍可独立服务各自原生 Host。
- 不改变 connectorId、installationId、账号和 token；已有发现文件在正常启动时由本实例重新发布，未执行清空或迁移。
- 若旧配置要求一个产品的 Connector 承载另一个产品的 Bridge，现在会明确返回不可用，不迁移或删除该配置；这类跨产品承载需改由所属产品的独立 Connector 提供。两个作用域若配置同一原生目录，也会明确冲突，不能同时驱动同一份资源。
- 无需修改服务端连接注册、心跳、租约及重连机制；也无需数据库迁移。

## 涉及文件

- yunwork-new：`yunwork-shell/scripts/prepare-yunwork-anywhere.mjs`。
- yuncontrol：`connector/connector/cli.py`、`core/runtime_owner.py`、`mesh/host.py`、`mesh/hub.py`、`runtime_protocol/supervisor.py`、新增 `runtime_protocol/resource_lease.py`、`runtimes/dsh/bridge/host.py`、`runtimes/dsh/discovery.py`、`runtimes/dsh/provider_config.py`、`runtimes/yunwork/provider.py`（后九项均相对 `connector/connector/`）。
- yuncontrol 插件：`dsh-bridge-next/src/host/account/binding.ts`、`config.ts`、`connector/process.ts`（后两项相对 `dsh-bridge-next/src/host/`）。
- yuncontrol 文档：`contracts/local-machine/2.0/README.md`、`CHANGELOG.md`、本文。
- yunwork-remote-control：`scripts/bundle-connector.ts`、`src/host/account/binding.ts`、`src/host/connector/process.ts`、`README.md`；`bundled-connector/connector/` 中同步了上述共用 Connector 文件（保留插件既有的 YunWork Provider 与 ACP 差异），`provider_config.py` 保留插件的 `YUNWORK_HOME` 适配并修正发现隔离。

## 已执行检查

| 检查 | 结果 |
| --- | --- |
| 第一阶段：两份生成的 Connector 产物在 YunWork 环境下分别解析 dsh / yunwork 发现文件 | 通过，两个路径不同 |
| yuncontrol 所有权、控制、并发、Bridge、重连与 Supervisor 既有测试 | 117 项通过 |
| 对远程插件 Connector 快照运行同组测试 | 117 项通过 |
| Codex、Claude、DSH Provider、Runtime 控制、同步、隔离与 Host 补充回归 | 181 项通过（与前组有部分重叠） |
| 账号、绑定、日志、存储与设备记录前端单元回归 | 30 项通过 |
| Connector 子进程与运行时所有权前端集成回归 | 23 项通过 |
| 两份插件的重新登录保留私有 connectorId / installationId / token | 临时数据检查通过 |
| 原生资源互斥：不同目录共存、相同目录冲突、释放后重试 | 临时实例检查通过 |
| 两份插件 Host / Client 类型检查与构建 | 通过；远程插件在临时构建副本复用现有依赖 |
| yuncontrol Bridge 构建产物检查 | 通过 |
| npm 包解包，核对 Host 作用域及关键 Connector 文件与源码一致 | 通过；临时验证包未发布 |
| 从最终 npm 包解包启动两份真实 Connector / Router，验证双启动顺序、跨作用域重复身份拒绝、独立发现与退出重启 | 通过；后端仅为本机 503 测试桩，不代表云端在线 |
| 各仓库 diff 格式检查；本次修改涉及模块的静态检查 | diff 检查通过；runtime_owner.py 有既有 TRY004，HEAD 原文亦可复现，其余相关文件通过 |

远程插件的完整 `check-build.ts` 在“Missing button: 远程控制”处失败；在相同依赖下，未修改的客户端源码同样失败（当前按钮文案为「云大师远程控制」，检查仍期待原文案），未通过修改断言掩盖问题。`check-connector-sync.ts` 还报告原有 ACP / Provider / 依赖快照漂移，本次未整体升级这些无关模块。因此完整发布门禁不能标为通过。

## 验证边界

- 已验证两份实际 Connector 的 CLI、Router 和 Control RPC，在临时数据目录中按两种顺序启动、同作用域拒绝重复启动、独立读取配置与发现文件、退出及重启不影响另一端。
- 已从最终 npm 产物解包后重复验证两种启动顺序、同作用域拒绝、跨作用域重复身份拒绝和退出重启；运行文件、配置和测试注册记录全部使用隔离临时目录，后端为本机测试桩。
- 这些检查不等同于完整图形客户端、真实云端远程任务或持续 30 分钟验收。发布前必须使用包含修复的云大师应用和远程控制插件，在现有账号下完成下面的检查。

## 客户端验收清单（未完成）

1. 分别单独启动 DSH 和云大师，确认登录、插件加载、已有会话与远程控制正常。
2. 分别按 DSH→云大师、云大师→DSH 顺序启动，核对两个 Python Connector PID、作用域记录、Bridge endpoint 和服务端 connectorId。
3. 两端分别执行有不同标记的远程任务，核对会话归属、任务结果、状态、审批和中断不串线。
4. 分别退出、重启、重新连接其中一端，另一端任务与连接不中断；账号绑定 ID 不变。
5. 两端持续运行至少 30 分钟，检查 Bridge、Connector、服务端日志，无交替发布、循环重连或非预期断连。
6. 回归重新登录、原有插件、历史会话、文件和终端等现有功能。

## 发布要求

- 重新打包云大师客户端，使内置 Bridge 和 Connector 均来自修复后的源码。
- 重新构建、发布远程控制插件，并在 DSH 中更新；仅更新云大师不能保证两个独立 Connector 共存。
- 不使用直接修改 `/Applications` 或已安装 `node_modules` 的方式交付修复。
- 未安装两份修复产物前，不应将当前旧客户端持续运行的结果计入修复验收。
