"""Feature 0031: historial clínico de Paku en HCVet (bloque E). HCVet simulado con httpx.MockTransport; sin base de
datos ni llamadas o credenciales reales."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException

from app.modules.hcvet.app import historial as servicio_historial
from app.modules.hcvet.app.historial import ServicioHistorialHcvet
from app.modules.hcvet.domain import consentimientos as c
from app.modules.hcvet.domain import historial as h
from app.modules.hcvet.domain import sincronizacion as s
from app.modules.hcvet.infra.models import HcvetMascotaModel
from app.modules.pet_records.app.use_cases_impl.correct_record import CorrectRecord
from app.modules.pet_records.app.use_cases_impl.delete_record import registro_modificable
from app.modules.pet_records.domain.consolidado import filtrar_externos, mezclar
from app.modules.pet_records.domain.record import RecordType
from test_integracion_hcvet import AHORA, ALTA_OK, HcvetSimulado, correr, procesador, servicio, usuario
from test_mascotas_hcvet import RepoMascotas

OCURRIDO = datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc)


class RepoHistorial(RepoMascotas):
    def __init__(self):
        super().__init__()
        self.records: dict = {}
        self.filas_r: dict = {}

    def agregar_record(self, pet, tipo="vaccine", rol="owner", **data):
        datos = data or {"vaccine_name": "Antirrábica", "next_dose_date": "2027-11-20"}
        r = SimpleNamespace(id=uuid4(), pet_id=pet.id, type=tipo, title=f"Registro {tipo}", occurred_at=OCURRIDO,
                            recorded_by_role=rol, recorded_by_user_id=pet.owner_id, data=datos, deleted_at=None)
        self.records[r.id] = r
        return r

    async def registro_paku(self, record_id):
        return self.records.get(record_id)

    async def vinculo_registro(self, record_id):
        return self.filas_r.get(record_id)

    async def vinculos_registros(self, record_ids):
        return [f for k, f in self.filas_r.items() if k in record_ids]

    async def guardar_vinculo_registro(self, fila):
        self.filas_r[fila.record_id] = fila

    def de_registro(self, record_id, tipo=None):
        return [o for o in self.ops if o.entidad == s.ENTIDAD_REGISTRO and o.payload.get("record_id") == str(record_id)
                and (tipo is None or o.tipo == tipo)]


@pytest.fixture(autouse=True)
def _cache():
    servicio_historial.limpiar_cache()
    yield
    servicio_historial.limpiar_cache()


def preparado(decisiones=None, hcvet_mascota_id=321):
    """Cliente con la integración autorizada, vinculado (acceso completo) y una mascota en HCVet."""
    repo = RepoHistorial()
    u = repo.agregar_usuario(usuario())
    todas = {t: True for t in c.TIPOS} | (decisiones or {})
    correr(servicio(repo).decidir(u.id, [c.Decision(t, v, c.VERSION_TEXTOS) for t, v in todas.items()],
                                  canal="web", ip=None, user_agent=None))
    correr(procesador(repo, HcvetSimulado({("POST", "/propietarios"): ALTA_OK})).procesar())
    pet = repo.agregar_pet(u.id)
    repo.vinculos_m[pet.id] = HcvetMascotaModel(pet_id=pet.id, user_id=u.id, hcvet_mascota_id=hcvet_mascota_id,
                                                origen="paku", estado="sincronizado" if hcvet_mascota_id else "pendiente")
    return repo, u, pet


def hist(repo, hcvet=None, activa=True):
    return ServicioHistorialHcvet(repo, activa=activa, cliente=hcvet.cliente() if hcvet else None, ahora=lambda: AHORA)


def evento_ok(id_=900):
    return httpx.Response(201, json={"id": id_})


# --- Mapeo (§9.3) sin pérdida de información ---

def test_todos_los_tipos_de_paku_tienen_destino_en_hcvet():
    for tipo in RecordType:
        assert tipo.value == h.PESO or tipo.value in h.TIPO_A_HCVET
    assert "otro" not in h.TIPO_A_HCVET.values()  # sin usar «otro» para resolver incompatibilidades


def test_vacuna_declarada_por_el_dueno():
    r = SimpleNamespace(id=uuid4(), type="vaccine", title="Vacuna: Antirrábica", occurred_at=OCURRIDO,
                        recorded_by_role="owner", data={"vaccine_name": "Antirrábica", "next_dose_date": "2027-11-20",
                                                        "vet_name": "Dra. Ruiz"})
    cuerpo = h.cuerpo(r)
    assert cuerpo["tipo"] == "vacuna" and cuerpo["fecha_evento"] == "2026-11-20"
    assert cuerpo["fecha_proxima"] == "2027-11-20"
    assert cuerpo["autor_tipo"] == "propietario" and "profesional" not in cuerpo  # no se presenta como certificada
    assert cuerpo["datos"]["vet_name"] == "Dra. Ruiz" and cuerpo["datos"]["paku"]["tipo"] == "vaccine"
    assert cuerpo["referencia_externa"] == f"paku:pet_record:{r.id}"


def test_bano_del_groomer_conserva_el_tipo_y_el_profesional():
    r = SimpleNamespace(id=uuid4(), type="bath", title="Baño", occurred_at=OCURRIDO, recorded_by_role="groomer",
                        data={"performed_by": "Luis"})
    cuerpo = h.cuerpo(r)
    assert (cuerpo["tipo"], cuerpo["autor_tipo"], cuerpo["profesional"]) == ("bano_grooming", "groomer", "Luis")
    assert cuerpo["datos"]["paku"]["tipo"] == "bath"


@pytest.mark.parametrize("tipo, data, esperado, descripcion", [
    ("nutrition", {"food_brand": "X", "food_type": "seco"}, "nutricion", None),
    ("note", {"text": "Come poco"}, "nota", "Come poco"),
    ("check_up", {"vet_name": "V", "diagnosis": "Otitis"}, "consulta", "Otitis"),
])
def test_tipos_y_descripcion(tipo, data, esperado, descripcion):
    r = SimpleNamespace(id=uuid4(), type=tipo, title="t", occurred_at=OCURRIDO, recorded_by_role="admin", data=data)
    cuerpo = h.cuerpo(r)
    assert cuerpo["tipo"] == esperado and cuerpo.get("descripcion") == descripcion
    assert cuerpo["autor_tipo"] == "administrativo"


def test_el_peso_va_al_historial_de_pesos():
    r = SimpleNamespace(id=uuid4(), type="weight_record", title="Peso", occurred_at=OCURRIDO,
                        recorded_by_role="groomer", data={"weight_kg": 12.5, "performed_by": "Luis"})
    assert h.cuerpo(r) == {"peso_kg": "12.500", "fecha": "2026-11-20", "autor_tipo": "groomer",
                           "referencia_externa": f"paku:pet_record:{r.id}", "profesional": "Luis"}


def test_la_fecha_del_evento_es_la_de_lima():
    r = SimpleNamespace(id=uuid4(), type="note", title="n", occurred_at=datetime(2026, 11, 21, 3, tzinfo=timezone.utc),
                        recorded_by_role="owner", data={"text": "x"})
    assert h.cuerpo(r)["fecha_evento"] == "2026-11-20"


# --- Envío con la cola (§9.2, §11) ---

def test_sin_consentimiento_de_registro_de_eventos_no_se_envia():
    repo, u, pet = preparado({c.REGISTRO_EVENTOS: False})
    r = repo.agregar_record(pet)
    assert correr(hist(repo).al_registrar(r.id)) is False and repo.de_registro(r.id) == []


def test_mascota_sin_vincular_no_se_envia():
    repo, u, pet = preparado()
    del repo.vinculos_m[pet.id]
    r = repo.agregar_record(pet)
    assert correr(hist(repo).al_registrar(r.id)) is False


def test_registra_el_evento_con_idempotency_key_y_referencia():
    repo, u, pet = preparado()
    r = repo.agregar_record(pet)
    assert correr(hist(repo).al_registrar(r.id)) is True
    hcvet = HcvetSimulado({("POST", "/mascotas/321/eventos"): evento_ok(900)})
    correr(procesador(repo, hcvet).procesar())
    (op,) = repo.de_registro(r.id)
    assert op.estado == s.SINCRONIZADO and repo.filas_r[r.id].hcvet_id == 900
    assert hcvet.solicitudes[-1].headers["Idempotency-Key"] == op.clave_idempotencia
    assert hcvet.cuerpos("POST", "/mascotas/321/eventos")[0]["referencia_externa"] == h.referencia(r.id)


def test_el_peso_se_envia_a_pesos_sin_tocar_cobros():
    repo, u, pet = preparado()
    r = repo.agregar_record(pet, "weight_record", "groomer", weight_kg=14.2, performed_by="Luis")
    correr(hist(repo).al_registrar(r.id))
    hcvet = HcvetSimulado({("POST", "/mascotas/321/pesos"): evento_ok(55)})
    correr(procesador(repo, hcvet).procesar())
    assert repo.filas_r[r.id].hcvet_id == 55
    assert [q.url.path for q in hcvet.solicitudes if q.method == "POST"][-1] == "/v1/mascotas/321/pesos"


def test_espera_a_que_la_mascota_este_en_hcvet():
    repo, u, pet = preparado(hcvet_mascota_id=None)
    r = repo.agregar_record(pet)
    correr(hist(repo).al_registrar(r.id))
    hcvet = HcvetSimulado()
    correr(procesador(repo, hcvet).procesar())
    (op,) = repo.de_registro(r.id)
    assert (op.estado, op.motivo, op.intentos) == (s.PENDIENTE, servicio_historial.ESPERA_MASCOTA, 0)
    assert not [q for q in hcvet.solicitudes if "eventos" in q.url.path]


def test_reintento_con_la_misma_clave_y_el_mismo_cuerpo():
    repo, u, pet = preparado()
    r = repo.agregar_record(pet)
    correr(hist(repo).al_registrar(r.id))
    hcvet = HcvetSimulado({("POST", "/mascotas/321/eventos"): [httpx.Response(503), evento_ok(901)]})
    from test_integracion_hcvet import Reloj

    reloj = Reloj()
    correr(procesador(repo, hcvet, reloj).procesar())
    assert repo.filas_r[r.id].estado == h.PENDIENTE
    r.title = "cambiado"
    reloj.avanzar(minutes=2)
    correr(procesador(repo, hcvet, reloj).procesar())
    primero, segundo = hcvet.cuerpos("POST", "/mascotas/321/eventos")
    assert primero == segundo
    assert len({q.headers["Idempotency-Key"] for q in hcvet.solicitudes if q.url.path.endswith("/eventos")}) == 1
    assert repo.filas_r[r.id].hcvet_id == 901


def test_un_409_por_referencia_adopta_el_existente_sin_duplicar():
    repo, u, pet = preparado()
    r = repo.agregar_record(pet)
    correr(hist(repo).al_registrar(r.id))
    hcvet = HcvetSimulado({
        ("POST", "/mascotas/321/eventos"): httpx.Response(409, json={"detail": "referencia"}),
        ("GET", "/mascotas/321/eventos"): httpx.Response(200, json=[{"id": 777, "referencia_externa": h.referencia(r.id)}]),
    })
    correr(procesador(repo, hcvet).procesar())
    assert repo.filas_r[r.id].hcvet_id == 777 and repo.de_registro(r.id)[0].estado == s.SINCRONIZADO


# --- Anulación y corrección (§9.6) ---

def _sincronizado(repo, pet, hcvet_id=900, **kw):
    r = repo.agregar_record(pet, **kw)
    correr(hist(repo).al_registrar(r.id))
    correr(procesador(repo, HcvetSimulado({("POST", "/mascotas/321/eventos"): evento_ok(hcvet_id)})).procesar())
    return r


def test_eliminar_en_paku_anula_en_hcvet_con_motivo():
    repo, u, pet = preparado()
    r = _sincronizado(repo, pet)
    assert correr(hist(repo).al_anular(r.id)) is True
    hcvet = HcvetSimulado({("POST", "/mascotas/321/eventos/900/anulacion"): httpx.Response(200, json={})})
    correr(procesador(repo, hcvet).procesar())
    assert hcvet.cuerpos("POST", "/mascotas/321/eventos/900/anulacion") == [{"motivo": "Eliminado en Paku"}]
    assert repo.filas_r[r.id].estado == h.ANULADO
    assert not [q for q in hcvet.solicitudes if q.method == "DELETE"]


def test_anular_algo_que_nunca_se_envio_solo_cancela():
    repo, u, pet = preparado()
    r = repo.agregar_record(pet)
    correr(hist(repo).al_registrar(r.id))
    correr(hist(repo).al_anular(r.id))
    hcvet = HcvetSimulado()
    correr(procesador(repo, hcvet).procesar())
    assert hcvet.solicitudes == [] or all("eventos" not in q.url.path for q in hcvet.solicitudes)
    assert repo.filas_r[r.id].estado == h.CANCELADO
    assert repo.de_registro(r.id, s.REGISTRO_HISTORIAL)[0].estado == s.CANCELADO


def test_anular_espera_si_el_alta_pudo_haber_llegado():
    repo, u, pet = preparado()
    r = repo.agregar_record(pet)
    correr(hist(repo).al_registrar(r.id))
    correr(procesador(repo, HcvetSimulado({("POST", "/mascotas/321/eventos"): httpx.Response(503)})).procesar())
    correr(hist(repo).al_anular(r.id))
    correr(procesador(repo, HcvetSimulado({("POST", "/mascotas/321/eventos"): httpx.Response(503)})).procesar())
    (anulacion,) = repo.de_registro(r.id, s.ANULACION_HISTORIAL)
    assert anulacion.estado == s.PENDIENTE and repo.filas_r[r.id].estado != h.CANCELADO


def test_corregir_crea_otro_en_hcvet_y_marca_el_anterior():
    repo, u, pet = preparado()
    r = _sincronizado(repo, pet)
    nuevo = repo.agregar_record(pet)
    correr(hist(repo).al_corregir(r.id, nuevo.id))
    hcvet = HcvetSimulado({("POST", "/mascotas/321/eventos/900/correccion"): httpx.Response(201, json={"id": 901})})
    correr(procesador(repo, hcvet).procesar())
    assert repo.filas_r[r.id].estado == h.CORREGIDO
    assert (repo.filas_r[nuevo.id].hcvet_id, repo.filas_r[nuevo.id].corrige_record_id) == (901, r.id)
    assert hcvet.cuerpos("POST", "/mascotas/321/eventos/900/correccion")[0]["referencia_externa"] == h.referencia(nuevo.id)


def test_corregir_algo_que_no_llego_lo_registra_como_nuevo():
    repo, u, pet = preparado()
    r = repo.agregar_record(pet)
    correr(hist(repo).al_registrar(r.id))
    nuevo = repo.agregar_record(pet)
    correr(hist(repo).al_corregir(r.id, nuevo.id))
    hcvet = HcvetSimulado({("POST", "/mascotas/321/eventos"): evento_ok(902)})
    correr(procesador(repo, hcvet).procesar())
    assert repo.filas_r[r.id].estado == h.CANCELADO and repo.filas_r[nuevo.id].hcvet_id == 902
    assert len(hcvet.cuerpos("POST", "/mascotas/321/eventos")) == 1


def test_revocar_la_integracion_cancela_los_envios():
    repo, u, pet = preparado()
    r = repo.agregar_record(pet)
    correr(hist(repo).al_registrar(r.id))
    correr(servicio(repo).decidir(u.id, [c.Decision(c.INTEGRACION, False, c.VERSION_TEXTOS)], canal="web", ip=None,
                                  user_agent=None))
    assert repo.de_registro(r.id)[0].estado == s.CANCELADO


def _revocar_eventos(repo, u):
    correr(servicio(repo).decidir(u.id, [c.Decision(c.REGISTRO_EVENTOS, False, c.VERSION_TEXTOS)], canal="web",
                                  ip=None, user_agent=None))


def test_con_el_registro_de_eventos_revocado_no_se_anula_ni_corrige():
    """HCVet D-113: Paku necesita la autorización del cliente; revocada, no modifica nada en HCVet."""
    repo, u, pet = preparado()
    r = _sincronizado(repo, pet)
    _revocar_eventos(repo, u)
    nuevo = repo.agregar_record(pet)
    assert correr(hist(repo).al_anular(r.id)) is False
    assert correr(hist(repo).al_corregir(r.id, nuevo.id)) is False
    assert repo.de_registro(r.id, s.ANULACION_HISTORIAL) == [] and repo.de_registro(r.id, s.CORRECCION_HISTORIAL) == []
    assert repo.filas_r[r.id].estado == h.SINCRONIZADO and nuevo.id not in repo.filas_r


def test_revocar_el_registro_de_eventos_cancela_lo_encolado():
    repo, u, pet = preparado()
    r = repo.agregar_record(pet)
    correr(hist(repo).al_registrar(r.id))
    _revocar_eventos(repo, u)
    hcvet = HcvetSimulado({("POST", "/mascotas/321/eventos"): evento_ok(903)})
    correr(procesador(repo, hcvet).procesar())
    (op,) = repo.de_registro(r.id)
    assert (op.estado, op.motivo) == (s.CANCELADO, servicio_historial.SIN_AUTORIZACION_EVENTOS)
    assert hcvet.cuerpos("POST", "/mascotas/321/eventos") == []


# --- Historial consolidado (§9.5) ---

OTROS = {
    ("GET", "/mascotas/321/eventos"): httpx.Response(200, json=[
        {"id": 1, "tipo": "consulta", "titulo": "Control", "fecha_evento": "2026-10-01",
         "fecha_registro": "2026-10-01T10:00:00+00:00", "descripcion": "Sano", "datos": None, "fecha_proxima": None,
         "registrante": {"tipo": "centro_veterinario", "centro_nombre": "Clínica Huellas", "profesional": "Dra. Ruiz"},
         "autor_tipo": "veterinario", "referencia_externa": None},
        {"id": 2, "tipo": "vacuna", "titulo": "De Paku", "fecha_evento": "2026-11-20",
         "fecha_registro": "2026-11-20T10:00:00+00:00", "datos": {}, "registrante": {"tipo": "centro_veterinario"},
         "referencia_externa": "paku:pet_record:x"},
    ]),
    ("GET", "/mascotas/321/pesos"): httpx.Response(200, json=[
        {"id": 3, "peso_kg": 12.3, "fecha": "2026-09-01", "registrante": {"tipo": "propietario", "dni": "1"}}]),
}


def test_consolidado_trae_lo_de_otros_establecimientos_sin_repetir_lo_de_paku():
    repo, u, pet = preparado()
    vista, estado = correr(hist(repo, HcvetSimulado(dict(OTROS))).externos(pet.id))
    assert estado == "ok" and len(vista) == 2
    consulta = next(v for v in vista if v["type"] == "check_up")
    assert (consulta["source"], consulta["origin_name"], consulta["author_type"], consulta["professional"]) == (
        "hcvet", "Clínica Huellas", "veterinario", "Dra. Ruiz")
    assert consulta["recorded_by_role"] == "external" and consulta["data"]["descripcion"] == "Sano"
    peso = next(v for v in vista if v["type"] == "weight_record")
    assert peso["author_type"] == "propietario" and peso["data"] == {"weight_kg": 12.3}


def test_consolidado_usa_cache():
    repo, u, pet = preparado()
    hcvet = HcvetSimulado(dict(OTROS))
    correr(hist(repo, hcvet).externos(pet.id))
    correr(hist(repo, hcvet).externos(pet.id))
    assert len([q for q in hcvet.solicitudes if q.method == "GET"]) == 2  # eventos y pesos, una sola vez


@pytest.mark.parametrize("decisiones, activa, esperado", [
    ({c.HISTORIAL: False}, True, "sin_autorizacion"),
    ({}, False, "inactiva"),
])
def test_consolidado_respeta_la_autorizacion_y_el_interruptor(decisiones, activa, esperado):
    repo, u, pet = preparado(decisiones)
    hcvet = HcvetSimulado(dict(OTROS))
    assert correr(hist(repo, hcvet, activa=activa).externos(pet.id)) == ([], esperado)
    assert not [q for q in hcvet.solicitudes if q.method == "GET"]


def test_consolidado_con_hcvet_caido():
    repo, u, pet = preparado()
    hcvet = HcvetSimulado({("GET", "/mascotas/321/eventos"): httpx.ConnectError("caído")})
    assert correr(hist(repo, hcvet).externos(pet.id)) == ([], "no_disponible")


def test_mezcla_ordena_filtra_y_pagina():
    base = datetime(2026, 11, 1, tzinfo=timezone.utc)
    locales = [{"occurred_at": base + timedelta(days=d), "type": "note", "n": f"L{d}"} for d in (5, 1)]
    externos = [{"occurred_at": base + timedelta(days=d), "type": t, "n": f"E{d}"} for d, t in ((3, "vaccine"),
                                                                                                (0, "note"))]
    assert [r["n"] for r in mezclar(locales, externos, limit=3, offset=0)] == ["L5", "E3", "L1"]
    assert [r["n"] for r in mezclar(locales, externos, limit=3, offset=3)] == ["E0"]
    assert filtrar_externos(externos, type="vaccine", date_from=None, date_to=None, role=None) == [externos[0]]
    assert filtrar_externos(externos, type=None, date_from=None, date_to=None, role="owner") == []


# --- Pet-records: quién anula o corrige y el peso (§9.6, §10) ---

class _Repos:
    def __init__(self, record, owner_id):
        self.record, self.pet = record, SimpleNamespace(id=record.pet_id, owner_id=owner_id)
        self.creados, self.anulados = [], []

    async def get_by_id(self, _id, include_deleted=False):
        return self.record if _id == self.record.id else (self.pet if _id == self.pet.id else None)

    async def create(self, r):
        self.creados.append(r)
        return r

    async def soft_delete(self, record_id, when):
        self.anulados.append(record_id)
        return self.record


def _record(tipo=RecordType.note, autor=None):
    return SimpleNamespace(id=uuid4(), pet_id=uuid4(), type=tipo, recorded_by_user_id=autor, deleted_at=None)


def test_el_dueno_solo_anula_lo_que_registro():
    dueno = uuid4()
    ajeno = _record(autor=uuid4())  # p. ej. lo registró el groomer
    repos = _Repos(ajeno, dueno)
    with pytest.raises(HTTPException) as e:
        correr(registro_modificable(repos, repos, pet_id=ajeno.pet_id, record_id=ajeno.id, user_id=dueno, role="user"))
    assert e.value.status_code == 403
    propio = _record(autor=dueno)
    repos = _Repos(propio, dueno)
    assert correr(registro_modificable(repos, repos, pet_id=propio.pet_id, record_id=propio.id, user_id=dueno,
                                       role="user")) is propio
    assert correr(registro_modificable(repos, repos, pet_id=propio.pet_id, record_id=propio.id, user_id=uuid4(),
                                       role="admin")) is propio


def test_el_peso_no_se_corrige_y_el_tipo_no_cambia():
    dueno = uuid4()
    peso = _record(RecordType.weight_record, dueno)
    repos = _Repos(peso, dueno)
    with pytest.raises(HTTPException) as e:
        correr(CorrectRecord(repos, repos).execute(pet_id=peso.pet_id, record_id=peso.id, user_id=dueno, role="user",
                                                   type=RecordType.weight_record, occurred_at=OCURRIDO,
                                                   data={"weight_kg": 10}))
    assert e.value.status_code == 409 and repos.creados == []
    nota = _record(RecordType.note, dueno)
    repos = _Repos(nota, dueno)
    with pytest.raises(HTTPException) as e:
        correr(CorrectRecord(repos, repos).execute(pet_id=nota.pet_id, record_id=nota.id, user_id=dueno, role="user",
                                                   type=RecordType.vaccine, occurred_at=OCURRIDO, data={}))
    assert e.value.status_code == 422


def test_corregir_crea_uno_nuevo_y_anula_el_anterior():
    dueno = uuid4()
    nota = _record(RecordType.note, dueno)
    repos = _Repos(nota, dueno)
    anterior, nuevo = correr(CorrectRecord(repos, repos).execute(
        pet_id=nota.pet_id, record_id=nota.id, user_id=dueno, role="user", type=RecordType.note,
        occurred_at=OCURRIDO, data={"text": "corregido"}))
    assert repos.anulados == [nota.id] and nuevo.data == {"text": "corregido"} and nuevo.id != nota.id
