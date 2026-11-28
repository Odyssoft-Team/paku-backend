"""hcvet_registros: vínculo de cada registro de Pet-records con su evento o peso en HCVet (feature 0031, bloque E)

Solo crea una tabla nueva; no toca ``pet_records`` ni migra historiales existentes. Las operaciones usan la cola
``hcvet_operaciones`` (``entidad = 'registro'``).

Revision ID: c5e8a1d4f7b3
Revises: b7d4f2a9c6e1
Create Date: 2026-11-28
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c5e8a1d4f7b3"
down_revision: Union[str, None] = "b7d4f2a9c6e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "hcvet_registros",
        sa.Column("record_id", sa.Uuid(), sa.ForeignKey("pet_records.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("pet_id", sa.Uuid(), sa.ForeignKey("pets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("entidad", sa.String(10), nullable=False),
        sa.Column("hcvet_id", sa.Integer(), nullable=True),
        sa.Column("estado", sa.String(20), nullable=False),
        sa.Column("motivo", sa.String(40), nullable=True),
        sa.Column("corrige_record_id", sa.Uuid(), nullable=True),
        sa.Column("creado_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actualizado_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sincronizado_en", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_hcvet_registros_pet_id", "hcvet_registros", ["pet_id"])


def downgrade() -> None:
    op.drop_index("ix_hcvet_registros_pet_id", table_name="hcvet_registros")
    op.drop_table("hcvet_registros")
