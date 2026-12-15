# Canvas skill catalog: kept apart from the YunWork plugin catalog on purpose.
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    Index,
    SmallInteger,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB


def canvas_skill_tables(metadata):
    """Declare canvas skills, their stored releases, and the audit flow."""

    def audit():
        """Return fresh audit columns for each canvas skill table."""
        return [
            Column("create_time", DateTime(timezone=True), nullable=False),
            Column("update_time", DateTime(timezone=True), nullable=False),
            Column("create_by", String(160), nullable=False),
            Column("update_by", String(160), nullable=False),
            Column("deleted", SmallInteger, nullable=False, server_default="0"),
        ]

    info = Table(
        "canvas_skill_info",
        metadata,
        Column("id", BigInteger, primary_key=True, autoincrement=False),
        Column("skill_key", String(160), nullable=False),
        Column("skill_type", String(16), nullable=False, server_default="canvas"),
        Column("source", String(32), nullable=False),
        Column("source_id", String(160), nullable=False),
        Column("release_id", String(160), nullable=False),
        Column("name", String(200), nullable=False),
        Column("description", Text, nullable=False, server_default=""),
        Column("version", String(64), nullable=False, server_default=""),
        Column("author", String(200), nullable=False, server_default=""),
        Column("license", String(120), nullable=False, server_default=""),
        Column("category", String(64), nullable=False, server_default=""),
        Column("tags", JSONB, nullable=False, server_default="[]"),
        Column("requirements", JSONB, nullable=False, server_default="[]"),
        Column("requirement_notes", Text, nullable=False, server_default=""),
        Column("source_url", String(2048), nullable=False, server_default=""),
        Column("download_url", String(2048), nullable=False, server_default=""),
        Column("archive_sha256", String(64), nullable=False, server_default=""),
        Column("archive_bytes", BigInteger, nullable=False, server_default="0"),
        Column("content_hash", String(64), nullable=False, server_default=""),
        Column("file_manifest", JSONB, nullable=False, server_default="[]"),
        Column("compatibility", JSONB, nullable=False, server_default="{}"),
        Column("raw_metadata", JSONB, nullable=False, server_default="{}"),
        Column("verification", String(24), nullable=False, server_default="unverified"),
        Column("status", String(16), nullable=False, server_default="draft"),
        Column("package_status", String(24), nullable=False, server_default="pending"),
        Column("package_error", Text, nullable=False, server_default=""),
        *audit(),
        CheckConstraint("skill_type = 'canvas'", name="ck_canvas_skill_info_type"),
        CheckConstraint(
            "status IN ('draft', 'published')", name="ck_canvas_skill_info_status"
        ),
        CheckConstraint(
            "package_status IN ('pending', 'downloading', 'verified', 'failed')",
            name="ck_canvas_skill_info_package_status",
        ),
        CheckConstraint("deleted IN (0, 1)", name="ck_canvas_skill_info_deleted"),
    )
    Index("uk_canvas_skill_info_skill_key", info.c.skill_key, unique=True)
    Index(
        "idx_canvas_skill_info_type_status",
        info.c.skill_type,
        info.c.status,
        info.c.deleted,
    )
    Index("idx_canvas_skill_info_source", info.c.source, info.c.source_id)
    Index("idx_canvas_skill_info_category", info.c.category)

    release = Table(
        "canvas_skill_release",
        metadata,
        Column("id", BigInteger, primary_key=True, autoincrement=False),
        Column("canvas_skill_info_id", BigInteger, nullable=False),
        Column("release_id", String(160), nullable=False),
        Column("license", String(120), nullable=False, server_default=""),
        Column("attestation", JSONB),
        Column("version", String(64), nullable=False, server_default=""),
        Column("content_hash", String(64), nullable=False, server_default=""),
        Column("archive_sha256", String(64), nullable=False, server_default=""),
        Column("archive_bytes", BigInteger, nullable=False, server_default="0"),
        Column("file_manifest", JSONB, nullable=False, server_default="[]"),
        Column("download_url", String(2048), nullable=False, server_default=""),
        Column("published_at", String(80), nullable=False, server_default=""),
        Column("skill_name", String(200), nullable=False, server_default=""),
        Column("skill_description", Text, nullable=False, server_default=""),
        Column("skill_version", String(64), nullable=False, server_default=""),
        Column("skill_frontmatter", JSONB, nullable=False, server_default="{}"),
        Column("package_status", String(24), nullable=False, server_default="pending"),
        Column("package_error", Text, nullable=False, server_default=""),
        Column("storage_file_id", String(160), nullable=False, server_default=""),
        Column("verification", String(24), nullable=False, server_default="unverified"),
        Column("verified_at", DateTime(timezone=True)),
        *audit(),
        UniqueConstraint(
            "canvas_skill_info_id",
            "release_id",
            name="uk_canvas_skill_release_identity",
        ),
        CheckConstraint(
            "package_status IN ('pending', 'downloading', 'verified', 'failed')",
            name="ck_canvas_skill_release_package_status",
        ),
        CheckConstraint("deleted IN (0, 1)", name="ck_canvas_skill_release_deleted"),
    )
    Index("idx_canvas_skill_release_info_id", release.c.canvas_skill_info_id)

    flow = Table(
        "canvas_skill_flow",
        metadata,
        Column("id", BigInteger, primary_key=True, autoincrement=False),
        Column("canvas_skill_info_id", BigInteger, nullable=False),
        Column("action", String(24), nullable=False),
        Column("status", String(16), nullable=False),
        *audit(),
        CheckConstraint("deleted IN (0, 1)", name="ck_canvas_skill_flow_deleted"),
    )
    Index("idx_canvas_skill_flow_info_id", flow.c.canvas_skill_info_id)
    return info, release, flow
