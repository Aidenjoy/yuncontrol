"""Bind redistribution and signature checks to the requested canvas release."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "v2_62"
down_revision = "v2_61"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Only the matching current release has a recoverable license and signature."""
    tables = {"canvas_skill_info", "canvas_skill_release", "canvas_skill_flow"}
    if not tables.issubset(sa.inspect(op.get_bind()).get_table_names()):
        raise RuntimeError("Incomplete v2_61 canvas skill tables")
    op.add_column(
        "canvas_skill_release",
        sa.Column("license", sa.String(120), nullable=False, server_default=""),
    )
    op.add_column("canvas_skill_release", sa.Column("attestation", JSONB))
    op.execute(
        """
        UPDATE canvas_skill_release AS r
        SET license = i.license, attestation = i.raw_metadata -> 'attestation'
        FROM canvas_skill_info AS i
        WHERE r.canvas_skill_info_id = i.id
          AND r.release_id = i.release_id
          AND r.content_hash = i.content_hash
          AND r.archive_sha256 = i.archive_sha256
          AND r.archive_bytes = i.archive_bytes
          AND r.file_manifest = i.file_manifest
        """
    )


def downgrade() -> None:
    """Remove the per-release snapshot without changing packages or skill rows."""
    op.drop_column("canvas_skill_release", "attestation")
    op.drop_column("canvas_skill_release", "license")
