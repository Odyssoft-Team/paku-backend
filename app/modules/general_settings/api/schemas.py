from __future__ import annotations

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field


class SettingOptionOut(BaseModel):
    value: str
    label: str


class SettingFieldOut(BaseModel):
    key: str
    label: str
    type: str = Field(description="text | ruc | email | phone | time | percent | int | choice | readonly")
    value: Any = None
    default: Any = None
    editable: bool
    help: Optional[str] = None
    min: Optional[float] = None
    max: Optional[float] = None
    options: Optional[list[SettingOptionOut]] = Field(default=None, description="Solo en `choice`")


class SettingSectionOut(BaseModel):
    code: str
    title: str
    fields: list[SettingFieldOut]


class GeneralSettingsOut(BaseModel):
    values: dict[str, Any] = Field(description="Valor efectivo de cada parámetro (clave → valor)")
    sections: list[SettingSectionOut]
    updated_at: Optional[datetime] = None
    updated_by: Optional[UUID] = None


class SettingChangeOut(BaseModel):
    """Un cambio auditado (feature 0029). Valores nulos = valor por defecto."""
    id: int
    key: str
    old_value: Any = None
    new_value: Any = None
    changed_by: Optional[UUID] = None
    changed_at: datetime


class IntegrationsStatusOut(BaseModel):
    """Estado de conexión (feature 0029): host, si hay clave y el resultado de la prueba; nunca credenciales."""
    hcvet: dict[str, Any]
    datosperu: dict[str, Any]


class GeneralSettingsUpdateIn(BaseModel):
    values: dict[str, Any] = Field(description="Solo las claves a cambiar; null vuelve al valor por defecto")
