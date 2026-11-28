"""Historial clínico de Paku en HCVet (feature 0031, REQUIREMENTS §9, §10 y §11).

- **Registro** (§9.2): un registro de Pet-records de una mascota vinculada se guarda en Paku como siempre y, si el cliente
  autorizó la integración y el registro de eventos, se encola su envío a HCVet (evento o peso) con ``Idempotency-Key``
  y ``referencia_externa``. Se reutiliza la cola, los reintentos y la clasificación de fallas del bloque C.
- **Anulación y corrección** (§9.6): solo de registros propios de Paku (HCVet exige que lo anule quien lo registró). Nada
  se borra en HCVet: se anula con motivo o se corrige con un registro nuevo que apunta al anterior.
- **Historial consolidado** (§9.5): lo de Paku (``pet_records``) más lo que HCVet devuelve de otros establecimientos,
  consultado en vivo con una caché corta. No se guarda una copia: no hay una segunda historia clínica.
- **Peso** (§10): enviar un peso a HCVet es solo historial clínico. El peso operativo, la cotización y los cobros
  siguen en Paku y nunca se disparan por una sincronización, un reintento o un peso externo.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional
from uuid import UUID, uuid4

from app.modules.hcvet.domain import consentimientos as c
from app.modules.hcvet.domain import historial as h
from app.modules.hcvet.domain import mascotas as m
from app.modules.hcvet.domain import sincronizacion as s
from app.modules.hcvet.infra.cliente import CONFLICTO, ErrorHcvet, HcvetNoConfigurado
from app.modules.hcvet.infra.models import HcvetOperacionModel, HcvetRegistroModel
from app.modules.hcvet.infra.repositorio import RepositorioHcvet

logger = logging.getLogger(__name__)

MOTIVO_ELIMINADO = "Eliminado en Paku"
ESPERA = timedelta(minutes=5)
CACHE_SEGUNDOS = 60
# Motivos sin datos personales.
SIN_AUTORIZACION_EVENTOS = "SIN_CONSENTIMIENTO_EVENTOS"
REGISTRO_ELIMINADO = "REGISTRO_ELIMINADO"
ESPERA_MASCOTA = "ESPERA_MASCOTA"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ultimos(filas) -> dict:
    estado: dict = {}
    for fila in filas:
        estado[fila.tipo] = fila
    return estado


async def eventos_autorizados(repo: RepositorioHcvet, user_id: UUID) -> bool:
    """Integración y registro de eventos concedidos (y no revocados) por el cliente en Paku. Lo exige todo envío de
    historial, incluidas anulaciones y correcciones (HCVet D-113: la ausencia de registro en HCVet no autoriza)."""
    decisiones = {t: f.concedido for t, f in _ultimos(await repo.consentimientos(user_id)).items()}
    return bool(decisiones.get(c.INTEGRACION) and decisiones.get(c.REGISTRO_EVENTOS))


def nueva_operacion(user_id: UUID, tipo: str, ahora: datetime, payload: dict) -> HcvetOperacionModel:
    op_id = uuid4()
    return HcvetOperacionModel(
        id=op_id, user_id=user_id, entidad=s.ENTIDAD_REGISTRO, tipo=tipo, estado=s.PENDIENTE,
        clave_idempotencia=f"paku-{tipo}-{op_id}", payload=payload, intentos=0, reintentable=False,
        creado_en=ahora, actualizado_en=ahora,
    )


def _del_registro(ops, record_id: UUID, tipo: Optional[str] = None) -> list:
    return [o for o in ops if o.entidad == s.ENTIDAD_REGISTRO and o.payload.get("record_id") == str(record_id)
            and (tipo is None or o.tipo == tipo)]


class ServicioHistorialHcvet:
    def __init__(self, repo: RepositorioHcvet, *, activa: bool, cliente: Any = None,
                 ahora: Callable[[], datetime] = _utcnow) -> None:
        self.repo = repo
        self.activa = activa
        self.cliente = cliente
        self.ahora = ahora

    # --- condiciones ---

    async def _decisiones(self, user_id: UUID) -> dict:
        return {t: f.concedido for t, f in _ultimos(await self.repo.consentimientos(user_id)).items()}

    async def _modifica_eventos(self, user_id: UUID) -> bool:
        """Autorización del cliente en Paku y vínculo no revocado: sin ambos no se registra, anula ni corrige nada."""
        if not await eventos_autorizados(self.repo, user_id):
            return False
        vinculo = await self.repo.vinculo(user_id)
        return vinculo is not None and vinculo.estado != s.VINCULO_REVOCADO

    async def _envia_eventos(self, user_id: UUID, pet_id: UUID) -> bool:
        """Integración y registro de eventos concedidos en Paku, vínculo no revocado y mascota vinculada."""
        if not await self._modifica_eventos(user_id):
            return False
        mascota = await self.repo.vinculo_mascota(pet_id)
        return mascota is not None and mascota.estado != m.DESVINCULADA

    # --- ganchos de pet_records (no llaman a HCVet) ---

    async def al_registrar(self, record_id: UUID) -> bool:
        record = await self.repo.registro_paku(record_id)
        if record is None or record.deleted_at is not None or h.entidad(record.type) is None:
            return False
        pet = await self.repo.mascota(record.pet_id)
        if pet is None or not await self._envia_eventos(pet.owner_id, record.pet_id):
            return False
        if await self.repo.vinculo_registro(record_id) is not None:
            return False
        ahora = self.ahora()
        await self.repo.guardar_vinculo_registro(HcvetRegistroModel(
            record_id=record_id, pet_id=record.pet_id, user_id=pet.owner_id, entidad=h.entidad(record.type),
            estado=h.PENDIENTE, creado_en=ahora, actualizado_en=ahora))
        await self.repo.agregar_operacion(nueva_operacion(pet.owner_id, s.REGISTRO_HISTORIAL, ahora,
                                                          {"record_id": str(record_id)}))
        await self.repo.confirmar()
        return True

    async def al_anular(self, record_id: UUID, motivo: str = MOTIVO_ELIMINADO) -> bool:
        """Se eliminó en Paku: se anula en HCVet (no se borra). Si nunca llegó, se cancela su envío."""
        fila = await self.repo.vinculo_registro(record_id)
        if fila is None or fila.estado in (h.ANULADO, h.CORREGIDO, h.CANCELADO):
            return False
        if not await self._modifica_eventos(fila.user_id):
            return False  # revocado: no se modifica nada en HCVet (lo ya registrado se conserva)
        ahora = self.ahora()
        await self.repo.agregar_operacion(nueva_operacion(fila.user_id, s.ANULACION_HISTORIAL, ahora,
                                                          {"record_id": str(record_id), "motivo": motivo[:300]}))
        await self.repo.confirmar()
        return True

    async def al_corregir(self, record_id: UUID, nuevo_record_id: UUID) -> bool:
        """Corrección en Paku (registro nuevo que reemplaza al anterior): se corrige en HCVet con un registro nuevo."""
        fila = await self.repo.vinculo_registro(record_id)
        if fila is None or fila.estado in (h.ANULADO, h.CORREGIDO, h.CANCELADO):
            return await self.al_registrar(nuevo_record_id)  # el anterior no estaba en HCVet: el nuevo va como alta
        if not await self._modifica_eventos(fila.user_id):
            return False
        ahora = self.ahora()
        await self.repo.guardar_vinculo_registro(HcvetRegistroModel(
            record_id=nuevo_record_id, pet_id=fila.pet_id, user_id=fila.user_id, entidad=fila.entidad,
            estado=h.PENDIENTE, corrige_record_id=record_id, creado_en=ahora, actualizado_en=ahora))
        await self.repo.agregar_operacion(nueva_operacion(
            fila.user_id, s.CORRECCION_HISTORIAL, ahora,
            {"record_id": str(record_id), "nuevo_record_id": str(nuevo_record_id)}))
        await self.repo.confirmar()
        return True

    # --- historial consolidado ---

    async def estados_locales(self, record_ids: list[UUID]) -> dict[UUID, str]:
        return {f.record_id: f.estado for f in await self.repo.vinculos_registros(record_ids)}

    async def externos(self, pet_id: UUID) -> tuple[list[dict], str]:
        """Registros de HCVet de otros establecimientos (o del dueño), como vista con el contrato de Paku.

        Devuelve (registros, estado): ``ok``, ``no_vinculada``, ``sin_autorizacion``, ``inactiva`` o ``no_disponible``.
        Lo que Paku registró ya está en ``pet_records`` y no se repite (``referencia_externa`` de Paku)."""
        if not self.activa or self.cliente is None or not self.cliente.configurado:
            return [], "inactiva"
        pet = await self.repo.mascota(pet_id)
        fila = await self.repo.vinculo_mascota(pet_id)
        if pet is None or fila is None or fila.estado == m.DESVINCULADA or not fila.hcvet_mascota_id:
            return [], "no_vinculada"
        decisiones = await self._decisiones(pet.owner_id)
        vinculo = await self.repo.vinculo(pet.owner_id)
        if not (decisiones.get(c.INTEGRACION) and decisiones.get(c.HISTORIAL)) or vinculo is None \
                or vinculo.estado != s.VINCULADO:
            return [], "sin_autorizacion"
        en_cache = _CACHE.get(fila.hcvet_mascota_id)
        if en_cache is not None and en_cache[0] > time.monotonic():
            return en_cache[1], "ok"
        try:
            eventos = await self.cliente.listar_historial(h.ENTIDAD_EVENTO, fila.hcvet_mascota_id)
            pesos = await self.cliente.listar_historial(h.ENTIDAD_PESO, fila.hcvet_mascota_id)
        except (ErrorHcvet, HcvetNoConfigurado):
            return [], "no_disponible"
        vista = [h.evento_como_registro(e, pet_id) for e in eventos if not h.es_de_paku(e.get("referencia_externa"))]
        vista += [h.peso_como_registro(p, pet_id) for p in pesos if not h.es_de_paku(p.get("referencia_externa"))]
        _CACHE[fila.hcvet_mascota_id] = (time.monotonic() + CACHE_SEGUNDOS, vista)
        return vista, "ok"


_CACHE: dict[int, tuple[float, list[dict]]] = {}


def limpiar_cache() -> None:
    _CACHE.clear()


class ProcesadorHistorial:
    """Envío de las operaciones de historial. Lo llama ``ProcesadorHcvet`` (mismos reintentos y estados)."""

    def __init__(self, base: Any) -> None:
        self.base = base
        self.repo = base.repo
        self.cliente = base.cliente

    async def procesar(self, op: HcvetOperacionModel, vinculo: Any) -> None:
        record_id = UUID(op.payload.get("record_id"))
        fila = await self.repo.vinculo_registro(record_id)
        if fila is None:
            self.base._cerrar(op, s.CANCELADO, REGISTRO_ELIMINADO)
            return
        if vinculo is None or vinculo.estado in (s.VINCULO_FALLIDO, s.VINCULO_CONFLICTO, s.VINCULO_REVOCADO):
            self.base._cerrar(op, s.CANCELADO, s.AUTORIZACION_NO_VIGENTE)
            return
        if not await eventos_autorizados(self.repo, fila.user_id):  # revocado después de encolar
            self.base._cerrar(op, s.CANCELADO, SIN_AUTORIZACION_EVENTOS)
            return
        if vinculo.estado != s.VINCULADO:
            self.base._volver(op, s.PENDIENTE, s.ESPERA_VINCULO, en=ESPERA)
            return
        mascota = await self.repo.vinculo_mascota(fila.pet_id)
        if mascota is None or mascota.estado == m.DESVINCULADA:
            self.base._cerrar(op, s.CANCELADO, m.MASCOTA_DESVINCULADA)
            return
        if not mascota.hcvet_mascota_id:  # la mascota aún no está en HCVet: espera sin gastar intentos
            self.base._volver(op, s.PENDIENTE, ESPERA_MASCOTA, en=ESPERA)
            return
        if op.tipo == s.REGISTRO_HISTORIAL:
            await self._registrar(op, fila, mascota.hcvet_mascota_id)
        elif op.tipo == s.ANULACION_HISTORIAL:
            await self._anular(op, fila, mascota.hcvet_mascota_id)
        elif op.tipo == s.CORRECCION_HISTORIAL:
            await self._corregir(op, fila, mascota.hcvet_mascota_id)
        else:
            self.base._cerrar(op, s.FALLIDO, s.RECHAZADO, "Tipo de operación desconocido.")

    # --- tipos ---

    async def _cuerpo(self, op, record_id: UUID) -> Optional[dict]:
        """El cuerpo del primer intento se guarda: cada reintento lleva el mismo con la misma clave (HCVet D-112)."""
        cuerpo = op.payload.get("cuerpo")
        if cuerpo is None:
            record = await self.repo.registro_paku(record_id)
            if record is None:
                return None
            cuerpo = h.cuerpo(record)
            op.payload = {**op.payload, "cuerpo": cuerpo}
        op.intentos += 1
        await self.repo.guardar_operacion(op)
        await self.repo.confirmar()
        return cuerpo

    async def _registrar(self, op, fila: HcvetRegistroModel, mascota_id: int) -> None:
        if fila.hcvet_id:
            self.base._cerrar(op, s.SINCRONIZADO, None, id_externo=str(fila.hcvet_id))
            return
        if fila.estado in (h.ANULADO, h.CANCELADO):
            self.base._cerrar(op, s.CANCELADO, REGISTRO_ELIMINADO)
            return
        if op.intentos == 0 and op.tipo == s.REGISTRO_HISTORIAL and any(
            o.estado in s.ABIERTOS
            for o in _del_registro(await self.repo.operaciones(fila.user_id), fila.record_id)
            if o.tipo in (s.ANULACION_HISTORIAL, s.CORRECCION_HISTORIAL)
        ):
            # Se anuló o corrigió en Paku antes de enviarse: no se manda algo que habría que anular enseguida.
            await self._estado(fila, h.CANCELADO)
            self.base._cerrar(op, s.CANCELADO, REGISTRO_ELIMINADO)
            return
        cuerpo = await self._cuerpo(op, fila.record_id)
        if cuerpo is None:
            self.base._cerrar(op, s.CANCELADO, REGISTRO_ELIMINADO)
            return
        try:
            registrado = await self.cliente.registrar_historial(fila.entidad, mascota_id, cuerpo,
                                                                clave_idempotencia=op.clave_idempotencia)
        except ErrorHcvet as error:
            if error.tipo == CONFLICTO and await self._recuperar(fila, mascota_id, cuerpo["referencia_externa"]):
                self.base._cerrar(op, s.SINCRONIZADO, None, id_externo=str(fila.hcvet_id))
                return
            await self._fallo(op, fila, error)
            return
        await self._sincronizado(fila, int(registrado["id"]))
        self.base._cerrar(op, s.SINCRONIZADO, None, id_externo=str(fila.hcvet_id))

    async def _recuperar(self, fila, mascota_id: int, referencia: str) -> bool:
        """409 por referencia ya registrada (un intento anterior sin respuesta, fuera de la ventana de idempotencia):
        se adopta el registro existente en vez de duplicarlo."""
        try:
            vigentes = await self.cliente.listar_historial(fila.entidad, mascota_id)
        except (ErrorHcvet, HcvetNoConfigurado):
            return False
        existente = next((r for r in vigentes if r.get("referencia_externa") == referencia), None)
        if existente is None:
            return False
        await self._sincronizado(fila, int(existente["id"]))
        return True

    async def _anular(self, op, fila: HcvetRegistroModel, mascota_id: int) -> None:
        if fila.estado in (h.ANULADO, h.CORREGIDO, h.CANCELADO):
            self.base._cerrar(op, s.SINCRONIZADO, None)
            return
        if not fila.hcvet_id:
            if await self._cancelar_envio_pendiente(fila):
                self.base._cerrar(op, s.SINCRONIZADO, None)
            else:  # el alta está en curso: se espera su resultado para no dejar un evento vivo en HCVet
                self.base._volver(op, s.PENDIENTE, m.ESPERA_REGISTRO, en=ESPERA)
            return
        op.intentos += 1
        try:
            await self.cliente.anular_historial(fila.entidad, mascota_id, fila.hcvet_id,
                                                op.payload.get("motivo") or MOTIVO_ELIMINADO,
                                                clave_idempotencia=op.clave_idempotencia)
        except ErrorHcvet as error:
            if error.tipo != CONFLICTO:  # 409: ya estaba anulado, que es lo que se quería
                await self.base._fallo(op, None, error, afecta_vinculo=False)
                return
        await self._estado(fila, h.ANULADO)
        self.base._cerrar(op, s.SINCRONIZADO, None)

    async def _corregir(self, op, anterior: HcvetRegistroModel, mascota_id: int) -> None:
        nuevo = await self.repo.vinculo_registro(UUID(op.payload["nuevo_record_id"]))
        if nuevo is None:
            self.base._cerrar(op, s.CANCELADO, REGISTRO_ELIMINADO)
            return
        if not anterior.hcvet_id:
            if await self._cancelar_envio_pendiente(anterior):
                # El anterior nunca llegó a HCVet: el nuevo se registra como alta, en esta misma operación.
                op.tipo, op.payload = s.REGISTRO_HISTORIAL, {"record_id": str(nuevo.record_id)}
                await self._registrar(op, nuevo, mascota_id)
            else:
                self.base._volver(op, s.PENDIENTE, m.ESPERA_REGISTRO, en=ESPERA)
            return
        cuerpo = await self._cuerpo(op, nuevo.record_id)
        if cuerpo is None:
            self.base._cerrar(op, s.CANCELADO, REGISTRO_ELIMINADO)
            return
        try:
            corregido = await self.cliente.corregir_historial(anterior.entidad, mascota_id, anterior.hcvet_id, cuerpo,
                                                              clave_idempotencia=op.clave_idempotencia)
        except ErrorHcvet as error:
            await self._fallo(op, nuevo, error)
            return
        await self._estado(anterior, h.CORREGIDO)
        await self._sincronizado(nuevo, int(corregido["id"]))
        self.base._cerrar(op, s.SINCRONIZADO, None, id_externo=str(nuevo.hcvet_id))

    # --- auxiliares ---

    async def _cancelar_envio_pendiente(self, fila: HcvetRegistroModel) -> bool:
        """Cancela el alta si nunca se intentó (o ya terminó sin llegar). False si hay un intento cuyo resultado se
        desconoce: podría haber llegado a HCVet."""
        ops = _del_registro(await self.repo.operaciones(fila.user_id), fila.record_id, s.REGISTRO_HISTORIAL)
        for o in ops:
            # Resultado desconocido: enviada sin respuesta, o falla temporal (pudo llegar). Un rechazo permanente no.
            desconocido = o.estado == s.SINCRONIZANDO or (o.estado == s.FALLIDO and o.reintentable) or (
                o.estado in (s.PENDIENTE, s.BLOQUEADO) and o.intentos > 0)
            if desconocido:
                return False
        ahora = self.base.ahora()
        for o in ops:
            if o.estado in s.ABIERTOS:
                o.estado, o.motivo, o.reintentable, o.proximo_intento_en, o.actualizado_en = (
                    s.CANCELADO, REGISTRO_ELIMINADO, False, None, ahora)
                await self.repo.guardar_operacion(o)
        await self._estado(fila, h.CANCELADO)
        return True

    async def _sincronizado(self, fila, hcvet_id: int) -> None:
        ahora = self.base.ahora()
        fila.hcvet_id, fila.estado, fila.motivo, fila.sincronizado_en, fila.actualizado_en = (
            hcvet_id, h.SINCRONIZADO, None, ahora, ahora)
        await self.repo.guardar_vinculo_registro(fila)

    async def _estado(self, fila, estado: str) -> None:
        fila.estado, fila.actualizado_en = estado, self.base.ahora()
        await self.repo.guardar_vinculo_registro(fila)

    async def _fallo(self, op, fila, error: ErrorHcvet) -> None:
        await self.base._fallo(op, None, error, afecta_vinculo=False)
        if op.estado == s.FALLIDO and op.reintentable:
            fila.estado = h.PENDIENTE
        else:
            fila.estado = h.CONFLICTO if op.estado == s.CONFLICTO else h.FALLIDO
        fila.motivo, fila.actualizado_en = op.motivo, self.base.ahora()
        await self.repo.guardar_vinculo_registro(fila)
