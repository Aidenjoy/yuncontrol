"use client"

import { useEffect, useState } from "react"
import { useAuth } from "@/components/auth/auth-context"
import { PageHeader } from "@/components/pages/page-header"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { Switch } from "@/components/ui/switch"
import { Badge } from "@/components/ui/badge"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from "@/components/ui/dialog"
import { Field, FieldLabel } from "@/components/ui/field"
import { apiClient } from "@/lib/api"

type CatalogItem = { id: string; name: string; displayName: string; summary: string; latestVersion: string; package?: { registry: "npm"; name: string }; categories?: string[]; keywords?: string[] }
type Entry = { id: string; status: "draft" | "published"; item: CatalogItem }
type CatalogPage = { items: Entry[]; total: number }
const example: CatalogItem = { id: "my-plugin", name: "dsh-plugin-example", displayName: "我的插件", summary: "插件说明", latestVersion: "1.0.0", package: { registry: "npm", name: "dsh-plugin-example" }, categories: ["tools"] }

type CanvasSkill = { id: string; name: string; description: string; version: string; author: string; source: string; category: string; status: "draft" | "published"; packageStatus: string; packageError: string; updatedAt: string }
type CanvasPage = { items: CanvasSkill[]; total: number }
type Directory = { view: "plugins"; page: CatalogPage } | { view: "canvas"; page: CanvasPage }

const PAGE_SIZE = 25
const PACKAGE_LABEL: Record<string, string> = { pending: "未下载", downloading: "下载中", verified: "已校验", failed: "校验失败" }

/** Manage the standard catalog metadata and the isolated canvas skills; installation remains entirely in YunWork. */
export function PluginsPage() {
  const { session } = useAuth()
  const token = session?.accessToken
  const [view, setView] = useState<"plugins" | "canvas">("plugins")
  const [directory, setDirectory] = useState<Directory | null>(null)
  const [revision, setRevision] = useState(0)
  const [loadError, setLoadError] = useState("")
  const [q, setQ] = useState("")
  const [category, setCategory] = useState("")
  const [offset, setOffset] = useState(0)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const [editor, setEditor] = useState<Entry | "new" | "import" | null>(null)
  const [text, setText] = useState("")
  const [remove, setRemove] = useState<Entry | CanvasSkill | null>(null)
  const total = directory?.page.total ?? 0

  useEffect(() => {
    let active = true
    setDirectory(null)
    setLoadError("")
    if (!token) return
    /** Refresh the current tab only and recover when a deletion empties its last page. */
    async function load() {
      const params = new URLSearchParams({ q, offset: String(offset), limit: String(PAGE_SIZE) })
      if (view === "plugins") params.set("category", category)
      const options = { token, cache: "no-store" } as const
      const result: Directory = view === "canvas"
        ? { view, page: await apiClient.get<CanvasPage>(`/admin/canvas-skills?${params}`, options) }
        : { view, page: await apiClient.get<CatalogPage>(`/admin/plugins?${params}`, options) }
      if (!active) return
      if (offset && offset >= result.page.total) {
        setOffset(Math.max(0, Math.ceil(result.page.total / PAGE_SIZE) - 1) * PAGE_SIZE)
        return
      }
      setDirectory(result)
    }
    void load().catch(() => {
      if (active) setLoadError(view === "canvas" ? "加载画布技能失败" : "加载插件失败")
    })
    return () => { active = false }
  }, [token, view, q, category, offset, revision])

  /** Keep failed operations visible and refresh from the server after every mutation. */
  async function mutate(action: () => Promise<unknown>) {
    if (busy) return
    setBusy(true); setError("")
    try { await action(); setEditor(null); setRemove(null) }
    catch (cause) { setError(cause instanceof Error ? cause.message : "操作失败") }
    finally { setRevision(current => current + 1); setBusy(false) }
  }

  /** Show a verification failure even when the server returned a skill record with HTTP 200. */
  async function download(id: string) {
    const skill = await apiClient.post<CanvasSkill>(`/admin/canvas-skills/${id}/download`, {}, { token })
    if (skill.packageStatus === "failed") throw new Error(skill.packageError || "技能包下载或校验失败")
  }

  /** Import standard provider pages or an items array; never accept publication flags. */
  async function save() {
    if (!token || !editor) return
    await mutate(async () => {
      const value = JSON.parse(text) as CatalogItem | CatalogItem[] | { items: CatalogItem[] }
      if (editor === "import") {
        const items = Array.isArray(value) ? value : "items" in value ? value.items : null
        if (!items) throw new Error("请输入标准目录页或插件数组")
        return apiClient.post("/admin/plugins/import", { items: items.map(item => ({ item })) }, { token })
      }
      return editor === "new"
        ? apiClient.post("/admin/plugins", { item: value }, { token })
        : apiClient.put(`/admin/plugins/${editor.id}`, { item: value }, { token })
    })
  }

  return <ScrollArea className="h-full w-full bg-background">
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-6 px-8 pb-16 pt-14">
      <PageHeader title="插件管理" description="管理云大师Agent插件目录与画布技能。新条目默认不上架；仅上架条目会出现在自有市场中。" />
      <div className="flex flex-wrap gap-2">
        <Button variant={view === "plugins" ? "default" : "outline"} disabled={busy} onClick={() => { setView("plugins"); setOffset(0); setError("") }}>插件</Button>
        <Button variant={view === "canvas" ? "default" : "outline"} disabled={busy} onClick={() => { setView("canvas"); setOffset(0); setError("") }}>画布技能</Button>
      </div>
      {error ? <p role="alert" className="text-destructive">{error}</p> : null}
      <div className="flex flex-wrap gap-3">
        <Input aria-label="搜索" placeholder="搜索名称或说明" value={q} maxLength={200} onChange={e => { setQ(e.target.value); setOffset(0) }} />
        {view === "plugins" ? <Input aria-label="插件分类" placeholder="分类，例如 tools" value={category} onChange={e => { setCategory(e.target.value); setOffset(0) }} /> : null}
        {view === "plugins" ? <>
          <Button disabled={busy} onClick={() => { setEditor("new"); setText(JSON.stringify(example, null, 2)) }}>新增插件</Button>
          <Button variant="outline" disabled={busy} onClick={() => { setEditor("import"); setText(JSON.stringify({ items: [example] }, null, 2)) }}>导入目录</Button>
        </> : null}
      </div>
      {loadError ? <div role="alert" className="text-destructive">{loadError} <Button variant="outline" onClick={() => setRevision(current => current + 1)}>重试</Button></div>
      : !directory || directory.view !== view ? <p role="status">加载中…</p>
      : directory.view === "canvas" ? <div className="divide-y rounded-lg border">
        {directory.page.items.map(entry => <div key={entry.id} className="flex flex-wrap items-center gap-4 p-4">
          <div className="min-w-0 flex-1">
            <p className="font-medium">{entry.name}</p>
            <p className="text-sm text-muted-foreground">{entry.source} · {entry.author || "—"} · {entry.version || "—"}</p>
            <p className="text-sm">{entry.description}</p>
            {entry.packageError ? <p role="alert" className="text-sm text-destructive">{entry.packageError}</p> : null}
          </div>
          <Badge variant={entry.packageStatus === "verified" ? "default" : entry.packageStatus === "failed" ? "destructive" : "outline"}>{PACKAGE_LABEL[entry.packageStatus] ?? entry.packageStatus}</Badge>
          <Field orientation="horizontal"><FieldLabel htmlFor={`canvas-${entry.id}`}>{entry.status === "published" ? "已上架" : "未上架"}</FieldLabel><Switch id={`canvas-${entry.id}`} checked={entry.status === "published"} disabled={busy} onCheckedChange={checked => token && void mutate(() => apiClient.patch(`/admin/canvas-skills/${entry.id}`, { status: checked ? "published" : "draft" }, { token }))} /></Field>
          <Button variant="outline" disabled={busy} onClick={() => token && void mutate(() => download(entry.id))}>下载技能包</Button>
          <Button variant="outline" disabled={busy} onClick={() => token && void mutate(() => apiClient.post(`/admin/canvas-skills/${entry.id}/update-version`, {}, { token }))}>更新版本</Button>
          <Button variant="destructive" disabled={busy} onClick={() => { setError(""); setRemove(entry) }}>删除</Button>
        </div>)}
        {directory.page.items.length === 0 ? <p className="p-6 text-muted-foreground">{q ? "没有符合条件的画布技能" : "暂无画布技能，请先在 Web 后台同步 BeefTV 技能市场。"}</p> : null}
      </div> : <div className="divide-y rounded-lg border">
        {directory.page.items.map(entry => <div key={entry.id} className="flex flex-wrap items-center gap-4 p-4">
          <div className="min-w-0 flex-1"><p className="font-medium">{entry.item.displayName}</p><p className="text-sm text-muted-foreground">{entry.item.package?.name ?? entry.item.name} · {entry.item.latestVersion}</p><p className="text-sm">{entry.item.summary}</p></div>
          <Field orientation="horizontal"><FieldLabel htmlFor={`plugin-${entry.id}`}>{entry.status === "published" ? "已上架" : "未上架"}</FieldLabel><Switch id={`plugin-${entry.id}`} checked={entry.status === "published"} disabled={busy} onCheckedChange={checked => token && void mutate(() => apiClient.patch(`/admin/plugins/${entry.id}`, { status: checked ? "published" : "draft" }, { token }))} /></Field>
          <Button variant="outline" disabled={busy} onClick={() => { setEditor(entry); setText(JSON.stringify(entry.item, null, 2)) }}>编辑</Button>
          <Button variant="destructive" disabled={busy} onClick={() => { setError(""); setRemove(entry) }}>删除</Button>
        </div>)}
        {directory.page.items.length === 0 ? <p className="p-6 text-muted-foreground">暂无插件</p> : null}
      </div>}
      <div className="flex items-center justify-between"><span>共 {total} 个</span><div className="flex gap-2"><Button variant="outline" disabled={!directory || offset === 0 || busy} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>上一页</Button><Button variant="outline" disabled={offset + PAGE_SIZE >= total || busy} onClick={() => setOffset(offset + PAGE_SIZE)}>下一页</Button></div></div>
    </div>
    <Dialog open={editor !== null} onOpenChange={open => { if (!open && !busy) setEditor(null) }}><DialogContent className="max-h-[90dvh] overflow-auto"><DialogHeader><DialogTitle>{editor === "import" ? "导入插件目录" : "插件资料"}</DialogTitle><DialogDescription>使用 YunWork 标准插件 JSON。插件 ID 创建后不能更改。导入更新已有资料，保留已有上架开关，新记录默认关闭。</DialogDescription></DialogHeader><Field><FieldLabel htmlFor="plugin-json">目录 JSON</FieldLabel><Textarea id="plugin-json" className="min-h-80 font-mono" value={text} onChange={e => setText(e.target.value)} /></Field>{error ? <p role="alert" className="text-destructive">{error}</p> : null}<Button disabled={busy} onClick={() => void save()}>保存</Button></DialogContent></Dialog>
    <Dialog open={remove !== null} onOpenChange={open => { if (!open && !busy) setRemove(null) }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{remove && "item" in remove ? "删除插件" : "删除画布技能"}</DialogTitle>
          <DialogDescription>{remove && "item" in remove
            ? `确认删除「${remove.item.displayName}」？删除后将立即从自有市场查询结果中移除，不会卸载用户已安装的插件。`
            : `确认删除「${remove?.name}」？删除后立即从客户端查询中移除。`}</DialogDescription>
        </DialogHeader>
        {error ? <p role="alert" className="text-destructive">{error}</p> : null}
        <Button variant="destructive" disabled={busy} onClick={() => token && remove && void mutate(() => apiClient.delete(`/admin/${"item" in remove ? "plugins" : "canvas-skills"}/${remove.id}`, { token }))}>确认删除</Button>
      </DialogContent>
    </Dialog>
  </ScrollArea>
}
