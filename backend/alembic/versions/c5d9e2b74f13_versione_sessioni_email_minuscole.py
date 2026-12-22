"""versione_sessioni on users and client_accounts; emails in lower case

The counter starts at 0, which is also what tokens issued before it count as,
so nobody is signed out by the release.

Emails: two accounts that differ only by case are the same mailbox and cannot
both keep the address. The one that can actually sign in (then the one with
more appointments, then the older) keeps it; the others are renamed to
`doppione-<id>-<email>` — nothing is deleted — and listed in the output.

Revision ID: c5d9e2b74f13
Revises: b8d4f1c62a97
Create Date: 2026-12-22
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c5d9e2b74f13"
down_revision: Union[str, None] = "b8d4f1c62a97"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PRECEDENZA = {
    "users": "t.is_active DESC, (t.role = 'admin') DESC, t.id",
    "client_accounts": (
        "(t.is_active AND t.email_verified AND t.phone_verified) DESC, "
        "(SELECT count(*) FROM appointments a JOIN clients c ON c.id = a.client_id "
        " WHERE c.account_id = t.id) DESC, t.id"
    ),
}


def upgrade() -> None:
    conn = op.get_bind()
    for tabella, precedenza in PRECEDENZA.items():
        op.add_column(
            tabella,
            sa.Column("versione_sessioni", sa.Integer(), server_default="0", nullable=False),
        )
        doppioni = conn.execute(sa.text(
            f"UPDATE {tabella} SET email = left('doppione-' || id || '-' || lower(email), 255) "
            f"WHERE id IN (SELECT id FROM (SELECT t.id, row_number() OVER "
            f"  (PARTITION BY lower(trim(t.email)) ORDER BY {precedenza}) AS posto "
            f"  FROM {tabella} t) x WHERE posto > 1) RETURNING id"
        )).scalars().all()
        if doppioni:
            print(f"{tabella}: stessa email con maiuscole diverse, rinominati gli id {doppioni}")
        conn.execute(sa.text(
            f"UPDATE {tabella} SET email = lower(trim(email)) WHERE email <> lower(trim(email))"
        ))
    conn.execute(sa.text(
        "UPDATE clients SET email = lower(trim(email)) WHERE email <> lower(trim(email))"
    ))


def downgrade() -> None:
    # Le email restano minuscole: com'erano scritte prima non si sa più.
    op.drop_column("client_accounts", "versione_sessioni")
    op.drop_column("users", "versione_sessioni")
