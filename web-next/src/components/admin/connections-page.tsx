"use client"

import * as React from "react"
import { RefreshCw } from "lucide-react"
import { useLocale, useTranslations } from "next-intl"

import { useAuth } from "@/components/auth/auth-context"
import { ChartCard, EmptyNote, StatGrid, StatTile } from "@/components/ops-dashboard/stat-tile"
import { PageHeader } from "@/components/pages/page-header"
import { Alert, AlertAction, AlertDescription } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Skeleton } from "@/components/ui/skeleton"
import { Spinner } from "@/components/ui/spinner"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { filterConnectorsByStatus, type ConnectionFilter } from "@/features/admin/connections"
import { dashboardApi } from "@/features/dashboard/api"
import type { AdminConnectorListResponse, ConnectorView } from "@/features/dashboard/types"
import { cn } from "@/lib/utils"

const REFRESH_MS = 30_000
const FILTERS: ConnectionFilter[] = ["all", "online", "offline"]

/** Administrator view of every Connector currently registered on this instance. */
export function ConnectionsPage() {
  const { session } = useAuth()
  const t = useTranslations("admin.connections")
  const locale = useLocale()
  const token = session?.accessToken

  const [data, setData] = React.useState<AdminConnectorListResponse | null>(null)
  const [loading, setLoading] = React.useState(true)
  const [error, setError] = React.useState<string | null>(null)
  const [reloadKey, setReloadKey] = React.useState(0)
  const [filter, setFilter] = React.useState<ConnectionFilter>("all")

  React.useEffect(() => {
    if (!token) return
    let cancelled = false
    const load = async () => {
      try {
        const result = await dashboardApi.getAdminConnectors(token)
        if (cancelled) return
        setData(result)
        setError(null)
      } catch (err: unknown) {
        if (cancelled) return
        setError(err instanceof Error ? err.message : t("loadFailed"))
      } finally {
        if (!cancelled) setLoading(false)
      }
    }
    setLoading(true)
    void load()
    const timer = window.setInterval(() => void load(), REFRESH_MS)
    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [reloadKey, t, token])

  const formatTime = React.useCallback(
    (value: string) =>
      new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(new Date(value)),
    [locale],
  )

  const refresh = () => setReloadKey((value) => value + 1)
  const connectors = data?.connectors ?? []
  const visible = filterConnectorsByStatus(connectors, filter)
  const counts: Record<ConnectionFilter, number> = {
    all: data?.total ?? 0,
    online: data?.online ?? 0,
    offline: data?.offline ?? 0,
  }

  return (
    <ScrollArea className="@container/page h-full w-full bg-background">
      <div className="mx-auto flex w-full max-w-5xl flex-col gap-6 px-8 pb-16 pt-14 @min-[68rem]/page:pt-8">
        <PageHeader title={t("title")} description={t("description")}>
          <Button type="button" variant="outline" size="sm" onClick={refresh} disabled={loading}>
            {loading ? <Spinner /> : <RefreshCw data-icon="inline-start" />}
            {t("refresh")}
          </Button>
        </PageHeader>

        {error ? (
          <Alert variant="destructive">
            <AlertDescription>{error}</AlertDescription>
            <AlertAction>
              <Button type="button" variant="outline" size="sm" onClick={refresh}>
                {t("retry")}
              </Button>
            </AlertAction>
          </Alert>
        ) : null}

        {data ? (
          <div className={cn("flex flex-col gap-6 transition-opacity", loading && "pointer-events-none opacity-60")}>
            <StatGrid columns={3}>
              <StatTile label={t("metrics.total")} value={String(data.total)} helper={t("metrics.hint")} />
              <StatTile label={t("metrics.online")} value={String(data.online)} />
              <StatTile
                label={t("metrics.offline")}
                value={String(data.offline)}
                helper={t("updatedAt", { time: formatTime(data.serverTime) })}
              />
            </StatGrid>

            <ChartCard title={t("listTitle")} hint={t("listHint")}>
              <div className="flex flex-col gap-4">
                <ToggleGroup
                  type="single"
                  variant="outline"
                  size="sm"
                  value={filter}
                  onValueChange={(value) => {
                    if (value) setFilter(value as ConnectionFilter)
                  }}
                >
                  {FILTERS.map((item) => (
                    <ToggleGroupItem key={item} value={item} aria-label={t(`filter.${item}`)}>
                      {t(`filter.${item}`)} ({counts[item]})
                    </ToggleGroupItem>
                  ))}
                </ToggleGroup>

                {connectors.length === 0 ? (
                  <EmptyNote>{t("empty")}</EmptyNote>
                ) : visible.length === 0 ? (
                  <EmptyNote>{t("emptyFiltered")}</EmptyNote>
                ) : (
                  <div className="overflow-x-auto">
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>{t("table.status")}</TableHead>
                          <TableHead>{t("table.name")}</TableHead>
                          <TableHead>{t("table.user")}</TableHead>
                          <TableHead>{t("table.kind")}</TableHead>
                          <TableHead>{t("table.os")}</TableHead>
                          <TableHead>{t("table.lastSeen")}</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {visible.map((connector) => (
                          <ConnectorRow key={connector.id} connector={connector} formatTime={formatTime} />
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                )}
              </div>
            </ChartCard>
          </div>
        ) : (
          <div className="flex flex-col gap-6">
            <Skeleton className="h-24 rounded-[24px]" />
            <Skeleton className="h-80 rounded-[24px]" />
          </div>
        )}
      </div>
    </ScrollArea>
  )
}

function ConnectorRow({
  connector,
  formatTime,
}: {
  connector: ConnectorView
  formatTime: (value: string) => string
}) {
  const t = useTranslations("admin.connections")
  const online = connector.status === "online"
  return (
    <TableRow>
      <TableCell>
        <Badge variant={online ? "default" : "secondary"}>{t(online ? "status.online" : "status.offline")}</Badge>
      </TableCell>
      <TableCell className="max-w-48 truncate font-medium">{connector.name}</TableCell>
      <TableCell className="max-w-40 truncate text-muted-foreground">{connector.userId}</TableCell>
      <TableCell>{t(`kind.${connector.connectorKind ?? "unknown"}`)}</TableCell>
      <TableCell>{t(`os.${connector.deviceOs ?? "unknown"}`)}</TableCell>
      <TableCell className="tabular-nums text-muted-foreground">
        {connector.lastSeenAt ? formatTime(connector.lastSeenAt) : t("never")}
      </TableCell>
    </TableRow>
  )
}