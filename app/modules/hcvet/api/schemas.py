from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field


class DecisionIn(BaseModel):
    tipo: str = Field(max_length=40)
    # Sin valor por defecto: cada consentimiento se decide explícitamente (REQUIREMENTS §6).
    concedido: bool
    # Versión del texto que el cliente leyó; si ya no es la vigente → 409 CONSENT_TEXT_OUTDATED.
    version_texto: str = Field(max_length=50)


class DecisionesIn(BaseModel):
    canal: Literal["web", "app"]
    decisiones: list[DecisionIn] = Field(min_length=1, max_length=5)


class DecisionOut(BaseModel):
    concedido: bool
    version_texto: str
    registrado_en: datetime


class ConsentimientoOut(BaseModel):
    tipo: str
    titulo: str
    texto: str
    version_texto: str
    decision: Optional[DecisionOut]


class IntegracionOut(BaseModel):
    # sin_autorizar | pendiente | bloqueado | sincronizando | vinculado | fallido | conflicto | revocado
    estado: str
    motivo: Optional[str]
    faltan: list[str]
    vinculado_en: Optional[datetime]
    # Solo con estado "vinculado": "completo" o "basico" (HCVet D-105).
    acceso: Optional[str] = None


class EstadoHcvetOut(BaseModel):
    integracion: IntegracionOut
    operaciones_pendientes: int
    textos_aprobados: bool
    consentimientos: list[ConsentimientoOut]


# --- Mascotas (feature 0030) ---


class VinculoMascotaOut(BaseModel):
    # pendiente | sincronizado | fallido | conflicto | desvinculada
    estado: str
    # p. ej. HCVET_NO_DISPONIBLE, POSIBLE_DUPLICADO, CAMBIOS_EN_HCVET, MASCOTA_DESVINCULADA
    motivo: Optional[str]
    # Identificador único de la mascota en HCVet (REQUIREMENTS §8.1). El id de Paku no cambia.
    hcvet_mascota_id: Optional[int]
    origen: str  # paku (Paku la registró) | hcvet (ya existía y se incorporó o vinculó)
    # HCVet la asoció de forma provisional (acceso básico, HCVet D-107).
    provisional: Optional[bool]
    sincronizado_en: Optional[datetime]
    operaciones_pendientes: int
    # Campos generales que difieren en HCVet (cambios de otras plataformas o del dueño): se muestran, no se pisan.
    diferencias: list[str]


class MascotaHcvetOut(BaseModel):
    pet_id: UUID
    nombre: str
    especie: str
    hcvet: Optional[VinculoMascotaOut]
    puede_registrar: bool


class MascotaEnHcvetOut(BaseModel):
    hcvet_mascota_id: int
    nombre: str
    especie: str
    raza: Optional[str]
    sexo: Optional[str]
    fecha_nacimiento: Optional[str]
    procedencia: Optional[str]
    asociacion_provisional: bool
    pet_id: Optional[UUID]  # mascota de Paku vinculada, si la hay
    incorporable: bool


class MascotasEnHcvetOut(BaseModel):
    consultado: bool
    # Por qué no se consultó: INTEGRACION_INACTIVA, HCVET_NOT_LINKED, ACCESO_BASICO, HCVET_NO_DISPONIBLE
    motivo: Optional[str]
    mascotas: list[MascotaEnHcvetOut]


class MascotasHcvetOut(BaseModel):
    integracion_autorizada: bool
    mascotas: list[MascotaHcvetOut]
    hcvet: MascotasEnHcvetOut


class IncorporarMascotaIn(BaseModel):
    hcvet_mascota_id: int = Field(gt=0)


class OperacionOut(BaseModel):
    id: UUID
    user_id: UUID
    entidad: str
    tipo: str
    estado: str
    motivo: Optional[str]
    ultimo_error: Optional[str]
    intentos: int
    reintentable: bool
    id_externo: Optional[str]
    proximo_intento_en: Optional[datetime]
    creado_en: datetime
    actualizado_en: datetime
    sincronizado_en: Optional[datetime]

    model_config = {"from_attributes": True}
