"""Download, verify and store BeefTV skill packages.

A package is only marked ``verified`` when every integrity rule below passes.
Nothing in a package is ever executed, and no file is ever written to disk
under a name taken from the archive, so path traversal has no landing spot.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import stat
import struct
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass

import httpx
from loguru import logger

from agent_server.core.canvas_skill import (
    MAX_ARCHIVE_BYTES,
    SkillMarkdown,
    contains_private_data,
    content_digest,
    normalize_manifest,
    parse_skill_markdown,
    safe_package_path,
)
from agent_server.infra.files.base import FileStorage
from agent_server.services.canvas_skill_sync import base_url
from agent_server.services.public_https import pin_public_https

STORAGE_SESSION = "canvas-skill"
_TRUSTED_KEYS_ENV = "AGENT_SERVER_BEEFTV_TRUSTED_KEYS"


class PackageError(ValueError):
    """A package failed validation; the reason is safe to show to an admin."""


@dataclass(slots=True)
class PackageOutcome:
    """Real result of one download attempt; failures are never reported as success."""

    status: str
    error: str = ""
    storage_file_id: str = ""
    verification: str = "unverified"
    markdown: SkillMarkdown | None = None


def _trusted_keys() -> dict[str, bytes]:
    raw = os.environ.get(_TRUSTED_KEYS_ENV, "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise PackageError("技能市场验签公钥配置无效") from exc
    if not isinstance(parsed, dict) or not parsed:
        raise PackageError("技能市场验签公钥配置无效")
    keys: dict[str, bytes] = {}
    for key_id, value in parsed.items():
        if not isinstance(key_id, str) or not isinstance(value, str):
            raise PackageError("技能市场验签公钥配置无效")
        try:
            keys[key_id] = base64.b64decode(value, validate=True)
        except ValueError as exc:
            raise PackageError("技能市场验签公钥配置无效") from exc
    return keys


def verify_attestation(attestation: dict | None, identity: dict[str, str]) -> bool:
    """Verify an Ed25519 attestation against pinned keys and the release identity.

    Without configured trusted keys or an upstream attestation the release stays
    ``unverified``; a signature is never assumed.
    """
    keys = _trusted_keys()
    if not keys or not isinstance(attestation, dict):
        return False
    if attestation.get("algorithm") != "Ed25519":
        raise PackageError("技能版本签名算法不受支持")
    key_id = attestation.get("keyId")
    public = keys.get(key_id) if isinstance(key_id, str) else None
    if public is None:
        raise PackageError("技能版本的签名密钥不受信任")
    try:
        payload = base64.b64decode(attestation["payload"], validate=True)
        signature = base64.b64decode(attestation["signature"], validate=True)
    except (KeyError, TypeError, ValueError) as exc:
        raise PackageError("技能版本签名内容无效") from exc
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PublicKey,
    )

    try:
        Ed25519PublicKey.from_public_bytes(public).verify(signature, payload)
    except (InvalidSignature, ValueError) as exc:
        raise PackageError("技能版本签名校验失败") from exc
    try:
        signed = json.loads(payload)
    except ValueError as exc:
        raise PackageError("技能签名内容无法读取") from exc
    if not isinstance(signed, dict) or "attestation" in signed:
        raise PackageError("技能签名内容无法读取")
    for field_name in ("skillId", "releaseId", "contentHash", "archiveSha256"):
        if signed.get(field_name) != identity.get(field_name):
            raise PackageError("技能版本内容与签名不符")
    return True


def _check_archive_digest(raw: bytes, expected: dict[str, object]) -> None:
    """Bind downloaded or stored bytes to the requested release before use."""
    size = len(raw)
    if not 0 < size <= MAX_ARCHIVE_BYTES or size != expected.get("archive_bytes"):
        raise PackageError("技能包大小与指定发布版本不符")
    if hashlib.sha256(raw).hexdigest() != expected.get("archive_sha256"):
        raise PackageError("技能包 SHA-256 与指定发布版本不符")


def _read_members(
    raw: bytes, manifest: list[dict], path: str | None = None
) -> dict[str, bytes]:
    """Check the ZIP index against the bounded manifest and inflate requested files only."""
    try:
        # 步骤1、先限制清单中的路径、文件数和解压总量，再核对每个 ZIP 条目。
        by_path = {entry.path: entry for entry in normalize_manifest(manifest)}
    except (TypeError, ValueError) as exc:
        raise PackageError("发布文件清单无效") from exc
    files: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            infos = archive.infolist()
            if len(infos) != len(by_path):
                raise PackageError("ZIP 文件数量与清单不符")
            for info in infos:
                # zipfile 会截断 NUL 后的内容，应比对原始名称并拒绝重复条目。
                name = info.orig_filename
                entry = by_path.pop(name, None)
                if entry is None or name != info.filename:
                    raise PackageError("ZIP 含不在清单中的文件或重复条目")
                mode = stat.S_IFMT(info.external_attr >> 16)
                if (
                    info.is_dir()
                    or info.external_attr & 0x10
                    or mode not in (0, stat.S_IFREG)
                ):
                    raise PackageError("ZIP 含非普通文件条目")
                if info.flag_bits & 0x1:
                    raise PackageError("ZIP 含加密条目")
                if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise PackageError("ZIP 压缩格式不受支持")
                if info.file_size != entry.size:
                    raise PackageError(f"ZIP 条目 {name} 大小与清单不符")
                # 步骤2、首次入库检查全部内容，回读单文件只解压目标条目。
                if path is not None and name != path:
                    continue
                with archive.open(info) as handle:
                    data = handle.read(entry.size + 1)
                if (
                    len(data) != entry.size
                    or hashlib.sha256(data).hexdigest() != entry.sha256
                ):
                    raise PackageError(f"发布文件 {name} 校验失败")
                if contains_private_data(data):
                    raise PackageError(f"发布文件 {name} 含敏感凭据或私钥")
                files[name] = data
    except PackageError:
        raise
    except (
        zipfile.BadZipFile,
        OSError,
        EOFError,
        RuntimeError,
        ValueError,
        struct.error,
        zlib.error,
    ) as exc:
        raise PackageError("技能包 ZIP 格式无效或内容已损坏") from exc
    return files


def verify_archive(
    raw: bytes, manifest: list[dict], expected: dict[str, object]
) -> dict[str, bytes]:
    """Validate every archive entry in memory before anything is stored."""
    _check_archive_digest(raw, expected)
    files = _read_members(raw, manifest)
    if "SKILL.md" not in files:
        raise PackageError("技能包缺少 SKILL.md")
    try:
        files["SKILL.md"].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PackageError("SKILL.md 不是合法 UTF-8") from exc
    if content_digest(files) != expected.get("content_hash"):
        raise PackageError("技能内容摘要与发布版本不符")
    return files


def _verify_download(raw: bytes, release_row: dict) -> SkillMarkdown:
    """Verify and parse in a worker, releasing inflated assets before storage I/O."""
    files = verify_archive(raw, release_row["file_manifest"], release_row)
    try:
        return parse_skill_markdown(files["SKILL.md"])
    except ValueError as exc:
        raise PackageError("SKILL.md 内容或元数据无效") from exc


class CanvasSkillPackageService:
    """Fetch one release archive, verify it end to end, and store the result."""

    def __init__(
        self,
        storage: FileStorage,
        http_factory: Callable[[], httpx.AsyncClient] | None = None,
    ) -> None:
        self._storage = storage
        self._http_factory = http_factory or (
            lambda: httpx.AsyncClient(
                timeout=30, follow_redirects=False, trust_env=False
            )
        )

    @staticmethod
    def storage_file_id(release_row_id: int) -> str:
        return f"r{release_row_id}"

    async def _fetch(self, client: httpx.AsyncClient, url: str) -> bytes:
        """Stream one archive with a hard byte cap, retrying transient failures."""
        try:
            request_url, headers, extensions = await asyncio.wait_for(
                pin_public_https(url), 10
            )
        except (OSError, TimeoutError) as exc:
            raise PackageError("技能市场域名无法解析") from exc
        except ValueError as exc:
            raise PackageError("技能市场地址必须解析到公网 IP") from exc
        last: Exception | None = None
        for attempt in range(3):
            try:
                async with (
                    asyncio.timeout(60),
                    client.stream(
                        "GET",
                        request_url,
                        headers=headers,
                        extensions=extensions,
                    ) as response,
                ):
                    response.raise_for_status()
                    buffer = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(buffer) + len(chunk) > MAX_ARCHIVE_BYTES:
                            raise PackageError("技能下载包超过大小上限")
                        buffer.extend(chunk)
                    return bytes(buffer)
            except (httpx.TransportError, httpx.HTTPStatusError, TimeoutError) as exc:
                retryable = not isinstance(
                    exc, httpx.HTTPStatusError
                ) or exc.response.status_code in (429, 500, 502, 503, 504)
                last = exc
                if not retryable or attempt == 2:
                    break
                await asyncio.sleep(0.25 * (attempt + 1))
        raise PackageError(f"技能下载失败：{type(last).__name__}")

    async def download(
        self, skill: dict, release_row: dict, attestation: dict | None = None
    ) -> PackageOutcome:
        """Download and fully verify one release; never raise for a bad package."""
        storage_id = self.storage_file_id(release_row["id"])
        try:
            # 步骤1、只使用校验过的技能和版本标识拼接地址，不跟随上游下载链接。
            manifest = release_row["file_manifest"] or []
            if not manifest or not all(
                safe_package_path(item["path"]) for item in manifest
            ):
                raise PackageError("发布文件清单为空或含不安全路径")
            url = (
                f"{base_url()}/skills/{skill['source_id']}"
                f"/releases/{release_row['release_id']}/archive"
            )
            async with self._http_factory() as client:
                raw = await self._fetch(client, url)
            # 步骤2、在线程中校验归档和签名，避免解压占用请求事件循环。
            markdown = await asyncio.to_thread(_verify_download, raw, release_row)
            identity = {
                "skillId": skill["source_id"],
                "releaseId": release_row["release_id"],
                "contentHash": release_row["content_hash"],
                "archiveSha256": release_row["archive_sha256"],
            }
            signed = await asyncio.to_thread(verify_attestation, attestation, identity)
            verification = "verified" if signed else "unverified"
            # 步骤3、完整性通过后再写入原始 ZIP，签名结果单独保留。
            await self._storage.write(
                STORAGE_SESSION,
                storage_id,
                raw,
                {
                    "kind": "canvas-skill-archive",
                    "skillKey": skill["skill_key"],
                    "releaseId": release_row["release_id"],
                    "contentHash": release_row["content_hash"],
                    "verification": verification,
                },
            )
            return PackageOutcome(
                status="verified",
                storage_file_id=storage_id,
                verification=verification,
                markdown=markdown,
            )
        except PackageError as exc:
            logger.warning(
                "Canvas skill package rejected skill={} release={} reason={}",
                skill["skill_key"],
                release_row["release_id"],
                exc,
            )
            return PackageOutcome(status="failed", error=str(exc))
        except Exception as exc:  # noqa: BLE001 - record any failure honestly
            logger.exception(
                "Canvas skill package failed skill={} release={}",
                skill["skill_key"],
                release_row["release_id"],
            )
            return PackageOutcome(
                status="failed", error=f"下载或校验异常：{type(exc).__name__}"
            )

    async def read_archive(self, release_row: dict) -> bytes:
        """Read the recorded object and recheck its release size and digest."""
        storage_id = release_row.get("storage_file_id")
        if not isinstance(storage_id, str) or not re.fullmatch(
            r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,159}", storage_id
        ):
            raise PackageError("技能包尚未下载到服务端或存储标识无效")
        try:
            data, _ = await self._storage.read(STORAGE_SESSION, storage_id)
        except KeyError as exc:
            raise PackageError("服务端技能包缺失，请重新下载") from exc
        except Exception as exc:
            logger.warning(
                "Canvas skill archive read failed release={} error={}",
                release_row.get("release_id"),
                type(exc).__name__,
            )
            raise PackageError("服务端技能包读取失败") from exc
        await asyncio.to_thread(_check_archive_digest, data, release_row)
        return data

    async def read_file(self, release_row: dict, path: str) -> tuple[bytes, dict]:
        """Extract one manifest file from the stored archive, re-checking its digest."""
        manifest = release_row["file_manifest"] or []
        if not isinstance(manifest, list) or not all(
            isinstance(item, dict) for item in manifest
        ):
            raise PackageError("发布文件清单无效")
        entry = next((item for item in manifest if item.get("path") == path), None)
        if entry is None:
            raise KeyError(path)
        raw = await self.read_archive(release_row)
        files = await asyncio.to_thread(_read_members, raw, manifest, path)
        return files[path], entry
