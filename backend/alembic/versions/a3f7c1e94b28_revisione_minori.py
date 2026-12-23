"""last birthday greeting, operation codes, old reset tokens

Revision ID: a3f7c1e94b28
Revises: e7a2c4b96d35
Create Date: 2026-12-23
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a3f7c1e94b28"
down_revision: Union[str, None] = "e7a2c4b96d35"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("clients", sa.Column("auguri_anno", sa.Integer(), nullable=True))
    op.create_table(
        "operazioni",
        sa.Column("codice", sa.String(64), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tipo", sa.String(20), nullable=False),
        sa.Column("id_oggetto", sa.Integer(), nullable=True),
        sa.Column("creata_il", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_operazioni_creata_il", "operazioni", ["creata_il"])
    # Reset links are signed now: the ones still stored in clear are of no use
    # to anyone but whoever reads a copy of the database.
    op.execute("UPDATE client_accounts SET reset_token = NULL, reset_token_expires = NULL "
               "WHERE reset_token IS NOT NULL")


def downgrade() -> None:
    op.drop_table("operazioni")
    op.drop_column("clients", "auguri_anno")
