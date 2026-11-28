from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional
from uuid import UUID

from fastapi import HTTPException, status

from app.modules.pet_records.domain.record import PetRecord, RecordRole, RecordType
from app.modules.pet_records.infra.postgres_pet_records_repository import PostgresPetRecordsRepository
from app.modules.pets.domain.pet import PetRepository
from app.modules.orders.infra.postgres_order_repository import PostgresOrderRepository


@dataclass
class ListRecords:
    records_repo: PostgresPetRecordsRepository
    pets_repo: PetRepository
    orders_repo: PostgresOrderRepository

    async def execute(
        self,
        *,
        pet_id: UUID,
        user_id: UUID,
        role: str,
        type: Optional[RecordType] = None,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        recorded_by_role: Optional[RecordRole] = None,
        limit: int = 20,
        offset: int = 0,
        max_limit: int = 100,
    ) -> List[PetRecord]:
        pet = await self.pets_repo.get_by_id(pet_id, include_deleted=(role == "admin"))
        if not pet:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pet not found")

        is_owner = pet.owner_id == user_id
        if role == "admin" or is_owner:
            pass
        elif role == "groomer":
            assigned = await self.orders_repo.is_groomer_assigned_to_pet(groomer_id=user_id, pet_id=pet_id)
            if not assigned:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")
        else:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized")

        # max_limit > 100 solo lo usa el historial consolidado para mezclar con HCVet (feature 0031).
        limit = max(1, min(limit, max_limit))
        offset = max(0, offset)

        return await self.records_repo.list_by_pet(
            pet_id=pet_id,
            type=type,
            date_from=date_from,
            date_to=date_to,
            role=recorded_by_role,
            limit=limit,
            offset=offset,
        )
