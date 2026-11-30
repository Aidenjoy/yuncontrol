import assert from "node:assert/strict"
import test from "node:test"

import { filterConnectorsByStatus } from "../src/features/admin/connections.ts"

const connectors = [
  { id: "c1", userId: "u1", name: "云电脑", status: "online", lastSeenAt: null, createdAt: "", updatedAt: "" },
  { id: "c2", userId: "u1", name: "MacBook", status: "offline", lastSeenAt: null, createdAt: "", updatedAt: "" },
  { id: "c3", userId: "u2", name: "Windows", status: "online", lastSeenAt: null, createdAt: "", updatedAt: "" },
]

test("connection filter keeps server order and narrows by live status", () => {
  assert.deepEqual(filterConnectorsByStatus(connectors, "all").map((item) => item.id), ["c1", "c2", "c3"])
  assert.deepEqual(filterConnectorsByStatus(connectors, "online").map((item) => item.id), ["c1", "c3"])
  assert.deepEqual(filterConnectorsByStatus(connectors, "offline").map((item) => item.id), ["c2"])
  assert.notEqual(filterConnectorsByStatus(connectors, "all"), connectors)
  assert.deepEqual(filterConnectorsByStatus([], "online"), [])
})