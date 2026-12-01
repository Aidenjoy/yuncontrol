"""Launch the original DeepSeek Harness CLI over ACP without a Bridge."""

import asyncio
import json
import tempfile
from dataclasses import replace
from pathlib import Path

from connector.core import runtime_owner

from ...domain.agents import AcpAgentDefinition, Executable, PathSetting
from ...domain.definitions import AcceptedPromptFailed, AcpError
from ...domain.dialect import AcpDialect
from ...infrastructure.launch import local_launch

# Import model providers only. Desktop UI, integrations and automations stay in Desktop.
DESKTOP_MODEL_PLUGINS = {
    "agent-default-model": "@deepseek-ai/dsh-agent-default-model",
    "llm-pi-ai": "@deepseek-ai/dsh-llm-pi-ai",
    "llm-xdpool": "dsh-xdpool",
}


class DshDialect(AcpDialect):
    """Translate DSH's explicit terminal turn error into an accepted failure."""

    def classify_error(self, error: Exception, phase: str) -> AcpError | None:
        if phase != "prompt" or not str(error).startswith("turn failed:"):
            return None
        detail = str(error).lower()
        if "api key" in detail or "credential" in detail:
            return AcceptedPromptFailed(
                "dsh_model_credential_missing",
                "DSH 已收到消息，但当前模型缺少有效凭据。请选择原版 DSH 中可用的模型。",
            )
        return AcceptedPromptFailed("dsh_turn_failed", "DSH 已收到消息，但执行失败。请检查原版 DSH 的模型和连接。")


async def apply_desktop_model_default(client, result, home):
    """Use the desktop's selected model when it is offered by the new ACP session."""
    import yaml

    path = Path(home).expanduser() / "profiles" / "desktop" / "cordis.patch.yml"
    if not path.is_file():
        return result
    for row in yaml.safe_load(path.read_text(encoding="utf-8")) or []:
        if not isinstance(row, dict) or row.get("id") != "agent-default-model":
            continue
        config = row.get("config") or {}
        provider, model = config.get("provider"), config.get("model")
        if not isinstance(provider, str) or not isinstance(model, str):
            break
        selected = json.dumps([provider, model], ensure_ascii=False, separators=(",", ":"))
        for option in result.get("configOptions", []):
            if option.get("category") != "model" or option.get("currentValue") == selected:
                continue
            if any(value.get("value") == selected
                   for group in option.get("options", [])
                   for value in group.get("options", [group])):
                return {**result, **await client.configure(result["sessionId"], option["id"], selected)}
        break
    return result


def desktop_model_launch(definition, values, root: Path):
    """Append the desktop model settings as a private ACP-only overlay."""
    import yaml

    launch = local_launch(definition, values)
    desktop = Path(values["dshHome"]).expanduser() / "profiles" / "desktop"
    patch = desktop / "cordis.patch.yml"
    if not patch.is_file():
        return launch
    try:
        rows = yaml.safe_load(patch.read_text(encoding="utf-8")) or []
        if not isinstance(rows, list):
            raise ValueError("expected a patch list")
        selected = []
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                continue
            name = DESKTOP_MODEL_PLUGINS.get(row["id"])
            if name is None or row.get("name", name) != name:
                continue
            config = row.get("config", {})
            if not isinstance(config, dict):
                raise ValueError("expected a model configuration")
            config = {key: value for key, value in config.items() if not key.startswith("automation")}
            package = desktop / "node_modules" / name
            entry = {
                "id": row["id"],
                "name": name,
                "config": config,
                **({"disabled": row["disabled"]} if "disabled" in row else {}),
            }
            if name == "dsh-xdpool":
                plugin = package / "lib" / "index.js"
                if not plugin.is_file():
                    continue
                entry["name"] = plugin.resolve().as_uri()
                selected.append({"insert": [entry]})
            else:
                selected.append(entry)
        if not selected:
            return launch
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=root, encoding="utf-8", delete=False) as file:
            staged = Path(file.name)
            try:
                # JSON is a YAML subset. Do not print or send provider secrets to Server.
                json.dump(selected, file, ensure_ascii=False)
                file.flush()
                overlay = root / "dsh-desktop-models.yml"
                staged.replace(overlay)
            finally:
                staged.unlink(missing_ok=True)
    except (OSError, ValueError, TypeError, yaml.YAMLError) as error:
        raise AcpError("dsh_desktop_models_invalid", "无法读取原版 DSH 的桌面模型配置。") from error
    return replace(launch, arguments=(*launch.arguments, "--patch", str(overlay)))


def _prepare_launch(context):
    """Build the DSH overlay each time a new ACP process starts."""
    async def prepare():
        return await asyncio.to_thread(
            desktop_model_launch, context.definition, dict(context.config.values), context.root
        )

    return prepare


def _normalize_home(_values, normalized):
    """Keep the ACP profile out of the launching YunWork host's data directory."""
    if not normalized.get("dshHome"):
        normalized["dshHome"] = str(runtime_owner.system_home() / ".dsh")
    return normalized


DSH_ACP = AcpAgentDefinition(
    runtime_type="dsh-acp",
    display_name="DeepSeek Harness",
    description="DeepSeek Harness",
    executable=Executable(
        "dsh",
        candidates=(
            "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh",
            "~/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh",
        ),
    ),
    arguments=("--profile", "acp"),
    check=("--profile", "acp", "--help"),
    settings=(PathSetting("dshHome", "DSH Home", "DSH_HOME"),),
    normalize_config=_normalize_home,
    dialect=lambda _context: DshDialect(),
    prepare_launch=_prepare_launch,
    native_inventory=True,
)
