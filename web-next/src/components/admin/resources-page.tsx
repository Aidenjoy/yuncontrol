"use client";

import { useEffect, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Package,
  Plus,
  RefreshCw,
  Search,
} from "lucide-react";
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import "./plugin-admin.css";
import { useAuth } from "@/components/auth/auth-context";
import { PageHeader } from "@/components/pages/page-header";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Field, FieldLabel } from "@/components/ui/field";
import { apiClient } from "@/lib/api";

const kinds = {
  expert: "专家",
  team: "专家团",
  skill: "技能",
  connector: "连接器",
};
type Kind = keyof typeof kinds;
const sources = {
  manual: "手动录入",
  gitcode: "GitCode",
  github: "GitHub",
  workbuddy: "腾讯 WorkBuddy",
};
const availabilityLabels = {
  installable: "可安装",
  unverified: "安装验证未通过",
  "catalog-only": "待提供安装地址",
  "requires-auth": "需授权",
  incompatible: "暂不兼容",
};
const syncStages = {
  experts: "读取专家和专家团",
  skills: "读取技能",
  connectors: "读取连接器",
  saving: "保存目录",
};
type ResourceData = {
  name: string;
  kind: Kind;
  category: string;
  summary: string;
  address: string;
};
type Resource = ResourceData & {
  icon?: unknown;
  availability?: keyof typeof availabilityLabels;
  installCandidates?: { url: string; transport: string }[];
  id: string;
  source: string;
  published: boolean;
  recommended: boolean;
};
type Page = { items: Resource[]; total: number };
type SyncResult = {
  created: number;
  updated: number;
  unchanged: number;
  failed: number;
  errors: Record<string, string>;
};
type WorkBuddyState = {
  enabled: boolean;
  state: "idle" | "running" | "succeeded" | "partial" | "failed";
  stage: keyof typeof syncStages | null;
  lastSuccessAt: string | null;
  result: SyncResult | null;
};

const empty: ResourceData = {
  name: "",
  kind: "expert",
  category: "",
  summary: "",
  address: "",
};
const root = "/admin/resources";
const size = 25;

/** Manage capability resources and operating status independently of the plugin directory. */
export function ResourcesPage() {
  const { session } = useAuth();
  const token = session?.accessToken;
  const [page, setPage] = useState<Page>({ items: [], total: 0 });
  const [q, setQ] = useState("");
  const [kind, setKind] = useState("");
  const [category, setCategory] = useState("");
  const [source, setSource] = useState("");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<string[]>([]);
  const [editing, setEditing] = useState<{
    id?: string;
    data: ResourceData;
  } | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [workBuddy, setWorkBuddy] = useState<WorkBuddyState | null>(null);
  const [startingWorkBuddy, setStartingWorkBuddy] = useState(false);
  const workBuddyRunning = workBuddy?.state === "running";

  useEffect(() => {
    if (!token) return;
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;

    async function poll() {
      try {
        const status = await apiClient.get<WorkBuddyState>(
          `${root}/workbuddy`,
          {
            token,
            cache: "no-store",
          },
        );
        if (!active) return;
        setWorkBuddy(status);
        if (status.state === "running") {
          timer = setTimeout(poll, 2500);
        } else if (workBuddyRunning) {
          setRefresh((value) => value + 1);
        }
      } catch {
        if (active && workBuddyRunning) timer = setTimeout(poll, 5000);
      }
    }

    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [token, workBuddyRunning]);

  useEffect(() => {
    if (!token) return;
    let active = true;
    setLoading(true);
    const params = new URLSearchParams({
      q,
      category,
      offset: String(offset),
      limit: String(size),
    });
    if (kind) params.set("kind", kind);
    if (source) params.set("source", source);
    apiClient
      .get<Page>(`${root}?${params}`, { token, cache: "no-store" })
      .then((next) => {
        if (active) setPage(next);
      })
      .catch(() => {
        if (active) setError("加载资源失败");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [token, q, kind, category, source, offset, refresh]);

  /** Refresh after successful writes and surface failed operations. */
  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await action();
      setRefresh((n) => n + 1);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "操作失败");
    } finally {
      setBusy(false);
    }
  }

  function filter(setter: (value: string) => void, value: string) {
    setter(value);
    setOffset(0);
    setSelected([]);
  }

  function bulk(flags: { published?: boolean; recommended?: boolean }) {
    if (!token || !selected.length) return;
    void run(async () => {
      await apiClient.patch(
        `${root}/bulk`,
        { ids: selected, ...flags },
        { token },
      );
      setSelected([]);
    });
  }

  /** Start a WorkBuddy import and let status polling refresh the list on completion. */
  async function syncWorkBuddy() {
    if (!token || !workBuddy?.enabled || startingWorkBuddy || workBuddyRunning)
      return;
    setError("");
    setStartingWorkBuddy(true);
    try {
      const status = await apiClient.post<WorkBuddyState>(
        `${root}/workbuddy`,
        {},
        { token },
      );
      setWorkBuddy(status);
      filter(setSource, "workbuddy");
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "腾讯 WorkBuddy 同步启动失败",
      );
    } finally {
      setStartingWorkBuddy(false);
    }
  }

  const allSelected =
    page.items.length > 0 &&
    page.items.every((row) => selected.includes(row.id));
  return (
    <div className="plugin-admin h-full overflow-y-auto bg-background text-foreground">
      <div className="flex w-full flex-col gap-4 p-6">
        <PageHeader
          title="专家·技能·连接器"
          description="管理专家、专家团、技能和连接器。"
        >
          <Button
            variant="outline"
            disabled={busy || !token}
            onClick={() =>
              token &&
              void run(async () => {
                const result = await apiClient.post<SyncResult>(
                  `${root}/sync`,
                  {},
                  { token },
                );
                const errors = Object.entries(result.errors)
                  .map(([source, reason]) => `${source} ${reason}`)
                  .join("、");
                setNotice(
                  `新增 ${result.created}，更新 ${result.updated}，未变 ${result.unchanged}，失败 ${result.failed}${errors ? `。来源错误 ${errors}` : ""}`,
                );
              })
            }
          >
            <RefreshCw data-icon="inline-start" />
            同步目录
          </Button>
          <Button
            variant="outline"
            disabled={
              !token ||
              !workBuddy?.enabled ||
              startingWorkBuddy ||
              workBuddyRunning
            }
            title={
              workBuddy?.enabled === false
                ? "腾讯 WorkBuddy 来源未启用"
                : undefined
            }
            onClick={() => void syncWorkBuddy()}
          >
            <RefreshCw
              data-icon="inline-start"
              className={
                workBuddyRunning || startingWorkBuddy
                  ? "animate-spin"
                  : undefined
              }
            />
            同步腾讯 WorkBuddy
          </Button>
          <Button
            disabled={busy}
            onClick={() => {
              setError("");
              setEditing({ data: empty });
            }}
          >
            <Plus data-icon="inline-start" />
            新增资源
          </Button>
        </PageHeader>
        {notice && (
          <p role="status" className="text-sm text-muted-foreground">
            {notice}
          </p>
        )}
        {workBuddy && workBuddy.state !== "idle" && (
          <p role="status" className="text-sm text-muted-foreground">
            腾讯 WorkBuddy
            {workBuddyRunning &&
              workBuddy.stage &&
              ` · ${syncStages[workBuddy.stage]}…`}
            {workBuddy.result &&
              ` · ${{ idle: "", running: "", succeeded: "同步完成", partial: "部分同步完成", failed: "同步失败" }[workBuddy.state]}，新增 ${workBuddy.result.created}，更新 ${workBuddy.result.updated}，未变 ${workBuddy.result.unchanged}，异常条目 ${workBuddy.result.failed}`}
            {workBuddy.result &&
              Object.entries(workBuddy.result.errors).map(([stage, reason]) => (
                <span key={stage}>
                  {" "}
                  · {syncStages[stage as keyof typeof syncStages] ??
                    "同步"}{" "}
                  {reason}
                </span>
              ))}
            {workBuddy.lastSuccessAt &&
              ` · 最近成功 ${new Date(workBuddy.lastSuccessAt).toLocaleString("zh-CN")}`}
          </p>
        )}
        {error && !editing && (
          <p
            role="alert"
            className="rounded-lg border border-destructive/30 p-3 text-sm text-destructive"
          >
            {error}
          </p>
        )}
        <section className="min-w-0 rounded-lg border bg-card">
          <div className="overflow-x-auto border-b px-4 py-3">
            <Tabs
              value={kind || "all"}
              onValueChange={(value) =>
                filter(setKind, value === "all" ? "" : value)
              }
            >
              <TabsList aria-label="资源分类">
                <TabsTrigger value="all">全部资源</TabsTrigger>
                {Object.entries(kinds).map(([key, label]) => (
                  <TabsTrigger key={key} value={key}>
                    {label}
                  </TabsTrigger>
                ))}
              </TabsList>
            </Tabs>
          </div>
          <div className="flex flex-col gap-3 border-b p-4">
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-48 flex-1">
                <Search className="pointer-events-none absolute left-3 top-2.5 size-4 text-muted-foreground" />
                <Input
                  className="h-9 pl-9"
                  aria-label="搜索资源"
                  placeholder="搜索资源名称、ID 或简介"
                  value={q}
                  onChange={(e) => filter(setQ, e.target.value)}
                />
              </div>
              <select
                className="h-9 rounded-md border bg-background px-3 text-sm"
                aria-label="来源"
                value={source}
                onChange={(event) => filter(setSource, event.target.value)}
              >
                <option value="">全部来源</option>
                {Object.entries(sources).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
              <Input
                className="h-9 w-40"
                aria-label="分类"
                placeholder="按分类筛选"
                value={category}
                onChange={(e) => filter(setCategory, e.target.value)}
              />
            </div>
            {selected.length > 0 && (
              <div className="flex flex-wrap items-center gap-2">
                <span className="mr-2 text-sm">
                  已选择 {selected.length} 项
                </span>
                <Button
                  variant="outline"
                  disabled={busy || loading}
                  onClick={() => bulk({ published: true })}
                >
                  批量上架
                </Button>
                <Button
                  variant="outline"
                  disabled={busy || loading}
                  onClick={() => bulk({ published: false })}
                >
                  批量下架
                </Button>
                <Button
                  variant="outline"
                  disabled={busy || loading}
                  onClick={() => bulk({ recommended: true })}
                >
                  推荐
                </Button>
                <Button
                  variant="outline"
                  disabled={busy || loading}
                  onClick={() => bulk({ recommended: false })}
                >
                  取消推荐
                </Button>
              </div>
            )}
          </div>
          <Table aria-busy={loading}>
            <TableHeader>
              <TableRow>
                <TableHead className="w-12 pl-4">
                  <Checkbox
                    aria-label="选择本页全部资源"
                    disabled={busy || loading || !page.items.length}
                    checked={
                      allSelected
                        ? true
                        : selected.length
                          ? "indeterminate"
                          : false
                    }
                    onCheckedChange={(checked) =>
                      setSelected(
                        checked === true ? page.items.map((row) => row.id) : [],
                      )
                    }
                  />
                </TableHead>
                <TableHead>资源名称及简介</TableHead>
                <TableHead>图标</TableHead>
                <TableHead>类型</TableHead>
                <TableHead>分类</TableHead>
                <TableHead>来源</TableHead>
                <TableHead>上架状态</TableHead>
                <TableHead>可用状态</TableHead>
                <TableHead>操作</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {loading || !page.items.length ? (
                <TableRow>
                  <TableCell
                    colSpan={9}
                    className="h-32 text-center text-muted-foreground"
                  >
                    {loading ? "加载中…" : "没有符合条件的资源"}
                  </TableCell>
                </TableRow>
              ) : (
                page.items.map((row) => (
                  <TableRow key={row.id} className="h-16">
                    <TableCell className="pl-4">
                      <Checkbox
                        aria-label={`选择 ${row.name}`}
                        disabled={busy}
                        checked={selected.includes(row.id)}
                        onCheckedChange={(checked) =>
                          setSelected((ids) =>
                            checked === true
                              ? [...ids, row.id]
                              : ids.filter((id) => id !== row.id),
                          )
                        }
                      />
                    </TableCell>
                    <TableCell>
                      <p className="font-medium">{row.name}</p>
                      {row.summary && (
                        <p
                          className="max-w-80 truncate text-xs text-muted-foreground"
                          title={row.summary}
                        >
                          {row.summary}
                        </p>
                      )}
                    </TableCell>
                    <TableCell>
                      <ResourceIcon value={row.icon} />
                    </TableCell>
                    <TableCell>
                      <Badge variant="secondary">{kinds[row.kind]}</Badge>
                    </TableCell>
                    <TableCell>{row.category || "未分类"}</TableCell>
                    <TableCell className="text-muted-foreground">
                      {sources[row.source as keyof typeof sources] ??
                        row.source}
                    </TableCell>
                    <TableCell>
                      <div className="flex items-center gap-2">
                        <Badge
                          variant={row.published ? "secondary" : "outline"}
                          className={row.published ? "catalog-live" : undefined}
                        >
                          {row.published ? "已上架" : "未上架"}
                        </Badge>
                        {row.recommended && (
                          <Badge variant="outline">推荐</Badge>
                        )}
                      </div>
                    </TableCell>
                    <TableCell>
                      {row.availability && (
                        <Badge
                          variant="outline"
                          title={row.installCandidates
                            ?.map((item) => item.url)
                            .join("\n")}
                        >
                          {availabilityLabels[row.availability]}
                        </Badge>
                      )}
                    </TableCell>
                    <TableCell>
                      <Button
                        variant="ghost"
                        disabled={busy}
                        onClick={() => {
                          const { name, kind, category, summary, address } =
                            row;
                          setError("");
                          setEditing({
                            id: row.id,
                            data: { name, kind, category, summary, address },
                          });
                        }}
                      >
                        编辑
                      </Button>
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
          <div className="flex flex-wrap items-center justify-between gap-3 border-t p-4 text-sm">
            <span className="text-muted-foreground">
              共 {page.total} 个结果
            </span>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                disabled={loading || offset === 0}
                onClick={() => {
                  setOffset(offset - size);
                  setSelected([]);
                }}
              >
                <ChevronLeft data-icon="inline-start" />
                上一页
              </Button>
              <span className="tabular-nums">
                {Math.floor(offset / size) + 1} /{" "}
                {Math.max(1, Math.ceil(page.total / size))}
              </span>
              <Button
                variant="outline"
                disabled={loading || offset + size >= page.total}
                onClick={() => {
                  setOffset(offset + size);
                  setSelected([]);
                }}
              >
                下一页
                <ChevronRight data-icon="inline-end" />
              </Button>
            </div>
          </div>
        </section>
      </div>
      <Sheet
        open={!!editing}
        onOpenChange={(open) => {
          if (!open && !busy) {
            setEditing(null);
            setError("");
          }
        }}
      >
        <SheetContent className="plugin-admin data-[side=right]:w-full data-[side=right]:sm:max-w-xl">
          <SheetHeader>
            <SheetTitle>{editing?.id ? "编辑资源" : "新增资源"}</SheetTitle>
            <SheetDescription>填写资源资料与下载或接入地址。</SheetDescription>
          </SheetHeader>
          {editing && (
            <form
              className="flex min-h-0 flex-col gap-4 overflow-y-auto px-6 pb-6"
              onSubmit={(e) => {
                e.preventDefault();
                if (!token) return;
                void run(async () => {
                  if (editing.id)
                    await apiClient.patch(
                      `${root}/${encodeURIComponent(editing.id)}`,
                      editing.data,
                      { token },
                    );
                  else await apiClient.post(root, editing.data, { token });
                  setEditing(null);
                });
              }}
            >
              <Field>
                <FieldLabel htmlFor="resource-name">名称</FieldLabel>
                <Input
                  id="resource-name"
                  required
                  maxLength={200}
                  value={editing.data.name}
                  onChange={(e) =>
                    setEditing({
                      ...editing,
                      data: { ...editing.data, name: e.target.value },
                    })
                  }
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="resource-kind">类型</FieldLabel>
                <select
                  id="resource-kind"
                  className="rounded-md border bg-background p-2"
                  value={editing.data.kind}
                  onChange={(e) =>
                    setEditing({
                      ...editing,
                      data: { ...editing.data, kind: e.target.value as Kind },
                    })
                  }
                >
                  {Object.entries(kinds).map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </select>
              </Field>
              <Field>
                <FieldLabel htmlFor="resource-category">分类</FieldLabel>
                <Input
                  id="resource-category"
                  maxLength={120}
                  value={editing.data.category}
                  onChange={(e) =>
                    setEditing({
                      ...editing,
                      data: { ...editing.data, category: e.target.value },
                    })
                  }
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="resource-summary">简介</FieldLabel>
                <Textarea
                  id="resource-summary"
                  maxLength={5000}
                  value={editing.data.summary}
                  onChange={(e) =>
                    setEditing({
                      ...editing,
                      data: { ...editing.data, summary: e.target.value },
                    })
                  }
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="resource-address">
                  下载或接入地址（HTTP/HTTPS，支持 OSS）
                </FieldLabel>
                <Input
                  id="resource-address"
                  type="url"
                  maxLength={4096}
                  value={editing.data.address}
                  onChange={(e) =>
                    setEditing({
                      ...editing,
                      data: { ...editing.data, address: e.target.value },
                    })
                  }
                />
              </Field>
              {error && (
                <p role="alert" className="text-destructive">
                  {error}
                </p>
              )}
              <Button type="submit" disabled={busy}>
                保存
              </Button>
            </form>
          )}
        </SheetContent>
      </Sheet>
    </div>
  );
}

/** Render upstream image URLs and emoji, with a fallback for unavailable images. */
function ResourceIcon({ value }: { value: unknown }) {
  const icon = typeof value === "string" ? value.trim() : "";
  const url = /^https?:\/\//i.test(icon) ? icon : undefined;
  return (
    <Avatar className="size-9 rounded-lg after:rounded-lg">
      {url && (
        <AvatarImage
          src={url}
          alt=""
          referrerPolicy="no-referrer"
          className="rounded-lg object-contain"
        />
      )}
      <AvatarFallback className="rounded-lg">
        {url || !icon ? <Package className="size-4" aria-hidden /> : icon}
      </AvatarFallback>
    </Avatar>
  );
}
