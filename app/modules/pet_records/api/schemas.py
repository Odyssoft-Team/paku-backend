from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.modules.pet_records.domain.record import RecordRole, RecordType


class AttachmentOut(BaseModel):
    """Preparado para futura integración con módulo media."""
    id: UUID
    url: str
    mime_type: str


class PetRecordCreateIn(BaseModel):
    type: RecordType
    occurred_at: datetime
    data: dict
    title: Optional[str] = None
    attachment_ids: list[UUID] = Field(default_factory=list)


class PetRecordOut(BaseModel):
    id: UUID
    pet_id: UUID
    type: RecordType
    title: str
    occurred_at: datetime
    created_at: datetime
    updated_at: datetime
    recorded_by_user_id: Optional[UUID]
    recorded_by_role: RecordRole
    recorded_by_name: Optional[str] = None  # resuelto por el backend, no viene de la BD de records
    data: dict
    attachment_ids: list[UUID]
    deleted_at: Optional[datetime] = None
    # Feature 0031 (historial consolidado con HCVet). Campos nuevos, opcionales:
    # "paku" (registrado en Paku) | "hcvet" (de otro establecimiento o del dueño, traído de HCVet; solo lectura).
    source: str = "paku"
    # Establecimiento o plataforma de origen (solo en los de HCVet).
    origin_name: Optional[str] = None
    # Autor declarado: propietario | groomer | veterinario | administrativo | automatizado (solo en los de HCVet).
    author_type: Optional[str] = None
    professional: Optional[str] = None
    # Solo en los de Paku: estado del envío a HCVet (pendiente | sincronizado | fallido | conflicto | anulado |
    # corregido | cancelado); null si no se comparte con HCVet.
    hcvet_status: Optional[str] = None
    hcvet_id: Optional[int] = None


class PriceCheckOut(BaseModel):
    """
    Presente solo si se detectó una diferencia de precio al registrar un weight_record
    (admin/groomer, con una orden pagada de esta mascota en curso). El front debe mostrar
    esto y ofrecer confirmar la generación del cobro de la diferencia
    (POST /orders/{order_id}/create-adjustment).
    """
    order_id: UUID
    old_price: float
    new_price: float
    difference: float


class PetRecordCreateOut(BaseModel):
    record: PetRecordOut
    price_check: Optional[PriceCheckOut] = None
