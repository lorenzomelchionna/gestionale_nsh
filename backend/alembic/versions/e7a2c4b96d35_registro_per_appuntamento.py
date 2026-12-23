"""index the message log by appointment

The calendar now says when a notice did not reach the client, so the log is
read by appointment on every load.

Revision ID: e7a2c4b96d35
Revises: d6e1f3a85c24
Create Date: 2026-12-23
"""
from typing import Sequence, Union

from alembic import op

revision: str = "e7a2c4b96d35"
down_revision: Union[str, None] = "d6e1f3a85c24"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index("ix_registro_messaggi_appointment_id", "registro_messaggi", ["appointment_id"])


def downgrade() -> None:
    op.drop_index("ix_registro_messaggi_appointment_id", table_name="registro_messaggi")
