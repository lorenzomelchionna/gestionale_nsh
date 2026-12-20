"""spostato_da: the time the client still believes in, until told otherwise

Nullable column, nothing to backfill: past moves were never announced and are
not announced now.

Revision ID: a3c7e95d1b48
Revises: e7b4d1a96f30
Create Date: 2026-12-20
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a3c7e95d1b48"
down_revision: Union[str, None] = "e7b4d1a96f30"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("appointments", sa.Column("spostato_da", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("appointments", "spostato_da")
