"""Autopilot and versions: releases autodev may still ship alone, the version open side by side, release tags

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-09 00:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("autopilot", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("projects", sa.Column("preview", JSONB(), nullable=True))
    op.add_column("releases", sa.Column("tag", sa.String(100), nullable=True))
    op.add_column("releases", sa.Column("sha", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("releases", "sha")
    op.drop_column("releases", "tag")
    op.drop_column("projects", "preview")
    op.drop_column("projects", "autopilot")
