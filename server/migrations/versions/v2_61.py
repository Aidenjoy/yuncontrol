"""Canvas skill catalog, stored releases, and audit flow.

New tables only. The YunWork plugin catalog (``plugin_catalog_info``) and its
public directory protocol are untouched, so existing plugin rows keep working
and no client can mistake a canvas skill for an installable npm plugin.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "v2_61"
down_revision = "v2_60"
branch_labels = None
depends_on = None

PACKAGE_STATUS_CHECK = (
    "package_status IN ('pending', 'downloading', 'verified', 'failed')"
)


def _audit() -> list[sa.Column]:
    return [
        sa.Column("create_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("update_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("create_by", sa.String(length=160), nullable=False),
        sa.Column("update_by", sa.String(length=160), nullable=False),
        sa.Column("deleted", sa.SmallInteger(), nullable=False, server_default="0"),
    ]


def upgrade() -> None:
    """Create the canvas skill tables without rewriting any existing row."""
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "canvas_skill_info" in tables:
        return
    op.create_table(
        "canvas_skill_info",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("skill_key", sa.String(length=160), nullable=False),
        sa.Column(
            "skill_type", sa.String(length=16), nullable=False, server_default="canvas"
        ),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("source_id", sa.String(length=160), nullable=False),
        sa.Column("release_id", sa.String(length=160), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("version", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("author", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("license", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("category", sa.String(length=64), nullable=False, server_default=""),
        sa.Column(
            "tags", postgresql.JSONB(), nullable=False, server_default="[]"
        ),
        sa.Column(
            "requirements",
            postgresql.JSONB(),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("requirement_notes", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "source_url", sa.String(length=2048), nullable=False, server_default=""
        ),
        sa.Column(
            "download_url", sa.String(length=2048), nullable=False, server_default=""
        ),
        sa.Column(
            "archive_sha256", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column("archive_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "content_hash", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column(
            "file_manifest",
            postgresql.JSONB(),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "compatibility",
            postgresql.JSONB(),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "raw_metadata",
            postgresql.JSONB(),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "verification",
            sa.String(length=24),
            nullable=False,
            server_default="unverified",
        ),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="draft"),
        sa.Column(
            "package_status",
            sa.String(length=24),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("package_error", sa.Text(), nullable=False, server_default=""),
        *_audit(),
        sa.CheckConstraint("skill_type = 'canvas'", name="ck_canvas_skill_info_type"),
        sa.CheckConstraint(
            "status IN ('draft', 'published')", name="ck_canvas_skill_info_status"
        ),
        sa.CheckConstraint(
            PACKAGE_STATUS_CHECK, name="ck_canvas_skill_info_package_status"
        ),
        sa.CheckConstraint("deleted IN (0, 1)", name="ck_canvas_skill_info_deleted"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uk_canvas_skill_info_skill_key",
        "canvas_skill_info",
        ["skill_key"],
        unique=True,
    )
    op.create_index(
        "idx_canvas_skill_info_type_status",
        "canvas_skill_info",
        ["skill_type", "status", "deleted"],
    )
    op.create_index(
        "idx_canvas_skill_info_source", "canvas_skill_info", ["source", "source_id"]
    )
    op.create_index("idx_canvas_skill_info_category", "canvas_skill_info", ["category"])

    op.create_table(
        "canvas_skill_release",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("canvas_skill_info_id", sa.BigInteger(), nullable=False),
        sa.Column("release_id", sa.String(length=160), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False, server_default=""),
        sa.Column(
            "content_hash", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column(
            "archive_sha256", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column("archive_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column(
            "file_manifest",
            postgresql.JSONB(),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "download_url", sa.String(length=2048), nullable=False, server_default=""
        ),
        sa.Column(
            "published_at", sa.String(length=80), nullable=False, server_default=""
        ),
        sa.Column(
            "skill_name", sa.String(length=200), nullable=False, server_default=""
        ),
        sa.Column("skill_description", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "skill_version", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column(
            "skill_frontmatter",
            postgresql.JSONB(),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "package_status",
            sa.String(length=24),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("package_error", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "storage_file_id", sa.String(length=160), nullable=False, server_default=""
        ),
        sa.Column(
            "verification",
            sa.String(length=24),
            nullable=False,
            server_default="unverified",
        ),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
        *_audit(),
        sa.UniqueConstraint(
            "canvas_skill_info_id", "release_id", name="uk_canvas_skill_release_identity"
        ),
        sa.CheckConstraint(
            PACKAGE_STATUS_CHECK, name="ck_canvas_skill_release_package_status"
        ),
        sa.CheckConstraint("deleted IN (0, 1)", name="ck_canvas_skill_release_deleted"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_canvas_skill_release_info_id",
        "canvas_skill_release",
        ["canvas_skill_info_id"],
    )

    op.create_table(
        "canvas_skill_flow",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("canvas_skill_info_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        *_audit(),
        sa.CheckConstraint("deleted IN (0, 1)", name="ck_canvas_skill_flow_deleted"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_canvas_skill_flow_info_id", "canvas_skill_flow", ["canvas_skill_info_id"]
    )


def downgrade() -> None:
    """Remove only the canvas skill tables; plugin catalog data is untouched."""
    op.drop_index("idx_canvas_skill_flow_info_id", table_name="canvas_skill_flow")
    op.drop_table("canvas_skill_flow")
    op.drop_index(
        "idx_canvas_skill_release_info_id", table_name="canvas_skill_release"
    )
    op.drop_table("canvas_skill_release")
    op.drop_index("idx_canvas_skill_info_category", table_name="canvas_skill_info")
    op.drop_index("idx_canvas_skill_info_source", table_name="canvas_skill_info")
    op.drop_index("idx_canvas_skill_info_type_status", table_name="canvas_skill_info")
    op.drop_index("uk_canvas_skill_info_skill_key", table_name="canvas_skill_info")
    op.drop_table("canvas_skill_info")
