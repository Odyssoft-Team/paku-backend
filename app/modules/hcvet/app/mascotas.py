"""Integración de mascotas con HCVet (feature 0030, REQUIREMENTS §8; HCVet D-107 a D-112).

Reutiliza lo del bloque C: la cola ``hcvet_operaciones`` (outbox), los reintentos y la clasificación de fallas del
``ProcesadorHcvet``, y el vínculo del propietario (``hcvet_vinculos``).

- **Registro** (§8.2): al crear una mascota en Paku, si el cliente autorizó la integración, se encola su registro en
  HCVet. Las mascotas que ya tenía se registran solo si el cliente lo pide (podrían existir ya en HCVet: no se crean
  duplicados por suposición). El registro usa una ``Idempotency-Key`` estable y la misma ficha en cada reintento.
- **Acceso básico** (HCVet D-107): Paku también registra mascotas nuevas; HCVet las asocia de forma provisional.
- **Incorporación** (§8.3): con acceso completo, el cliente ve sus mascotas de HCVet, sabe cuáles ya están en Paku e
  incorpora las que quiera (se crea la mascota en Paku con el mismo identificador de HCVet, sin registrarla de nuevo).
  Los posibles duplicados no se fusionan solos: el cliente vincula una mascota de Paku con una ficha de HCVet.
- **Actualización** (§8.6): los cambios de datos generales en Paku se envían con ``datos_al``; si HCVet tiene un cambio
  más reciente (de otra plataforma o del dueño), no se sobrescribe y se muestra la diferencia.
- **Desvincular o eliminar** en Paku no borra nada en HCVet.

Los datos operativos de grooming quedan en Paku (``domain/mascotas.py``). Ninguna operación comercial depende de esto:
los ganchos de ``pets`` nunca fallan por HCVet.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional
from uuid import UUID, uuid4

from app.modules.hcvet.domain import consentimientos as c
from app.modules.hcvet.domain import mascotas as m
from app.modules.hcvet.domain import sincronizacion as s
from app.modules.hcvet.infra.cliente import CONFLICTO, NO_ENCONTRADO, ErrorHcvet, HcvetNoConfigurado
from app.modules.hcvet.infra.models import HcvetMascotaModel, HcvetOperacionModel
from app.modules.hcvet.infra.repositorio import RepositorioHcvet

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ErrorMascotas(Exception):
    """Error para el cliente: ``status`` HTTP, ``code`` estable y mensaje."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def nueva_operacion_mascota(user_id: UUID, tipo: str, pet_id: UUID, ahora: datetime) -> HcvetOperacionModel:
    op_id = uuid4()
    return HcvetOperacionModel(
        id=op_id, user_id=user_id, entidad=s.ENTIDAD_MASCOTA, tipo=tipo, estado=s.PENDIENTE,
        # Estable entre reintentos: HCVet devuelve la misma mascota con la misma clave (D-112).
        clave_idempotencia=f"paku-{tipo}-{op_id}", payload={"pet_id": str(pet_id)}, intentos=0, reintentable=False,
        creado_en=ahora, actualizado_en=ahora,
    )


def _de_la_mascota(ops: list[HcvetOperacionModel], pet_id: UUID, tipo: Optional[str] = None) -> list:
    return [o for o in ops if o.entidad == s.ENTIDAD_MASCOTA and o.payload.get("pet_id") == str(pet_id)
            and (tipo is None or o.tipo == tipo)]


class ServicioMascotasHcvet:
    def __init__(self, repo: RepositorioHcvet, *, activa: bool, cliente: Any = None,
                 ahora: Callable[[], datetime] = _utcnow) -> None:
        self.repo = repo
        self.activa = activa
        self.cliente = cliente
        self.ahora = ahora

    # --- condiciones ---

    async def _autorizada(self, user_id: UUID) -> bool:
        """El cliente concedió la integración y no la revocó (el vínculo puede estar aún pendiente)."""
        integracion = _ultimo(await self.repo.consentimientos(user_id), c.INTEGRACION)
        vinculo = await self.repo.vinculo(user_id)
        return (integracion is not None and integracion.concedido and vinculo is not None
                and vinculo.estado != s.VINCULO_REVOCADO)

    async def _acceso_completo(self, user_id: UUID):
        """Vínculo con acceso completo y la integración activa y configurada; si no, ErrorMascotas."""
        if not self.activa:
            raise ErrorMascotas(409, s.INTEGRACION_INACTIVA, "La integración con HCVet no está activa por ahora.")
        vinculo = await self.repo.vinculo(user_id)
        if vinculo is None or vinculo.estado != s.VINCULADO or not await self._autorizada(user_id):
            raise ErrorMascotas(409, "HCVET_NOT_LINKED", "Primero autoriza y completa tu vínculo con HCVet.")
        if vinculo.acceso == s.ACCESO_BASICO:
            raise ErrorMascotas(409, s.ACCESO_BASICO_MOTIVO,
                                "Tu historial en HCVet ya existía: para ver tus mascotas de HCVet, autoriza a Paku "
                                "desde HCVet o desde tu veterinaria.")
        if self.cliente is None or not self.cliente.configurado:
            raise ErrorMascotas(503, s.HCVET_NO_DISPONIBLE, "HCVet no está disponible por ahora.")
        return vinculo

    async def _mascota_del_cliente(self, user_id: UUID, pet_id: UUID):
        pet = await self.repo.mascota(pet_id)
        if pet is None or pet.deleted_at is not None or pet.owner_id != user_id:
            raise ErrorMascotas(404, "PET_NOT_FOUND", "Mascota no encontrada.")
        return pet

    async def _ficha_hcvet(self, hcvet_mascota_id: int) -> dict:
        try:
            return await self.cliente.obtener_mascota(hcvet_mascota_id)
        except ErrorHcvet as error:
            if error.tipo == NO_ENCONTRADO:
                raise ErrorMascotas(404, "HCVET_PET_NOT_FOUND", "No encontramos esa mascota en tu historial de HCVet.")
            raise ErrorMascotas(503, s.HCVET_NO_DISPONIBLE, "HCVet no está disponible por ahora.") from error
        except HcvetNoConfigurado as error:
            raise ErrorMascotas(503, s.HCVET_NO_DISPONIBLE, "HCVet no está disponible por ahora.") from error

    # --- ganchos del módulo pets (no llaman a HCVet; nunca deben romper la operación comercial) ---

    async def al_crear(self, user_id: UUID, pet_id: UUID) -> bool:
        """Mascota nueva en Paku: si el cliente autorizó la integración, se encola su registro en HCVet."""
        pet = await self.repo.mascota(pet_id)
        if pet is None or not m.especie_atendida(pet.species) or not await self._autorizada(user_id):
            return False
        if await self.repo.vinculo_mascota(pet_id) is not None:
            return False
        await self._encolar_registro(user_id, pet_id, None)
        await self.repo.confirmar()
        return True

    async def al_actualizar(self, user_id: UUID, pet_id: UUID) -> bool:
        """Cambiaron datos generales: se encola (o se agrupa) la actualización en HCVet."""
        fila = await self.repo.vinculo_mascota(pet_id)
        if fila is None or fila.estado == m.DESVINCULADA or not await self._autorizada(user_id):
            return False
        ahora = self.ahora()
        ops = await self.repo.operaciones(user_id)
        pendiente = next((o for o in _de_la_mascota(ops, pet_id, s.ACTUALIZACION_MASCOTA)
                          if o.estado in (s.PENDIENTE, s.BLOQUEADO)), None)
        if pendiente is not None:  # se agrupa: al enviarse lleva los valores vigentes
            pendiente.actualizado_en = ahora
            await self.repo.guardar_operacion(pendiente)
        else:
            await self.repo.agregar_operacion(nueva_operacion_mascota(user_id, s.ACTUALIZACION_MASCOTA, pet_id, ahora))
        await self.repo.confirmar()
        return True

    async def al_eliminar(self, user_id: UUID, pet_id: UUID) -> bool:
        """Eliminada en Paku: se desvincula. HCVet conserva su identidad y su historia (§8.6)."""
        fila = await self.repo.vinculo_mascota(pet_id)
        if fila is None or fila.estado == m.DESVINCULADA:
            return False
        await self._desvincular(user_id, fila, m.MASCOTA_ELIMINADA)
        await self.repo.confirmar()
        return True

    # --- acciones del cliente ---

    async def registrar(self, user_id: UUID, pet_id: UUID) -> dict:
        """Registrar en HCVet una mascota que ya estaba en Paku (o reintentar un registro fallido, con la misma clave)."""
        pet = await self._mascota_del_cliente(user_id, pet_id)
        if not m.especie_atendida(pet.species):
            raise ErrorMascotas(422, "SPECIES_NOT_SUPPORTED", "Esta especie no se registra en HCVet desde Paku.")
        if not await self._autorizada(user_id):
            raise ErrorMascotas(409, "HCVET_NOT_AUTHORIZED", "Primero autoriza la integración con HCVet.")
        fila = await self.repo.vinculo_mascota(pet_id, bloquear=True)
        if fila is not None and fila.estado in (m.PENDIENTE, m.SINCRONIZADO):
            raise ErrorMascotas(409, "PET_ALREADY_LINKED", "Esta mascota ya está registrada o en proceso en HCVet.")
        if fila is not None and fila.hcvet_mascota_id:
            # Ya tiene ficha en HCVet (se había desvinculado): se vuelve a vincular la misma, sin crear otra (§8.1).
            ahora = self.ahora()
            fila.estado, fila.motivo, fila.desvinculado_en, fila.actualizado_en = m.SINCRONIZADO, None, None, ahora
            await self.repo.guardar_vinculo_mascota(fila)
            await self.repo.confirmar()
            return await self._estado_mascota(user_id, pet_id)
        ops = _de_la_mascota(await self.repo.operaciones(user_id), pet_id, s.REGISTRO_MASCOTA)
        previa = next((o for o in ops if o.estado in (s.FALLIDO, s.CONFLICTO, s.BLOQUEADO)), None)
        await self._encolar_registro(user_id, pet_id, fila, reintentar=previa)
        await self.repo.confirmar()
        return await self._estado_mascota(user_id, pet_id)

    async def desvincular(self, user_id: UUID, pet_id: UUID) -> dict:
        await self._mascota_del_cliente(user_id, pet_id)
        fila = await self.repo.vinculo_mascota(pet_id, bloquear=True)
        if fila is None or fila.estado == m.DESVINCULADA:
            raise ErrorMascotas(404, "PET_NOT_LINKED", "Esta mascota no está vinculada con HCVet.")
        await self._desvincular(user_id, fila, m.MASCOTA_DESVINCULADA)
        await self.repo.confirmar()
        return await self._estado_mascota(user_id, pet_id)

    async def incorporar(self, user_id: UUID, hcvet_mascota_id: int) -> dict:
        """Incorpora a Paku una mascota que ya existía en HCVet (sin crearla otra vez en HCVet, §8.3)."""
        await self._acceso_completo(user_id)
        if await self._vinculada_a(user_id, hcvet_mascota_id) is not None:
            raise ErrorMascotas(409, "HCVET_PET_ALREADY_IN_PAKU", "Esa mascota ya está en Paku.")
        ficha = await self._ficha_hcvet(hcvet_mascota_id)
        try:
            datos = m.datos_paku_desde_hcvet(ficha)
        except ValueError as error:
            raise ErrorMascotas(422, "SPECIES_NOT_SUPPORTED", str(error)) from error
        from app.modules.pets.domain.pet import Pet, Sex, Species

        pet = Pet.new(owner_id=user_id, name=datos["name"], species=Species(datos["species"]),
                      breed_name=datos["breed_name"], sex=Sex(datos["sex"]) if datos["sex"] else None,
                      birth_date=datos["birth_date"], sterilized=datos["sterilized"])
        ahora = self.ahora()
        await self.repo.crear_mascota(pet)
        await self.repo.guardar_vinculo_mascota(HcvetMascotaModel(
            pet_id=pet.id, user_id=user_id, hcvet_mascota_id=hcvet_mascota_id, origen=m.ORIGEN_HCVET,
            estado=m.SINCRONIZADO, provisional=bool(ficha.get("asociacion_provisional")), creado_en=ahora,
            actualizado_en=ahora, sincronizado_en=ahora,
        ))
        await self.repo.confirmar()
        return await self._estado_mascota(user_id, pet.id)

    async def vincular_existente(self, user_id: UUID, pet_id: UUID, hcvet_mascota_id: int) -> dict:
        """Resolución de un posible duplicado (§8.3): la mascota de Paku es la misma que una ficha de HCVet. Lo decide el
        cliente; nunca se fusiona por coincidencias de nombre, raza o especie."""
        await self._acceso_completo(user_id)
        pet = await self._mascota_del_cliente(user_id, pet_id)
        otra = await self._vinculada_a(user_id, hcvet_mascota_id)
        if otra is not None and otra.pet_id != pet_id:
            raise ErrorMascotas(409, "HCVET_PET_ALREADY_IN_PAKU", "Esa ficha de HCVet ya está vinculada a otra mascota.")
        fila = await self.repo.vinculo_mascota(pet_id, bloquear=True)
        if fila is not None and fila.estado != m.DESVINCULADA and fila.hcvet_mascota_id:
            raise ErrorMascotas(409, "PET_ALREADY_LINKED", "Esta mascota ya está vinculada con una ficha de HCVet.")
        ops = _de_la_mascota(await self.repo.operaciones(user_id), pet_id)
        if any(o.estado == s.SINCRONIZANDO for o in ops):
            raise ErrorMascotas(409, "PET_SYNC_IN_PROGRESS", "Estamos registrando esta mascota; intenta en unos minutos.")
        ficha = await self._ficha_hcvet(hcvet_mascota_id)
        if m.ESPECIE_A_HCVET.get(getattr(pet.species, "value", pet.species)) != ficha.get("especie"):
            raise ErrorMascotas(422, "SPECIES_MISMATCH", "La especie no coincide: no parece la misma mascota.")
        ahora = self.ahora()
        for o in ops:  # el registro que iba a crear otra ficha ya no hace falta
            if o.estado in s.ABIERTOS or o.estado == s.CONFLICTO:
                o.estado, o.motivo, o.reintentable, o.proximo_intento_en, o.actualizado_en = (
                    s.CANCELADO, m.MASCOTA_DESVINCULADA, False, None, ahora)
                await self.repo.guardar_operacion(o)
        if fila is None:
            fila = HcvetMascotaModel(pet_id=pet_id, user_id=user_id, creado_en=ahora)
        fila.hcvet_mascota_id, fila.origen, fila.estado, fila.motivo = hcvet_mascota_id, m.ORIGEN_HCVET, m.SINCRONIZADO, None
        fila.provisional = bool(ficha.get("asociacion_provisional"))
        fila.actualizado_en = fila.sincronizado_en = ahora
        fila.desvinculado_en = None
        await self.repo.guardar_vinculo_mascota(fila)
        await self.repo.confirmar()
        return await self._estado_mascota(user_id, pet_id)

    # --- consulta ---

    async def listar(self, user_id: UUID) -> dict:
        """Mascotas de Paku con su estado en HCVet y, con acceso completo, las de HCVet (incorporables o ya vinculadas).

        La lista de HCVet se consulta en vivo; si HCVet no responde, Paku muestra lo suyo igual."""
        pets = await self.repo.mascotas_de(user_id)
        filas = {f.pet_id: f for f in await self.repo.vinculos_mascotas(user_id)}
        ops = await self.repo.operaciones(user_id)
        autorizada = await self._autorizada(user_id)
        remotas, motivo = await self._remotas(user_id)
        por_id = {r.get("id"): r for r in remotas}
        vinculadas = {f.hcvet_mascota_id: f.pet_id for f in filas.values()
                      if f.hcvet_mascota_id and f.estado != m.DESVINCULADA}
        return {
            "integracion_autorizada": autorizada,
            "mascotas": [self._vista(p, filas.get(p.id), ops, por_id, autorizada) for p in pets],
            "hcvet": {
                "consultado": motivo is None,
                "motivo": motivo,
                "mascotas": [
                    {
                        "hcvet_mascota_id": r.get("id"),
                        "nombre": r.get("nombre"),
                        "especie": r.get("especie"),
                        "raza": r.get("raza"),
                        "sexo": r.get("sexo"),
                        "fecha_nacimiento": r.get("fecha_nacimiento"),
                        "procedencia": (r.get("procedencia") or {}).get("centro_nombre"),
                        "asociacion_provisional": bool(r.get("asociacion_provisional")),
                        "pet_id": vinculadas.get(r.get("id")),
                        "incorporable": r.get("id") not in vinculadas and r.get("especie") in m.ESPECIE_DESDE_HCVET,
                    }
                    for r in remotas
                ],
            },
        }

    async def _remotas(self, user_id: UUID) -> tuple[list[dict], Optional[str]]:
        try:
            vinculo = await self._acceso_completo(user_id)
        except ErrorMascotas as error:
            return [], error.code
        try:
            return await self.cliente.mascotas_de_propietario(vinculo.dni_vinculado), None
        except (ErrorHcvet, HcvetNoConfigurado):
            return [], s.HCVET_NO_DISPONIBLE

    def _vista(self, pet, fila, ops, remotas: dict, autorizada: bool) -> dict:
        abiertas = [o for o in _de_la_mascota(ops, pet.id) if o.estado in s.ABIERTOS]
        activa = fila is not None and fila.estado != m.DESVINCULADA
        remota = remotas.get(fila.hcvet_mascota_id) if activa and fila.hcvet_mascota_id else None
        return {
            "pet_id": pet.id,
            "nombre": pet.name,
            "especie": pet.species,
            "hcvet": None if fila is None else {
                "estado": fila.estado,
                "motivo": fila.motivo,
                "hcvet_mascota_id": fila.hcvet_mascota_id,
                "origen": fila.origen,
                "provisional": fila.provisional,
                "sincronizado_en": fila.sincronizado_en,
                "operaciones_pendientes": len(abiertas),
                # Cambios hechos en HCVet por otras plataformas o el dueño (§8.6): se muestran, no se pisan.
                "diferencias": m.diferencias(pet, remota) if remota else [],
            },
            "puede_registrar": autorizada and m.especie_atendida(pet.species) and not activa,
        }

    async def _estado_mascota(self, user_id: UUID, pet_id: UUID) -> dict:
        pet = await self.repo.mascota(pet_id)
        return self._vista(pet, await self.repo.vinculo_mascota(pet_id), await self.repo.operaciones(user_id), {},
                           await self._autorizada(user_id))

    # --- internos ---

    async def _vinculada_a(self, user_id: UUID, hcvet_mascota_id: int) -> Optional[HcvetMascotaModel]:
        return next((f for f in await self.repo.vinculos_mascotas(user_id)
                     if f.hcvet_mascota_id == hcvet_mascota_id and f.estado != m.DESVINCULADA), None)

    async def _encolar_registro(self, user_id: UUID, pet_id: UUID, fila: Optional[HcvetMascotaModel], *,
                                reintentar: Optional[HcvetOperacionModel] = None) -> None:
        ahora = self.ahora()
        if fila is None:
            fila = HcvetMascotaModel(pet_id=pet_id, user_id=user_id, creado_en=ahora)
        fila.origen, fila.estado, fila.motivo, fila.actualizado_en = m.ORIGEN_PAKU, m.PENDIENTE, None, ahora
        fila.desvinculado_en = None
        await self.repo.guardar_vinculo_mascota(fila)
        if reintentar is not None:  # misma clave: si el intento anterior llegó a HCVet, no se duplica
            reintentar.estado, reintentar.motivo, reintentar.reintentable = s.PENDIENTE, None, False
            reintentar.proximo_intento_en, reintentar.intentos, reintentar.actualizado_en = None, 0, ahora
            await self.repo.guardar_operacion(reintentar)
        else:
            await self.repo.agregar_operacion(nueva_operacion_mascota(user_id, s.REGISTRO_MASCOTA, pet_id, ahora))

    async def _desvincular(self, user_id: UUID, fila: HcvetMascotaModel, motivo: str) -> None:
        ahora = self.ahora()
        fila.estado, fila.motivo, fila.desvinculado_en, fila.actualizado_en = m.DESVINCULADA, motivo, ahora, ahora
        await self.repo.guardar_vinculo_mascota(fila)
        for o in _de_la_mascota(await self.repo.operaciones(user_id), fila.pet_id):
            if o.estado in (s.PENDIENTE, s.BLOQUEADO, s.FALLIDO):
                o.estado, o.motivo, o.reintentable, o.proximo_intento_en, o.actualizado_en = (
                    s.CANCELADO, motivo, False, None, ahora)
                await self.repo.guardar_operacion(o)


def _ultimo(filas, tipo: str):
    ultimo = None
    for fila in filas:
        if fila.tipo == tipo:
            ultimo = fila
    return ultimo


class ProcesadorMascotas:
    """Envío de las operaciones de mascotas. Lo llama ``ProcesadorHcvet`` (mismos reintentos y estados)."""

    def __init__(self, base: Any) -> None:
        self.base = base
        self.repo = base.repo
        self.cliente = base.cliente

    async def procesar(self, op: HcvetOperacionModel, vinculo: Any) -> None:
        pet_id = UUID(op.payload.get("pet_id"))
        fila = await self.repo.vinculo_mascota(pet_id)
        if fila is None or fila.estado == m.DESVINCULADA:
            self.base._cerrar(op, s.CANCELADO, m.MASCOTA_DESVINCULADA)
            return
        pet = await self.repo.mascota(pet_id)
        if pet is None or pet.deleted_at is not None:
            self.base._cerrar(op, s.CANCELADO, m.MASCOTA_ELIMINADA)
            return
        if vinculo is None or vinculo.estado in (s.VINCULO_FALLIDO, s.VINCULO_CONFLICTO, s.VINCULO_REVOCADO):
            self.base._cerrar(op, s.CANCELADO, s.AUTORIZACION_NO_VIGENTE)
            return
        if vinculo.estado != s.VINCULADO:
            # Depende del vínculo del propietario: espera sin gastar intentos (§11).
            self.base._volver(op, s.PENDIENTE, s.ESPERA_VINCULO, en=timedelta(minutes=5))
            return
        # Con acceso básico también se registra y actualiza lo propio (HCVet D-107).
        if op.tipo == s.REGISTRO_MASCOTA:
            await self._registrar(op, vinculo, fila, pet)
        elif op.tipo == s.ACTUALIZACION_MASCOTA:
            await self._actualizar(op, fila, pet)
        else:
            self.base._cerrar(op, s.FALLIDO, s.RECHAZADO, "Tipo de operación desconocido.")

    async def _registrar(self, op, vinculo, fila: HcvetMascotaModel, pet) -> None:
        if fila.hcvet_mascota_id:
            self.base._cerrar(op, s.SINCRONIZADO, None, id_externo=str(fila.hcvet_mascota_id))
            return
        ficha = op.payload.get("ficha")
        if ficha is None:
            try:
                ficha = m.ficha_para_hcvet(pet)
            except ValueError as error:
                self.base._cerrar(op, s.FALLIDO, s.RECHAZADO, str(error))
                return
        # La ficha y el intento se guardan antes de enviar: un reintento lleva el mismo cuerpo con la misma clave
        # (si no, HCVet respondería 409 por reutilizar la clave con otro cuerpo, D-112).
        op.payload = {**op.payload, "ficha": ficha}
        op.intentos += 1
        await self.repo.guardar_operacion(op)
        await self.repo.confirmar()
        try:
            registrada = await self.cliente.registrar_mascota(
                {**ficha, "dni_propietario_principal": vinculo.dni_vinculado},
                clave_idempotencia=op.clave_idempotencia,
            )
        except ErrorHcvet as error:
            await self.base._fallo(op, None, error, afecta_vinculo=False)
            if error.tipo == CONFLICTO:
                op.motivo = m.POSIBLE_DUPLICADO
            await self._reflejar(fila, op)
            return
        ahora = self.base.ahora()
        fila.hcvet_mascota_id = int(registrada["id"])
        fila.provisional = bool(registrada.get("asociacion_provisional"))
        fila.estado, fila.motivo, fila.sincronizado_en, fila.actualizado_en = m.SINCRONIZADO, None, ahora, ahora
        await self.repo.guardar_vinculo_mascota(fila)
        self.base._cerrar(op, s.SINCRONIZADO, None, id_externo=str(fila.hcvet_mascota_id))

    async def _actualizar(self, op, fila: HcvetMascotaModel, pet) -> None:
        if not fila.hcvet_mascota_id:
            ops = _de_la_mascota(await self.repo.operaciones(op.user_id), fila.pet_id, s.REGISTRO_MASCOTA)
            if any(o.estado in s.ABIERTOS for o in ops):
                self.base._volver(op, s.PENDIENTE, m.ESPERA_REGISTRO, en=timedelta(minutes=5))
            else:  # el registro lleva los datos vigentes cuando se reintente
                self.base._cerrar(op, s.CANCELADO, m.ESPERA_REGISTRO)
            return
        try:
            cuerpo = m.cambios_para_hcvet(pet)
        except ValueError as error:
            self.base._cerrar(op, s.FALLIDO, s.RECHAZADO, str(error))
            return
        op.intentos += 1
        try:
            await self.cliente.actualizar_mascota(fila.hcvet_mascota_id, cuerpo)
        except ErrorHcvet as error:
            await self.base._fallo(op, None, error, afecta_vinculo=False)
            if error.tipo == CONFLICTO:
                op.motivo = m.CAMBIOS_EN_HCVET  # no se sobrescribe ni se reintenta (§8.6)
                fila.motivo, fila.actualizado_en = m.CAMBIOS_EN_HCVET, self.base.ahora()
                await self.repo.guardar_vinculo_mascota(fila)
            return
        ahora = self.base.ahora()
        fila.motivo, fila.sincronizado_en, fila.actualizado_en = None, ahora, ahora
        await self.repo.guardar_vinculo_mascota(fila)
        self.base._cerrar(op, s.SINCRONIZADO, None, id_externo=str(fila.hcvet_mascota_id))

    async def _reflejar(self, fila: HcvetMascotaModel, op) -> None:
        """Estado del vínculo de la mascota según el resultado del registro."""
        if op.estado == s.FALLIDO and op.reintentable:
            fila.estado = m.PENDIENTE
        elif op.estado == s.CONFLICTO:
            fila.estado = m.CONFLICTO
        else:
            fila.estado = m.FALLIDO
        fila.motivo, fila.actualizado_en = op.motivo, self.base.ahora()
        await self.repo.guardar_vinculo_mascota(fila)
