# 专家·技能·连接器

接口前缀为 `/api/v2`。下文示例中的相对路径拼接到实际部署域名。

| 用途 | 方法和路径 | 鉴权 | 成功响应 |
| --- | --- | --- | --- |
| 客户端查询已上架资源 | GET /api/v2/resources | 无需登录 | 200，分页对象 |
| 后台查询全部资源 | GET /api/v2/admin/resources | 管理员 | 200，分页对象 |
| 手动新增资源 | POST /api/v2/admin/resources | 管理员 | 201，资源对象 |
| 编辑资源 | PATCH /api/v2/admin/resources/{id} | 管理员 | 200，资源对象 |
| 批量上下架、设为或取消推荐 | PATCH /api/v2/admin/resources/bulk | 管理员 | 200，更新数量 |
| 同步两个上游目录 | POST /api/v2/admin/resources/sync | 管理员 | 200，同步统计 |

管理接口携带 `Authorization: Bearer <accessToken>`。有 JSON 请求体时发送 `Content-Type: application/json`。列表响应设置 `Cache-Control: no-store`。

## 列表查询与分页

公开接口只返回已上架资源，管理接口同时返回已上架和未上架资源。两个接口使用相同的筛选参数。

| 参数 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `kind` | string | 省略 | `expert` 专家、`team` 专家团、`skill` 技能、`connector` 连接器。查看全部时省略 |
| `q` | string | 空 | 最多 200 字符，对名称、简介和资源 ID 做不区分大小写的包含匹配 |
| `category` | string | 空 | 最多 120 字符，按分类值精确匹配 |
| `recommended` | boolean | 省略 | `true` 仅推荐，`false` 仅非推荐；省略返回两者 |
| `limit` | integer | 50 | 每页 1–100 条 |
| `offset` | integer | 0 | 跳过的记录数，不能小于 0 |

`kind` 表示资源类型，`category` 是资源自己的分类文本。切换标签或筛选条件时将 `offset` 重置为 0。结果先按推荐优先排序，再按名称和 ID 排序。`total` 是筛选后、分页前的总数。

```http
GET /api/v2/resources?kind=connector&recommended=true&limit=20&offset=0
```

```json
{
  "items": [
    {
      "id": "connector:example",
      "name": "示例连接器",
      "kind": "connector",
      "category": "效率工具",
      "summary": "查询示例数据",
      "address": "https://example.com/mcp",
      "source": "github",
      "published": true,
      "recommended": true,
      "servers": [
        {"url": "https://example.com/mcp", "transport": "streamable-http", "name": "example"}
      ]
    }
  ],
  "total": 1
}
```

| 字段 | 类型 | 前端处理 |
| --- | --- | --- |
| `id` | string | 资源唯一标识。作为列表 key 或编辑路径参数，路径中用 `encodeURIComponent(id)` |
| `name`, `kind` | string | 资源名称及类型 |
| `category`, `summary`, `address` | string | 分类、简介、下载或接入地址，可能为空字符串 |
| `source` | string | `manual` 手动录入、`gitcode`、`github` |
| `published`, `recommended` | boolean | 上架及推荐状态。公开列表的 `published` 恒为 `true` |
| `servers` | array，可缺省 | 同步条目携带接入描述。元素含 `url`、`transport`、`name`，并可带内容协商用的 `headers`。URL 可能为空，名称可能为 `null` |
| `version`, `vendor`, `icon`, `expertType`, `teamInfo` | 可缺省 | 源目录提供时返回。展示前判断字段是否存在及实际类型 |
| `tags` | string[]，可缺省 | 将上游多语言标签转换为展示文本并去重 |
| `authMode`, `needsSetup` | string / boolean，可缺省 | 分别表示上游声明的鉴权方式和是否需要设置 |

`address` 支持 HTTP/HTTPS，可能指向资源文件、仓库目录或服务端点。按资源类型和实际地址决定是否显示下载或接入操作。连接器的 `servers` 不包含 stdio 命令；没有 URL 的条目不能通过此接口直接连接。

## 新增和编辑

`POST /api/v2/admin/resources` 与 `PATCH /api/v2/admin/resources/{id}` 使用同一请求体。编辑时提交完整的可编辑字段，省略 `category`、`summary` 或 `address` 会保存为空字符串。

```json
{
  "name": "调价助手",
  "kind": "skill",
  "category": "门店运营",
  "summary": "辅助门店调价",
  "address": "https://example-bucket.oss-cn-beijing.aliyuncs.com/resources/pricing.zip"
}
```

| 字段 | 约束 |
| --- | --- |
| `name` | 必填，1–200 字符 |
| `kind` | 必填，四种资源类型之一 |
| `category` | 可选，最多 120 字符 |
| `summary` | 可选，最多 5000 字符 |
| `address` | 可选，最多 4096 字符。非空时需为完整 HTTP/HTTPS 地址，支持 OSS 和查询参数，不接受嵌入凭据、片段、空白、反斜杠或非法端口 |

新增返回完整资源对象，`source` 为 `manual`，默认未上架、未推荐。编辑返回更新后的资源对象，上架和推荐通过批量接口调整。

## 批量上下架和推荐

`PATCH /api/v2/admin/resources/bulk` 同时支持单条和批量操作。`ids` 接受 1–200 个 ID。至少提交一个状态字段，传 `false` 表示下架或取消推荐，省略某项表示保留原状态。

```json
{
  "ids": ["connector:example"],
  "published": true,
  "recommended": true
}
```

成功返回 `{"updated": 1}`，按去重后的 ID 计数。任一 ID 不存在时返回 404，整个批次不生效。推荐状态与上架状态独立，未上架的推荐资源仍不出现在公开目录。

## 同步上游目录

`POST /api/v2/admin/resources/sync` 无必填请求体。服务端完成两个来源的读取和保存后返回结果，前端等待期间可将同步按钮置为加载状态，收到结果后刷新列表。

```json
{
  "created": 12,
  "updated": 3,
  "unchanged": 20,
  "failed": 1,
  "errors": {"github": "TimeoutError"}
}
```

- `created`、`updated`、`unchanged` 分别表示新增、更新和没有变化的资源数。
- `failed` 是单条元数据转换失败数。来源级失败单独放在 `errors`，键为 `gitcode` 或 `github`。HTTP 200 时仍需检查该对象，其他来源可能已成功入库。
- GitCode 来源包含专家、专家团、技能及连接器。GitHub 来源提供连接器。相同连接器 ID 优先使用 GitHub 元数据。
- 同步只保存目录元数据与地址，新资源默认下架且未推荐。重复同步保留管理员编辑、上下架及推荐状态，上游缺失的条目仍保留。

## 错误处理

| HTTP 状态 | 前端处理 |
| --- | --- |
| 401 | 登录状态无效或缺少凭证，进入登录流程 |
| 403 | 当前账号缺少管理员权限 |
| 404 | 资源不存在，刷新列表后重新选择 |
| 422 | 检查字段、筛选参数或批量请求。FastAPI 的 `detail` 可能是字符串或字段错误数组 |

能力资源使用独立目录存储，部署无需数据库迁移。

## 上游图标与接入信息

同步会读取专家头像、技能图标和连接器图标。接口的 `icon` 仍是字符串，可以是 emoji 或图片 URL。GitCode 仓库内的图片通过 YunControl 的 `GET /api/v2/resources/icon` 按需提供，目录同步只保存图片路径。

专家的本地化简介和分类、技能的本地化简介，以及 GitCode 连接器的 HTTP 服务配置在重新同步后生效。连接器仍通过 `servers` 返回 HTTP URL、传输方式和公开的内容协商请求头。本机命令、凭据和密钥由客户端的专用接入流程处理，目录不会把网页地址或纯本机命令伪装成可直接接入的 HTTP 服务。
