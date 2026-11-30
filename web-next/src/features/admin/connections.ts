import type { ConnectorView } from "@/features/dashboard/types"

export type ConnectionFilter = "all" | "online" | "offline"

/** Keep the server order; only narrow the list by live presence. */
export function filterConnectorsByStatus(
  connectors: readonly ConnectorView[],
  filter: ConnectionFilter,
): ConnectorView[] {
  if (filter === "all") return [...connectors]
  return connectors.filter((connector) => connector.status === filter)
}