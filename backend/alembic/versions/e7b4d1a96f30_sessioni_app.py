"""sessioni_app: one row per phone signed in from the app

Session and push subscription share the row, so closing a phone remotely also
silences it. Only adds a table: nothing existing changes.

Revision ID: e7b4d1a96f30
Revises: d2f6a8c1e473
Create Date: 2026-12-20
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e7b4d1a96f30"
down_revision: Union[str, None] = "d2f6a8c1e473"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "sessioni_app",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("client_account_id", sa.Integer(), nullable=True),
        sa.Column("refresh_hash", sa.String(length=64), nullable=False),
        sa.Column("refresh_precedente_hash", sa.String(length=64), nullable=True),
        sa.Column("precedente_valido", sa.Boolean(), nullable=False),
        sa.Column("giro", sa.Integer(), nullable=False),
        sa.Column("piattaforma", sa.String(length=10), nullable=False),
        sa.Column("dispositivo", sa.String(length=100), nullable=True),
        sa.Column("versione_app", sa.String(length=20), nullable=True),
        sa.Column("creata_il", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("ultimo_uso", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("scade_il", sa.DateTime(timezone=True), nullable=False),
        sa.Column("chiusa_il", sa.DateTime(timezone=True), nullable=True),
        sa.Column("motivo_chiusura", sa.String(length=30), nullable=True),
        sa.Column("push_canale", sa.String(length=10), nullable=True),
        sa.Column("push_indirizzo", sa.Text(), nullable=True),
        sa.Column("push_chiavi", sa.JSON(), nullable=True),
        sa.Column("push_iscritto_il", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(user_id IS NULL) <> (client_account_id IS NULL)",
            name="ck_sessioni_app_un_soggetto",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["client_account_id"], ["client_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("push_indirizzo"),
    )
    op.create_index("ix_sessioni_app_user_id", "sessioni_app", ["user_id"])
    op.create_index("ix_sessioni_app_client_account_id", "sessioni_app", ["client_account_id"])


def downgrade() -> None:
    op.drop_index("ix_sessioni_app_client_account_id", table_name="sessioni_app")
    op.drop_index("ix_sessioni_app_user_id", table_name="sessioni_app")
    op.drop_table("sessioni_app")
