"""Admin operations and published client view for capability resources."""

import asyncio
import json
from datetime import UTC, datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response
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
        **row["data"],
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
    name = raw.get("displayName") or raw.get("name") or upstream_id
    if isinstance(name, dict):
        name = name.get("zh-CN") or name.get("zh") or name.get("en") or upstream_id
    category = raw.get("category")
    summary = raw.get("summary") or raw.get("description") or ""
    endpoints = []
    for server in raw.get("servers") or []:
        if not isinstance(server, dict):
            continue
        try:
            address = ResourceData.check_address(server.get("url") or "")
        except (ValueError, TypeError, AttributeError):
            continue
        # A stdio descriptor identifies the upstream transport without exporting executable commands.
        endpoints.append(
            {
                "url": address,
                "transport": server.get("transport"),
                "name": server.get("serverName"),
            }
        )
    data = ResourceData(
        kind=kind,
        name=name,
        category=category if isinstance(category, str) else "",
        summary=summary if isinstance(summary, str) else "",
        address=raw.get("downloadUrl")
        or raw.get("address")
        or next(
            (entry["url"] for entry in endpoints if entry["url"]),
            raw.get("homepage") or "",
        ),
    ).model_dump()
    data["servers"] = endpoints
    for field in ("version", "vendor", "icon", "tags", "expertType", "teamInfo"):
        if field in raw:
            data[field] = raw[field]
    namespace = {"connector": "connector", "skill": "gitcode:skill"}.get(
        kind, "gitcode"
    )
    identity = f"{namespace}:{upstream_id}"
    return identity, data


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


def page(rows, q, kind, category, recommended, limit, offset, published_only):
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
    return {"items": items[offset : offset + limit], "total": len(items)}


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
    response: Response,
    filters: Annotated[ResourceQuery, Query()],
    store: Annotated[object, Depends(get_store)],
):
    """Return published resources only, with no intermediary caching after takedown."""
    response.headers["Cache-Control"] = "no-store"
    return page(await read_rows(store), **filters.model_dump(), published_only=True)


@admin.get("")
async def list_resources(
    response: Response,
    filters: Annotated[ResourceQuery, Query()],
    store: Annotated[object, Depends(get_store)],
):
    """Return drafts and published resources to authenticated administrators."""
    response.headers["Cache-Control"] = "no-store"
    return page(await read_rows(store), **filters.model_dump(), published_only=False)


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
