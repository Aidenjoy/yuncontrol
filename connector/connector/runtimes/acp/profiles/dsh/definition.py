"""Launch the original DeepSeek Harness CLI over ACP without a Bridge."""

from connector.core import runtime_owner

from ...domain.agents import AcpAgentDefinition, Executable, PathSetting


def _normalize_home(_values, normalized):
    """Keep the ACP profile out of the launching YunWork host's data directory."""
    if not normalized.get("dshHome"):
        normalized["dshHome"] = str(runtime_owner.system_home() / ".dsh")
    return normalized


DSH_ACP = AcpAgentDefinition(
    runtime_type="dsh-acp",
    display_name="DeepSeek Harness (ACP)",
    description="DeepSeek Harness via ACP stdio",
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
    # The experimental provider only manages sessions created through ACP.
    native_inventory=False,
)
