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


def _historial(session: AsyncSession):
    from app.core.settings import settings
    from app.modules.hcvet.app.historial import ServicioHistorialHcvet
    from app.modules.hcvet.infra.repositorio import PostgresRepositorioHcvet

    return ServicioHistorialHcvet(PostgresRepositorioHcvet(session), activa=settings.HCVET_INTEGRACION_ACTIVA)


async def _seguro_historial(session: AsyncSession, accion: str, *args) -> None:
    try:
        await getattr(_historial(session), accion)(*args)
    except Exception:  # noqa: BLE001 — la integración no puede romper Pet-records ni los cobros
        logger.exception("HCVet: no se pudo encolar %s del registro %s", accion, args[0])
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001
            pass


# --- Pet-records (feature 0031) ---


async def registro_creado(session: AsyncSession, record_id: UUID) -> None:
    await _seguro_historial(session, "al_registrar", record_id)


async def registro_eliminado(session: AsyncSession, record_id: UUID) -> None:
    await _seguro_historial(session, "al_anular", record_id)


async def registro_corregido(session: AsyncSession, record_id: UUID, nuevo_record_id: UUID) -> None:
    await _seguro_historial(session, "al_corregir", record_id, nuevo_record_id)


async def historial_externo(session: AsyncSession, pet_id: UUID) -> tuple[list[dict], str]:
    """Registros de HCVet para el historial consolidado. Ante cualquier falla: vacío y ``no_disponible``."""
    try:
        from app.modules.hcvet.infra.cliente import cliente_desde_settings

        servicio = _historial(session)
        servicio.cliente = cliente_desde_settings()
        return await servicio.externos(pet_id)
    except Exception:  # noqa: BLE001
        logger.exception("HCVet: no se pudo consultar el historial de la mascota %s", pet_id)
        return [], "no_disponible"


async def estados_en_hcvet(session: AsyncSession, record_ids: list[UUID]) -> dict[UUID, str]:
    try:
        return await _historial(session).estados_locales(record_ids)
    except Exception:  # noqa: BLE001
        logger.exception("HCVet: no se pudo leer el estado de sincronización de los registros")
        return {}


# --- Mascotas (feature 0030) ---


async def mascota_creada(session: AsyncSession, user_id: UUID, pet_id: UUID) -> None:
    await _seguro(session, "al_crear", user_id, pet_id)


async def mascota_actualizada(session: AsyncSession, user_id: UUID, pet_id: UUID) -> None:
    await _seguro(session, "al_actualizar", user_id, pet_id)


async def mascota_eliminada(session: AsyncSession, user_id: UUID, pet_id: UUID) -> None:
    await _seguro(session, "al_eliminar", user_id, pet_id)
