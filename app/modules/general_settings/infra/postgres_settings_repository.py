from __future__ import annotations

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.general_settings.infra.models import GeneralSettingChangeModel, GeneralSettingModel, utcnow


class PostgresSettingsRepository:
    def __init__(self, *, session: AsyncSession) -> None:
        self._session = session

    async def get_all(self) -> dict[str, Any]:
        rows = (await self._session.execute(select(GeneralSettingModel))).scalars().all()
        return {r.key: r.value for r in rows}

    async def last_update(self) -> tuple[Optional[datetime], Optional[UUID]]:
        stmt = select(GeneralSettingModel.updated_at, GeneralSettingModel.updated_by).order_by(
            GeneralSettingModel.updated_at.desc()
        ).limit(1)
        row = (await self._session.execute(stmt)).first()
        return (row.updated_at, row.updated_by) if row else (None, None)

    async def get(self, key: str) -> Any:
        stmt = select(GeneralSettingModel.value).where(GeneralSettingModel.key == key)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def changes(self, *, keys: Optional[list[str]] = None, limit: int = 50) -> list[GeneralSettingChangeModel]:
        """Últimos cambios auditados (feature 0029), del más reciente al más antiguo."""
        stmt = select(GeneralSettingChangeModel).order_by(GeneralSettingChangeModel.id.desc()).limit(limit)
        if keys:
            stmt = stmt.where(GeneralSettingChangeModel.key.in_(keys))
        return list((await self._session.execute(stmt)).scalars().all())

    async def save(self, values: dict[str, Any], *, updated_by: UUID) -> None:
        """Guarda o reemplaza cada clave; `None` borra la fila (vuelve al valor por defecto).

        Cada clave cuyo valor guardado cambia deja un registro en `general_settings_changes`, en la misma transacción.
        """
        now = utcnow()
        for key, value in values.items():
            model = await self._session.get(GeneralSettingModel, key)
            old = model.value if model is not None else None
            if old != value:
                self._session.add(GeneralSettingChangeModel(
                    key=key, old_value=old, new_value=value, changed_by=updated_by, changed_at=now,
                ))
            if value is None:
                if model is not None:
                    await self._session.delete(model)
                continue
            if model is None:
                self._session.add(GeneralSettingModel(key=key, value=value, updated_by=updated_by, updated_at=now))
            else:
                model.value = value
                model.updated_by = updated_by
                model.updated_at = now
        await self._session.commit()
