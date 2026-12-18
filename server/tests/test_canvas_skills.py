"""Canvas skill normalization, package verification, sync and access boundaries.

Every upstream interaction is mocked; no real network request and no model call
is made from this suite.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import stat
import zipfile

import httpx
import pytest
from sqlalchemy import select
from test_backend_mvp import auth_headers, make_client

from agent_server.core.canvas_skill import (
    BEEFTV_SOURCE,
    content_digest,
    normalize_beeftv_release,
    parse_skill_markdown,
    safe_package_path,
)
from agent_server.infra.db.schema import canvas_skill_info
from agent_server.infra.repositories.canvas_skill import CanvasSkillRepository
from agent_server.infra.repositories.plugin_catalog import PluginCatalogRepository
from agent_server.services.canvas_skill_package import PackageError, verify_archive
from agent_server.services.canvas_skill_sync import CanvasSkillSync
from agent_server.services.plugin_catalog_sync import PluginCatalogSync

SKILL_MD = b"---\nname: demo-skill\ndescription: A demo canvas skill.\n---\n# Demo\nbody\n"


def _release(
    skill_id: str = "demo-skill",
    release_id: str = "demo-skill-1.0.0",
    version: str = "1.0.0",
    *,
    files: dict[str, bytes] | None = None,
    **extra,
) -> dict:
    files = files if files is not None else {"SKILL.md": SKILL_MD}
    manifest = [
        {
            "path": path,
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
            "mimeType": "text/markdown; charset=utf-8",
        }
        for path, data in sorted(files.items())
    ]
    raw = {
        "skillId": skill_id,
        "releaseId": release_id,
        "versionLabel": version,
        "name": "演示技能",
        "description": "把创意整理成双镜头文字分镜。",
        "author": "BeefTV 官方",
        "license": "CC0-1.0",
        "sourceUrl": "https://beeftv.cn",
        "contentHash": content_digest(files),
        "archiveSha256": "0" * 64,
        "archiveBytes": 1024,
        "files": manifest,
        "requirements": [],
        "tags": ["script_writing"],
        "downloadUrl": f"/api/beeftv/skillhub/v1/skills/{skill_id}/releases/{release_id}/archive",
        "publishedAt": "2026-10-16T00:00:00Z",
    }
    raw.update(extra)
    return raw


def _archive(entries: list[tuple[str, bytes]], *, symlink: bool = False) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries:
            info = zipfile.ZipInfo(name)
            info.external_attr = (
                (stat.S_IFLNK | 0o777) if symlink else (stat.S_IFREG | 0o644)
            ) << 16
            archive.writestr(info, data)
    return buffer.getvalue()


def _expected(raw: bytes, files: dict[str, bytes]) -> dict:
    return {
        "archive_bytes": len(raw),
        "archive_sha256": hashlib.sha256(raw).hexdigest(),
        "content_hash": content_digest(files),
    }


# --------------------------------------------------------------------- pure


def test_normalize_accepts_a_real_shaped_release():
    entry = normalize_beeftv_release(_release())
    assert entry.skill_key == f"{BEEFTV_SOURCE}:demo-skill"
    assert entry.source_id == "demo-skill"
    assert entry.verification == "unverified"
    assert entry.compatibility["capabilityCategory"] == "director"
    # A skill is never declared fully compatible without an execution check.
    assert entry.compatibility["yuncanvas"]["status"] == "unverified"


def test_normalize_rejects_hostile_or_malformed_releases():
    good = _release()
    for label, mutate in [
        ("traversal path", lambda r: r["files"][0].update(path="../evil.md")),
        ("secret path", lambda r: r["files"][0].update(path=".env")),
        ("node_modules", lambda r: r["files"][0].update(path="node_modules/x.js")),
        ("bad digest", lambda r: r.update(contentHash="nope")),
        ("bad archive size", lambda r: r.update(archiveBytes=0)),
        ("oversized archive", lambda r: r.update(archiveBytes=64 * 1024 * 1024)),
        ("bad id", lambda r: r.update(skillId="../etc")),
        ("missing name", lambda r: r.update(name="")),
        ("control chars", lambda r: r.update(name="bad\x00name")),
    ]:
        raw = json.loads(json.dumps(good))
        mutate(raw)
        with pytest.raises((ValueError, TypeError)):
            normalize_beeftv_release(raw)


def test_normalize_drops_foreign_download_url_but_keeps_identity():
    entry = normalize_beeftv_release(
        _release(downloadUrl="https://evil.example/x.zip")
    )
    assert entry.download_url == ""


def test_safe_package_path_matrix():
    for path in (
        "../etc/passwd",
        "/etc/passwd",
        "a/../../b",
        "a/./b",
        "a//b",
        "C:/x",
        "a\\b",
        "__MACOSX/x",
        ".hidden",
        "con.txt",
        ".env",
        "credentials.json",
        "id_rsa",
        "x.pem",
        "node_modules/x.js",
    ):
        assert not safe_package_path(path), path
    for path in ("SKILL.md", "references/a.md", "scripts/run.sh", "assets/x.json"):
        assert safe_package_path(path), path


def test_verify_archive_accepts_a_consistent_package():
    raw = _archive([("SKILL.md", SKILL_MD)])
    manifest = [
        {
            "path": "SKILL.md",
            "sha256": hashlib.sha256(SKILL_MD).hexdigest(),
            "size": len(SKILL_MD),
        }
    ]
    files = verify_archive(raw, manifest, _expected(raw, {"SKILL.md": SKILL_MD}))
    assert files["SKILL.md"] == SKILL_MD


@pytest.mark.parametrize(
    "label,build",
    [
        ("extra entry", lambda: _archive([("SKILL.md", SKILL_MD), ("evil.txt", b"x")])),
        ("symlink", lambda: _archive([("SKILL.md", SKILL_MD)], symlink=True)),
        ("empty archive", lambda: _archive([])),
    ],
)
def test_verify_archive_rejects_structural_attacks(label, build):
    raw = build()
    manifest = [
        {
            "path": "SKILL.md",
            "sha256": hashlib.sha256(SKILL_MD).hexdigest(),
            "size": len(SKILL_MD),
        }
    ]
    with pytest.raises(PackageError):
        verify_archive(raw, manifest, _expected(raw, {"SKILL.md": SKILL_MD}))


def test_verify_archive_rejects_digest_and_size_lies():
    raw = _archive([("SKILL.md", SKILL_MD)])
    expected = _expected(raw, {"SKILL.md": SKILL_MD})
    good = [
        {
            "path": "SKILL.md",
            "sha256": hashlib.sha256(SKILL_MD).hexdigest(),
            "size": len(SKILL_MD),
        }
    ]
    with pytest.raises(PackageError):
        verify_archive(raw, good, {**expected, "archive_sha256": "0" * 64})
    with pytest.raises(PackageError):
        verify_archive(raw, good, {**expected, "content_hash": "0" * 64})
    with pytest.raises(PackageError):
        verify_archive(raw, [{**good[0], "size": len(SKILL_MD) + 10}], expected)
    with pytest.raises(PackageError):
        verify_archive(raw, [{**good[0], "sha256": "0" * 64}], expected)


def test_verify_archive_rejects_encrypted_entries():
    raw = bytearray(_archive([("SKILL.md", SKILL_MD)]))
    raw[raw.find(b"PK\x03\x04") + 6] |= 0x01
    raw[raw.find(b"PK\x01\x02") + 8] |= 0x01
    raw = bytes(raw)
    manifest = [
        {
            "path": "SKILL.md",
            "sha256": hashlib.sha256(SKILL_MD).hexdigest(),
            "size": len(SKILL_MD),
        }
    ]
    with pytest.raises(PackageError):
        verify_archive(raw, manifest, _expected(raw, {"SKILL.md": SKILL_MD}))


def test_parse_skill_markdown_reads_front_matter():
    parsed = parse_skill_markdown(SKILL_MD)
    assert parsed.name == "demo-skill"
    assert parsed.description == "A demo canvas skill."
    assert parsed.body.lstrip().startswith("# Demo")
    with pytest.raises(ValueError):
        parse_skill_markdown(b"---\nname: x\ndescription: y\n# unclosed\n")


# ------------------------------------------------------------------ database


def _engine(client):
    return client.app.state.store._engine


def test_sync_creates_updates_and_deduplicates(tmp_path):
    client = make_client(tmp_path)
    engine = _engine(client)
    plugin_repo = PluginCatalogRepository(engine)
    canvas_repo = CanvasSkillRepository(engine, plugin_repo)
    pages = {1: [_release()], 2: []}

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "items": pages.get(page, []),
                    "page": page,
                    "pageSize": 100,
                    "total": 1,
                },
            },
        )

    catalog = PluginCatalogSync(
        plugin_repo,
        http_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    catalog.canvas_sync = CanvasSkillSync(catalog, canvas_repo)

    async def run(records):
        pages[1] = records
        state = await plugin_repo.claim_sync([BEEFTV_SOURCE])
        await catalog.run(state, "admin")
        return await plugin_repo.sync_status()

    first = asyncio.run(run([_release()]))
    assert (first.created, first.updated, first.unchanged) == (1, 0, 0)
    assert first.processed == 1

    # A repeated sync of identical content must not create a duplicate row.
    second = asyncio.run(run([_release()]))
    assert (second.created, second.updated, second.unchanged) == (0, 0, 1)

    # A new release updates the same skill and appends a version row.
    third = asyncio.run(
        run([_release(release_id="demo-skill-1.1.0", version="1.1.0")])
    )
    assert (third.created, third.updated) == (0, 1)

    async def rows():
        async with engine.connect() as conn, conn.begin():
            return (
                (await conn.execute(select(canvas_skill_info))).mappings().all()
            )

    stored = asyncio.run(rows())
    assert len(stored) == 1
    assert stored[0]["status"] == "draft"
    assert stored[0]["skill_type"] == "canvas"
    assert stored[0]["version"] == "1.1.0"

    detail = asyncio.run(canvas_repo.detail(stored[0]["id"]))
    assert len(detail.releases) == 2


def test_sync_does_not_resurrect_deleted_skills(tmp_path):
    client = make_client(tmp_path)
    engine = _engine(client)
    plugin_repo = PluginCatalogRepository(engine)
    canvas_repo = CanvasSkillRepository(engine, plugin_repo)

    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "items": [_release()] if page == 1 else [],
                    "page": page,
                    "pageSize": 100,
                    "total": 1,
                },
            },
        )

    catalog = PluginCatalogSync(
        plugin_repo,
        http_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    catalog.canvas_sync = CanvasSkillSync(catalog, canvas_repo)

    async def run():
        state = await plugin_repo.claim_sync([BEEFTV_SOURCE])
        await catalog.run(state, "admin")
        return await plugin_repo.sync_status()

    asyncio.run(run())
    async def first_id():
        async with engine.connect() as conn, conn.begin():
            return await conn.scalar(select(canvas_skill_info.c.id))

    identifier = asyncio.run(first_id())
    asyncio.run(canvas_repo.mutate("admin", identifier=identifier, delete=True))
    again = asyncio.run(run())
    assert again.created == 0 and again.skipped == 1
    assert asyncio.run(canvas_repo.list()).total == 0


def test_admin_and_client_boundaries(tmp_path):
    client = make_client(tmp_path)
    admin = auth_headers(client)
    member = auth_headers(client, user_id="member")
    engine = _engine(client)
    canvas_repo = CanvasSkillRepository(
        engine, PluginCatalogRepository(engine)
    )

    # Management endpoints stay administrator-only.
    for headers in ({}, member):
        assert client.get("/api/v2/admin/canvas-skills", headers=headers).status_code in (
            401,
            403,
        )
    # The list is public, while per-skill routes still require authentication.
    assert client.get("/api/v2/canvas-skills/1").status_code == 401

    entry = normalize_beeftv_release(_release())
    asyncio.run(canvas_repo.refresh("admin", [entry]))
    listing = client.get("/api/v2/admin/canvas-skills", headers=admin)
    assert listing.status_code == 200, listing.text
    record = listing.json()["items"][0]
    identifier = record["id"]
    assert record["skillType"] == "canvas"
    assert record["status"] == "draft"

    # A draft is invisible to ordinary clients.
    assert client.get("/api/v2/canvas-skills", headers=member).json()["total"] == 0
    assert (
        client.get(f"/api/v2/canvas-skills/{identifier}", headers=member).status_code
        == 404
    )

    # An unverified package is never distributed.
    assert (
        client.get(
            f"/api/v2/canvas-skills/{identifier}/releases/{record['releaseId']}/archive",
            headers=member,
        ).status_code
        == 404
    )

    published = client.patch(
        f"/api/v2/admin/canvas-skills/{identifier}",
        headers=admin,
        json={"status": "published"},
    )
    assert published.status_code == 200, published.text
    visible = client.get("/api/v2/canvas-skills")
    assert visible.json()["total"] == 1
    assert visible.headers["cache-control"] == "no-store"

    # Still not distributable until the integrity check has actually passed.
    assert (
        client.get(
            f"/api/v2/canvas-skills/{identifier}/releases/{record['releaseId']}/archive",
            headers=member,
        ).status_code
        == 409
    )

    # Canvas skills never leak into the YunWork plugin directory.
    assert client.get("/api/v2/plugins/search").json()["items"] == []

    detail = client.get(f"/api/v2/admin/canvas-skills/{identifier}", headers=admin)
    assert detail.status_code == 200
    assert detail.json()["releases"][0]["releaseId"] == record["releaseId"]

    summary = client.get("/api/v2/admin/canvas-skills/summary", headers=admin)
    assert summary.status_code == 200
    assert summary.json()["total"] == 1

    deleted = client.delete(
        f"/api/v2/admin/canvas-skills/{identifier}", headers=admin
    )
    assert deleted.status_code == 200
    assert client.get("/api/v2/canvas-skills", headers=member).json()["total"] == 0


def test_bulk_publication_is_atomic(tmp_path):
    client = make_client(tmp_path)
    admin = auth_headers(client)
    engine = _engine(client)
    canvas_repo = CanvasSkillRepository(engine, PluginCatalogRepository(engine))
    entries = [
        normalize_beeftv_release(_release(skill_id=f"skill-{index}"))
        for index in range(3)
    ]
    asyncio.run(canvas_repo.refresh("admin", entries))
    listing = client.get("/api/v2/admin/canvas-skills", headers=admin).json()
    ids = [int(item["id"]) for item in listing["items"]]

    result = client.post(
        "/api/v2/admin/canvas-skills/bulk",
        headers=admin,
        json={"ids": ids, "status": "published"},
    )
    assert result.status_code == 200, result.text
    assert result.json()["updated"] == 3

    # An unknown ID rolls the whole batch back.
    failed = client.post(
        "/api/v2/admin/canvas-skills/bulk",
        headers=admin,
        json={"ids": [*ids, 9223372036854775807], "status": "draft"},
    )
    assert failed.status_code == 404
    still = client.get("/api/v2/admin/canvas-skills", headers=admin).json()
    assert all(item["status"] == "published" for item in still["items"])
