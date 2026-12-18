"""Canvas skill distribution for YunCanvas and administrator management.

Canvas skills live outside the YunWork plugin catalog, so nothing here can be
reached through ``/api/v2/plugins/**`` and no client can install one as an npm
plugin. Only published skills are visible to ordinary clients, and a package is
only distributed once its integrity check has actually passed.
"""

from __future__ import annotations

from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from fastapi import Path as ApiPath
from loguru import logger

from agent_server.core.canvas_skill import (
    CanvasSkillBulkDownloadRequest,
    CanvasSkillBulkPublication,
    CanvasSkillBulkResult,
    CanvasSkillDetail,
    CanvasSkillDownloadRequest,
    CanvasSkillList,
    CanvasSkillPublication,
    CanvasSkillSummary,
    CanvasSkillView,
    CanvasSkillWrite,
    distributable,
    normalize_beeftv_release,
    package_media_type,
)
from agent_server.core.models import UserView
from agent_server.deps import current_user, get_store, require_admin
from agent_server.infra.repositories.canvas_skill import CanvasSkillRepository
from agent_server.infra.repositories.facade import Store
from agent_server.infra.repositories.plugin_catalog import PluginCatalogRepository
from agent_server.services.canvas_skill_package import (
    CanvasSkillPackageService,
    PackageError,
)
from agent_server.services.canvas_skill_sync import CanvasSkillSync
from agent_server.services.plugin_catalog_sync import PluginCatalogSync


def _no_store(response: Response) -> None:
    """Publication and download state can change immediately after any response."""
    response.headers["Cache-Control"] = "no-store"


# Only the published list is anonymous. Keep all per-skill routes authenticated.
public_router = APIRouter(
    prefix="/canvas-skills",
    tags=["canvas-skills"],
    dependencies=[Depends(_no_store)],
)
router = APIRouter(
    prefix="/canvas-skills",
    tags=["canvas-skills"],
    dependencies=[Depends(current_user), Depends(_no_store)],
)
admin_router = APIRouter(
    prefix="/admin/canvas-skills",
    tags=["admin"],
    dependencies=[Depends(require_admin), Depends(_no_store)],
)

_ID = Annotated[int, ApiPath(ge=1, le=9223372036854775807)]
_RELEASE = Annotated[
    str, ApiPath(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
]


def repository(store: Annotated[Store, Depends(get_store)]) -> CanvasSkillRepository:
    """Reuse the server database and its lifecycle, without a separate backend."""
    return CanvasSkillRepository(store._engine, PluginCatalogRepository(store._engine))


def package_service(
    store: Annotated[Store, Depends(get_store)],
) -> CanvasSkillPackageService:
    """Reuse the existing file/object storage; no second storage system."""
    return CanvasSkillPackageService(store.files)


async def _release_or_404(
    repo: CanvasSkillRepository, identifier: int, release_id: str, *, public: bool
) -> dict:
    """Hide unpublished releases and check the selected version before returning data."""
    target = await repo.package_target(identifier, release_id)
    if not target:
        raise HTTPException(404, "canvas skill release not found")
    skill, release_row = target
    if public and skill["status"] != "published":
        raise HTTPException(404, "canvas skill release not found")
    if release_row["package_status"] != "verified":
        raise HTTPException(409, "技能包尚未通过下载完整性校验")
    if public and not distributable(
        release_row["package_status"], release_row["license"]
    ):
        raise HTTPException(409, "技能授权协议不明确，不对外分发完整内容")
    return release_row


# --------------------------------------------------------------------- client


@public_router.get("", response_model=CanvasSkillList)
async def list_canvas_skills(
    q: str = Query("", max_length=200, pattern=r"^[^\x00]*$"),
    category: str = Query("", max_length=64, pattern=r"^[^\x00]*$"),
    source: str = Query("", max_length=32, pattern=r"^[^\x00]*$"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0, le=1000000),
    repo: Annotated[CanvasSkillRepository, Depends(repository)] = None,
):
    """Allow anonymous search and pagination over published, non-deleted skills."""
    return await repo.list(q, category, source, None, limit, offset, public=True)


@router.get("/{identifier}", response_model=CanvasSkillDetail)
async def canvas_skill_detail(
    identifier: _ID,
    repo: Annotated[CanvasSkillRepository, Depends(repository)] = None,
):
    """Return one published canvas skill with its stored release history."""
    detail = await repo.detail(identifier, public=True)
    if detail is None:
        raise HTTPException(404, "canvas skill not found")
    return detail


@router.get("/{identifier}/releases")
async def canvas_skill_releases(
    identifier: _ID,
    repo: Annotated[CanvasSkillRepository, Depends(repository)] = None,
):
    """Return the stored version list for one published canvas skill."""
    detail = await repo.detail(identifier, public=True)
    if detail is None:
        raise HTTPException(404, "canvas skill not found")
    return {"items": detail.releases, "total": len(detail.releases)}


@router.get("/{identifier}/compatibility")
async def canvas_skill_compatibility(
    identifier: _ID,
    repo: Annotated[CanvasSkillRepository, Depends(repository)] = None,
):
    """Return required capabilities and the YunCanvas adaptation status."""
    detail = await repo.current(identifier, public=True)
    if detail is None:
        raise HTTPException(404, "canvas skill not found")
    return {
        "skillId": detail.id,
        "compatibility": detail.compatibility,
        "requirements": detail.requirements,
        "requirementNotes": detail.requirementNotes,
        "license": detail.license,
    }


@router.get("/{identifier}/updates")
async def canvas_skill_updates(
    identifier: _ID,
    knownReleaseId: str = Query("", max_length=128),
    repo: Annotated[CanvasSkillRepository, Depends(repository)] = None,
):
    """Compare a client's installed release with the current one, without upstream calls."""
    detail = await repo.current(identifier, public=True)
    if detail is None:
        raise HTTPException(404, "canvas skill not found")
    return {
        "skillId": detail.id,
        "currentReleaseId": detail.releaseId,
        "currentVersion": detail.version,
        "contentHash": detail.contentHash,
        "packageStatus": detail.packageStatus,
        "updated": bool(knownReleaseId) and knownReleaseId != detail.releaseId,
        "updatedAt": detail.updatedAt,
    }


@router.get("/{identifier}/releases/{release_id}/files")
async def canvas_skill_files(
    identifier: _ID,
    release_id: _RELEASE,
    repo: Annotated[CanvasSkillRepository, Depends(repository)] = None,
):
    """Return the verified file manifest of one stored release."""
    target = await _release_or_404(repo, identifier, release_id, public=True)
    return {"releaseId": target["release_id"], "items": target["file_manifest"] or []}


@router.get("/{identifier}/releases/{release_id}/skill-md")
async def canvas_skill_markdown(
    identifier: _ID,
    release_id: _RELEASE,
    repo: Annotated[CanvasSkillRepository, Depends(repository)] = None,
    service: Annotated[CanvasSkillPackageService, Depends(package_service)] = None,
):
    """Return the verified SKILL.md body and its parsed front matter."""
    target = await _release_or_404(repo, identifier, release_id, public=True)
    return await _read_markdown(service, target)


async def _read_markdown(service: CanvasSkillPackageService, target: dict) -> dict:
    """Read SKILL.md after the appropriate client or administrator checks."""
    try:
        data, _ = await service.read_file(target, "SKILL.md")
    except KeyError:
        raise HTTPException(404, "SKILL.md not found") from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {
        "releaseId": target["release_id"],
        "version": target["version"],
        "path": "SKILL.md",
        "frontmatter": target["skill_frontmatter"] or {},
        "content": data.decode("utf-8"),
    }


@router.get("/{identifier}/releases/{release_id}/files/{file_path:path}")
async def canvas_skill_file(
    identifier: _ID,
    release_id: _RELEASE,
    file_path: str,
    repo: Annotated[CanvasSkillRepository, Depends(repository)] = None,
    service: Annotated[CanvasSkillPackageService, Depends(package_service)] = None,
):
    """Return one manifest file of a verified release, re-checking its digest."""
    target = await _release_or_404(repo, identifier, release_id, public=True)
    try:
        data, entry = await service.read_file(target, file_path)
    except KeyError:
        raise HTTPException(404, "file not in release manifest") from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return Response(
        content=data,
        media_type=package_media_type(entry.get("mimeType")),
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "attachment",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@router.get("/{identifier}/releases/{release_id}/archive")
async def canvas_skill_archive(
    identifier: _ID,
    release_id: _RELEASE,
    repo: Annotated[CanvasSkillRepository, Depends(repository)] = None,
    service: Annotated[CanvasSkillPackageService, Depends(package_service)] = None,
):
    """Download the verified package; internal storage paths are never exposed."""
    target = await _release_or_404(repo, identifier, release_id, public=True)
    try:
        data = await service.read_archive(target)
    except PackageError as exc:
        raise HTTPException(409, str(exc)) from exc
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": (
                f'attachment; filename="canvas-skill-{target["release_id"]}.zip"'
            ),
        },
    )


# ---------------------------------------------------------------------- admin


@admin_router.get("", response_model=CanvasSkillList)
async def list_canvas_skills_admin(
    q: str = Query("", max_length=200, pattern=r"^[^\x00]*$"),
    category: str = Query("", max_length=64, pattern=r"^[^\x00]*$"),
    source: str = Query("", max_length=32, pattern=r"^[^\x00]*$"),
    status: Literal["draft", "published"] | None = Query(None),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0, le=1000000),
    repo: Annotated[CanvasSkillRepository, Depends(repository)] = None,
):
    """List drafts and published canvas skills for authenticated administrators."""
    return await repo.list(q, category, source, status, limit, offset)


@admin_router.get("/summary", response_model=CanvasSkillSummary)
async def canvas_skill_summary(
    repo: Annotated[CanvasSkillRepository, Depends(repository)],
):
    """Return global live statistics and filter options, aggregated in SQL."""
    return await repo.summary()


@admin_router.post("/bulk", response_model=CanvasSkillBulkResult)
async def bulk_publish(
    payload: CanvasSkillBulkPublication,
    admin: Annotated[UserView, Depends(require_admin)],
    repo: Annotated[CanvasSkillRepository, Depends(repository)],
):
    """Publish or unpublish selected records atomically with the existing audit."""
    try:
        result = await repo.mutate(
            admin.userId, identifiers=payload.ids, status=payload.status
        )
    except KeyError:
        raise HTTPException(404, "canvas skill not found") from None
    return CanvasSkillBulkResult(updated=len(result))


@admin_router.post("/bulk-download", status_code=202)
async def bulk_download(
    payload: CanvasSkillBulkDownloadRequest,
    tasks: BackgroundTasks,
    admin: Annotated[UserView, Depends(require_admin)],
    repo: Annotated[CanvasSkillRepository, Depends(repository)],
    service: Annotated[CanvasSkillPackageService, Depends(package_service)],
):
    """Queue package downloads without blocking the catalog sync job."""
    try:
        targets = await repo.download_targets(payload.ids)
    except KeyError:
        raise HTTPException(404, "canvas skill not found") from None
    tasks.add_task(_download_many, repo, service, admin.userId, targets)
    return {"queued": len(targets)}


@admin_router.get("/{identifier}", response_model=CanvasSkillDetail)
async def canvas_skill_detail_admin(
    identifier: _ID,
    repo: Annotated[CanvasSkillRepository, Depends(repository)] = None,
):
    """Return one canvas skill including retained upstream metadata."""
    detail = await repo.detail(identifier)
    if detail is None:
        raise HTTPException(404, "canvas skill not found")
    return detail


@admin_router.put("/{identifier}", response_model=CanvasSkillView)
async def edit_canvas_skill(
    identifier: _ID,
    payload: CanvasSkillWrite,
    admin: Annotated[UserView, Depends(require_admin)] = None,
    repo: Annotated[CanvasSkillRepository, Depends(repository)] = None,
):
    """Edit administrator-owned fields without implicitly publishing."""
    try:
        return (
            await repo.mutate(admin.userId, identifier=identifier, payload=payload)
        )[0]
    except KeyError:
        raise HTTPException(404, "canvas skill not found") from None


@admin_router.patch("/{identifier}", response_model=CanvasSkillView)
async def publish_canvas_skill(
    identifier: _ID,
    payload: CanvasSkillPublication,
    admin: Annotated[UserView, Depends(require_admin)] = None,
    repo: Annotated[CanvasSkillRepository, Depends(repository)] = None,
):
    """Apply the explicit publish/unpublish switch with a transactional audit row."""
    try:
        return (
            await repo.mutate(
                admin.userId, identifier=identifier, status=payload.status
            )
        )[0]
    except KeyError:
        raise HTTPException(404, "canvas skill not found") from None


@admin_router.delete("/{identifier}", response_model=CanvasSkillView)
async def delete_canvas_skill(
    identifier: _ID,
    admin: Annotated[UserView, Depends(require_admin)] = None,
    repo: Annotated[CanvasSkillRepository, Depends(repository)] = None,
):
    """Soft-delete a skill; it is immediately excluded from client queries."""
    try:
        return (await repo.mutate(admin.userId, identifier=identifier, delete=True))[0]
    except KeyError:
        raise HTTPException(404, "canvas skill not found") from None


@admin_router.post("/{identifier}/download", response_model=CanvasSkillDetail)
async def download_canvas_skill(
    identifier: _ID,
    admin: Annotated[UserView, Depends(require_admin)],
    repo: Annotated[CanvasSkillRepository, Depends(repository)],
    service: Annotated[CanvasSkillPackageService, Depends(package_service)],
    payload: CanvasSkillDownloadRequest | None = None,
):
    """Download a specified or current release and report the actual package state."""
    try:
        downloaded_id, failure = await _download_one(
            repo,
            service,
            admin.userId,
            identifier,
            payload.releaseId if payload else None,
        )
    except KeyError:
        raise HTTPException(404, "canvas skill release not found") from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    detail = await repo.detail(identifier)
    if detail is None:
        raise HTTPException(404, "canvas skill not found")
    if failure and downloaded_id != detail.releaseId:
        raise HTTPException(409, failure)
    return detail


@admin_router.post("/{identifier}/update-version", response_model=CanvasSkillDetail)
async def update_canvas_skill_version(
    identifier: _ID,
    admin: Annotated[UserView, Depends(require_admin)],
    repo: Annotated[CanvasSkillRepository, Depends(repository)],
    store: Annotated[Store, Depends(get_store)],
):
    """Re-read this skill from the upstream catalog and append any new release."""
    detail = await repo.current(identifier)
    if detail is None:
        raise HTTPException(404, "canvas skill not found")
    catalog = PluginCatalogSync(PluginCatalogRepository(store._engine))
    sync = CanvasSkillSync(catalog, repo)
    try:
        async with catalog.http_factory() as client:
            raw = await sync.fetch_latest(client, detail.sourceId)
    except (httpx.HTTPError, TimeoutError, ValueError, TypeError) as exc:
        logger.warning(
            "Canvas refresh failed id={} reason={}", identifier, type(exc).__name__
        )
        raise HTTPException(502, "读取技能市场目录失败，请稍后重试") from exc
    if raw is None:
        raise HTTPException(404, "上游目录中已找不到该技能；本地记录保持不变")
    try:
        entry = normalize_beeftv_release(raw)
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(422, f"上游技能数据无效：{exc}") from exc
    counts = await repo.refresh(admin.userId, [entry])
    if counts["failed"]:
        raise HTTPException(409, "上游版本标识未变但摘要不一致，已保留原版本")
    updated = await repo.detail(identifier)
    if updated is None:
        raise HTTPException(404, "canvas skill not found")
    return updated


@admin_router.get("/{identifier}/releases/{release_id}/skill-md")
async def canvas_skill_markdown_admin(
    identifier: _ID,
    release_id: _RELEASE,
    repo: Annotated[CanvasSkillRepository, Depends(repository)] = None,
    service: Annotated[CanvasSkillPackageService, Depends(package_service)] = None,
):
    """Return SKILL.md for an administrator even when the package is unpublished."""
    target = await _release_or_404(repo, identifier, release_id, public=False)
    return await _read_markdown(service, target)


async def _download_one(
    repo: CanvasSkillRepository,
    service: CanvasSkillPackageService,
    actor: str,
    identifier: int,
    release_id: str | None,
) -> tuple[str, str]:
    """Fetch outside the transaction and return the attempted version and any failure."""
    skill, target = await repo.claim_download(actor, identifier, release_id)
    outcome = await service.download(skill, target, target["attestation"])
    saved = await repo.finish_download(
        actor,
        skill,
        target,
        status=outcome.status,
        error=outcome.error,
        storage_file_id=outcome.storage_file_id,
        verification=outcome.verification,
        markdown=outcome.markdown,
    )
    if not saved:
        raise ValueError("技能或下载任务已变更，请刷新后重试")
    return target["release_id"], outcome.error


async def _download_many(
    repo: CanvasSkillRepository,
    service: CanvasSkillPackageService,
    actor: str,
    targets: list[tuple[int, str]],
) -> None:
    """Process one version at a time, skipping deleted and already busy releases."""
    for identifier, release_id in targets:
        try:
            await _download_one(repo, service, actor, identifier, release_id)
        except (KeyError, ValueError) as exc:
            logger.info("Canvas download skipped id={} reason={}", identifier, exc)
        except Exception:  # noqa: BLE001 - keep the remaining queue alive
            logger.exception("Canvas skill bulk download failed id={}", identifier)
