"""Check which public WorkBuddy resources the current YunWork installer can use."""

import asyncio
import ipaddress
import json
import re
from urllib.parse import urlsplit

import httpx
from loguru import logger

from agent_server.services.public_https import pin_public_https

CATALOG_CHECK_LIMIT = 120
CHECK_CONCURRENCY = 16
PROBE_BODY_LIMIT = 256 * 1024
MCP_VERSIONS = ("2025-03-26", "2025-06-18", "2025-11-25")
NEW_MCP_VERSION = "2026-07-28"
SECRET_PATH = re.compile(
    r"(?:^|/)(?:eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_.-]+|[A-Za-z0-9_-]{48,})(?:/|$)"
)


def install_url(value: object) -> str | None:
    """Accept credential-free public HTTPS URLs with no query or fragment."""
    if (
        not isinstance(value, str)
        or len(value) > 2048
        or not value.isascii()
        or any(
            ord(char) < 33 or ord(char) == 127 or char in "\\{}$<>@?#%"
            for char in value
        )
    ):
        return None
    try:
        parts = urlsplit(value)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or not re.fullmatch(r"[a-z0-9.-]+\.[a-z0-9-]+", parts.hostname)
            or parts.port not in (None, 443)
            or parts.hostname.endswith(
                (".local", ".localhost", ".internal", ".test", ".invalid")
            )
            or SECRET_PATH.search(parts.path)
        ):
            return None
        if (
            re.fullmatch(r"[0-9.]+", parts.hostname)
            and not ipaddress.ip_address(parts.hostname).is_global
        ):
            return None
    except ValueError:
        return None
    return value


def artifact_url(value: object, kind: str) -> str | None:
    """Return an operator-reviewed URL for an independent skill or expert file."""
    url = install_url(value)
    extension = {"skill": ".zip", "expert": ".md"}.get(kind)
    return (
        url
        if url and extension and urlsplit(url).path.lower().endswith(extension)
        else None
    )


async def verify_installation(entries: list[tuple[str, str, dict]]) -> None:
    """Verify all supported candidates with bounded concurrency and no credentials."""
    gate = asyncio.Semaphore(CHECK_CONCURRENCY)
    async with httpx.AsyncClient(
        timeout=5,
        trust_env=False,
        follow_redirects=False,
        # The transport URL is an IP; pooled TLS connections must not cross SNI names.
        limits=httpx.Limits(
            max_connections=CHECK_CONCURRENCY, max_keepalive_connections=0
        ),
    ) as client:

        async def verify(kind: str, raw: dict) -> None:
            async with gate:
                if kind == "expert" and (address := raw.get("_promptCandidate")):
                    await verify_expert(client, address, raw)
                elif kind == "connector" and raw.get("availability") == "unverified":
                    await verify_connector(client, raw)

        try:
            async with asyncio.timeout(CATALOG_CHECK_LIMIT):
                await asyncio.gather(*(verify(kind, raw) for kind, _, raw in entries))
        except TimeoutError:
            logger.warning(
                "WorkBuddy installation verification exceeded the feed time budget"
            )


async def verify_expert(client: httpx.AsyncClient, address: str, raw: dict) -> None:
    """Verify the fixed Tencent CDN response is usable expert Markdown."""
    try:
        async with (
            asyncio.timeout(7),
            client.stream("GET", address) as response,
        ):
            response.raise_for_status()
            media = (
                response.headers.get("Content-Type", "")
                .split(";", 1)[0]
                .strip()
                .lower()
            )
            if media not in (
                "text/markdown",
                "text/x-markdown",
                "text/plain",
                "application/octet-stream",
            ):
                return
            content = bytearray()
            async for chunk in response.aiter_bytes():
                content.extend(chunk)
                if len(content) > 1024 * 1024:
                    return
            prompt = content.decode("utf-8-sig").strip()
            if not prompt or prompt.startswith("<") or "\x00" in prompt:
                return
            raw.update(address=address, availability="installable")
    except (httpx.HTTPError, TimeoutError, UnicodeError):
        return


async def verify_connector(client: httpx.AsyncClient, raw: dict) -> None:
    """Publish each verified Streamable HTTP endpoint and classify authentication replies."""
    verified = []
    requires_auth = False
    for candidate in raw["installCandidates"]:
        if candidate["transport"] != "streamable-http" or candidate["requiresAuth"]:
            continue
        address = candidate["url"]
        try:
            async with asyncio.timeout(9):
                url, headers, extensions = await pin_public_https(address)
                if await list_mcp_tools(client, url, headers, extensions):
                    verified.append(candidate)
        except PermissionError:
            requires_auth = True
        except (httpx.HTTPError, OSError, ValueError, TypeError, RecursionError):
            continue
    if verified:
        raw.update(servers=verified, availability="installable", authMode="none")
    elif requires_auth or any(
        candidate["requiresAuth"] for candidate in raw["installCandidates"]
    ):
        raw.update(availability="requires-auth", needsSetup=True)


async def list_mcp_tools(client, url, headers, extensions) -> bool:
    """Check the MCP protocol and discover tools without executing any of them."""
    headers = {**headers, "Accept": "application/json, text/event-stream"}
    initialize = {
        "protocolVersion": MCP_VERSIONS[-1],
        "capabilities": {},
        "clientInfo": {"name": "YunControl", "version": "1"},
    }
    try:
        handshake, session = await mcp_request(
            client, url, headers, extensions, "initialize", initialize, 1
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code not in (400, 404, 405, 422):
            raise
        handshake, session = {}, None
    session_version = handshake.get("protocolVersion")
    if session_version in MCP_VERSIONS:
        headers["MCP-Protocol-Version"] = session_version
        if session:
            if not re.fullmatch(r"[!-~]{1,256}", session):
                return False
            headers["Mcp-Session-Id"] = session
        await mcp_request(
            client, url, headers, extensions, "notifications/initialized", {}, None
        )
        result, _ = await mcp_request(
            client, url, headers, extensions, "tools/list", {}, 2
        )
    else:
        headers.update(
            {"MCP-Protocol-Version": NEW_MCP_VERSION, "Mcp-Method": "tools/list"}
        )
        params = {"_meta": {"io.modelcontextprotocol/protocolVersion": NEW_MCP_VERSION}}
        result, _ = await mcp_request(
            client, url, headers, extensions, "tools/list", params, 2
        )
    tools = result.get("tools")
    return isinstance(tools, list) and any(
        isinstance(tool, dict) and isinstance(tool.get("name"), str) and tool["name"]
        for tool in tools
    )


async def mcp_request(client, url, headers, extensions, method, params, request_id):
    """Read a bounded JSON-RPC response from either JSON or an SSE event."""
    request = {"jsonrpc": "2.0", "method": method, "params": params}
    if request_id is not None:
        request["id"] = request_id
    async with client.stream(
        "POST", url, headers=headers, extensions=extensions, json=request
    ) as response:
        if response.status_code in (401, 403):
            raise PermissionError("MCP authorization required")
        response.raise_for_status()
        if request_id is None:
            return {}, None
        session = response.headers.get("Mcp-Session-Id")
        media = response.headers.get("Content-Type", "").partition(";")[0].lower()
        if media not in ("application/json", "text/event-stream"):
            return {}, None
        content = bytearray()
        async for chunk in response.aiter_bytes():
            content.extend(chunk)
            if len(content) > PROBE_BODY_LIMIT:
                return {}, None
            if media == "text/event-stream" and (
                result := sse_result(content, request_id)
            ):
                return result, session
        if media == "application/json":
            return rpc_result(json.loads(content), request_id), session
        return {}, None


def sse_result(content: bytes | bytearray, request_id: int) -> dict:
    """Find a matching JSON-RPC result among complete SSE frames."""
    frames = content.replace(b"\r\n", b"\n").split(b"\n\n")[:-1]
    for frame in frames:
        data = b"\n".join(
            line[5:].lstrip()
            for line in frame.splitlines()
            if line.startswith(b"data:")
        )
        if data and (result := rpc_result(json.loads(data), request_id)):
            return result
    return {}


def rpc_result(message: object, request_id: int) -> dict:
    """Return only the result attached to the current JSON-RPC request."""
    if (
        isinstance(message, dict)
        and message.get("jsonrpc") == "2.0"
        and message.get("id") == request_id
    ):
        result = message.get("result")
        if isinstance(result, dict):
            return result
    return {}
