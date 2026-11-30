# Admin Connector Connections API

管理员查看当前实例上所有 Connector 的连接状态。页面位于管理后台「数据 → 连接状态」，路由为 `#/admin/connections`。

## GET `/api/v2/admin/connectors`

仅管理员可调用；普通用户返回 403，未登录返回 401。

返回所有未删除（`revoked = 0`）的 Connector，并按服务器当前保持的实时连接覆盖 `status`。正在删除（`revoked = 2`）的设备不计入总数。

响应字段：

| 字段 | 说明 |
| --- | --- |
| `connectors` | `ConnectorView` 数组，字段与普通 `/connectors` 列表一致，`status` 为实时 `online` / `offline` |
| `total` | 未删除 Connector 总数 |
| `online` | 当前在线数量 |
| `offline` | 当前断线数量 |
| `serverTime` | 服务器生成本次快照的时间 |

在线判定复用 Connector presence：本机 WebSocket 连接或 Redis 中有效的在线租约任一成立即为在线。断线设备仍保留记录，`lastSeenAt` 为最后一次在线时间，可能为 `null`。

示例：

```bash
curl -H "Authorization: Bearer <admin-access-token>" \
  https://<server>/api/v2/admin/connectors
```

Web 页面每 30 秒轮询一次该接口，并提供手动刷新与按全部 / 在线 / 断线筛选。该接口只读，不提供断开或删除操作；设备删除仍走现有 `/connectors/{connectorId}` 或云电脑关闭流程。