"""Canvas skill records, upstream BeefTV normalization, and package digest rules.

Canvas skills are a business type of their own (``skill_type = "canvas"``). They
never enter the YunWork plugin catalog, so no client can mistake them for an
installable npm plugin. Everything upstream supplies is treated as untrusted
inert data: it is validated, stored and displayed, never fetched or executed.
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

BEEFTV_SOURCE = "beeftv"
CANVAS_SKILL_TYPE = "canvas"

#: Hard limits; stricter than the upstream market so a hostile release cannot
#: exhaust server memory or disk before validation rejects it.
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_PACKAGE_BYTES = 64 * 1024 * 1024
MAX_MANIFEST_FILES = 5000
MAX_NAME_RUNES = 80
MAX_DESCRIPTION_RUNES = 1024

_RESOURCE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")
_MEDIA_TYPE = re.compile(
    r"[a-zA-Z0-9!#$&^_.+-]+/[a-zA-Z0-9!#$&^_.+-]+(?:; *charset=[a-zA-Z0-9._-]+)?",
    re.IGNORECASE | re.ASCII,
)
_WINDOWS_DEVICE = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$")
_SECRET_BASENAMES = frozenset(
    {
        "credentials.json",
        "tokens.json",
        "secrets.json",
        "auth.json",
        ".env",
        "id_rsa",
        "id_ed25519",
    }
)
_SECRET_LITERALS = (
    re.compile(rb"btvpub_[A-Za-z0-9_-]{20,}"),
    re.compile(rb"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
)

CAPABILITY_CATEGORIES = (
    "prompt",
    "image",
    "video",
    "director",
    "canvas-node",
    "timeline",
    "external-tool",
)


def package_media_type(value: object) -> str:
    """Allow a single MIME type and optional charset in the download header."""
    if isinstance(value, str) and len(value) <= 160 and _MEDIA_TYPE.fullmatch(value):
        return value
    return "application/octet-stream"


def distributable(status: str, license_value: str) -> bool:
    """Apply the same per-release gate to content and embedded manifests."""
    return status == "verified" and license_value.strip().casefold() not in {
        "",
        "none",
        "unknown",
        "noassertion",
        "unlicensed",
    }


def safe_package_path(name: str) -> bool:
    """Reject traversal, absolute, device, hidden and secret-bearing paths."""
    if not name or len(name) > 512 or not name.isprintable():
        return False
    if "\x00" in name or "\\" in name or ":" in name or name.startswith("/"):
        return False
    for part in name.split("/"):
        if part in ("", ".", "..", "__MACOSX") or part.startswith("."):
            return False
        if part.rstrip(" .") != part or re.search(r'[<>"|?*\r\n]', part):
            return False
        if _WINDOWS_DEVICE.match(part.split(".", 1)[0].upper()):
            return False
        if part.lower() == "node_modules":
            return False
    base = name.rsplit("/", 1)[-1].lower()
    if base in _SECRET_BASENAMES or base.startswith(".env."):
        return False
    return not ("private_key" in base or base.endswith((".pem", ".key")))


def contains_private_data(data: bytes) -> bool:
    """Detect credential-shaped literals so a package never carries secrets."""
    return any(pattern.search(data) for pattern in _SECRET_LITERALS)


def content_digest(files: dict[str, bytes]) -> str:
    """Reproduce the upstream content hash: sorted ``path NUL content NUL``."""
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(files[name])
        digest.update(b"\x00")
    return digest.hexdigest()


class SkillMarkdown(BaseModel):
    """Parsed ``SKILL.md``; the body is kept verbatim and never rewritten."""

    frontmatter: dict[str, str] = Field(default_factory=dict)
    body: str = ""
    name: str = ""
    description: str = ""
    version: str = ""


def parse_skill_markdown(data: bytes) -> SkillMarkdown:
    """Parse a minimal YAML front matter block without adding a YAML dependency."""
    if b"\x00" in data:
        raise ValueError("SKILL.md contains a NUL character")
    text = data.decode("utf-8").replace("\r\n", "\n")
    lines = text.split("\n")
    front: dict[str, str] = {}
    body_start = 0
    if lines and lines[0].strip() == "---":
        closed = False
        for index in range(1, len(lines)):
            if lines[index].strip() == "---":
                body_start = index + 1
                closed = True
                _parse_frontmatter(lines[1:index], front)
                break
        if not closed:
            raise ValueError("SKILL.md front matter is not closed")
    body = "\n".join(lines[body_start:])
    name = front.get("name", "").strip()
    description = front.get("description", "").strip()
    version = (front.get("version") or front.get("metadata.version") or "").strip()
    if not name:
        name = _first_markdown_title(body)
    if not description:
        description = _first_paragraph(body)
    if not name or len(name) > MAX_NAME_RUNES:
        raise ValueError("SKILL.md name is missing or too long")
    if not description or len(description) > MAX_DESCRIPTION_RUNES:
        raise ValueError("SKILL.md description is missing or too long")
    if _CONTROL.search(name) or _CONTROL.search(description):
        raise ValueError("SKILL.md metadata contains control characters")
    return SkillMarkdown(
        frontmatter=front,
        body=body,
        name=name,
        description=description,
        version=version[:64],
    )


def _parse_frontmatter(lines: list[str], target: dict[str, str]) -> None:
    """Read ``key: value`` pairs, tracking one level of ``metadata:`` nesting."""
    nested_key = ""
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        key, _, raw = stripped.partition(":")
        key = key.strip()
        value = _scalar(raw)
        if indent == 0:
            nested_key = ""
            if value == "" and key == "metadata":
                nested_key = "metadata."
                continue
            if key and key not in target:
                target[key] = value
        elif nested_key and value and f"{nested_key}{key}" not in target:
            target[f"{nested_key}{key}"] = value


def _scalar(raw: str) -> str:
    value = raw.strip()
    if value in (">", "|", ">-", "|-", ">+", "|+", ""):
        return ""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1].strip()
    return value


def _first_markdown_title(body: str) -> str:
    for line in body.split("\n"):
        if line.startswith("# "):
            return line[2:].strip().rstrip("#").strip()
    return ""


def _first_paragraph(body: str) -> str:
    paragraph: list[str] = []
    for line in body.split("\n"):
        trimmed = line.strip()
        if not trimmed:
            if paragraph:
                break
            continue
        if trimmed.startswith(("#", "```")):
            continue
        paragraph.append(trimmed)
    return " ".join(paragraph)[:MAX_DESCRIPTION_RUNES]


def classify_capability(
    name: str, description: str, tags: list[str], requirements: list[str], notes: str
) -> tuple[str, list[str]]:
    """Derive a coarse capability category and external dependencies from metadata.

    This is a heuristic over untrusted upstream text. It never claims runtime
    compatibility; it only records what the skill appears to depend on.
    """
    haystack = f"{name} {description} {notes}".lower()
    tag_set = {tag.lower() for tag in tags}
    dependencies: list[str] = []
    for marker, label in (
        ("多模态", "multimodal-model"),
        ("媒体", "media-tools"),
        ("渲染", "render-tools"),
        ("编辑", "edit-tools"),
        ("mcp", "mcp-server"),
    ):
        if marker in haystack and label not in dependencies:
            dependencies.append(label)
    if "beeftv.canvas" in requirements:
        return "canvas-node", dependencies
    if "video_generation" in tag_set or any(
        marker in haystack for marker in ("视频提示词", "seedance", "视频生成")
    ):
        return "video", dependencies
    if "character_design" in tag_set or any(
        marker in haystack for marker in ("参考图", "图片生成", "三视图")
    ):
        return "image", dependencies
    if any(marker in haystack for marker in ("剪辑", "时间线", "时间轴")):
        return "timeline", dependencies
    if any(
        marker in haystack
        for marker in ("分镜", "导演", "大纲", "提纲", "剧本", "分集", "改编")
    ):
        return "director", dependencies
    if dependencies:
        return "external-tool", dependencies
    return "prompt", dependencies


def build_compatibility(
    name: str,
    description: str,
    tags: list[str],
    requirements: list[str],
    notes: str,
    upstream: dict[str, Any] | None,
) -> dict[str, Any]:
    """Record upstream compatibility plus an always-unverified YunCanvas verdict."""
    category, dependencies = classify_capability(
        name, description, tags, requirements, notes
    )
    reasons = ["尚未在友画中实际执行验证"]
    status = "unverified"
    if "beeftv.canvas" in requirements:
        status = "needs-adaptation"
        reasons.append("依赖 BeefTV 专有画布能力 beeftv.canvas，需要适配")
    if dependencies:
        if status == "unverified":
            status = "needs-adaptation"
        reasons.append("依赖外部能力：" + "、".join(dependencies))
    return {
        "upstream": upstream or {"status": "unverified", "reasons": []},
        "capabilityCategory": category,
        "requiredCapabilities": list(requirements),
        "externalDependencies": dependencies,
        "yuncanvas": {"status": status, "reasons": reasons},
    }


class CanvasSkillFile(BaseModel):
    """One manifest entry; sizes and digests are validated before storage."""

    path: str
    sha256: str
    size: int
    mimeType: str = "application/octet-stream"


class CanvasSkillWrite(BaseModel):
    """Administrator-editable subset; upstream-owned fields are never hand-edited."""

    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=5000)
    category: str = Field(default="", max_length=64)

    @field_validator("name", "description")
    @classmethod
    def plain_text(cls, value: str) -> str:
        """Reject characters that cannot be displayed as ordinary admin text."""
        if _CONTROL.search(value):
            raise ValueError("control characters are not allowed")
        return value

    @field_validator("name")
    @classmethod
    def nonempty_name(cls, value: str) -> str:
        """Keep a human-readable skill name after trimming surrounding spaces."""
        if not value.strip():
            raise ValueError("name must not be blank")
        return value.strip()

    @field_validator("category")
    @classmethod
    def category_id(cls, value: str) -> str:
        if value and not re.fullmatch(r"[a-z0-9][a-z0-9._:-]*", value):
            raise ValueError("category must match [a-z0-9][a-z0-9._:-]*")
        return value


class CanvasSkillPublication(BaseModel):
    """Explicit administrator publication decision, independent of metadata sync."""

    status: Literal["draft", "published"]


class _CanvasSkillSelection(BaseModel):
    """Validate a bounded set of lossless bigint IDs for bulk operations."""

    ids: list[int] = Field(min_length=1, max_length=100)

    @field_validator("ids", mode="before", json_schema_input_type=list[str | int])
    @classmethod
    def valid_ids(cls, value: Any) -> list[int]:
        """Accept decimal strings or integers, rejecting rounded floats and duplicates."""
        if not isinstance(value, list) or not 1 <= len(value) <= 100:
            raise ValueError("expected 1 to 100 canvas skill IDs")
        ids = []
        for item in value:
            if isinstance(item, str) and re.fullmatch(r"[0-9]{1,19}", item):
                item = int(item)
            if type(item) is not int or not 1 <= item <= 9223372036854775807:
                raise ValueError("invalid canvas skill ID")
            ids.append(item)
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate canvas skill IDs")
        return ids


class CanvasSkillBulkPublication(CanvasSkillPublication, _CanvasSkillSelection):
    """Publish or unpublish one selection of canvas skills atomically."""


class CanvasSkillView(BaseModel):
    """Administrator record with lossless string serialization of its bigint ID."""

    id: str
    skillKey: str
    skillType: str = CANVAS_SKILL_TYPE
    source: str
    sourceId: str
    releaseId: str
    name: str
    description: str
    version: str
    author: str
    license: str
    category: str
    tags: list[str] = Field(default_factory=list)
    requirements: list[str] = Field(default_factory=list)
    requirementNotes: str = ""
    sourceUrl: str = ""
    downloadUrl: str = ""
    archiveSha256: str = ""
    archiveBytes: int = 0
    contentHash: str = ""
    fileManifest: list[CanvasSkillFile] = Field(default_factory=list)
    compatibility: dict[str, Any] = Field(default_factory=dict)
    verification: str = "unverified"
    status: Literal["draft", "published"]
    packageStatus: str = "pending"
    packageError: str = ""
    createdAt: str
    updatedAt: str


class CanvasSkillDetail(CanvasSkillView):
    """Administrator detail adds retained upstream metadata and release history."""

    rawMetadata: dict[str, Any] = Field(default_factory=dict)
    releases: list[CanvasSkillReleaseView] = Field(default_factory=list)


class CanvasSkillReleaseView(BaseModel):
    """One stored release; internal storage identifiers are never exposed."""

    id: str
    releaseId: str
    version: str
    contentHash: str
    archiveSha256: str
    archiveBytes: int
    fileManifest: list[CanvasSkillFile] = Field(default_factory=list)
    downloadUrl: str = ""
    publishedAt: str = ""
    skillName: str = ""
    skillDescription: str = ""
    skillVersion: str = ""
    packageStatus: str = "pending"
    packageError: str = ""
    verification: str = "unverified"
    verifiedAt: str | None = None
    createdAt: str
    updatedAt: str


class CanvasSkillList(BaseModel):
    """Administrator page using the repository's limit/offset conventions."""

    items: list[CanvasSkillView]
    total: int


class CanvasSkillSummary(BaseModel):
    """Global live counts and distinct filter options, aggregated in SQL."""

    total: int
    published: int
    draft: int
    verifiedPackages: int
    categories: list[str]
    sources: list[str]


class CanvasSkillBulkResult(BaseModel):
    """Number of records whose explicit bulk request completed."""

    updated: int


class CanvasSkillDownloadRequest(BaseModel):
    """Explicit download or re-download request for one stored release."""

    releaseId: str | None = Field(default=None, pattern=_RESOURCE_ID.pattern)


class CanvasSkillBulkDownloadRequest(_CanvasSkillSelection):
    """Queue the current releases of the selected canvas skills."""


class CanvasSkillSyncEntry(BaseModel):
    """Normalized upstream release ready for a batched catalog write."""

    skill_key: str
    source: str
    source_id: str
    release_id: str
    name: str
    description: str
    version: str
    author: str
    license: str
    tags: list[str]
    requirements: list[str]
    requirement_notes: str
    source_url: str
    download_url: str
    archive_sha256: str
    archive_bytes: int
    content_hash: str
    file_manifest: list[CanvasSkillFile]
    compatibility: dict[str, Any]
    raw_metadata: dict[str, Any]
    published_at: str
    verification: str
    attestation: dict[str, Any] | None = None


def _text(raw: dict[str, Any], key: str, limit: int, *, required: bool = False) -> str:
    value = raw.get(key, "")
    if not isinstance(value, str):
        raise TypeError(f"{key}: expected a string")
    value = value.strip()
    if required and not value:
        raise ValueError(f"{key}: must not be empty")
    if len(value) > limit or _CONTROL.search(value):
        raise ValueError(f"{key}: too long or contains control characters")
    return value


def _string_list(raw: dict[str, Any], key: str, limit: int = 64) -> list[str]:
    value = raw.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise TypeError(f"{key}: expected an array")
    result: list[str] = []
    for item in value[:limit]:
        if not isinstance(item, str):
            raise TypeError(f"{key}: expected string entries")
        item = item.strip()
        if item and len(item) <= 96 and not _CONTROL.search(item):
            result.append(item)
    return list(dict.fromkeys(result))


def _validate_json(value: Any, depth: int = 0) -> None:
    """Reject unsupported PostgreSQL JSONB values before a record joins a batch."""
    if depth > 64:
        raise ValueError("release metadata exceeds the nesting limit")
    if isinstance(value, str):
        if "\x00" in value or re.search(r"[\ud800-\udfff]", value):
            raise ValueError("invalid release metadata string")
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("invalid release metadata number")
    elif isinstance(value, dict):
        for key, item in value.items():
            _validate_json(key, depth + 1)
            _validate_json(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _validate_json(item, depth + 1)


def normalize_beeftv_release(raw: Any) -> CanvasSkillSyncEntry:
    """Validate one upstream release and convert it into an internal record.

    Every field is bounded and shape-checked; anything unexpected raises so the
    caller can count it as failed without aborting the whole batch.
    """
    if not isinstance(raw, dict):
        raise TypeError("release must be an object")
    source_id = _text(raw, "skillId", 128, required=True)
    release_id = _text(raw, "releaseId", 128, required=True)
    if not _RESOURCE_ID.fullmatch(source_id) or not _RESOURCE_ID.fullmatch(release_id):
        raise ValueError("skillId/releaseId do not match the upstream ID grammar")
    name = _text(raw, "name", 200, required=True)
    description = _text(raw, "description", 5000)
    version = _text(raw, "versionLabel", 64)
    author = _text(raw, "author", 200)
    license_value = _text(raw, "license", 120)
    notes = _text(raw, "requirementNotes", 2000)
    source_url = _text(raw, "sourceUrl", 2048)
    if source_url and not source_url.startswith(("https://", "builtin://")):
        source_url = ""
    download_url = _text(raw, "downloadUrl", 2048)
    if download_url and not download_url.startswith("/api/beeftv/skillhub/v1/"):
        # Upstream may hand back an absolute or foreign URL; it is never fetched.
        download_url = ""
    content_hash = _text(raw, "contentHash", 64, required=True)
    archive_sha256 = _text(raw, "archiveSha256", 64, required=True)
    if not _SHA256.fullmatch(content_hash) or not _SHA256.fullmatch(archive_sha256):
        raise ValueError("contentHash/archiveSha256 must be lowercase sha256 hex")
    archive_bytes = raw.get("archiveBytes")
    if type(archive_bytes) is not int or not 0 < archive_bytes <= MAX_ARCHIVE_BYTES:
        raise ValueError("archiveBytes is outside the accepted range")
    manifest = normalize_manifest(raw.get("files"))
    tags = _string_list(raw, "tags")
    aliases = _string_list(raw, "aliases")
    requirements = _string_list(raw, "requirements")
    published_at = _text(raw, "publishedAt", 80)
    attestation = raw.get("attestation")
    if attestation is not None and not isinstance(attestation, dict):
        raise TypeError("attestation: expected an object")
    compatibility = build_compatibility(
        name, description, [*tags, *aliases], requirements, notes, None
    )
    retained = {
        key: raw[key]
        for key in (
            "skillId",
            "releaseId",
            "versionLabel",
            "name",
            "description",
            "author",
            "license",
            "sourceUrl",
            "requirementNotes",
            "tags",
            "aliases",
            "requirements",
            "showcase",
            "minClientVersion",
            "publishedAt",
            "contentHash",
            "archiveSha256",
            "archiveBytes",
            "downloadUrl",
            "attestation",
            "review",
        )
        if key in raw
    }
    _validate_json(retained)
    retained["files"] = [entry.model_dump() for entry in manifest]
    return CanvasSkillSyncEntry(
        skill_key=f"{BEEFTV_SOURCE}:{source_id}",
        source=BEEFTV_SOURCE,
        source_id=source_id,
        release_id=release_id,
        name=name,
        description=description,
        version=version,
        author=author,
        license=license_value,
        tags=tags,
        requirements=requirements,
        requirement_notes=notes,
        source_url=source_url,
        download_url=download_url,
        archive_sha256=archive_sha256,
        archive_bytes=archive_bytes,
        content_hash=content_hash,
        file_manifest=manifest,
        compatibility=compatibility,
        raw_metadata=retained,
        published_at=published_at,
        verification="unverified",
        attestation=attestation,
    )


def normalize_manifest(raw: Any) -> list[CanvasSkillFile]:
    """Validate exact archive paths, content digests and cumulative size."""
    if not isinstance(raw, list) or not raw or len(raw) > MAX_MANIFEST_FILES:
        raise ValueError("files: expected a non-empty bounded array")
    seen: set[str] = set()
    total = 0
    result: list[CanvasSkillFile] = []
    for item in raw:
        if not isinstance(item, dict):
            raise TypeError("files[]: expected an object")
        path = item.get("path")
        if not isinstance(path, str) or not safe_package_path(path):
            raise ValueError("files[].path is not a safe package path")
        if path.lower() in seen:
            raise ValueError("files[].path is duplicated")
        seen.add(path.lower())
        digest = _text(item, "sha256", 64, required=True)
        if not _SHA256.fullmatch(digest):
            raise ValueError("files[].sha256 must be lowercase sha256 hex")
        size = item.get("size")
        if type(size) is not int or size < 0 or size > MAX_PACKAGE_BYTES - total:
            raise ValueError("files[].size is outside the accepted range")
        total += size
        result.append(
            CanvasSkillFile(
                path=path,
                sha256=digest,
                size=size,
                mimeType=package_media_type(item.get("mimeType")),
            )
        )
    return result


CanvasSkillDetail.model_rebuild()
