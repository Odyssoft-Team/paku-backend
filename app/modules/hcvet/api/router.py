"""Integración con HCVet (feature 0028): consentimientos del cliente, estado del vínculo y cola de operaciones.

Estas rutas no llaman a HCVet: guardan en Paku y encolan. Responden igual con HCVet caído.
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, get_current_user, require_roles
from app.core.db import get_async_session
from app.core.settings import settings
from app.modules.hcvet.api.schemas import (
    DecisionesIn,
    EstadoHcvetOut,
    IncorporarMascotaIn,
    MascotaHcvetOut,
    MascotasHcvetOut,
    OperacionOut,
)
from app.modules.hcvet.app.mascotas import ErrorMascotas, ServicioMascotasHcvet
from app.modules.hcvet.app.servicio import ProcesadorHcvet, ServicioIntegracionHcvet, UsuarioNoEncontrado
from app.modules.hcvet.domain import sincronizacion as s
from app.modules.hcvet.domain.consentimientos import Decision, DecisionInvalida, VersionDeTextoDesactualizada
from app.modules.hcvet.infra.cliente import cliente_desde_settings
from app.modules.hcvet.infra.repositorio import PostgresRepositorioHcvet, RepositorioHcvet

router = APIRouter(tags=["hcvet"])
admin_router = APIRouter(tags=["hcvet-admin"])
admin_only = require_roles("admin")


def obtener_repositorio_hcvet(session: AsyncSession = Depends(get_async_session)) -> RepositorioHcvet:
    return PostgresRepositorioHcvet(session)


def _servicio(repo: RepositorioHcvet) -> ServicioIntegracionHcvet:
    return ServicioIntegracionHcvet(repo, activa=settings.HCVET_INTEGRACION_ACTIVA)


def _solo_clientes(current: CurrentUser) -> None:
    if current.role != "user":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "HCVET_ONLY_CLIENTS", "message": "La integración con HCVet es para clientes."},
        )


def _ip(request: Request) -> Optional[str]:
    reenviada = request.headers.get("X-Forwarded-For")
    if reenviada:
        return reenviada.split(",")[0].strip()
    return request.client.host if request.client else None


@router.get("/users/me/hcvet", response_model=EstadoHcvetOut)
async def estado_hcvet(
    current: CurrentUser = Depends(get_current_user),
    repo: RepositorioHcvet = Depends(obtener_repositorio_hcvet),
) -> dict:
    """Consentimientos (con el texto vigente y la última decisión) y estado del vínculo con HCVet.

    ``vinculado`` solo cuando HCVet lo confirmó, con ``acceso`` ``completo`` o ``basico`` (vinculado a un propietario
    que ya existía: sin acceso a sus mascotas e historiales previos hasta que el dueño lo amplíe, con su sesión en
    HCVet o por medio de otra plataforma que ya tenga su autorización; nunca Paku a sí mismo, HCVet D-106).
    """
    _solo_clientes(current)
    return await _servicio(repo).estado(current.id)


@router.put("/users/me/hcvet/consentimientos", response_model=EstadoHcvetOut)
async def decidir_consentimientos(
    payload: DecisionesIn,
    request: Request,
    current: CurrentUser = Depends(get_current_user),
    repo: RepositorioHcvet = Depends(obtener_repositorio_hcvet),
) -> dict:
    """Registra decisiones explícitas (concede o rechaza) con evidencia. Rechazar no limita los servicios de Paku."""
    _solo_clientes(current)
    try:
        return await _servicio(repo).decidir(
            current.id,
            [Decision(d.tipo, d.concedido, d.version_texto) for d in payload.decisiones],
            canal=payload.canal,
            ip=_ip(request),
            user_agent=request.headers.get("User-Agent"),
        )
    except VersionDeTextoDesactualizada as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail={"code": "CONSENT_TEXT_OUTDATED", "message": str(error)}) from error
    except DecisionInvalida as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail={"code": "CONSENT_INVALID", "message": str(error)}) from error
    except UsuarioNoEncontrado as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found") from error


# --- Mascotas (feature 0030, REQUIREMENTS §8) ---


def _mascotas(repo: RepositorioHcvet) -> ServicioMascotasHcvet:
    return ServicioMascotasHcvet(repo, activa=settings.HCVET_INTEGRACION_ACTIVA, cliente=cliente_desde_settings())


async def _accion_mascotas(current: CurrentUser, accion) -> dict:
    _solo_clientes(current)
    try:
        return await accion
    except ErrorMascotas as error:
        raise HTTPException(status_code=error.status, detail={"code": error.code, "message": error.message}) from error


@router.get("/users/me/hcvet/mascotas", response_model=MascotasHcvetOut)
async def mascotas_hcvet(
    current: CurrentUser = Depends(get_current_user),
    repo: RepositorioHcvet = Depends(obtener_repositorio_hcvet),
) -> dict:
    """Mascotas de Paku con su estado en HCVet y, con acceso completo, las que el cliente tiene en HCVet (cuáles ya
    están en Paku y cuáles puede incorporar). Si HCVet no responde, se muestra lo de Paku igual."""
    return await _accion_mascotas(current, _mascotas(repo).listar(current.id))


@router.post("/users/me/hcvet/mascotas/{pet_id}/registro", response_model=MascotaHcvetOut)
async def registrar_mascota_hcvet(
    pet_id: UUID,
    current: CurrentUser = Depends(get_current_user),
    repo: RepositorioHcvet = Depends(obtener_repositorio_hcvet),
) -> dict:
    """Registra en HCVet una mascota que ya estaba en Paku, o reintenta un registro fallido con la misma clave."""
    return await _accion_mascotas(current, _mascotas(repo).registrar(current.id, pet_id))


@router.delete("/users/me/hcvet/mascotas/{pet_id}/vinculo", response_model=MascotaHcvetOut)
async def desvincular_mascota_hcvet(
    pet_id: UUID,
    current: CurrentUser = Depends(get_current_user),
    repo: RepositorioHcvet = Depends(obtener_repositorio_hcvet),
) -> dict:
    """Desvincula la mascota de HCVet en Paku. En HCVet no se borra nada: su identidad e historia se conservan."""
    return await _accion_mascotas(current, _mascotas(repo).desvincular(current.id, pet_id))


@router.post("/users/me/hcvet/mascotas/incorporar", response_model=MascotaHcvetOut,
             status_code=status.HTTP_201_CREATED)
async def incorporar_mascota_hcvet(
    payload: IncorporarMascotaIn,
    current: CurrentUser = Depends(get_current_user),
    repo: RepositorioHcvet = Depends(obtener_repositorio_hcvet),
) -> dict:
    """Crea en Paku una mascota que ya existía en HCVet, con su mismo identificador (no la crea otra vez en HCVet).
    Después el cliente completa los datos de grooming en la ficha de Paku."""
    return await _accion_mascotas(current, _mascotas(repo).incorporar(current.id, payload.hcvet_mascota_id))


@router.post("/users/me/hcvet/mascotas/{pet_id}/vinculo", response_model=MascotaHcvetOut)
async def vincular_mascota_hcvet(
    pet_id: UUID,
    payload: IncorporarMascotaIn,
    current: CurrentUser = Depends(get_current_user),
    repo: RepositorioHcvet = Depends(obtener_repositorio_hcvet),
) -> dict:
    """Resolución de un posible duplicado: el cliente indica que su mascota de Paku es esa ficha de HCVet."""
    return await _accion_mascotas(current, _mascotas(repo).vincular_existente(current.id, pet_id,
                                                                              payload.hcvet_mascota_id))


@admin_router.get("/hcvet/operaciones", response_model=list[OperacionOut])
async def listar_operaciones(
    estado: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    _: CurrentUser = Depends(admin_only),
    repo: RepositorioHcvet = Depends(obtener_repositorio_hcvet),
) -> list:
    """Cola de sincronización con HCVet (sin datos personales: solo ids, estados y errores saneados)."""
    if estado is not None and estado not in s.ESTADOS_OPERACION:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Estado desconocido.")
    return await repo.listar_operaciones(estado, limit)


@admin_router.post("/hcvet/operaciones/{op_id}/reintentar", response_model=OperacionOut)
async def reintentar_operacion(
    op_id: UUID,
    _: CurrentUser = Depends(admin_only),
    repo: RepositorioHcvet = Depends(obtener_repositorio_hcvet),
):
    """Vuelve a encolar una operación fallida, en conflicto o bloqueada (p. ej., tras corregir la API Key)."""
    op = await ProcesadorHcvet(repo, cliente_desde_settings(), activa=settings.HCVET_INTEGRACION_ACTIVA).reintentar(op_id)
    if op is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Operación no encontrada.")
    return op
