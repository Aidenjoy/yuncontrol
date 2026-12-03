from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from connector.core import runtime_owner
from connector.runtime_protocol import RuntimeInvalidRequestError
from connector.runtime_protocol.filesystem import canonical_path

DEFAULT_STARTUP_TIMEOUT_MS = 30_000
DEFAULT_REQUEST_TIMEOUT_MS = 60_000
DEFAULT_MAX_RESTART_ATTEMPTS = 3
DEFAULT_RESTART_BACKOFF_MS = 1_000


def runtime_type() -> str:
    return os.environ.get("YUNWORK_ANYWHERE_RUNTIME_TYPE", "").strip() or "dsh"


def shared_bridge_homes() -> dict[str, Path]:
    """Read the two explicit host homes for a single scoped Connector."""
    if os.environ.get("AA_SHARED_DSH_BRIDGES") != "1":
        return {}
    homes = {
        "dsh": Path(os.environ.get("DSH_HOME", "")),
        "yunwork": Path(os.environ.get("YUNWORK_HOME", "")),
    }
    if not os.environ.get("AA_CONNECTOR_SCOPE", "").strip() or any(not path.is_absolute() for path in homes.values()):
        raise ValueError("Shared Bridges require AA_CONNECTOR_SCOPE, DSH_HOME and YUNWORK_HOME")
    resolved = {name: path.resolve() for name, path in homes.items()}
    dsh, yunwork = resolved["dsh"], resolved["yunwork"]
    if dsh == yunwork or dsh in yunwork.parents or yunwork in dsh.parents:
        raise ValueError("Shared Bridges require separate DSH and YunWork homes")
    return resolved


def serves_bridge(selected: str) -> bool:
    """Keep the owning host restriction unless the other host is explicitly configured."""
    return (
        selected in shared_bridge_homes()
        or not os.environ.get("AA_CONNECTOR_SCOPE", "").strip()
        or selected == runtime_type()
    )


def runtime_display_name(selected_runtime_type: str | None = None) -> str:
    """Resolve branding for one provider without changing another provider identity."""
    if (selected_runtime_type or runtime_type()) != "dsh":
        return (
            os.environ.get("YUNWORK_SHORT_NAME", "").strip()
            or os.environ.get("YUNWORK_PRODUCT_NAME", "").strip()
            or "云大师Agent"
        )
    return "DeepSeek Harness"


def dsh_config_schema() -> dict[str, Any]:
    positive_timeout = {"type": "integer", "minimum": 100, "maximum": 600_000}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {
            "defaultAgentPreset": {
                "type": "string", "minLength": 1, "maxLength": 256,
                "title": "新会话默认模式",
                "description": "仅用于以后创建的会话，已有会话保持原模式。",
            },
            "dshHome": {
                "type": "string",
                "minLength": 1,
                "title": "DSH home",
                "description": "Absolute data directory of the DSH host. When managed by YunWork, plain DSH defaults to ~/.dsh.",
            },
            "startupTimeoutMs": {
                **positive_timeout,
                "default": DEFAULT_STARTUP_TIMEOUT_MS,
            },
            "requestTimeoutMs": {
                **positive_timeout,
                "default": DEFAULT_REQUEST_TIMEOUT_MS,
            },
            "maxRestartAttempts": {
                "type": "integer",
                "minimum": 0,
                "maximum": 10,
                "default": DEFAULT_MAX_RESTART_ATTEMPTS,
                "description": "Fast reconnect attempts before polling the local Bridge every 5 seconds.",
            },
            "restartBackoffMs": {
                **positive_timeout,
                "default": DEFAULT_RESTART_BACKOFF_MS,
            },
        },
        "additionalProperties": False,
    }


def default_config_values() -> dict[str, Any]:
    return {
        "startupTimeoutMs": DEFAULT_STARTUP_TIMEOUT_MS,
        "requestTimeoutMs": DEFAULT_REQUEST_TIMEOUT_MS,
        "maxRestartAttempts": DEFAULT_MAX_RESTART_ATTEMPTS,
        "restartBackoffMs": DEFAULT_RESTART_BACKOFF_MS,
    }


def normalized_config_values(raw: dict[str, Any]) -> dict[str, Any]:
    values = {**default_config_values(), **raw}
    if "defaultAgentPreset" in values and (
        not isinstance(values["defaultAgentPreset"], str)
        or not 1 <= len(values["defaultAgentPreset"]) <= 256
    ):
        raise RuntimeInvalidRequestError("defaultAgentPreset must be a non-empty mode ID")
    dsh_home = values.get("dshHome")
    if dsh_home is not None:
        if (
            not isinstance(dsh_home, str)
            or not Path(dsh_home).expanduser().is_absolute()
        ):
            raise RuntimeInvalidRequestError("dshHome must be an absolute path")
        values["dshHome"] = canonical_path(dsh_home)
    for key in ("startupTimeoutMs", "requestTimeoutMs", "restartBackoffMs"):
        value = values.get(key)
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or not 100 <= value <= 600_000
        ):
            raise RuntimeInvalidRequestError(
                f"{key} must be an integer between 100 and 600000"
            )
    attempts = values.get("maxRestartAttempts")
    if (
        not isinstance(attempts, int)
        or isinstance(attempts, bool)
        or not 0 <= attempts <= 10
    ):
        raise RuntimeInvalidRequestError(
            "maxRestartAttempts must be an integer between 0 and 10"
        )
    return values


def dsh_home(values: dict[str, Any]) -> Path:
    """Resolve the instance home without inheriting YunWork's home for plain DSH."""
    configured = values.get("dshHome")
    if isinstance(configured, str):
        return Path(canonical_path(Path(configured)))
    # DSH_HOME belongs to the host that launched this Connector.
    host_home = os.environ.get("DSH_HOME") if runtime_type() == "dsh" else None
    path = Path(host_home) if host_home else runtime_owner.system_home() / ".dsh"
    return Path(canonical_path(path))


def bridge_directory(runtime_type: str = "dsh") -> Path:
    """Per-user rendezvous shared with the plugin; isolated under DSH_HOME when set."""
    shared_home = shared_bridge_homes().get(runtime_type)
    if shared_home is not None:
        return shared_home / "anywhere" / "dsh-bridge"
    if os.environ.get("AA_CONNECTOR_SCOPE", "").strip():
        # Only the selected runtime belongs to this host. Other types must never
        # republish another product's rendezvous during discovery or retries.
        if runtime_type != (os.environ.get("YUNWORK_ANYWHERE_RUNTIME_TYPE", "").strip() or "dsh"):
            return runtime_owner.runtime_directory() / "bridges" / runtime_type
        home = os.environ.get("YUNWORK_HOME", "") if runtime_type == "yunwork" else ""
        home = home.strip() or os.environ.get("DSH_HOME", "").strip()
        if home and Path(home).is_absolute():
            return Path(canonical_path(Path(home) / "anywhere" / "dsh-bridge"))
    dsh_home_env = os.environ.get("DSH_HOME", "").strip()
    if runtime_type == "yunwork" and dsh_home_env and Path(dsh_home_env).is_absolute():
        # Keep branded installations' existing rendezvous, without moving plain DSH.
        return Path(canonical_path(Path(dsh_home_env) / "anywhere" / "dsh-bridge"))
    return Path(canonical_path(runtime_owner.system_home() / ".agents-anywhere" / ("yunwork-bridge" if runtime_type == "yunwork" else "dsh-bridge")))


def endpoint_path(runtime_type: str = "dsh") -> Path:
    """Where this Connector publishes its Router for the plugin (the 2.0 rendezvous)."""
    return bridge_directory(runtime_type) / "connector.json"


def legacy_endpoint_path(values: dict[str, Any]) -> Path:
    """Endpoint location of 1.x plugins under DSH_HOME, kept only as the session identity."""
    return Path(
        canonical_path(
            dsh_home(values) / "agents-anywhere" / "bridge" / "endpoint.json"
        )
    )


def dsh_capabilities(reported: dict[str, Any] | None = None) -> dict[str, bool]:
    enabled = {
        row.get("capabilityId") for row in (reported or {}).get("capabilities", [])
        if isinstance(row, dict) and row.get("supported") and row.get("available") and row.get("allowed")
    }
    return {
        "modelCatalog": "catalog.model" in enabled,
        "permissionCatalog": "catalog.permission" in enabled,
        "sessionDiscovery": True,
        "sessionSnapshot": True,
        "sessionState": True,
        "sessionNotices": False,
        "createAndStartSession": "session.send_message" in enabled,
        "startTurn": "session.send_message" in enabled,
        "steerTurn": False,
        "interruptTurn": "session.interrupt" in enabled,
        "commands": "session.commands" in enabled,
        "interactions": False,
        "attachments": "runtime.attachment" in enabled,
        "ipc": True,
    }
