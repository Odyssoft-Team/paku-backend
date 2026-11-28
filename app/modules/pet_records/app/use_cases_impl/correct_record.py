"""Corrección de un registro de Pet-records (feature 0031, REQUIREMENTS §9.6).

Se corrige creando un registro nuevo y anulando el anterior (sin borrar), como en HCVet (feature 0003 de HCVet). Mismo
tipo; quién puede, igual que al anular (``registro_modificable``).

El peso no se corrige por aquí (§10): corregir un ``weight_record`` cambiaría el peso operativo y podría recalcular un
cobro. Para el peso se registra uno nuevo (con sus reglas comerciales de siempre) o se anula el equivocado.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional
from uuid import UUID

from fastapi import HTTPException, status

from app.modules.pet_records.app.use_cases_impl.delete_record import registro_modificable
from app.modules.pet_records.domain.record import PetRecord, RecordRole, RecordType, validate_record_data
from app.modules.pet_records.infra.postgres_pet_records_repository import PostgresPetRecordsRepository
from app.modules.pets.domain.pet import PetRepository


@dataclass
class CorrectRecord:
    records_repo: PostgresPetRecordsRepository
    pets_repo: PetRepository

    async def execute(
        self,
        *,
        pet_id: UUID,
        record_id: UUID,
        user_id: UUID,
        role: str,
        type: RecordType,
        occurred_at: datetime,
        data: dict,
        title: Optional[str] = None,
        attachment_ids: Optional[List[UUID]] = None,
    ) -> tuple[PetRecord, PetRecord]:
        anterior = await registro_modificable(self.records_repo, self.pets_repo, pet_id=pet_id, record_id=record_id,
                                              user_id=user_id, role=role)
        if anterior.type == RecordType.weight_record:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "RECORD_WEIGHT_NOT_CORRECTABLE",
                        "message": "El peso no se corrige: registra un peso nuevo o anula el equivocado."},
            )
        if type != anterior.type:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={"code": "RECORD_TYPE_CHANGE", "message": "La corrección no cambia el tipo de registro."},
            )
        missing = validate_record_data(type, data)
        if missing:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid record data. Missing or invalid fields: {', '.join(missing)}",
            )
        rol = RecordRole.admin if role == "admin" else RecordRole.owner
        try:
            nuevo = PetRecord.new(pet_id=pet_id, type=type, occurred_at=occurred_at, data=data, recorded_by_role=rol,
                                  recorded_by_user_id=user_id, title=title, attachment_ids=attachment_ids)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
        guardado = await self.records_repo.create(nuevo)
        anulado = await self.records_repo.soft_delete(record_id, datetime.now(timezone.utc))
        return anulado or anterior, guardado
