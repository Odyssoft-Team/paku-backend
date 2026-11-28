"""Persistencia de la integración con HCVet (feature 0028)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Optional, Protocol
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.hcvet.domain import sincronizacion as s
from app.modules.hcvet.infra.models import (
    HcvetConsentimientoModel,
    HcvetMascotaModel,
    HcvetOperacionModel,
    HcvetRegistroModel,
    HcvetVinculoModel,
)


class RepositorioHcvet(Protocol):
    async def usuario(self, user_id: UUID) -> Any: ...
    async def distrito(self, user_id: UUID) -> Optional[str]: ...
    async def consentimientos(self, user_id: UUID) -> list[HcvetConsentimientoModel]: ...
    async def agregar_consentimiento(self, fila: HcvetConsentimientoModel) -> None: ...
    async def vinculo(self, user_id: UUID, *, bloquear: bool = False) -> Optional[HcvetVinculoModel]: ...
    async def guardar_vinculo(self, vinculo: HcvetVinculoModel) -> None: ...
    async def operaciones(self, user_id: UUID) -> list[HcvetOperacionModel]: ...
    async def agregar_operacion(self, op: HcvetOperacionModel) -> None: ...
    async def guardar_operacion(self, op: HcvetOperacionModel) -> None: ...
    async def operacion(self, op_id: UUID) -> Optional[HcvetOperacionModel]: ...
    async def tomar_vencidas(self, ahora: datetime, limite: int) -> list[HcvetOperacionModel]: ...
    async def listar_operaciones(self, estado: Optional[str], limite: int) -> list[HcvetOperacionModel]: ...
    async def confirmar(self) -> None: ...
    # Mascotas (feature 0030)
    async def mascota(self, pet_id: UUID) -> Any: ...
    async def mascotas_de(self, user_id: UUID) -> list[Any]: ...
    async def vinculo_mascota(self, pet_id: UUID, *, bloquear: bool = False) -> Optional[HcvetMascotaModel]: ...
    async def vinculos_mascotas(self, user_id: UUID) -> list[HcvetMascotaModel]: ...
    async def guardar_vinculo_mascota(self, fila: HcvetMascotaModel) -> None: ...
    async def crear_mascota(self, pet: Any) -> None: ...
    # Historial (feature 0031)
    async def registro_paku(self, record_id: UUID) -> Any: ...
    async def vinculo_registro(self, record_id: UUID) -> Optional[HcvetRegistroModel]: ...
    async def vinculos_registros(self, record_ids: list[UUID]) -> list[HcvetRegistroModel]: ...
    async def guardar_vinculo_registro(self, fila: HcvetRegistroModel) -> None: ...


def condicion_vencida(ahora: datetime):
    """Operaciones que toca procesar: pendientes, bloqueadas a revisar, fallas temporales vencidas y envíos colgados."""
    colgada = ahora - timedelta(minutes=s.COLGADA_MINUTOS)
    a_tiempo = or_(HcvetOperacionModel.proximo_intento_en.is_(None), HcvetOperacionModel.proximo_intento_en <= ahora)
    return or_(
        and_(HcvetOperacionModel.estado.in_((s.PENDIENTE, s.BLOQUEADO)), a_tiempo),
        and_(HcvetOperacionModel.estado == s.FALLIDO, HcvetOperacionModel.reintentable.is_(True), a_tiempo),
        and_(HcvetOperacionModel.estado == s.SINCRONIZANDO, HcvetOperacionModel.actualizado_en <= colgada),
    )


class PostgresRepositorioHcvet:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def usuario(self, user_id: UUID) -> Any:
        from app.modules.iam.infra.models import UserModel

        return await self.session.get(UserModel, user_id)

    async def distrito(self, user_id: UUID) -> Optional[str]:
        """Nombre del distrito de la dirección principal (o la más reciente); si no hay, el del perfil antiguo."""
        from app.modules.geo.infra.districts_data import get_district_by_id
        from app.modules.iam.infra.models import UserAddressModel, UserModel

        fila = (
            await self.session.execute(
                select(UserAddressModel.district_id)
                .where(UserAddressModel.user_id == user_id, UserAddressModel.deleted_at.is_(None))
                .order_by(UserAddressModel.is_default.desc(), UserAddressModel.updated_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if fila is None:
            usuario = await self.session.get(UserModel, user_id)
            fila = usuario.address_district_id if usuario else None
        distrito = get_district_by_id(fila) if fila else None
        return (distrito or {}).get("name")

    async def consentimientos(self, user_id: UUID) -> list[HcvetConsentimientoModel]:
        resultado = await self.session.execute(
            select(HcvetConsentimientoModel)
            .where(HcvetConsentimientoModel.user_id == user_id)
            .order_by(HcvetConsentimientoModel.registrado_en)
        )
        return list(resultado.scalars())

    async def agregar_consentimiento(self, fila: HcvetConsentimientoModel) -> None:
        self.session.add(fila)

    async def vinculo(self, user_id: UUID, *, bloquear: bool = False) -> Optional[HcvetVinculoModel]:
        consulta = select(HcvetVinculoModel).where(HcvetVinculoModel.user_id == user_id)
        if bloquear:
            consulta = consulta.with_for_update()
        return (await self.session.execute(consulta)).scalar_one_or_none()

    async def guardar_vinculo(self, vinculo: HcvetVinculoModel) -> None:
        self.session.add(vinculo)

    async def operaciones(self, user_id: UUID) -> list[HcvetOperacionModel]:
        resultado = await self.session.execute(
            select(HcvetOperacionModel)
            .where(HcvetOperacionModel.user_id == user_id)
            .order_by(HcvetOperacionModel.creado_en)
        )
        return list(resultado.scalars())

    async def agregar_operacion(self, op: HcvetOperacionModel) -> None:
        self.session.add(op)

    async def guardar_operacion(self, op: HcvetOperacionModel) -> None:
        self.session.add(op)

    async def operacion(self, op_id: UUID) -> Optional[HcvetOperacionModel]:
        return await self.session.get(HcvetOperacionModel, op_id)

    async def tomar_vencidas(self, ahora: datetime, limite: int) -> list[HcvetOperacionModel]:
        """``FOR UPDATE SKIP LOCKED``: dos instancias del backend no toman la misma operación."""
        resultado = await self.session.execute(
            select(HcvetOperacionModel)
            .where(condicion_vencida(ahora))
            .order_by(HcvetOperacionModel.creado_en)
            .limit(limite)
            .with_for_update(skip_locked=True)
        )
        return list(resultado.scalars())

    async def listar_operaciones(self, estado: Optional[str], limite: int) -> list[HcvetOperacionModel]:
        consulta = select(HcvetOperacionModel).order_by(HcvetOperacionModel.creado_en.desc()).limit(limite)
        if estado:
            consulta = consulta.where(HcvetOperacionModel.estado == estado)
        return list((await self.session.execute(consulta)).scalars())

    async def confirmar(self) -> None:
        await self.session.commit()

    # --- Mascotas (feature 0030) ---

    async def mascota(self, pet_id: UUID) -> Any:
        """La mascota de Paku (también eliminada: ``deleted_at`` lo indica)."""
        from app.modules.pets.infra.models import PetModel

        return await self.session.get(PetModel, pet_id)

    async def mascotas_de(self, user_id: UUID) -> list[Any]:
        from app.modules.pets.infra.models import PetModel

        resultado = await self.session.execute(
            select(PetModel).where(PetModel.owner_id == user_id, PetModel.deleted_at.is_(None))
            .order_by(PetModel.created_at)
        )
        return list(resultado.scalars())

    async def vinculo_mascota(self, pet_id: UUID, *, bloquear: bool = False) -> Optional[HcvetMascotaModel]:
        consulta = select(HcvetMascotaModel).where(HcvetMascotaModel.pet_id == pet_id)
        if bloquear:
            consulta = consulta.with_for_update()
        return (await self.session.execute(consulta)).scalar_one_or_none()

    async def vinculos_mascotas(self, user_id: UUID) -> list[HcvetMascotaModel]:
        resultado = await self.session.execute(
            select(HcvetMascotaModel).where(HcvetMascotaModel.user_id == user_id)
        )
        return list(resultado.scalars())

    async def guardar_vinculo_mascota(self, fila: HcvetMascotaModel) -> None:
        self.session.add(fila)

    # --- Historial (feature 0031) ---

    async def registro_paku(self, record_id: UUID) -> Any:
        """El registro de Pet-records (también eliminado: ``deleted_at`` lo indica)."""
        from app.modules.pet_records.infra.models import PetRecordModel

        return await self.session.get(PetRecordModel, record_id)

    async def vinculo_registro(self, record_id: UUID) -> Optional[HcvetRegistroModel]:
        return await self.session.get(HcvetRegistroModel, record_id)

    async def vinculos_registros(self, record_ids: list[UUID]) -> list[HcvetRegistroModel]:
        if not record_ids:
            return []
        resultado = await self.session.execute(
            select(HcvetRegistroModel).where(HcvetRegistroModel.record_id.in_(record_ids)))
        return list(resultado.scalars())

    async def guardar_vinculo_registro(self, fila: HcvetRegistroModel) -> None:
        self.session.add(fila)

    async def crear_mascota(self, pet: Any) -> None:
        """Agrega la mascota de Paku (dominio ``Pet``) a la sesión, sin confirmar: va en la misma transacción que su
        vínculo con HCVet (incorporación, §8.3)."""
        from app.modules.pets.infra.models import PetModel

        self.session.add(PetModel(
            id=pet.id, owner_id=pet.owner_id, name=pet.name, species=getattr(pet.species, "value", pet.species),
            breed_id=pet.breed_id, breed_name=pet.breed_name,
            sex=getattr(pet.sex, "value", pet.sex) if pet.sex is not None else None,
            birth_date=pet.birth_date, notes=pet.notes, sterilized=pet.sterilized,
            created_at=pet.created_at, updated_at=pet.updated_at or pet.created_at,
        ))
        await self.session.flush()
