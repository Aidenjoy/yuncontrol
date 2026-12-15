"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import { useTranslations } from "next-intl"
import {
  ChevronLeft,
  ChevronRight,
  Download,
  MoreHorizontal,
  RefreshCw,
  Search,
  Sparkles,
} from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Switch } from "@/components/ui/switch"
import { Checkbox } from "@/components/ui/checkbox"
import { Badge } from "@/components/ui/badge"
import {
  Table,
  TableHeader,
  TableRow,
  TableHead,
  TableBody,
  TableCell,
} from "@/components/ui/table"
import {
  Select,
  SelectTrigger,
  SelectValue,
  SelectContent,
  SelectGroup,
  SelectItem,
} from "@/components/ui/select"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
} from "@/components/ui/dropdown-menu"
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog"
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetDescription,
} from "@/components/ui/sheet"
import { apiClient } from "@/lib/api"

export type CanvasSkillFile = {
  path: string
  sha256: string
  size: number
  mimeType: string
}
export type CanvasSkillRelease = {
  id: string
  releaseId: string
  version: string
  contentHash: string
  archiveSha256: string
  archiveBytes: number
  fileManifest: CanvasSkillFile[]
  packageStatus: string
  packageError: string
  verification: string
  createdAt: string
  updatedAt: string
}
export type CanvasSkill = {
  id: string
  skillKey: string
  skillType: string
  source: string
  sourceId: string
  releaseId: string
  name: string
  description: string
  version: string
  author: string
  license: string
  category: string
  tags: string[]
  requirements: string[]
  requirementNotes: string
  sourceUrl: string
  compatibility: {
    capabilityCategory?: string
    requiredCapabilities?: string[]
    externalDependencies?: string[]
    yuncanvas?: { status?: string; reasons?: string[] }
  }
  verification: string
  status: "draft" | "published"
  packageStatus: string
  packageError: string
  createdAt: string
  updatedAt: string
}
type CanvasSkillDetail = CanvasSkill & {
  rawMetadata: Record<string, unknown>
  releases: CanvasSkillRelease[]
}
type Page = { items: CanvasSkill[]; total: number }
type Summary = {
  total: number
  published: number
  draft: number
  verifiedPackages: number
  categories: string[]
  sources: string[]
}
type Confirmation =
  | { kind: "delete"; entry: CanvasSkill }
  | { kind: "bulk"; status: "draft" | "published"; ids: string[] }

/** Server-side enumerations; unknown values fall back to the raw identifier. */
const CAPABILITIES = [
  "prompt",
  "image",
  "video",
  "director",
  "canvas-node",
  "timeline",
  "external-tool",
] as const
const PACKAGE_STATES = [
  "pending",
  "downloading",
  "verified",
  "failed",
] as const
const VERIFICATIONS = ["unverified", "verified"] as const

/** Keep filters and pagination when the shared catalog sync job finishes. */
export function CanvasSkillsPanel({
  token,
  syncRevision = 0,
}: {
  token: string
  syncRevision?: number
}) {
  const t = useTranslations("canvasSkill")
  const [page, setPage] = useState<Page>({ items: [], total: 0 })
  const [summary, setSummary] = useState<Summary | null>(null)
  const [q, setQ] = useState("")
  const [query, setQuery] = useState("")
  const [category, setCategory] = useState("all")
  const [source, setSource] = useState("all")
  const [status, setStatus] = useState("all")
  const [limit, setLimit] = useState(20)
  const [offset, setOffset] = useState(0)
  const [loading, setLoading] = useState(true)
  const [revision, setRevision] = useState(0)
  const [loadError, setLoadError] = useState("")
  const [error, setError] = useState("")
  const [notice, setNotice] = useState("")
  const [busy, setBusy] = useState(false)
  const [details, setDetails] = useState<CanvasSkill | CanvasSkillDetail | null>(null)
  const [detailError, setDetailError] = useState("")
  const [markdown, setMarkdown] = useState("")
  const [confirmation, setConfirmation] = useState<Confirmation | null>(null)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const operation = useRef(false)
  const request = useRef(0)
  const detailRequest = useRef(0)

  useEffect(() => {
    const timer = setTimeout(() => {
      setQuery(q)
      setOffset(0)
    }, 250)
    return () => clearTimeout(timer)
  }, [q])

  /** Only publish results for the latest page and filter combination. */
  const load = useCallback(async () => {
    const id = ++request.current
    setLoading(true)
    setLoadError("")
    setSelected(new Set())
    const params = new URLSearchParams({
      q: query,
      limit: String(limit),
      offset: String(offset),
    })
    if (category !== "all") params.set("category", category)
    if (source !== "all") params.set("source", source)
    if (status !== "all") params.set("status", status)
    try {
      const [next, stats] = await Promise.all([
        apiClient.get<Page>(`/admin/canvas-skills?${params}`, {
          token,
          cache: "no-store",
        }),
        apiClient.get<Summary>("/admin/canvas-skills/summary", {
          token,
          cache: "no-store",
        }),
      ])
      if (id !== request.current) return
      if (offset && !next.items.length) {
        setOffset(Math.max(0, Math.ceil(next.total / limit) * limit - limit))
        return
      }
      setPage(next)
      setSummary(stats)
    } catch (cause) {
      if (id === request.current) {
        setPage({ items: [], total: 0 })
        setLoadError(cause instanceof Error ? cause.message : t("loadFailed"))
      }
    } finally {
      if (id === request.current) setLoading(false)
    }
  }, [token, query, limit, offset, category, source, status, t])

  useEffect(() => {
    void load()
    return () => {
      request.current++
    }
  }, [load, revision, syncRevision])

  /** Serialize writes and let the current filters drive the subsequent refresh. */
  async function mutate(action: () => Promise<unknown>) {
    if (operation.current) return
    operation.current = true
    setBusy(true)
    setNotice("")
    setError("")
    try {
      const result = await action()
      setNotice(
        typeof result === "object" &&
          result !== null &&
          "queued" in result &&
          typeof result.queued === "number"
          ? t("downloadQueued", { count: result.queued })
          : t("saved"),
      )
      setConfirmation(null)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : t("saveFailed"))
    } finally {
      // Failed downloads also persist their status and error on the server.
      setRevision((current) => current + 1)
      operation.current = false
      setBusy(false)
    }
  }

  /** A successful HTTP response can still describe a failed package verification. */
  async function download(id: string) {
    const skill = await apiClient.post<CanvasSkillDetail>(
      `/admin/canvas-skills/${id}/download`,
      {},
      { token },
    )
    if (skill.packageStatus === "failed")
      throw new Error(skill.packageError || t("downloadFailed"))
  }

  /** Keep each detail and its SKILL.md tied to the same open drawer. */
  async function openDetails(entry: CanvasSkill) {
    const id = ++detailRequest.current
    setDetails(entry)
    setMarkdown("")
    setDetailError("")
    try {
      const detail = await apiClient.get<CanvasSkillDetail>(
        `/admin/canvas-skills/${entry.id}`,
        { token, cache: "no-store" },
      )
      if (id !== detailRequest.current) return
      setDetails(detail)
      if (detail.packageStatus === "verified") {
        const body = await apiClient.get<{ content: string }>(
          `/admin/canvas-skills/${entry.id}/releases/${detail.releaseId}/skill-md`,
          { token, cache: "no-store" },
        )
        if (id === detailRequest.current) setMarkdown(body.content)
      }
    } catch (cause) {
      if (id === detailRequest.current)
        setDetailError(cause instanceof Error ? cause.message : t("loadFailed"))
    }
  }

  /** Isolate a new confirmation from errors left by an earlier operation. */
  function confirmAction(next: Confirmation) {
    setError("")
    setConfirmation(next)
  }

  const filter = (setter: (value: string) => void, value: string) => {
    setter(value)
    setOffset(0)
    setSelected(new Set())
  }
  const allSelected =
    page.items.length > 0 && page.items.every((entry) => selected.has(entry.id))
  const packageLabel = (value: string) =>
    (PACKAGE_STATES as readonly string[]).includes(value)
      ? t(`package.${value}` as "package.pending")
      : value
  const capabilityLabel = (value: string) =>
    (CAPABILITIES as readonly string[]).includes(value)
      ? t(`capability.${value}` as "capability.prompt")
      : value
  const verificationLabel = (value: string) =>
    (VERIFICATIONS as readonly string[]).includes(value)
      ? t(`verificationState.${value}` as "verificationState.unverified")
      : value
  const capability = details?.compatibility?.capabilityCategory

  return (
    <div className="flex flex-col gap-4">
      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
        {(["total", "published", "draft", "verifiedPackages"] as const).map(
          (key) => (
            <div key={key} className="rounded-lg border bg-card p-4">
              <p className="text-xs text-muted-foreground">{t(`stats.${key}`)}</p>
              <p className="mt-1 text-2xl font-semibold tabular-nums">
                {summary ? summary[key].toLocaleString() : "—"}
              </p>
            </div>
          ),
        )}
      </div>
      {error || loadError ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-destructive/30 p-3 text-sm text-destructive"
        >
          <span>{error || loadError}</span>
          <Button
            variant="outline"
            onClick={() => {
              setError("")
              void load()
            }}
          >
            {t("retry")}
          </Button>
        </div>
      ) : null}
      {notice ? (
        <p role="status" className="text-sm text-muted-foreground">
          {notice}
        </p>
      ) : null}
      <section className="min-w-0 rounded-lg border bg-card">
        <div className="flex flex-col gap-3 border-b p-4">
          <Tabs value={status} onValueChange={(value) => filter(setStatus, value)}>
            <TabsList variant="line">
              <TabsTrigger value="all">{t("all")}</TabsTrigger>
              <TabsTrigger value="published">{t("published")}</TabsTrigger>
              <TabsTrigger value="draft">{t("draft")}</TabsTrigger>
            </TabsList>
          </Tabs>
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-48 flex-1">
              <Search
                aria-hidden
                className="pointer-events-none absolute left-3 top-2.5 size-4 text-muted-foreground"
              />
              <Input
                className="h-9 pl-9"
                aria-label={t("search")}
                placeholder={t("search")}
                maxLength={200}
                value={q}
                onChange={(event) => setQ(event.target.value)}
              />
            </div>
            <Select
              value={category}
              onValueChange={(value) => filter(setCategory, value)}
            >
              <SelectTrigger className="h-9 w-44" aria-label={t("category")}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  <SelectItem value="all">{t("allCategories")}</SelectItem>
                  {summary?.categories.map((value) => (
                    <SelectItem key={value} value={value}>
                      {capabilityLabel(value)}
                    </SelectItem>
                  ))}
                </SelectGroup>
              </SelectContent>
            </Select>
            <Select
              value={source}
              onValueChange={(value) => filter(setSource, value)}
            >
              <SelectTrigger className="h-9 w-44" aria-label={t("source")}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  <SelectItem value="all">{t("allSources")}</SelectItem>
                  {summary?.sources.map((value) => (
                    <SelectItem key={value} value={value}>
                      {value === "beeftv" ? "BeefTV" : value}
                    </SelectItem>
                  ))}
                </SelectGroup>
              </SelectContent>
            </Select>
            <Button
              variant="outline"
              size="icon-sm"
              aria-label={t("refresh")}
              disabled={busy || loading}
              onClick={() => void load()}
            >
              <RefreshCw />
            </Button>
          </div>
          {selected.size ? (
            <div className="flex flex-wrap items-center gap-2">
              <span className="mr-2 text-sm">
                {t("selected", { count: selected.size })}
              </span>
              <Button
                variant="outline"
                disabled={busy || loading}
                onClick={() =>
                  confirmAction({
                    kind: "bulk",
                    status: "published",
                    ids: [...selected],
                  })
                }
              >
                {t("bulkPublish")}
              </Button>
              <Button
                variant="outline"
                disabled={busy || loading}
                onClick={() =>
                  confirmAction({
                    kind: "bulk",
                    status: "draft",
                    ids: [...selected],
                  })
                }
              >
                {t("bulkUnpublish")}
              </Button>
              <Button
                variant="outline"
                disabled={busy || loading}
                onClick={() =>
                  void mutate(() =>
                    apiClient.post(
                      "/admin/canvas-skills/bulk-download",
                      { ids: [...selected] },
                      { token },
                    ),
                  )
                }
              >
                <Download data-icon="inline-start" />
                {t("download")}
              </Button>
            </div>
          ) : null}
        </div>
        <Table aria-busy={loading}>
          <TableHeader>
            <TableRow>
              <TableHead className="w-12 pl-4">
                <Checkbox
                  aria-label={t("selectPage")}
                  checked={
                    allSelected ? true : selected.size ? "indeterminate" : false
                  }
                  disabled={busy || loading || !page.items.length}
                  onCheckedChange={(checked) =>
                    setSelected(
                      checked
                        ? new Set(page.items.map((entry) => entry.id))
                        : new Set(),
                    )
                  }
                />
              </TableHead>
              <TableHead>{t("skill")}</TableHead>
              <TableHead>{t("type")}</TableHead>
              <TableHead>{t("category")}</TableHead>
              <TableHead>{t("source")}</TableHead>
              <TableHead>{t("author")}</TableHead>
              <TableHead>{t("version")}</TableHead>
              <TableHead>{t("packageStatus")}</TableHead>
              <TableHead>{t("publication")}</TableHead>
              <TableHead>{t("updatedAt")}</TableHead>
              <TableHead className="w-12">
                <span className="sr-only">{t("actions")}</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {loading ? (
              <TableRow>
                <TableCell
                  colSpan={11}
                  className="h-32 text-center text-muted-foreground"
                  role="status"
                >
                  {t("loading")}
                </TableCell>
              </TableRow>
            ) : page.items.length ? (
              page.items.map((entry) => (
                <TableRow key={entry.id} className="h-16">
                  <TableCell className="pl-4">
                    <Checkbox
                      aria-label={t("selectSkill", { name: entry.name })}
                      disabled={busy}
                      checked={selected.has(entry.id)}
                      onCheckedChange={(checked) =>
                        setSelected((current) => {
                          const next = new Set(current)
                          if (checked) next.add(entry.id)
                          else next.delete(entry.id)
                          return next
                        })
                      }
                    />
                  </TableCell>
                  <TableCell>
                    <button
                      className="block max-w-[min(30vw,420px)] truncate text-left font-medium hover:underline"
                        disabled={busy}
                        onClick={() => void openDetails(entry)}
                    >
                      {entry.name}
                    </button>
                    <p className="max-w-[min(35vw,520px)] truncate text-xs text-muted-foreground">
                      {entry.description}
                    </p>
                  </TableCell>
                  <TableCell>
                    <Badge variant="secondary">{t("title")}</Badge>
                  </TableCell>
                  <TableCell>
                    <Badge variant="outline">
                      {capabilityLabel(entry.category)}
                    </Badge>
                  </TableCell>
                  <TableCell>
                    <span className="text-xs text-muted-foreground">
                      {entry.source === "beeftv" ? "BeefTV" : entry.source}
                    </span>
                  </TableCell>
                  <TableCell>
                    <span className="text-xs text-muted-foreground">
                      {entry.author || "—"}
                    </span>
                  </TableCell>
                  <TableCell>
                    <span className="text-xs tabular-nums">
                      {entry.version || "—"}
                    </span>
                  </TableCell>
                  <TableCell>
                    <Badge
                      variant={
                        entry.packageStatus === "verified"
                          ? "default"
                          : entry.packageStatus === "failed"
                            ? "destructive"
                            : "outline"
                      }
                    >
                      {packageLabel(entry.packageStatus)}
                    </Badge>
                  </TableCell>
                  <TableCell>
                    <div className="flex items-center gap-2">
                      <Switch
                        aria-label={t("publicationFor", { name: entry.name })}
                        checked={entry.status === "published"}
                        disabled={busy}
                        onCheckedChange={(checked) =>
                          void mutate(() =>
                            apiClient.patch(
                              `/admin/canvas-skills/${entry.id}`,
                              { status: checked ? "published" : "draft" },
                              { token },
                            ),
                          )
                        }
                      />
                      <span className="text-xs text-muted-foreground">
                        {t(entry.status)}
                      </span>
                    </div>
                  </TableCell>
                  <TableCell>
                    <span className="text-xs tabular-nums text-muted-foreground">
                      {new Date(entry.updatedAt).toLocaleString()}
                    </span>
                  </TableCell>
                  <TableCell>
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button
                          size="icon-sm"
                          variant="ghost"
                          aria-label={t("actionsFor", { name: entry.name })}
                          disabled={busy}
                        >
                          <MoreHorizontal />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end">
                        <DropdownMenuGroup>
                          <DropdownMenuItem
                            onSelect={() => void openDetails(entry)}
                          >
                            {t("details")}
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            onSelect={() => void mutate(() => download(entry.id))}
                          >
                            <Download data-icon="inline-start" />
                            {entry.packageStatus === "verified"
                              ? t("redownload")
                              : t("download")}
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            onSelect={() =>
                              void mutate(() =>
                                apiClient.post(
                                  `/admin/canvas-skills/${entry.id}/update-version`,
                                  {},
                                  { token },
                                ),
                              )
                            }
                          >
                            <RefreshCw data-icon="inline-start" />
                            {t("updateVersion")}
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            variant="destructive"
                            onSelect={() =>
                              confirmAction({ kind: "delete", entry })
                            }
                          >
                            {t("delete")}
                          </DropdownMenuItem>
                        </DropdownMenuGroup>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </TableCell>
                </TableRow>
              ))
            ) : (
              <TableRow>
                <TableCell colSpan={11} className="h-40 text-center">
                  <Sparkles className="mx-auto mb-2 size-6 text-muted-foreground" />
                  <p>{loadError ? t("loadFailed") : t("empty")}</p>
                  {!loadError && summary?.total === 0 ? (
                    <p className="mt-1 text-xs text-muted-foreground">
                      {t("emptyHint")}
                    </p>
                  ) : null}
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
        <div className="flex flex-wrap items-center justify-between gap-3 border-t p-4 text-sm">
          <span className="text-muted-foreground">
            {t("totalResults", { count: page.total })}
          </span>
          <div className="flex items-center gap-2">
            <Select
              value={String(limit)}
              onValueChange={(value) => {
                setLimit(Number(value))
                setOffset(0)
                setSelected(new Set())
              }}
            >
              <SelectTrigger className="h-9 w-28" aria-label={t("pageSize")}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  {[20, 50, 100].map((size) => (
                    <SelectItem key={size} value={String(size)}>
                      {t("perPage", { count: size })}
                    </SelectItem>
                  ))}
                </SelectGroup>
              </SelectContent>
            </Select>
            <Button
              variant="outline"
              size="icon-sm"
              aria-label={t("previous")}
              disabled={busy || loading || offset === 0}
              onClick={() => setOffset(Math.max(0, offset - limit))}
            >
              <ChevronLeft />
            </Button>
            <span className="tabular-nums">
              {Math.floor(offset / limit) + 1} /{" "}
              {Math.max(1, Math.ceil(page.total / limit))}
            </span>
            <Button
              variant="outline"
              size="icon-sm"
              aria-label={t("next")}
              disabled={busy || loading || offset + limit >= page.total}
              onClick={() => setOffset(offset + limit)}
            >
              <ChevronRight />
            </Button>
          </div>
        </div>
      </section>

      <Sheet
        open={Boolean(details)}
        onOpenChange={(open) => {
          if (!open) {
            detailRequest.current++
            setDetails(null)
          }
        }}
      >
        <SheetContent className="plugin-admin data-[side=right]:w-full data-[side=right]:sm:max-w-2xl">
          <SheetHeader>
            <SheetTitle>{details?.name}</SheetTitle>
            <SheetDescription>{t("details")}</SheetDescription>
          </SheetHeader>
          {detailError ? (
            <p role="alert" className="px-6 text-sm text-destructive">
              {detailError}
            </p>
          ) : null}
          {details && "releases" in details ? (
            <div className="flex flex-col gap-4 overflow-auto px-6 pb-6 text-sm">
              <div className="flex flex-wrap gap-2">
                <Badge variant="secondary">{t(details.status)}</Badge>
                <Badge variant="outline">{packageLabel(details.packageStatus)}</Badge>
                <Badge variant="outline">
                  {verificationLabel(details.verification)}
                </Badge>
                {capability ? (
                  <Badge variant="outline">
                    {capabilityLabel(capability)}
                  </Badge>
                ) : null}
              </div>
              <p>{details.description}</p>
              {details.packageError ? (
                <p role="alert" className="text-destructive">
                  {details.packageError}
                </p>
              ) : null}
              <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-xs">
                <dt className="text-muted-foreground">{t("author")}</dt>
                <dd>{details.author || "—"}</dd>
                <dt className="text-muted-foreground">{t("license")}</dt>
                <dd>{details.license || "—"}</dd>
                <dt className="text-muted-foreground">{t("sourceUrl")}</dt>
                <dd className="break-all">{details.sourceUrl || "—"}</dd>
                <dt className="text-muted-foreground">{t("requirementNotes")}</dt>
                <dd>{details.requirementNotes || "—"}</dd>
              </dl>
              <section>
                <h3 className="mb-1 font-medium">{t("compatibility")}</h3>
                <pre className="overflow-auto rounded-lg border bg-muted p-3 text-xs">
                  {JSON.stringify(details.compatibility, null, 2)}
                </pre>
              </section>
              <section>
                <h3 className="mb-1 font-medium">{t("releases")}</h3>
                <ul className="flex flex-col gap-1 text-xs">
                  {details.releases.map((item) => (
                    <li key={item.id} className="rounded border px-2 py-1">
                      {item.releaseId} · {item.version || "—"} ·{" "}
                      {packageLabel(item.packageStatus)}
                    </li>
                  ))}
                </ul>
              </section>
              <section>
                <h3 className="mb-1 font-medium">{t("files")}</h3>
                <ul className="flex flex-col gap-1 text-xs">
                  {details.releases
                    .find((item) => item.releaseId === details.releaseId)
                    ?.fileManifest.map((file) => (
                      <li key={file.path} className="rounded border px-2 py-1">
                        {file.path} · {file.size} B
                      </li>
                    ))}
                </ul>
              </section>
              <section>
                <h3 className="mb-1 font-medium">{t("skillMd")}</h3>
                <pre className="max-h-96 overflow-auto rounded-lg border bg-muted p-3 text-xs whitespace-pre-wrap">
                  {markdown || (details.packageStatus === "verified" && !detailError
                    ? t("loading")
                    : "—")}
                </pre>
              </section>
              <section>
                <h3 className="mb-1 font-medium">{t("rawMetadata")}</h3>
                <pre className="max-h-64 overflow-auto rounded-lg border bg-muted p-3 text-xs">
                  {JSON.stringify(details.rawMetadata, null, 2)}
                </pre>
              </section>
            </div>
          ) : details && !detailError ? (
            <p role="status" className="px-6 text-sm text-muted-foreground">
              {t("loading")}
            </p>
          ) : null}
        </SheetContent>
      </Sheet>

      <Dialog
        open={Boolean(confirmation)}
        onOpenChange={(open) => {
          if (!open && !busy) setConfirmation(null)
        }}
      >
        <DialogContent className="plugin-admin">
          <DialogHeader>
            <DialogTitle>
              {confirmation?.kind === "delete"
                ? t("delete")
                : t(
                    confirmation?.status === "published"
                      ? "bulkPublish"
                      : "bulkUnpublish",
                  )}
            </DialogTitle>
            <DialogDescription>
              {confirmation?.kind === "delete"
                ? t("deleteConfirm", { name: confirmation.entry.name })
                : t("bulkConfirm", {
                    count: confirmation?.ids.length ?? 0,
                    status: t(confirmation?.status ?? "draft"),
                  })}
            </DialogDescription>
          </DialogHeader>
          {error ? (
            <p role="alert" className="text-sm text-destructive">{error}</p>
          ) : null}
          <DialogFooter>
            <Button
              variant="outline"
              disabled={busy}
              onClick={() => setConfirmation(null)}
            >
              {t("cancel")}
            </Button>
            <Button
              variant={
                confirmation?.kind === "delete" ? "destructive" : "default"
              }
              disabled={busy}
              onClick={() =>
                confirmation &&
                void mutate(() =>
                  confirmation.kind === "delete"
                    ? apiClient.delete(
                        `/admin/canvas-skills/${confirmation.entry.id}`,
                        { token },
                      )
                    : apiClient.post(
                        "/admin/canvas-skills/bulk",
                        {
                          ids: confirmation.ids,
                          status: confirmation.status,
                        },
                        { token },
                      ),
                )
              }
            >
              {busy ? t("saving") : t("confirm")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
