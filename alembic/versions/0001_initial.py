"""Initial metadata schema (Phase 1).

The initial revision materializes the SQLAlchemy metadata directly so the
migration can never drift from the models at bootstrap time. Later revisions
should be generated with ``alembic revision --autogenerate``.

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-26
"""

from __future__ import annotations

from alembic import op
from app.db.models import Base

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    Base.metadata.drop_all(bind=op.get_bind())
