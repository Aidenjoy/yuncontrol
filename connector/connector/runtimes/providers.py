from __future__ import annotations

from connector.runtime_protocol import RuntimeProvider
from connector.runtimes.acp.profiles.antigravity.definition import ANTIGRAVITY
from connector.runtimes.acp.profiles.codebuddy.definition import CODEBUDDY
from connector.runtimes.acp.profiles.commandcode.definition import COMMAND_CODE
from connector.runtimes.acp.profiles.dsh.definition import DSH_ACP
from connector.runtimes.acp.profiles.hermes.provider import hermes_acp_provider
from connector.runtimes.acp.profiles.mimo.definition import MIMO
from connector.runtimes.acp.profiles.minimax.definition import MINIMAX
from connector.runtimes.acp.profiles.opencode.definition import OPENCODE
from connector.runtimes.acp.profiles.pi.provider import pi_acp_provider
from connector.runtimes.acp.provider import AcpAgentProvider
from connector.runtimes.claude.provider import ClaudeProvider
from connector.runtimes.codex.provider import CodexProvider
from connector.runtimes.dsh.provider import DshProvider
from connector.runtimes.yunwork.provider import YunworkProvider


def default_runtime_providers() -> tuple[RuntimeProvider, ...]:
    return (
        YunworkProvider(),
        CodexProvider(),
        ClaudeProvider(),
        # DSH connects through the Bridge plugin again, so it is advertised.
        DshProvider(),
        # Kept only so existing "dsh-acp" instances still resolve by type;
        # RuntimeSupervisor.discover() no longer offers it as a connection method.
        AcpAgentProvider(DSH_ACP),
        pi_acp_provider(),
        hermes_acp_provider(),
        AcpAgentProvider(COMMAND_CODE),
        AcpAgentProvider(OPENCODE),
        AcpAgentProvider(ANTIGRAVITY),
        AcpAgentProvider(MINIMAX),
        AcpAgentProvider(CODEBUDDY),
        AcpAgentProvider(MIMO),
    )
