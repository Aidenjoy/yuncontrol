"""Read public WorkBuddy catalog metadata and images without extracting packages."""

import asyncio
import hashlib
import json
import re
from io import BytesIO
from pathlib import PurePosixPath
from tempfile import TemporaryFile
from urllib.parse import quote
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

import httpx
from loguru import logger
from PIL import Image, UnidentifiedImageError

from agent_server.infra.files import FileStorage
from agent_server.services.resource_sources import ICON_TYPES
from agent_server.services.workbuddy_install import install_url

MIB = 1024 * 1024
EXPERT_BASE = (
    "https://acc-1258344699.cos.accelerate.myqcloud.com/workbuddy/expert-marketplace/"
)
FEEDS = {
    "experts": (EXPERT_BASE + "expert_center.json", 8 * MIB),
    "skills": (
        "https://download.codebuddy.cn/skill-marketplace/skill-marketplace.zip",
        64 * MIB,
    ),
    "connectors": (
        "https://acc-1258344699.cos.ap-guangzhou.myqcloud.com/connectors-config-v2/connectors-config.zip",
        64 * MIB,
    ),
}
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}")
ARCHIVE_LIMIT = 256 * MIB
INDEX_LIMIT = 8 * MIB
CONFIG_LIMIT = 128 * 1024
ICON_LIMIT = 6 * MIB
ICON_FEED_LIMIT = 24 * MIB
ICON_STORAGE = "catalog-workbuddy-icons"
SVG_DOCTYPE = (
    '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
    '"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">'
)


async def load_feed(feed: str) -> tuple[list[tuple[str, str, dict]], int]:
    """Stream one fixed public URL to a bounded temporary file and parse its metadata."""
    url, limit = FEEDS[feed]
    with TemporaryFile() as content:
        async with (
            asyncio.timeout(120),
            httpx.AsyncClient(
                timeout=25, follow_redirects=False, trust_env=False
            ) as client,
            client.stream("GET", url) as response,
        ):
            response.raise_for_status()
            size = 0
            async for chunk in response.aiter_bytes(128 * 1024):
                size += len(chunk)
                if size > limit:
                    raise ValueError("WorkBuddy download exceeds size limit")
                content.write(chunk)
        content.seek(0)
        return await asyncio.to_thread(parse_feed, feed, content)


def parse_feed(feed, content) -> tuple[list[tuple[str, str, dict]], int]:
    """Parse the feed and return usable metadata plus the count of malformed rows."""
    if feed == "experts":
        return expert_entries(json.load(content))
    with ZipFile(content) as archive:
        files = archive_files(archive)
        icons = {
            PurePosixPath(path).stem: path
            for path in sorted(files)
            if icon_path(path, "icons/")
        }
        if feed == "skills":
            index = archive_json(
                archive, files, ".codebuddy-skill/marketplace.json", INDEX_LIMIT
            )
            entries, failed = skill_entries(index, icons, files)
        elif feed == "connectors":
            index = archive_json(
                archive, files, ".codebuddy-connector/connectors.json", INDEX_LIMIT
            )
            entries, failed = connector_entries(index, icons, archive, files)
        else:
            raise ValueError("Unknown WorkBuddy feed")
        read_icons(archive, files, entries)
        return entries, failed


def archive_files(archive: ZipFile) -> dict:
    """Index validated entries. ZIP contents never become filesystem paths."""
    members = archive.infolist()
    if len(members) > 30_000 or sum(item.file_size for item in members) > ARCHIVE_LIMIT:
        raise ValueError("WorkBuddy ZIP exceeds expanded size or entry count limit")
    files = {}
    for item in members:
        name = item.filename.rstrip("/")
        mode = (item.external_attr >> 16) & 0o170000
        if (
            "\\" in name
            or ":" in name
            or any(part in ("", ".", "..") for part in name.split("/"))
            or mode not in (0, 0o040000, 0o100000)
            or item.flag_bits & 1
            or name in files
        ):
            raise ValueError("WorkBuddy ZIP contains an unsafe or duplicate entry")
        if not item.is_dir():
            files[name] = item
    return files


def archive_json(archive: ZipFile, files: dict, path: str, limit: int) -> dict:
    """Read an explicitly named JSON member within its own decompression limit."""
    entry = files.get(path)
    if entry is None or entry.file_size > limit:
        raise ValueError("WorkBuddy ZIP metadata is missing or too large")
    with archive.open(entry) as stream:
        payload = stream.read(limit + 1)
    if len(payload) > limit:
        raise ValueError("WorkBuddy ZIP metadata exceeds size limit")
    result = json.loads(payload)
    if not isinstance(result, dict):
        raise TypeError("WorkBuddy ZIP metadata must be a JSON object")
    return result


def index_rows(document, key: str) -> list:
    """Validate public index envelopes before accepting records."""
    rows = document.get(key) if isinstance(document, dict) else None
    if not isinstance(rows, list) or not rows or len(rows) > 5000:
        raise ValueError(f"Invalid WorkBuddy {key} index")
    return rows


def slug(value) -> str | None:
    """Accept stable upstream IDs and single directory names."""
    return value if isinstance(value, str) and SLUG.fullmatch(value) else None


def icon_path(value, prefix: str) -> bool:
    """Accept an image filename directly under its known catalog icon directory."""
    if not isinstance(value, str) or not value.startswith(prefix):
        return False
    filename = value.removeprefix(prefix)
    return bool(slug(filename) and PurePosixPath(filename).suffix.lower() in ICON_TYPES)


def public_record(record: dict) -> bool:
    """Skip records restricted to internal channels, deployment types, or plans."""
    visibility = record.get("visible_in")
    return not record.get("private") and (
        visibility is None or isinstance(visibility, list) and "public" in visibility
    )


def expert_entries(document) -> tuple[list[tuple[str, str, dict]], int]:
    """Read expert and team display metadata, retaining upstream plugin references."""
    rows = index_rows(document, "experts")
    categories = {
        row.get("id"): row.get("name")
        for row in index_rows(document, "categories")
        if isinstance(row, dict) and slug(row.get("id"))
    }
    entries = []
    failed = 0
    for row in rows:
        identifier = slug(row.get("id")) if isinstance(row, dict) else None
        if not identifier or row.get("expertType") not in ("agent", "team"):
            failed += 1
            continue
        if not public_record(row):
            continue
        expert_type = row["expertType"]
        raw = {
            "displayName": row.get("displayName"),
            "description": row.get("description"),
            "category": categories.get(row.get("categoryId"))
            if isinstance(row.get("categoryId"), str)
            else None,
            "categoryId": row.get("categoryId"),
            "expertType": expert_type,
            "tags": row.get("tags"),
        }
        if plugin := slug(row.get("plugin")):
            raw["packageRef"] = plugin
        prompt = row.get("promptFile")
        if expert_type == "team":
            raw["availability"] = "incompatible"
        elif plugin and isinstance(prompt, str):
            prefix = f"/plugins/{plugin}/agents/"
            filename = prompt.removeprefix(prefix)
            if filename != prompt and slug(filename) and filename.endswith(".md"):
                address = EXPERT_BASE + quote(prompt[1:], safe="/")
                raw.update(
                    _promptCandidate=address,
                    installCandidates=[{"url": address, "transport": "markdown"}],
                    availability="unverified",
                )
        avatar = row.get("avatar")
        path = avatar.removeprefix("/") if isinstance(avatar, str) else None
        if icon_path(path, "avatars/") or (
            plugin and icon_path(path, f"plugins/{plugin}/avatars/")
        ):
            raw["icon"] = EXPERT_BASE + quote(path, safe="/")
        if expert_type == "team" and isinstance(row.get("members"), list):
            raw["teamInfo"] = {
                "memberCount": len(row["members"]),
            }
        entries.append(("team" if expert_type == "team" else "expert", identifier, raw))
    return entries, failed


def skill_entries(
    index: dict, icons: dict, files: dict
) -> tuple[list[tuple[str, str, dict]], int]:
    """Read the official skill index and record each skill directory by reference."""
    entries = []
    failed = 0
    for row in index_rows(index, "skills"):
        identifier = slug(row.get("source")) if isinstance(row, dict) else None
        if not identifier or f"skills/{identifier}/SKILL.md" not in files:
            failed += 1
            continue
        if not public_record(row):
            continue
        tags = row.get("tags_zh")
        raw = {
            "displayName": row.get("name_zh") or row.get("name"),
            "description_zh": row.get("description_zh"),
            "description": row.get("description"),
            "category": row.get("category_zh")
            or (tags[0] if isinstance(tags, list) and tags else None),
            "tags": tags,
            "version": row.get("version"),
            "directoryRef": f"skills/{identifier}",
        }
        if icon := icons.get(identifier):
            raw["iconRef"] = icon
        entries.append(("skill", identifier, raw))
    return entries, failed


def connector_entries(
    index, icons, archive, files
) -> tuple[list[tuple[str, str, dict]], int]:
    """Read public connectors and classify only their transport and auth metadata."""
    entries = []
    failed = 0
    for row in index_rows(index, "connectors"):
        identifier = slug(row.get("id")) if isinstance(row, dict) else None
        directory = slug(row.get("source")) if identifier else None
        if not identifier or not directory:
            failed += 1
            continue
        if not public_record(row):
            continue
        prefix = f"connectors/{directory}"
        try:
            raw = connector_metadata(row, archive, files, prefix)
        except (OSError, RuntimeError, ValueError, TypeError):
            failed += 1
            continue
        if icon := icons.get(directory):
            raw["iconRef"] = icon
        entries.append(("connector", identifier, raw))
    return entries, failed


def connector_metadata(row: dict, archive: ZipFile, files: dict, prefix: str) -> dict:
    """Extract installation candidates and record runtime or authorization requirements."""
    transports = set()
    candidates = []
    auth = row.get("auth_mode")
    auth_mode = (
        auth
        if auth in ("oauth", "token", "server-side", "oneid-token", "mcp")
        else "unknown"
    )
    if f"{prefix}/token-schema.json" in files and auth_mode == "unknown":
        auth_mode = "token"

    path = f"{prefix}/mcp.json"
    if path in files:
        config = archive_json(archive, files, path, CONFIG_LIMIT).get("mcpServers")
        if not isinstance(config, dict):
            raise ValueError("Invalid WorkBuddy MCP configuration")
        for name, declaration in config.items():
            if (
                not isinstance(declaration, dict)
                or declaration.get("disabled") is True
                or declaration.get("enabled") is False
            ):
                continue
            transport = declaration.get("type")
            if transport == "stdio" or declaration.get("command"):
                transports.add("stdio")
                continue
            address = declaration.get("url")
            if not isinstance(address, str) or not address.startswith(
                ("http://", "https://")
            ):
                continue
            if transport in ("streamableHttp", "streamable-http", "http", None):
                transport = "streamable-http"
            elif transport != "sse":
                transport = "http"
            transports.add(transport)
            if url := install_url(address):
                requires_auth = bool(
                    declaration.get("staticHeaders")
                ) or has_private_headers(declaration.get("headers"))
                candidates.append(
                    {
                        "serverName": name[:120],
                        "url": url,
                        "transport": transport,
                        "requiresAuth": requires_auth,
                    }
                )
    if row.get("type") == "cli" or f"{prefix}/cli.json" in files:
        transports.add("cli")
    remote = bool(transports.intersection(("streamable-http", "sse", "http")))
    if remote and auth_mode != "unknown":
        availability = "requires-auth"
    elif any(
        candidate["transport"] == "streamable-http" and not candidate["requiresAuth"]
        for candidate in candidates
    ):
        availability = "unverified"
    elif any(candidate["requiresAuth"] for candidate in candidates):
        availability = "requires-auth"
    else:
        availability = "incompatible"
    return {
        "displayName": row.get("name_zh") or row.get("name"),
        "description_zh": row.get("description_zh"),
        "description": row.get("description"),
        "version": row.get("version"),
        "authMode": auth_mode,
        "needsSetup": availability == "requires-auth",
        "availability": availability,
        "transports": sorted(transports),
        "installCandidates": candidates,
    }


def has_private_headers(headers: object) -> bool:
    """Require separate authorization for custom headers instead of forwarding them."""
    if not isinstance(headers, dict):
        return bool(headers)
    return any(key.lower() not in ("accept", "content-type") for key in headers)


def read_icons(
    archive: ZipFile, files: dict, entries: list[tuple[str, str, dict]]
) -> None:
    """Attach only the bounded image blobs referenced by imported public records."""
    used = skipped = 0
    for _, _, raw in entries:
        path = raw.get("iconRef")
        if path is None:
            continue
        item = files[path]
        if item.file_size > min(ICON_LIMIT, ICON_FEED_LIMIT - used):
            skipped += 1
            continue
        used += item.file_size
        try:
            with archive.open(item) as stream:
                content = stream.read(item.file_size + 1)
            if len(content) != item.file_size:
                raise ValueError("Invalid WorkBuddy icon size")
            raw["_icon"] = validate_icon(content, path)
        except (
            BadZipFile,
            OSError,
            RuntimeError,
            ValueError,
            ElementTree.ParseError,
            Image.DecompressionBombError,
        ):
            skipped += 1
    if skipped:
        logger.warning("WorkBuddy skipped {} invalid or oversized icons", skipped)


def validate_icon(content: bytes, path: str) -> tuple[bytes, str]:
    """Identify raster images by contents and accept SVG without XML entities."""
    try:
        with Image.open(BytesIO(content), formats=("PNG", "JPEG", "WEBP")) as image:
            if max(image.size) > 4096:
                raise ValueError("WorkBuddy icon has oversized dimensions")
            media = Image.MIME[image.format]
            image.verify()
        return content, media
    except UnidentifiedImageError:
        if not path.lower().endswith(".svg"):
            raise
    svg = content.decode("utf-8-sig").replace(SVG_DOCTYPE, "", 1)
    if "<!DOCTYPE" in svg or "<!ENTITY" in svg:
        raise ValueError("Disallowed XML declaration in WorkBuddy icon")
    root = ElementTree.fromstring(svg)
    if root.tag not in ("svg", "{http://www.w3.org/2000/svg}svg"):
        raise ValueError("Invalid WorkBuddy SVG icon")
    return svg.encode("utf-8"), "image/svg+xml"


async def store_icons(files: FileStorage, entries: list[tuple[str, str, dict]]) -> None:
    """Save deduplicated, content-addressed public icons before publishing references."""
    pending = {}
    for _, _, raw in entries:
        if icon := raw.pop("_icon", None):
            content, media = icon
            digest = hashlib.sha256(content).hexdigest()
            pending[digest] = (content, media)
            raw["_iconDigest"] = digest
    if not pending:
        return

    items = list(pending.items())
    async with asyncio.timeout(45):
        for offset in range(0, len(items), 12):
            await asyncio.gather(
                *(
                    files.write(ICON_STORAGE, digest, content, {"mediaType": media})
                    for digest, (content, media) in items[offset : offset + 12]
                )
            )
