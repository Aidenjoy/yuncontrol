"""Cross-Connector exclusion for native resources already declared by providers."""
from __future__ import annotations

import hashlib

from connector.core import runtime_owner
from connector.core.runtime_owner import (
    ConnectorAlreadyRunningError,
    RuntimeLease,
)
from connector.runtime_protocol.errors import RuntimeConflictError
from connector.runtime_protocol.instance_models import RuntimeResourceClaim


class RuntimeResourceLease:
    """Hold native directories/endpoints until runtime cleanup succeeds.

    Connector scopes may coexist, but two instances must not drive the same
    declared native resource. Reuse the existing process-identity based lease
    so a crashed owner can be recovered without deleting live locks.
    """

    def __init__(self, claims: tuple[RuntimeResourceClaim, ...]) -> None:
        self._claims = sorted({(claim.kind, claim.key): claim for claim in claims}.values(),
                              key=lambda claim: (claim.kind, claim.key))
        self._leases: list[RuntimeLease] = []

    def claim(self) -> None:
        """Acquire all declared resources; roll back partial acquisition on conflict."""
        root = runtime_owner.system_home() / ".agents-anywhere" / "runtime-resources"
        try:
            for claim in self._claims:
                key = hashlib.sha256(f"{claim.kind}\n{claim.key}".encode()).hexdigest()
                lease = RuntimeLease(root / f"{key}.json", kind="runtime-resource")
                try:
                    lease.claim()
                except ConnectorAlreadyRunningError as exc:
                    raise RuntimeConflictError(f"{claim.label} is in use by another runtime (PID {exc.owner.pid})") from exc
                self._leases.append(lease)
        except BaseException:
            self.release()
            raise

    def release(self) -> None:
        """Release only records owned by this instance, after native shutdown."""
        for lease in reversed(self._leases):
            lease.release()
        self._leases.clear()
