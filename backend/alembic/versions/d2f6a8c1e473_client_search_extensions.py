"""pg_trgm and unaccent, for the client search

Both ship with Postgres and are "trusted": the database owner can enable them
without being a superuser. Available on the production image (checked
2026-12-02).

Revision ID: d2f6a8c1e473
Revises: b5e1c8d37a92
Create Date: 2026-12-02
"""
from typing import Sequence, Union

from alembic import op

revision: str = "d2f6a8c1e473"
down_revision: Union[str, None] = "b5e1c8d37a92"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")


def downgrade() -> None:
    op.execute("DROP EXTENSION IF EXISTS unaccent")
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
