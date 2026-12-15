"""cobros por canal (web / app): orders.payment_channel

Culqi afilia la web y la app como comercios distintos, con llaves propias. La orden guarda con qué
comercio se intentó cobrar para que la reconciliación consulte el culqi-python correcto y para saber
en qué panel de Culqi hacer una devolución. Null = web (órdenes anteriores a este cambio).

Las tarjetas y los Customers ya se separan por `provider` ("culqi" = web, "culqi_app" = app), sin
cambios de esquema.

Revision ID: a1c7e3b9d5f2
Revises: c5e8a1d4f7b3
Create Date: 2026-12-15
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a1c7e3b9d5f2"
down_revision: Union[str, None] = "c5e8a1d4f7b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("payment_channel", sa.String(10), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "payment_channel")
