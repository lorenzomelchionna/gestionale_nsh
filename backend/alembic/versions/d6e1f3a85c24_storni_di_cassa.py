"""reversals of payments and gift card redemptions, gift card refunds

Additive. The movements of products sold before this migration are linked to
their payment here: both rows get `now()`, which in Postgres is the start of
the transaction, so a sale and its payment carry the very same instant.

Revision ID: d6e1f3a85c24
Revises: c5d9e2b74f13
Create Date: 2026-12-22
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d6e1f3a85c24"
down_revision: Union[str, None] = "c5d9e2b74f13"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("payments", sa.Column("reverses_payment_id", sa.Integer(), nullable=True))
    op.add_column("payments", sa.Column("created_by_id", sa.Integer(), nullable=True))
    op.create_foreign_key("payments_reverses_payment_id_fkey", "payments", "payments",
                          ["reverses_payment_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("payments_created_by_id_fkey", "payments", "users",
                          ["created_by_id"], ["id"], ondelete="SET NULL")
    op.create_unique_constraint("payments_reverses_payment_id_key", "payments", ["reverses_payment_id"])

    op.add_column("gift_cards", sa.Column("refund_payment_id", sa.Integer(), nullable=True))
    op.create_foreign_key("gift_cards_refund_payment_id_fkey", "gift_cards", "payments",
                          ["refund_payment_id"], ["id"], ondelete="SET NULL")

    op.add_column("gift_card_redemptions", sa.Column("reverses_redemption_id", sa.Integer(), nullable=True))
    op.create_foreign_key("gift_card_redemptions_reverses_redemption_id_fkey",
                          "gift_card_redemptions", "gift_card_redemptions",
                          ["reverses_redemption_id"], ["id"], ondelete="CASCADE")
    op.create_unique_constraint("gift_card_redemptions_reverses_redemption_id_key",
                                "gift_card_redemptions", ["reverses_redemption_id"])

    op.add_column("product_movements", sa.Column("payment_id", sa.Integer(), nullable=True))
    op.create_foreign_key("product_movements_payment_id_fkey", "product_movements", "payments",
                          ["payment_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_product_movements_payment_id", "product_movements", ["payment_id"])

    # I nomi degli enum a database sono quelli dei membri, non i valori.
    op.execute(
        "UPDATE product_movements m SET payment_id = p.id FROM payments p "
        "WHERE m.type = 'sale' AND p.type = 'product' AND p.date = m.created_at "
        "AND m.appointment_id IS NOT DISTINCT FROM p.appointment_id"
    )


def downgrade() -> None:
    op.drop_column("product_movements", "payment_id")
    op.drop_column("gift_card_redemptions", "reverses_redemption_id")
    op.drop_column("gift_cards", "refund_payment_id")
    op.drop_column("payments", "created_by_id")
    op.drop_column("payments", "reverses_payment_id")
