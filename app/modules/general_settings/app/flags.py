"""Refresco de los interruptores en memoria (``app.core.flags``) desde ``general_settings`` (feature 0029)."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select

from app.core import flags

log = logging.getLogger(__name__)


def aplicar(valores: dict[str, Any]) -> None:
    """Carga en memoria los interruptores a partir de valores efectivos (tras guardar, sin otra consulta)."""
    flags.cargar({clave: valores.get(clave) for clave in flags.INTERRUPTORES})


async def refrescar(*, forzar: bool = False) -> None:
    """Lee los interruptores de la base si la copia en memoria venció. Si falla, conserva los valores que había."""
    if not forzar and not flags.vencido():
        return
    from app.core.db import AsyncSessionLocal
    from app.modules.general_settings.infra.models import GeneralSettingModel

    try:
        async with AsyncSessionLocal() as session:
            filas = (await session.execute(
                select(GeneralSettingModel.key, GeneralSettingModel.value)
                .where(GeneralSettingModel.key.in_(list(flags.INTERRUPTORES)))
            )).all()
    except Exception:  # noqa: BLE001 — la configuración no debe tumbar la petición
        log.exception("No se pudieron leer los interruptores; se conservan los valores en memoria")
        return
    flags.cargar({f.key: f.value for f in filas})
