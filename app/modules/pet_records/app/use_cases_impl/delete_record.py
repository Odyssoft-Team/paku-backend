from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException, status

from app.modules.pet_records.domain.record import PetRecord
from app.modules.pet_records.infra.postgres_pet_records_repository import PostgresPetRecordsRepository
from app.modules.pets.domain.pet import PetRepository


async def registro_modificable(
    records_repo: PostgresPetRecordsRepository, pets_repo: PetRepository, *, pet_id: UUID, record_id: UUID,
    user_id: UUID, role: str,
) -> PetRecord:
    """Registro que el usuario puede anular o corregir (feature 0031, REQUIREMENTS §9.6).

    - Admin: cualquier registro de Paku.
    - Dueño de la mascota: solo los que registró él (no los del groomer ni los del admin). Antes podía eliminar
      cualquiera de su mascota.
    - Groomer y otros: no.
    Los registros de otros establecimientos (traídos de HCVet) no son de Paku: no se pueden anular ni corregir aquí.
    """
    pet = await pets_repo.get_by_id(pet_id)
    if not pet:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pet not found")

    if role != "admin" and pet.owner_id != user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")

    record = await records_repo.get_by_id(record_id)
    if not record or record.pet_id != pet_id or record.deleted_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Record not found")

    if role != "admin" and record.recorded_by_user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "RECORD_NOT_OWN", "message": "Solo puedes anular o corregir los registros que hiciste tú."},
        )
    return record


@dataclass
class DeleteRecord:
    records_repo: PostgresPetRecordsRepository
    pets_repo: PetRepository

    async def execute(
        self,
        *,
        pet_id: UUID,
        record_id: UUID,
        user_id: UUID,
        role: str,
    ) -> PetRecord:
        """Anulación: el registro queda con ``deleted_at`` (no se borra) y, si se compartió, se anula en HCVet.
        No cambia el peso operativo ni cobros ya calculados (§10)."""
        record = await registro_modificable(self.records_repo, self.pets_repo, pet_id=pet_id, record_id=record_id,
                                            user_id=user_id, role=role)
        deleted = await self.records_repo.soft_delete(record_id, datetime.now(timezone.utc))
        return deleted or record
