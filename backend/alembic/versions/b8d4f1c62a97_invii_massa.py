"""invii_massa and invii_destinatari: mass messages, one row per recipient

Two new tables, nothing existing is touched: sending moves from the web
request to the worker, and a retry can tell who already got the message.

Revision ID: b8d4f1c62a97
Revises: a3c7e95d1b48
Create Date: 2026-12-22
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b8d4f1c62a97"
down_revision: Union[str, None] = "a3c7e95d1b48"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "invii_massa",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("creato_il", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("aggiornato_il", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("canale", sa.String(16), nullable=False),
        sa.Column("oggetto", sa.Text(), nullable=False),
        sa.Column("testo", sa.Text(), nullable=False),
        sa.Column("filtro", sa.JSON(), nullable=False),
        sa.Column("stato", sa.String(20), nullable=False),
    )
    op.create_index("ix_invii_massa_creato_il", "invii_massa", ["creato_il"])
    op.create_table(
        "invii_destinatari",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("invio_id", sa.Integer(), sa.ForeignKey("invii_massa.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="SET NULL"), nullable=True),
        sa.Column("stato", sa.String(20), nullable=False),
        sa.Column("email_ok", sa.Boolean(), nullable=True),
        sa.Column("whatsapp_ok", sa.Boolean(), nullable=True),
        sa.UniqueConstraint("invio_id", "client_id", name="uq_invii_destinatari_invio_cliente"),
    )
    op.create_index("ix_invii_destinatari_invio_stato", "invii_destinatari", ["invio_id", "stato"])


def downgrade() -> None:
    op.drop_table("invii_destinatari")
    op.drop_table("invii_massa")
