"""general_settings_changes: auditoría de la configuración general (feature 0029)

Solo crea una tabla nueva (solo inserción). Los interruptores ``hcvet_integration_active`` y ``dni_required`` no
necesitan filas: sin fila valen su valor por defecto (apagados).

Revision ID: a3c9e7f1b5d2
Revises: f4b2c8e1a7d3
Create Date: 2026-11-28
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a3c9e7f1b5d2"
down_revision: Union[str, None] = "f4b2c8e1a7d3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "general_settings_changes",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("key", sa.String(50), nullable=False),
        sa.Column("old_value", sa.JSON(), nullable=True),
        sa.Column("new_value", sa.JSON(), nullable=True),
        sa.Column("changed_by", sa.Uuid(), nullable=True),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_general_settings_changes_key", "general_settings_changes", ["key"])


def downgrade() -> None:
    op.drop_index("ix_general_settings_changes_key", table_name="general_settings_changes")
    op.drop_table("general_settings_changes")
