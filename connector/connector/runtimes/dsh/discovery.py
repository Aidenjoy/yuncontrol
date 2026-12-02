from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from connector.runtimes.dsh import provider_config


@dataclass(frozen=True, slots=True)
class DshDiscovery:
    available: bool
    configured: bool
    bridge_version: str | None = None
    reason: str | None = None
    metadata: dict[str, Any] | None = None


def _static_metadata(values: dict[str, Any], runtime_type: str = "dsh") -> dict[str, Any]:
    return {
        "endpoint": str(provider_config.endpoint_path() if runtime_type == "dsh" else provider_config.endpoint_path(runtime_type)),
        "storageMode": "dsh-native",
        "sameSessionWriterLimit": 1,
        "crossProcessWriterExclusion": False,
    }


async def discover(values: dict[str, Any], runtime_type: str = "dsh") -> DshDiscovery:
    """Report that this connector supports the DSH runtime type.

    The device list only answers "which runtime types does this connector
    support", so discovery must not touch the DSH bridge. Whether a bridge is
    actually reachable is a configuration/start concern and belongs to
    probe(); ``configured`` is only meaningful there.
    """
    if os.environ.get("AA_CONNECTOR_SCOPE", "").strip() and runtime_type != provider_config.runtime_type():
        return DshDiscovery(False, False, reason="此 Connector 仅承载所属产品的 Bridge。", metadata=_static_metadata(values, runtime_type))
    return DshDiscovery(True, True, reason=None, metadata=_static_metadata(values, runtime_type))


async def probe(values: dict[str, Any], runtime_type: str = "dsh") -> DshDiscovery:
    """Ask the plugin registered on this process's Router. Configuration/start only.

    Probing publishes the rendezvous, so a plugin that is running finds this
    Connector; until it has registered the Bridge, the probe reports offline.
    """
    from connector.runtimes.dsh.bridge.client import BridgeClient, BridgeRpcError
    from connector.runtimes.dsh.bridge.host import bridge_host

    try:
        client = BridgeClient(await (bridge_host() if runtime_type == "dsh" else bridge_host(runtime_type)), connector_id="discovery", startup_timeout=2, request_timeout=2)
    except (OSError, RuntimeError) as exc:
        return DshDiscovery(False, False, reason=f"无法启动本机 Router：{exc}")
    try:
        result = await client.start()
        await client.request("ping")
        extra: dict[str, Any] = {}
        for method, key in (("getRuntimeCapabilities", "runtimeCapabilities"), ("listAgentPresets", "agentPresetCatalog")):
            try:
                extra[key] = await client.request(method)
            except BridgeRpcError:
                # Read-only plugins remain discoverable; they cannot advertise these controls.
                pass
    except (OSError, RuntimeError, ValueError):
        return DshDiscovery(False, False, reason="请启动 DSH，并启用手机连接插件。")
    finally:
        await client.close()
    return DshDiscovery(
        True,
        True,
        bridge_version=result["identity"].get("bridgeVersion"),
        metadata={**extra, **_static_metadata(values, runtime_type)},
    )
