"""Admin operations and published client view for capability resources."""

import asyncio
import json
import os
from datetime import UTC, datetime
from typing import Annotated, Literal
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from agent_server.deps import get_store, require_admin
from agent_server.infra.db.schema import instance_settings
from agent_server.services import resource_sources

Kind = Literal["expert", "team", "skill", "connector"]
KEY = "capability-resources-v1"
admin = APIRouter(prefix="/admin/resources", dependencies=[Depends(require_admin)])
public = APIRouter(prefix="/resources")


class ResourceData(BaseModel):
    """Editable resource metadata, including inert HTTP/HTTPS addresses."""

    name: str = Field(min_length=1, max_length=200)
    kind: Kind
    category: str = Field("", max_length=120)
    summary: str = Field("", max_length=5000)
    address: str = Field("", max_length=4096)

    @field_validator("address")
    @classmethod
    def check_address(cls, value: str) -> str:
        """Allow public catalog and OSS links without performing a request."""
        if not value:
            return value
        url = urlsplit(value)
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or "@" in url.netloc
            or "#" in value
            or any(c.isspace() or c == chr(92) for c in value)
        ):
            raise ValueError("Expected an HTTP/HTTPS resource URL")
        _ = url.port
        return value


class BulkUpdate(BaseModel):
    """Apply one publication or recommendation decision to selected resources."""

    ids: list[str] = Field(min_length=1, max_length=200)
    published: bool | None = None
    recommended: bool | None = None


def visible(row):
    """Merge upstream data and administrative overrides for API consumers."""
    return {
        **{key: value for key, value in row["data"].items() if key != "_repoIcon"},
        **row.get("overrides", {}),
        "id": row["id"],
        "source": row["source"],
        "published": row["published"],
        "recommended": row["recommended"],
    }


def normalize(kind, upstream_id, raw):
    """Map explicit catalog fields and safe connector endpoint descriptors."""
    if (
        not isinstance(upstream_id, str)
        or not upstream_id
        or len(upstream_id) > 200
        or "/" in upstream_id
    ):
        raise ValueError("Invalid upstream resource ID")
    name = next(
        (
            text
            for value in (raw.get("displayName"), raw.get("name"))
            if (text := localized(value))
        ),
        upstream_id,
    )
    category = localized(raw.get("category")) or localized(raw.get("categoryId"))
    summary = next(
        (
            text
            for field in (
                "summary",
                "displayDescription",
                "description_zh",
                "description",
                "description_en",
            )
            if (text := localized(raw.get(field)))
        ),
        "",
    )
    endpoints = connector_endpoints(raw) if kind == "connector" else []
    data = ResourceData(
        kind=kind,
        name=name[:200],
        category=category[:120],
        summary=summary[:5000],
        address=raw.get("downloadUrl")
        or raw.get("address")
        or next(
            (entry["url"] for entry in endpoints if entry["url"]),
            raw.get("homepage") or "",
        ),
    ).model_dump()
    data["servers"] = endpoints
    for field in ("version", "vendor", "icon", "expertType", "teamInfo"):
        if field in raw:
            data[field] = raw[field]
    tags = raw.get("tags")
    if isinstance(tags, list):
        data["tags"] = list(
            dict.fromkeys(text for tag in tags if (text := localized(tag)))
        )
    if kind == "connector" and "vendor" not in data:
        vendor = localized(raw.get("author"))
        if vendor:
            data["vendor"] = vendor
    for field in ("icon", "iconSource", "iconDownloadedFrom"):
        candidate = raw.get(field)
        if isinstance(candidate, str) and candidate.strip().startswith(
            ("https://", "http://")
        ):
            try:
                data["icon"] = ResourceData.check_address(candidate.strip())
            except ValueError:
                continue
            break
    if isinstance(raw.get("_repoIcon"), dict):
        data["_repoIcon"] = raw["_repoIcon"]
    if kind == "connector":
        auth = raw.get("auth")
        mode = auth.get("mode") if isinstance(auth, dict) else raw.get("authMode")
        if isinstance(mode, str) and mode.strip():
            data["authMode"] = mode.strip()[:64]
        if isinstance(raw.get("needsSetup"), bool):
            data["needsSetup"] = raw["needsSetup"]
    namespace = {"connector": "connector", "skill": "gitcode:skill"}.get(
        kind, "gitcode"
    )
    identity = f"{namespace}:{upstream_id}"
    return identity, data


def localized(value) -> str:
    """Select the Chinese or English string used by an upstream manifest."""
    if isinstance(value, dict):
        value = next(
            (
                value.get(key)
                for key in ("zh-CN", "zh", "en")
                if isinstance(value.get(key), str) and value[key].strip()
            ),
            "",
        )
    return value.strip() if isinstance(value, str) else ""


def connector_endpoints(raw: dict) -> list[dict]:
    """Normalize GitCode and GitHub MCP endpoints without forwarding credentials."""
    config = raw.get("config")
    nested = config.get("mcpServers") if isinstance(config, dict) else None
    candidates = [
        (entry.get("serverName"), entry)
        for entry in (raw.get("servers") or [])
        if isinstance(entry, dict)
    ]
    if isinstance(nested, dict):
        candidates.extend(
            (name, entry) for name, entry in nested.items() if isinstance(entry, dict)
        )
    if not candidates:
        candidates.append((raw.get("id"), raw))
    endpoints = []
    for name, entry in candidates:
        if entry.get("disabled") is True or entry.get("enabled") is False:
            continue
        transport = entry.get("transport") or entry.get("type")
        if transport in ("streamableHttp", "http"):
            transport = "streamable-http"
        if transport not in ("streamable-http", "sse", "stdio", "cli"):
            continue
        try:
            url = ResourceData.check_address(entry.get("url") or "")
        except (ValueError, TypeError, AttributeError):
            continue
        if transport in ("stdio", "cli") or any(
            token in url for token in ("{", "}", "$", "<", ">")
        ):
            url = ""
        headers = entry.get("headers")
        endpoint = {"url": url, "transport": transport, "name": localized(name) or None}
        if url and isinstance(headers, dict):
            allowed = {
                key: value
                for key, value in headers.items()
                if key.lower() in ("accept", "content-type")
                and isinstance(value, str)
                and len(value) <= 256
                and "\r" not in value
                and "\n" not in value
                and not any(token in value for token in ("{", "}", "$", "<", ">"))
            }
            if allowed:
                endpoint["headers"] = allowed
        endpoints.append(endpoint)
    return endpoints


async def read_rows(store):
    """Read this module's isolated catalog from existing instance storage."""
    async with store._engine.connect() as conn:
        value = await conn.scalar(
            select(instance_settings.c.value).where(instance_settings.c.key == KEY)
        )
    return json.loads(value) if value else {}


async def change(store, action):
    """Serialize sync and admin updates on one row to preserve operating decisions."""
    async with store._engine.begin() as conn:
        now = datetime.now(UTC).isoformat()
        await conn.execute(
            insert(instance_settings)
            .values(key=KEY, value="{}", updated_at=now)
            .on_conflict_do_nothing()
        )
        value = await conn.scalar(
            select(instance_settings.c.value)
            .where(instance_settings.c.key == KEY)
            .with_for_update()
        )
        rows = json.loads(value)
        result = action(rows)
        await conn.execute(
            update(instance_settings)
            .where(instance_settings.c.key == KEY)
            .values(value=json.dumps(rows, ensure_ascii=False), updated_at=now)
        )
        return result


def page(
    rows, q, kind, category, recommended, limit, offset, published_only, icon_endpoint
):
    """Filter before paginating, with recommended items first."""
    items = []
    for row in rows.values():
        item = visible(row)
        if published_only and not item["published"]:
            continue
        if kind and kind != item["kind"] or category and category != item["category"]:
            continue
        if recommended is not None and recommended != item["recommended"]:
            continue
        if (
            q.casefold()
            not in " ".join((item["name"], item["summary"], item["id"])).casefold()
        ):
            continue
        items.append(item)
    items.sort(
        key=lambda item: (not item["recommended"], item["name"].casefold(), item["id"])
    )
    result = items[offset : offset + limit]
    for item in result:
        reference = rows[item["id"]]["data"].get("_repoIcon")
        existing = item.get("icon")
        if reference and not (
            isinstance(existing, str) and existing.startswith(("https://", "http://"))
        ):
            item["icon"] = f"{icon_endpoint}?{urlencode(reference)}"
    return {"items": result, "total": len(items)}


def icon_endpoint(request: Request) -> str:
    """Use the deployment's public origin when constructing client image URLs."""
    url = request.url_for("resource_icon")
    configured = os.environ.get("AGENT_SERVER_PUBLIC_ORIGIN", "").strip().rstrip("/")
    return f"{configured}{url.path}" if configured else str(url)


@public.get("/icon")
async def resource_icon(
    path: Annotated[str, Query(max_length=512)],
    ref: Annotated[str, Query(pattern=r"^[a-f0-9]{40}$")],
):
    """Serve a public GitCode image by its pinned repository path."""
    content_type = resource_sources.icon_type(path)
    if content_type is None:
        raise HTTPException(404, "Icon not found")
    try:
        content = await resource_sources.load_icon(path, ref)
    except (httpx.HTTPError, TimeoutError, TypeError, ValueError) as exc:
        raise HTTPException(502, "Resource icon unavailable") from exc
    return Response(
        content,
        media_type=content_type,
        headers={
            "Cache-Control": "public, max-age=86400",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'",
        },
    )


class ResourceQuery(BaseModel):
    """List filters shared by the public and administration endpoints."""

    q: str = Field("", max_length=200)
    kind: Kind | None = None
    category: str = Field("", max_length=120)
    recommended: bool | None = None
    limit: int = Field(50, ge=1, le=100)
    offset: int = Field(0, ge=0)


@public.get("")
async def list_published(
    request: Request,
    response: Response,
    filters: Annotated[ResourceQuery, Query()],
    store: Annotated[object, Depends(get_store)],
):
    """Return published resources only, with no intermediary caching after takedown."""
    response.headers["Cache-Control"] = "no-store"
    return page(
        await read_rows(store),
        **filters.model_dump(),
        published_only=True,
        icon_endpoint=icon_endpoint(request),
    )


@admin.get("")
async def list_resources(
    request: Request,
    response: Response,
    filters: Annotated[ResourceQuery, Query()],
    store: Annotated[object, Depends(get_store)],
):
    """Return drafts and published resources to authenticated administrators."""
    response.headers["Cache-Control"] = "no-store"
    return page(
        await read_rows(store),
        **filters.model_dump(),
        published_only=False,
        icon_endpoint=icon_endpoint(request),
    )


@admin.post("", status_code=201)
async def create_resource(
    payload: ResourceData, store: Annotated[object, Depends(get_store)]
):
    """Create a manual draft with a stable ID."""

    def apply(rows):
        identifier = f"manual:{uuid4()}"
        row = {
            "id": identifier,
            "source": "manual",
            "data": payload.model_dump(),
            "published": False,
            "recommended": False,
        }
        rows[identifier] = row
        return visible(row)

    return await change(store, apply)


@admin.patch("/bulk")
async def bulk_update(
    payload: BulkUpdate, store: Annotated[object, Depends(get_store)]
):
    """Atomically apply bulk publication and recommendation changes."""
    flags = payload.model_dump(exclude={"ids"}, exclude_none=True)
    if not flags:
        raise HTTPException(422, "Choose publication or recommendation")

    def apply(rows):
        identifiers = set(payload.ids)
        if identifiers.difference(rows):
            raise HTTPException(404, "Resource not found")
        for identifier in identifiers:
            rows[identifier].update(flags)
        return {"updated": len(identifiers)}

    return await change(store, apply)


@admin.patch("/{identifier}")
async def edit_resource(
    identifier: str, payload: ResourceData, store: Annotated[object, Depends(get_store)]
):
    """Save administrator metadata independently of the upstream snapshot."""

    def apply(rows):
        if identifier not in rows:
            raise HTTPException(404, "Resource not found")
        row = rows[identifier]
        row["overrides"] = {
            key: value
            for key, value in payload.model_dump().items()
            if value != row["data"][key] or key in row.get("overrides", {})
        }
        return visible(row)

    return await change(store, apply)


@admin.post("/sync")
async def sync_resources(store: Annotated[object, Depends(get_store)]):
    """Read both catalogs and apply changed records without overwriting admin decisions."""
    results = await asyncio.gather(
        asyncio.wait_for(resource_sources.gitcode(), 240),
        asyncio.wait_for(resource_sources.github(), 60),
        return_exceptions=True,
    )
    errors = {}
    incoming = {}
    failed = 0
    for source, result in zip(("gitcode", "github"), results, strict=True):
        if isinstance(result, BaseException):
            errors[source] = type(result).__name__
            continue
        for kind, upstream_id, raw in result:
            try:
                identifier, data = normalize(kind, upstream_id, raw)
            except (ValueError, TypeError, AttributeError):
                failed += 1
                continue
            incoming[identifier] = (source, data)

    def apply(rows):
        counts = {"created": 0, "updated": 0, "unchanged": 0}
        for identifier, (source, data) in incoming.items():
            if (old := rows.get(identifier)) is None:
                rows[identifier] = {
                    "id": identifier,
                    "data": data,
                    "source": source,
                    "published": False,
                    "recommended": False,
                }
                counts["created"] += 1
            elif old["source"] == "github" and source != "github":
                counts["unchanged"] += 1
            elif old["data"] != data or old["source"] != source:
                old.update(data=data, source=source)
                counts["updated"] += 1
            else:
                counts["unchanged"] += 1
        return {**counts, "failed": failed, "errors": errors}

    return await change(store, apply)
