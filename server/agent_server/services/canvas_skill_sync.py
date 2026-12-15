"""BeefTV catalog synchronization into the canvas skill tables.

Metadata only: no archive is fetched here, no script is executed, and no model
is called. Package download is a separate, explicitly triggered operation.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx
from loguru import logger

from agent_server.core.canvas_skill import (
    BEEFTV_SOURCE,
    CanvasSkillSyncEntry,
    normalize_beeftv_release,
)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from agent_server.infra.repositories.canvas_skill import CanvasSkillRepository
    from agent_server.services.plugin_catalog_sync import PluginCatalogSync

DEFAULT_BASE_URL = "https://beeftv.cn/api/beeftv/skillhub/v1"
#: The upstream clamps ``pageSize`` to 100; asking for more silently truncates.
PAGE_SIZE = 100
MAX_PAGES = 1000


def base_url() -> str:
    """Return the configured market base URL, rejecting anything but HTTPS 443."""
    value = (
        (os.environ.get("AGENT_SERVER_BEEFTV_SKILLHUB_URL") or DEFAULT_BASE_URL)
        .strip()
        .rstrip("/")
    )
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or "\\" in value
        or any(char.isspace() or not char.isprintable() for char in value)
    ):
        raise ValueError("BeefTV 技能市场地址必须是无凭据的 HTTPS 443 地址")
    return value


class CanvasSkillSync:
    """Page through the public BeefTV catalog and commit bounded batches."""

    def __init__(
        self,
        catalog: PluginCatalogSync,
        repository: CanvasSkillRepository,
    ) -> None:
        """Reuse the plugin catalog transport, retry and progress helpers."""
        self._catalog = catalog
        self.repo = repository

    async def run_source(
        self, client: httpx.AsyncClient, job_id: str, actor: str
    ) -> None:
        """Sync the first valid occurrence of each skill and account for all rows."""
        await self._catalog.repo.sync_progress(job_id, source=BEEFTV_SOURCE)
        seen: set[str] = set()
        async for page, total, records in self._pages(client):
            if page == 1:
                await self._catalog.repo.sync_progress(job_id, total_delta=total)
            logger.info(
                "Canvas skill catalog metadata job={} page={} total={} records={}",
                job_id,
                page,
                total,
                len(records),
            )
            if records:
                await self._ingest(job_id, actor, records, seen)

    async def _pages(
        self, client: httpx.AsyncClient
    ) -> AsyncIterator[tuple[int, int, list]]:
        """Yield checked pages for full sync and single-skill refresh alike."""
        base = base_url()
        catalog = self._catalog
        page_size = PAGE_SIZE
        total: int | None = None
        for page in range(1, MAX_PAGES + 1):
            data = await catalog._json(
                client,
                f"{base}/catalog",
                {"page": page, "pageSize": page_size},
                custom=base != DEFAULT_BASE_URL,
            )
            if data.get("success") is not True:
                raise ValueError("BeefTV 目录返回 success=false")
            payload = data.get("data")
            if not isinstance(payload, dict):
                raise TypeError("data: expected an object")
            count = payload.get("total")
            catalog._integer(count, "total", 0, 100_000)
            catalog._expect(payload.get("page"), page, "page")
            size = payload.get("pageSize")
            catalog._integer(size, "pageSize", 1, PAGE_SIZE)
            # 步骤1、上游可缩小首屏页长，后续请求与条数校验都沿用实际值。
            if total is None:
                total, page_size = count, size
                if total > page_size * MAX_PAGES:
                    raise ValueError("BeefTV 目录分页超过上限")
            elif count != total or size != page_size:
                raise ValueError("BeefTV 目录在分页期间发生变化，请重试")
            # 步骤2、拒绝缺页或截断的响应，避免同步提前成功或误报技能不存在。
            records = payload.get("items")
            if not isinstance(records, list):
                raise TypeError("items: expected an array")
            expected = min(page_size, total - (page - 1) * page_size)
            catalog._expect(len(records), expected, "items.length")
            yield page, total, records
            if page * page_size >= total:
                return

    async def _ingest(
        self, job_id: str, actor: str, records: list, seen: set[str] | None = None
    ) -> None:
        """Commit one bounded page, skipping duplicate keys across this job."""
        if seen is None:
            seen = set()
        entries: list[CanvasSkillSyncEntry] = []
        failed = skipped = 0
        for raw in records:
            try:
                entry = normalize_beeftv_release(raw)
            except (ValueError, TypeError, KeyError):
                failed += 1
                continue
            if entry.skill_key in seen:
                skipped += 1
                continue
            seen.add(entry.skill_key)
            entries.append(entry)
        state = await self.repo.sync_batch(
            job_id, actor, entries, failed=failed, skipped=skipped
        )
        logger.info(
            "Canvas skill sync job={} processed={} created={} updated={} unchanged={} skipped={} failed={}",
            job_id,
            state.processed,
            state.created,
            state.updated,
            state.unchanged,
            state.skipped,
            state.failed,
        )

    async def fetch_latest(
        self, client: httpx.AsyncClient, source_id: str
    ) -> dict | None:
        """Find one skill's current upstream release by paging the public catalog."""
        async for _, _, records in self._pages(client):
            for record in records:
                key = record.get("skillId") if isinstance(record, dict) else None
                if isinstance(key, str) and key.strip() == source_id:
                    return record
        return None
