# 能力资源目录

客户端 GET /api/v2/resources，支持 q、kind、category、recommended、limit、offset，仅返回已上架资源，推荐项优先。

管理端 /api/v2/admin/resources 支持 GET 列表、POST 新建、PATCH /{id} 编辑、PATCH /bulk 批量运营、POST /sync 同步。kind 为 expert、team、skill、connector。address 接受 HTTP/HTTPS 文件地址（含 OSS）或接入地址。连接器的 servers 保留接入描述。

同步按来源和上游标识去重，更新有变化的元数据，不删除上游缺失的条目。管理员编辑覆盖同名上游字段，发布和推荐完全由管理员控制。


GitCode 读取仓库目录树、专家清单、技能元数据和连接器目录，专家及技能的默认地址指向仓库对应目录。GitHub 读取公开连接器 JSON。相同连接器 ID 优先使用 GitHub 元数据。连接器接入信息只保留 URL、名称、传输方式，服务器不会运行 stdio 命令或检测接入地址。部分来源失败时，响应的 errors 按来源报告失败，其他来源仍可完成同步。

存储复用实例设置，按独立键保存资源目录，无需数据库迁移。上线需同步部署 Server 与 Web。OSS 对象可通过可访问的 HTTP/HTTPS 地址接入。
