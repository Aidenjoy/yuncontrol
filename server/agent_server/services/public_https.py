"""Pin catalog HTTP requests to a validated public address while retaining TLS identity."""

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit, urlunsplit


async def pin_public_https(url: str) -> tuple[str, dict[str, str], dict[str, str]]:
    """Resolve a validated HTTPS URL and connect only to a public IP on port 443."""
    parts = urlsplit(url)
    host = parts.hostname
    if not host or parts.scheme != "https" or parts.port not in (None, 443):
        raise ValueError("Expected a public HTTPS URL")
    infos = await asyncio.get_running_loop().getaddrinfo(
        host, 443, type=socket.SOCK_STREAM
    )
    addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
    if not addresses or any(
        not addr.is_global or addr.is_multicast for addr in addresses
    ):
        raise ValueError("Catalog host must resolve only to public unicast IPs")
    address = next((addr for addr in addresses if addr.version == 4), addresses[0])
    netloc = f"[{address}]" if address.version == 6 else str(address)
    return (
        urlunsplit(("https", netloc, parts.path, parts.query, "")),
        {"Host": parts.netloc},
        {"sni_hostname": host},
    )
