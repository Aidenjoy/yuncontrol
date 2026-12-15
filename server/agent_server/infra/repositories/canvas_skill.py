"""Canvas skill persistence: batched sync, publication, releases and packages."""

from __future__ import annotations

import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from loguru import logger
from sqlalchemy import Text, bindparam, cast, func, insert, or_, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from agent_server.core.canvas_skill import (
    CANVAS_SKILL_TYPE,
    CanvasSkillDetail,
    CanvasSkillList,
    CanvasSkillReleaseView,
    CanvasSkillSummary,
    CanvasSkillSyncEntry,
    CanvasSkillView,
    CanvasSkillWrite,
    SkillMarkdown,
    distributable,
)
from agent_server.core.plugin_catalog import PluginSyncState
from agent_server.infra.db.schema import canvas_skill_flow as flow
from agent_server.infra.db.schema import canvas_skill_info as info
from agent_server.infra.db.schema import canvas_skill_release as release
from agent_server.infra.db.schema import instance_settings
from agent_server.infra.repositories.plugin_catalog import PluginCatalogRepository

_CLOCK_KEY = "canvas-skill-clock"
_DOWNLOAD_LEASE = timedelta(minutes=5)
_LIST_COLUMNS = [column for column in info.c if column.name != "raw_metadata"]


class CanvasSkillRepository:
    """Read live publication state on every query; no cached skill index."""

    def __init__(
        self, engine: AsyncEngine, sync_state: PluginCatalogRepository | None = None
    ) -> None:
        """Share the server engine and the existing sync-job lease bookkeeping."""
        self._engine = engine
        self._sync_state = sync_state or PluginCatalogRepository(engine)

    # ------------------------------------------------------------------ reads

    @staticmethod
    def _view(row, *, public: bool = False) -> CanvasSkillView:
        """Keep raw errors and unverified package metadata in the admin view."""
        show_files = not public or distributable(row["package_status"], row["license"])
        return CanvasSkillView(
            id=str(row["id"]),
            skillKey=row["skill_key"],
            skillType=row["skill_type"],
            source=row["source"],
            sourceId=row["source_id"],
            releaseId=row["release_id"],
            name=row["name"],
            description=row["description"],
            version=row["version"],
            author=row["author"],
            license=row["license"],
            category=row["category"],
            tags=row["tags"] or [],
            requirements=row["requirements"] or [],
            requirementNotes=row["requirement_notes"],
            sourceUrl=row["source_url"],
            downloadUrl=row["download_url"] if show_files else "",
            archiveSha256=row["archive_sha256"],
            archiveBytes=row["archive_bytes"],
            contentHash=row["content_hash"],
            fileManifest=row["file_manifest"] if show_files else [],
            compatibility=row["compatibility"] or {},
            verification=row["verification"],
            status=row["status"],
            packageStatus=row["package_status"],
            packageError="" if public else row["package_error"],
            createdAt=row["create_time"].isoformat(),
            updatedAt=row["update_time"].isoformat(),
        )

    @staticmethod
    def _release_view(row, *, public: bool = False) -> CanvasSkillReleaseView:
        """Apply the requested release's own distribution policy to its manifest."""
        show_files = not public or distributable(row["package_status"], row["license"])
        return CanvasSkillReleaseView(
            id=str(row["id"]),
            releaseId=row["release_id"],
            version=row["version"],
            contentHash=row["content_hash"],
            archiveSha256=row["archive_sha256"],
            archiveBytes=row["archive_bytes"],
            fileManifest=row["file_manifest"] if show_files else [],
            downloadUrl=row["download_url"] if show_files else "",
            publishedAt=row["published_at"],
            skillName=row["skill_name"] if show_files else "",
            skillDescription=row["skill_description"] if show_files else "",
            skillVersion=row["skill_version"] if show_files else "",
            packageStatus=row["package_status"],
            packageError="" if public else row["package_error"],
            verification=row["verification"],
            verifiedAt=row["verified_at"].isoformat() if row["verified_at"] else None,
            createdAt=row["create_time"].isoformat(),
            updatedAt=row["update_time"].isoformat(),
        )

    async def list(
        self,
        q: str = "",
        category: str = "",
        source: str = "",
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
        public: bool = False,
    ) -> CanvasSkillList:
        """Filter before counting/paging; search input is treated as literal text."""
        conditions = [info.c.deleted == 0, info.c.skill_type == CANVAS_SKILL_TYPE]
        if public:
            conditions.append(info.c.status == "published")
        elif status:
            conditions.append(info.c.status == status)
        if source:
            conditions.append(info.c.source == source)
        if category:
            conditions.append(info.c.category == category)
        if q:
            needle = (
                "%"
                + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                + "%"
            )
            conditions.append(
                or_(
                    info.c.name.ilike(needle, escape="\\"),
                    info.c.description.ilike(needle, escape="\\"),
                    info.c.author.ilike(needle, escape="\\"),
                    info.c.skill_key.ilike(needle, escape="\\"),
                    cast(info.c.tags, Text).ilike(needle, escape="\\"),
                )
            )
        async with self._engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                rows = (
                    (
                        await conn.execute(
                            select(*_LIST_COLUMNS)
                            .where(*conditions)
                            .order_by(info.c.id)
                            .limit(limit)
                            .offset(offset)
                        )
                    )
                    .mappings()
                    .all()
                )
                total = await conn.scalar(
                    select(func.count()).select_from(info).where(*conditions)
                )
        return CanvasSkillList(
            items=[self._view(row, public=public) for row in rows], total=total or 0
        )

    async def current(
        self, identifier: int, *, public: bool = False
    ) -> CanvasSkillView | None:
        """Read the current version for polling without loading release history or files."""
        columns = [column for column in _LIST_COLUMNS if column.name != "file_manifest"]
        query = select(*columns).where(info.c.id == identifier, info.c.deleted == 0)
        if public:
            query = query.where(info.c.status == "published")
        async with self._engine.connect() as conn:
            row = (await conn.execute(query)).mappings().first()
        if row is None:
            return None
        return self._view({**row, "file_manifest": []}, public=public)

    async def detail(
        self, identifier: int, *, public: bool = False
    ) -> CanvasSkillDetail | None:
        """Load one skill with its release history; deleted rows stay invisible."""
        conditions = [info.c.id == identifier, info.c.deleted == 0]
        if public:
            conditions.append(info.c.status == "published")
        async with self._engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                row = (
                    (await conn.execute(select(info).where(*conditions)))
                    .mappings()
                    .first()
                )
                if not row:
                    return None
                releases = (
                    (
                        await conn.execute(
                            select(release)
                            .where(
                                release.c.canvas_skill_info_id == identifier,
                                release.c.deleted == 0,
                            )
                            .order_by(release.c.id.desc())
                        )
                    )
                    .mappings()
                    .all()
                )
        view = self._view(row, public=public)
        return CanvasSkillDetail(
            **view.model_dump(),
            rawMetadata={} if public else row["raw_metadata"],
            releases=[self._release_view(entry, public=public) for entry in releases],
        )

    async def summary(self) -> CanvasSkillSummary:
        """Aggregate live counts and filter options in SQL without loading rows."""
        live = (info.c.deleted == 0) & (info.c.skill_type == CANVAS_SKILL_TYPE)
        async with self._engine.connect() as conn:
            await conn.execution_options(isolation_level="REPEATABLE READ")
            async with conn.begin():
                counts = (
                    (
                        await conn.execute(
                            select(
                                func.count().label("total"),
                                func.count()
                                .filter(info.c.status == "published")
                                .label("published"),
                                func.count()
                                .filter(info.c.status == "draft")
                                .label("draft"),
                                func.count()
                                .filter(info.c.package_status == "verified")
                                .label("verified_packages"),
                            )
                            .select_from(info)
                            .where(live)
                        )
                    )
                    .mappings()
                    .one()
                )
                categories = (
                    (
                        await conn.execute(
                            select(info.c.category)
                            .where(live, info.c.category != "")
                            .distinct()
                            .order_by(info.c.category)
                        )
                    )
                    .scalars()
                    .all()
                )
                sources = (
                    (
                        await conn.execute(
                            select(info.c.source)
                            .where(live)
                            .distinct()
                            .order_by(info.c.source)
                        )
                    )
                    .scalars()
                    .all()
                )
        return CanvasSkillSummary(
            total=counts["total"],
            published=counts["published"],
            draft=counts["draft"],
            verifiedPackages=counts["verified_packages"],
            categories=list(categories),
            sources=list(sources),
        )

    # ----------------------------------------------------------------- writes

    @asynccontextmanager
    async def _id_clock(self, conn):
        """Lock the clock, allocate IDs and persist the final sequence in one transaction."""
        await conn.execute(
            pg_insert(instance_settings)
            .values(
                key=_CLOCK_KEY,
                value="0",
                updated_at=datetime.now(UTC).isoformat(),
            )
            .on_conflict_do_nothing()
        )
        last = int(
            await conn.scalar(
                select(instance_settings.c.value)
                .where(instance_settings.c.key == _CLOCK_KEY)
                .with_for_update()
            )
        )

        initial = last

        def next_id() -> int:
            """Advance the Snowflake sequence even when the system clock moves back."""
            nonlocal last
            timestamp = max(int(time.time() * 1000) - 1704067200000, last >> 22)
            sequence = (last & 4095) + 1 if timestamp == last >> 22 else 0
            if sequence > 4095:
                timestamp += 1
                sequence = 0
            last = (timestamp << 22) | sequence
            return last

        yield next_id
        if last == initial:
            return
        await conn.execute(
            update(instance_settings)
            .where(instance_settings.c.key == _CLOCK_KEY)
            .values(value=str(last), updated_at=datetime.now(UTC).isoformat())
        )

    async def mutate(
        self,
        actor: str,
        *,
        identifier: int | None = None,
        identifiers: list[int] | None = None,
        status: str | None = None,
        delete: bool = False,
        payload: CanvasSkillWrite | None = None,
    ) -> list[CanvasSkillView]:
        """Apply explicit publication, deletion or admin field edits with audit."""
        targets = identifiers if identifiers else [identifier]
        if any(item is None for item in targets):
            raise ValueError("identifier is required")
        values = {"update_by": actor, "update_time": datetime.now(UTC)}
        action = "edit"
        if payload is not None:
            values.update(payload.model_dump())
        if status is not None:
            values["status"] = status
            action = "publish" if status == "published" else "unpublish"
        if delete:
            values["deleted"] = 1
            action = "delete"
        async with self._engine.begin() as conn, self._id_clock(conn) as next_id:
            # 步骤1，整批更新并核对返回的 ID，缺任一条即回滚。
            rows = await conn.execute(
                update(info)
                .where(info.c.id.in_(targets), info.c.deleted == 0)
                .values(**values)
                .returning(*_LIST_COLUMNS)
            )
            found = {row["id"]: row for row in rows.mappings()}
            if len(found) != len(set(targets)):
                raise KeyError("canvas skill not found")
            # 步骤2，按请求顺序一次写入审计流水，和上下架状态一起提交。
            await conn.execute(
                insert(flow),
                [
                    self._audit(
                        next_id(), found[target], actor, action, values["update_time"]
                    )
                    for target in targets
                ],
            )
            result = [self._view(found[target]) for target in targets]
        logger.info(
            "Canvas skill mutation actor={} action={} count={}",
            actor,
            action,
            len(result),
        )
        return result

    @staticmethod
    def _audit(identifier: int, skill, actor: str, action: str, now: datetime) -> dict:
        """Record the resulting publication state alongside a catalog or package change."""
        return {
            "id": identifier,
            "canvas_skill_info_id": skill["id"],
            "action": action,
            "status": skill["status"],
            "create_time": now,
            "update_time": now,
            "create_by": actor,
            "update_by": actor,
        }

    @staticmethod
    async def _stored_versions(conn, existing, unique) -> dict:
        """Read only the releases referenced by the incoming catalog page."""
        pairs = [
            (row["id"], unique[key].release_id)
            for key, row in existing.items()
            if not row["deleted"]
        ]
        versions = {}
        if pairs:
            rows = await conn.execute(
                select(
                    release.c.canvas_skill_info_id,
                    release.c.release_id,
                    release.c.content_hash,
                    release.c.archive_sha256,
                    release.c.archive_bytes,
                    release.c.package_status,
                    release.c.package_error,
                    release.c.verification,
                    release.c.license,
                    release.c.attestation,
                    release.c.file_manifest,
                    release.c.version,
                    release.c.download_url,
                    release.c.published_at,
                ).where(
                    tuple_(release.c.canvas_skill_info_id, release.c.release_id).in_(
                        pairs
                    ),
                    release.c.deleted == 0,
                )
            )
            versions = {row["canvas_skill_info_id"]: row for row in rows.mappings()}

        return versions

    @staticmethod
    async def _refresh_version(conn, stored, entry, package, now, actor):
        """Refresh metadata without changing the identity of a verified package."""
        metadata = {
            "license": entry.license,
            "attestation": entry.attestation,
            "version": entry.version,
            "published_at": entry.published_at,
            "download_url": entry.download_url,
        }
        if all(stored[key] == value for key, value in metadata.items()):
            return
        if stored["attestation"] != entry.attestation:
            package.update(
                verification="unverified", package_status="pending", package_error=""
            )
            metadata.update(**package, verified_at=None)
        # A live download uses update_time as its ownership token.
        if package["package_status"] != "downloading":
            metadata.update(update_by=actor, update_time=now)
        await conn.execute(
            update(release)
            .where(
                release.c.canvas_skill_info_id == stored["canvas_skill_info_id"],
                release.c.release_id == stored["release_id"],
            )
            .values(**metadata)
        )

    async def _apply(
        self, conn, actor: str, entries: list[CanvasSkillSyncEntry], next_id
    ):
        """Batch upsert metadata, preserving manual edits and immutable release identities."""
        counts = {"created": 0, "updated": 0, "unchanged": 0, "skipped": 0, "failed": 0}
        if not entries:
            return counts
        now = datetime.now(UTC)
        # 步骤1，只查询本批技能和对应版本，避免读取全部历史文件清单。
        unique = {}
        for entry in entries:
            unique.setdefault(entry.skill_key, entry)
        counts["skipped"] = len(entries) - len(unique)
        rows = await conn.execute(
            select(
                info.c.id,
                info.c.skill_key,
                info.c.deleted,
                info.c.status,
                info.c.release_id,
                info.c.name,
                info.c.description,
                info.c.raw_metadata,
                info.c.package_status,
            ).where(info.c.skill_key.in_(list(unique)))
        )
        existing = {row["skill_key"]: row for row in rows.mappings()}
        versions = await self._stored_versions(conn, existing, unique)

        # 步骤2，拒绝同一版本标识下的内容变化，回到已知版本时复用其真实校验结果。
        creates, edits, additions, history = [], [], [], []
        for key, entry in unique.items():
            old = existing.get(key)
            if old and old["deleted"]:
                counts["skipped"] += 1
                continue
            row_id = old["id"] if old else next_id()
            stored = versions.get(row_id)
            if stored and (
                stored["content_hash"] != entry.content_hash
                or stored["archive_sha256"] != entry.archive_sha256
                or stored["archive_bytes"] != entry.archive_bytes
                or stored["file_manifest"] != entry.raw_metadata["files"]
            ):
                logger.warning(
                    "Canvas release digest conflict skill={} release={}",
                    key,
                    entry.release_id,
                )
                counts["failed"] += 1
                continue
            if (
                stored
                and old["release_id"] == entry.release_id
                and old["raw_metadata"] == entry.raw_metadata
                and old["package_status"] == stored["package_status"]
                and stored["license"] == entry.license
                and stored["attestation"] == entry.attestation
            ):
                counts["unchanged"] += 1
                continue

            package = {
                "verification": stored["verification"]
                if stored
                else entry.verification,
                "package_status": stored["package_status"] if stored else "pending",
                "package_error": stored["package_error"] if stored else "",
            }
            version = {
                "release_id": entry.release_id,
                "version": entry.version,
                "license": entry.license,
                "download_url": entry.download_url,
                "archive_sha256": entry.archive_sha256,
                "archive_bytes": entry.archive_bytes,
                "content_hash": entry.content_hash,
                "file_manifest": entry.raw_metadata["files"],
                "update_by": actor,
                "update_time": now,
            }
            if stored:
                await self._refresh_version(conn, stored, entry, package, now, actor)
            else:
                additions.append(
                    dict(
                        **version,
                        **package,
                        id=next_id(),
                        canvas_skill_info_id=row_id,
                        published_at=entry.published_at,
                        attestation=entry.attestation,
                        create_time=now,
                        create_by=actor,
                    )
                )

            values = dict(
                **version,
                **package,
                name=entry.name,
                description=entry.description,
                author=entry.author,
                tags=entry.tags,
                requirements=entry.requirements,
                requirement_notes=entry.requirement_notes,
                source_url=entry.source_url,
                compatibility=entry.compatibility,
                raw_metadata=entry.raw_metadata,
            )
            if old:
                for field in ("name", "description"):
                    if old[field] != (old["raw_metadata"].get(field) or "").strip():
                        values[field] = old[field]
                edits.append({"pk_id": row_id, **values})
                counts["updated"] += 1
            else:
                creates.append(
                    dict(
                        **values,
                        id=row_id,
                        skill_key=key,
                        skill_type=CANVAS_SKILL_TYPE,
                        source=entry.source,
                        source_id=entry.source_id,
                        status="draft",
                        category=entry.compatibility.get("capabilityCategory", ""),
                        create_time=now,
                        create_by=actor,
                    )
                )
                counts["created"] += 1
            skill = old or {"id": row_id, "status": "draft"}
            history.append(self._audit(next_id(), skill, actor, "sync", now))

        # 步骤3，批量提交主记录、追加版本和审计流水，任何写入失败均由外层事务回滚。
        if creates:
            await conn.execute(insert(info), creates)
        if edits:
            await conn.execute(
                update(info).where(info.c.id == bindparam("pk_id")),
                edits,
            )
        if additions:
            await conn.execute(insert(release), additions)
        if history:
            await conn.execute(insert(flow), history)
        return counts

    async def sync_batch(
        self,
        job_id: str,
        actor: str,
        entries: list[CanvasSkillSyncEntry],
        *,
        failed: int = 0,
        skipped: int = 0,
    ) -> PluginSyncState:
        """Upsert one metadata batch and commit audit/progress in one transaction."""
        if len(entries) > 200:
            raise ValueError("canvas skill batch exceeds 200 entries")
        async with self._engine.begin() as conn:
            state = await self._sync_state._sync_state(conn)
            if state.jobId != job_id or state.status != "running":
                raise RuntimeError("sync job no longer owns the lease")
            async with self._id_clock(conn) as next_id:
                counts = await self._apply(conn, actor, entries, next_id)
            state.failed += failed + counts["failed"]
            state.skipped += skipped + counts["skipped"]
            state.processed += len(entries) + failed + skipped
            state.created += counts["created"]
            state.updated += counts["updated"]
            state.unchanged += counts["unchanged"]
            await self._sync_state._save_sync(conn, state)
            return state

    async def refresh(
        self, actor: str, entries: list[CanvasSkillSyncEntry]
    ) -> dict[str, int]:
        """Apply an explicit single-skill refresh outside a catalog sync job."""
        async with self._engine.begin() as conn, self._id_clock(conn) as next_id:
            return await self._apply(conn, actor, entries, next_id)

    # ---------------------------------------------------------------- package

    async def download_targets(self, identifiers: list[int]) -> list[tuple[int, str]]:
        """Resolve a bulk request in one query, retaining only IDs in the queue."""
        query = (
            select(info.c.id, info.c.release_id)
            .join(release, release.c.canvas_skill_info_id == info.c.id)
            .where(
                info.c.id.in_(identifiers),
                info.c.deleted == 0,
                release.c.release_id == info.c.release_id,
                release.c.deleted == 0,
            )
        )
        async with self._engine.connect() as conn:
            targets = dict((await conn.execute(query)).all())
        if len(targets) != len(identifiers):
            raise KeyError("canvas skill not found")
        return [(identifier, targets[identifier]) for identifier in identifiers]

    @staticmethod
    async def _target(conn, identifier: int, release_id: str | None):
        """Read publication status and the selected version in one database snapshot."""
        query = (
            select(info.c.skill_key, info.c.source_id, info.c.status, release)
            .join_from(info, release, release.c.canvas_skill_info_id == info.c.id)
            .where(
                info.c.id == identifier,
                info.c.deleted == 0,
                release.c.deleted == 0,
                release.c.release_id
                == (release_id if release_id is not None else info.c.release_id),
            )
        )
        row = (await conn.execute(query)).mappings().first()
        if row is None:
            return None
        skill = {
            "id": identifier,
            "status": row["status"],
            "source_id": row["source_id"],
            "skill_key": row["skill_key"],
        }
        return skill, {column.name: row[column] for column in release.c}

    async def package_target(
        self, identifier: int, release_id: str | None = None
    ) -> tuple[dict, dict] | None:
        """Look up the requested release without changing download state."""
        async with self._engine.connect() as conn:
            return await self._target(conn, identifier, release_id)

    async def claim_download(
        self, actor: str, identifier: int, release_id: str | None
    ) -> tuple[dict, dict]:
        """Reserve one live release across workers, allowing abandoned attempts to expire."""
        async with self._engine.begin() as conn, self._id_clock(conn) as next_id:
            found = await self._target(conn, identifier, release_id)
            if found is None:
                raise KeyError("canvas skill release not found")
            skill, target = found
            now = datetime.now(UTC)
            if (
                target["package_status"] == "downloading"
                and target["update_time"] > now - _DOWNLOAD_LEASE
            ):
                raise ValueError("该版本正在下载，请稍后重试")
            values = {
                "package_status": "downloading",
                "package_error": "",
                "update_time": now,
                "update_by": actor,
            }
            await conn.execute(
                update(release).where(release.c.id == target["id"]).values(**values)
            )
            await self._record_package(conn, next_id, skill, target, values)
            target.update(values)
            return skill, target

    async def finish_download(
        self,
        actor: str,
        skill: dict,
        target: dict,
        *,
        status: str,
        error: str,
        storage_file_id: str,
        verification: str,
        markdown: SkillMarkdown | None,
    ) -> bool:
        """Save the result only if the original download still owns this version."""
        async with self._engine.begin() as conn, self._id_clock(conn) as next_id:
            # 步骤1，重试或签名变化后，过期请求不得覆盖新结果。
            current = (
                (
                    await conn.execute(
                        select(info.c.id, info.c.status).where(
                            info.c.id == skill["id"], info.c.deleted == 0
                        )
                    )
                )
                .mappings()
                .first()
            )
            if current is None:
                return False
            values = {
                "package_status": status,
                "package_error": error[:2000],
                "update_time": datetime.now(UTC),
                "update_by": actor,
            }
            metadata = {}
            if status == "verified" and markdown is not None:
                values["verification"] = verification
                metadata = {
                    "storage_file_id": storage_file_id,
                    "verified_at": values["update_time"],
                    "skill_name": markdown.name,
                    "skill_description": markdown.description,
                    "skill_version": markdown.version,
                    "skill_frontmatter": markdown.frontmatter,
                }
            updated = await conn.scalar(
                update(release)
                .where(
                    release.c.id == target["id"],
                    release.c.deleted == 0,
                    release.c.package_status == "downloading",
                    release.c.update_time == target["update_time"],
                )
                .values(**values, **metadata)
                .returning(release.c.id)
            )
            if updated is None:
                return False
            # 步骤2，仅在当前版本仍匹配时同步主表，流水记录实际完成状态。
            await self._record_package(conn, next_id, current, target, values)
            return True

    async def _record_package(self, conn, next_id, skill, target, values) -> None:
        """Mirror only the current release and audit each download transition atomically."""
        await conn.execute(
            update(info)
            .where(info.c.id == skill["id"], info.c.release_id == target["release_id"])
            .values(**values)
        )
        action = (
            "download_start"
            if values["package_status"] == "downloading"
            else "download_" + values["package_status"]
        )
        await conn.execute(
            insert(flow).values(
                **self._audit(
                    next_id(), skill, values["update_by"], action, values["update_time"]
                )
            )
        )
