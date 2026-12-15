from __future__ import annotations

from datetime import date as date_type
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID, uuid4

from sqlalchemy import Date, DateTime, ForeignKey, Integer, JSON, Numeric, String, Text
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class OrderModel(Base):
    __tablename__ = "orders"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), index=True, nullable=False)

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="created")

    items_snapshot: Mapped[Any] = mapped_column(JSON, nullable=False)
    total_snapshot: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="PEN")
    delivery_address_snapshot: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)

    # Asignación desnormalizada para queries rápidas (ej: órdenes del groomer X)
    # El detalle completo vive en order_assignments
    groomer_id: Mapped[Optional[UUID]] = mapped_column(Uuid(as_uuid=True), index=True, nullable=True)
    scheduled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # Reserva de cupo de la orden (se conserva aunque se libere, como historial)
    hold_id: Mapped[Optional[UUID]] = mapped_column(Uuid(as_uuid=True), nullable=True)
    # Día de la reserva vigente; null si el cupo se liberó (cancelada / parada saltada)
    reserved_date: Mapped[Optional[date_type]] = mapped_column(Date, nullable=True)

    # Orden que originó esta (solo presente en "órdenes de ajuste" por recálculo de precio)
    parent_order_id: Mapped[Optional[UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("orders.id", ondelete="CASCADE"), nullable=True
    )

    # Pago: se actualiza al llamar POST /orders/{id}/pay (u orquestado por el cronjob de
    # reconciliación cuando queda en "verifying")
    # payment_status: pending → verifying → paid | failed
    # culqi_charge_id: chr_(test|live)_XXXXXXXXXXXXXXXX — presente solo cuando paid vía Culqi
    # payment_method: card | yape | cash — cash se confirma directo por el groomer, sin Culqi
    payment_status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    culqi_charge_id: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    payment_method: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    # Comercio de Culqi con el que se intentó/cobró: "web" | "app" (null = web, órdenes anteriores).
    # Lo usa la reconciliación para consultar el culqi-python correcto; las devoluciones se hacen
    # desde el panel de Culqi de ese comercio.
    payment_channel: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)

    # Proceso del servicio (pedido 3): paso actual, bitácora de pasos y addons realizados.
    service_step: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    service_steps_log: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)  # [{step, started_at}]
    addons_done: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)        # [{addon_id, done_at}]

    # Parada saltada (pedido 4)
    skip_reason: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    skip_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    skipped_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # Peso real registrado en el servicio y cobro extra por diferencia (feature 0003-saldo-por-peso)
    measured_weight_kg: Mapped[Optional[Decimal]] = mapped_column(Numeric(6, 2), nullable=True)
    measured_weight_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    extra_charge: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)
    adjustment_order_id: Mapped[Optional[UUID]] = mapped_column(Uuid(as_uuid=True), nullable=True)

    # Revisión previa del admin (feature 0008, p. ej. manto muy apelmazado)
    review_status: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, index=True)
    review_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # Tiempos de atención (C-32)
    departed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # Campaña aplicada (feature 0013): total_snapshot ya es el neto (subtotal − descuento)
    discount_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)
    campaign_id: Mapped[Optional[UUID]] = mapped_column(Uuid(as_uuid=True), nullable=True)
    # Cobro registrado a mano por un admin (C-63)
    payment_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    payment_registered_by: Mapped[Optional[UUID]] = mapped_column(Uuid(as_uuid=True), nullable=True)
    payment_registered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class OrderPhotoModel(Base):
    """Fotos del servicio tomadas por el groomer (pedido 6): inicial, final o incidencia."""
    __tablename__ = "order_photos"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("orders.id", ondelete="CASCADE"), index=True, nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # initial | final | incident
    object_name: Mapped[str] = mapped_column(String(300), nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    uploaded_by: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class OrderDelayReportModel(Base):
    """Aviso de demora del groomer (pedido 5)."""
    __tablename__ = "order_delay_reports"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("orders.id", ondelete="CASCADE"), index=True, nullable=False
    )
    groomer_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    delay_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class OrderAssignmentModel(Base):
    """
    Registro de asignación de un groomer a una orden por parte del administrador.
    Cada reasignación genera un nuevo registro (historial completo).
    """
    __tablename__ = "order_assignments"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("orders.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    groomer_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), index=True, nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    assigned_by: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class OrderPetModel(Base):
    """
    Tabla puente: qué mascota(s) cubre una orden. Se puebla al crear la orden a partir
    del carrito, extrayendo los pet_id de items_snapshot[].meta.pet_id (una orden puede
    incluir servicios para más de una mascota). Existe para poder consultar directo
    "¿qué orden(es) tiene esta mascota?" sin parsear el JSON de items_snapshot.
    """
    __tablename__ = "order_pets"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("orders.id", ondelete="CASCADE"), index=True, nullable=False
    )
    pet_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), index=True, nullable=False)


async def ensure_orders_schema(engine: AsyncEngine) -> None:
    # DDL gestionado por Alembic. No crear tablas aquí.
    pass
