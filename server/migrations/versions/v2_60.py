"""Allow separate YunCanvas release records for each supported platform."""

from alembic import op

revision = "v2_60"
down_revision = "v2_59"
branch_labels = None
depends_on = None

_PREVIOUS_PLATFORMS = (
    "'desktop-macos-arm64', 'desktop-macos-x64', 'desktop-macos', "
    "'desktop-windows', 'desktop-linux', 'android', 'ios'"
)
_YUNCANVAS_PLATFORMS = (
    "'yuncanvas-windows', 'yuncanvas-macos-arm64', 'yuncanvas-macos-x64'"
)


def upgrade() -> None:
    """Extend the existing constraint without rewriting release records."""
    op.drop_constraint("ck_release_files_platform", "release_files", type_="check")
    op.create_check_constraint(
        "ck_release_files_platform",
        "release_files",
        f"platform IN ({_PREVIOUS_PLATFORMS}, {_YUNCANVAS_PLATFORMS})",
    )


def downgrade() -> None:
    """Restore the earlier constraint once YunCanvas records have been removed."""
    op.drop_constraint("ck_release_files_platform", "release_files", type_="check")
    op.create_check_constraint(
        "ck_release_files_platform", "release_files", f"platform IN ({_PREVIOUS_PLATFORMS})"
    )
