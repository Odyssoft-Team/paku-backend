"""hcvet_mascotas: vínculo de cada mascota de Paku con su ficha en HCVet (feature 0030, bloque D)

Solo crea una tabla nueva; no toca ``pets`` (los ids de Paku se conservan) ni datos existentes. Las operaciones de
mascotas usan la cola existente ``hcvet_operaciones`` (``entidad = 'mascota'``).

Revision ID: b7d4f2a9c6e1
Revises: a3c9e7f1b5d2
Create Date: 2026-11-28
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b7d4f2a9c6e1"
down_revision: Union[str, None] = "a3c9e7f1b5d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "hcvet_mascotas",
        sa.Column("pet_id", sa.Uuid(), sa.ForeignKey("pets.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("hcvet_mascota_id", sa.Integer(), nullable=True),
        sa.Column("origen", sa.String(10), nullable=False),
        sa.Column("estado", sa.String(20), nullable=False),
        sa.Column("motivo", sa.String(40), nullable=True),
        sa.Column("provisional", sa.Boolean(), nullable=True),
        sa.Column("creado_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actualizado_en", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sincronizado_en", sa.DateTime(timezone=True), nullable=True),
        sa.Column("desvinculado_en", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_hcvet_mascotas_user_id", "hcvet_mascotas", ["user_id"])
    # Una ficha de HCVet se vincula a una sola mascota activa de cada cliente.
    op.create_index(
        "uq_hcvet_mascotas_usuario_ficha", "hcvet_mascotas", ["user_id", "hcvet_mascota_id"], unique=True,
        postgresql_where=sa.text("hcvet_mascota_id IS NOT NULL AND estado <> 'desvinculada'"),
    )


def downgrade() -> None:
    op.drop_index("uq_hcvet_mascotas_usuario_ficha", table_name="hcvet_mascotas")
    op.drop_index("ix_hcvet_mascotas_user_id", table_name="hcvet_mascotas")
    op.drop_table("hcvet_mascotas")
