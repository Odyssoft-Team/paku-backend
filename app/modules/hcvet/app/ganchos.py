"""Ganchos que el módulo ``pets`` llama después de confirmar sus cambios (feature 0030).

Solo encolan operaciones (no llaman a HCVet) y **nunca** propagan un error: crear, editar o eliminar una mascota en Paku
funciona igual con la integración apagada, HCVet caído o una falla aquí (Paku sigue operando comercialmente, §11). Si
algo falla, el cliente puede registrar la mascota en HCVet después desde «Historial clínico».
"""

from __future__ import annotations

import logging
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


def _servicio(session: AsyncSession):
    from app.core.settings import settings
    from app.modules.hcvet.app.mascotas import ServicioMascotasHcvet
    from app.modules.hcvet.infra.repositorio import PostgresRepositorioHcvet

    return ServicioMascotasHcvet(PostgresRepositorioHcvet(session), activa=settings.HCVET_INTEGRACION_ACTIVA)


async def _seguro(session: AsyncSession, accion: str, user_id: UUID, pet_id: UUID) -> None:
    try:
        await getattr(_servicio(session), accion)(user_id, pet_id)
    except Exception:  # noqa: BLE001 — la integración no puede romper la operación comercial
        logger.exception("HCVet: no se pudo encolar %s de la mascota %s", accion, pet_id)
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001
            pass


async def mascota_creada(session: AsyncSession, user_id: UUID, pet_id: UUID) -> None:
    await _seguro(session, "al_crear", user_id, pet_id)


async def mascota_actualizada(session: AsyncSession, user_id: UUID, pet_id: UUID) -> None:
    await _seguro(session, "al_actualizar", user_id, pet_id)


async def mascota_eliminada(session: AsyncSession, user_id: UUID, pet_id: UUID) -> None:
    await _seguro(session, "al_eliminar", user_id, pet_id)
