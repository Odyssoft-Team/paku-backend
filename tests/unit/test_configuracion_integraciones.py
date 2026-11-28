"""Feature 0029: interruptores en la configuración persistente, auditoría y estado de conexión. Sin base de datos ni
llamadas reales (httpx.MockTransport)."""
import asyncio
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException

from app.core import flags
from app.core.settings import settings
from app.modules.general_settings.app import integraciones
from app.modules.general_settings.app.use_cases import GetSettings, UpdateSettings
from app.modules.general_settings.domain.settings import FIELDS_BY_KEY, SettingInvalid, validate_value
from app.modules.general_settings.infra.models import GeneralSettingChangeModel, GeneralSettingModel
from app.modules.general_settings.infra.postgres_settings_repository import PostgresSettingsRepository

CLAVE_HCVET = "hcv_secreto_de_prueba_123"
CLAVE_DP = "dp_secreto_de_prueba_456"


def correr(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _limpiar():
    flags.reiniciar()
    yield
    flags.reiniciar()


class _RepoMemoria:
    def __init__(self, **guardados):
        self.guardados = dict(guardados)

    async def get_all(self):
        return dict(self.guardados)

    async def save(self, values, *, updated_by):
        for k, v in values.items():
            if v is None:
                self.guardados.pop(k, None)
            else:
                self.guardados[k] = v


class _SesionFalsa:
    """Lo que usa PostgresSettingsRepository.save."""

    def __init__(self, *filas: GeneralSettingModel):
        self.filas = {f.key: f for f in filas}
        self.agregados: list = []
        self.confirmada = False

    async def get(self, _modelo, clave):
        return self.filas.get(clave)

    def add(self, obj):
        self.agregados.append(obj)
        if isinstance(obj, GeneralSettingModel):
            self.filas[obj.key] = obj

    async def delete(self, obj):
        self.filas.pop(obj.key, None)

    async def commit(self):
        self.confirmada = True


# --- Interruptores ---

def test_los_interruptores_estan_apagados_por_defecto():
    assert settings.HCVET_INTEGRACION_ACTIVA is False and settings.DNI_OBLIGATORIO is False
    assert FIELDS_BY_KEY["hcvet_integration_active"].default is False
    assert FIELDS_BY_KEY["dni_required"].default is False
    assert FIELDS_BY_KEY["dni_required"].section == "integrations"


def test_lo_leido_de_la_base_se_aplica_y_lo_ausente_vuelve_a_apagado():
    flags.cargar({"hcvet_integration_active": True})
    assert settings.HCVET_INTEGRACION_ACTIVA is True and settings.DNI_OBLIGATORIO is False
    flags.cargar({})
    assert settings.HCVET_INTEGRACION_ACTIVA is False


def test_un_valor_no_booleano_en_la_base_no_enciende_nada():
    flags.cargar({"hcvet_integration_active": "true", "dni_required": 1})
    assert settings.HCVET_INTEGRACION_ACTIVA is False and settings.DNI_OBLIGATORIO is False


def test_la_copia_en_memoria_vence():
    assert flags.vencido()
    flags.cargar({}, ahora=100.0)
    assert not flags.vencido(ahora=100.0 + flags.TTL_SEGUNDOS - 1)
    assert flags.vencido(ahora=100.0 + flags.TTL_SEGUNDOS)


def test_solo_acepta_booleanos():
    assert validate_value("dni_required", True) is True
    assert validate_value("dni_required", False) is False
    assert validate_value("dni_required", None) is None  # vuelve al valor por defecto
    for malo in ("true", 1, 0):
        with pytest.raises(SettingInvalid):
            validate_value("hcvet_integration_active", malo)


def test_el_cambio_desde_admin_se_aplica_sin_reiniciar():
    repo = _RepoMemoria()
    valores = correr(UpdateSettings(repo=repo).execute({"hcvet_integration_active": True}, actor_id=uuid4()))
    assert valores["hcvet_integration_active"] is True
    assert settings.HCVET_INTEGRACION_ACTIVA is True  # sin reiniciar
    correr(UpdateSettings(repo=repo).execute({"hcvet_integration_active": None}, actor_id=uuid4()))
    assert settings.HCVET_INTEGRACION_ACTIVA is False


def test_un_cambio_invalido_no_cambia_nada():
    repo = _RepoMemoria()
    with pytest.raises(HTTPException) as e:
        correr(UpdateSettings(repo=repo).execute({"dni_required": True, "igv_percent": 500}, actor_id=uuid4()))
    assert e.value.status_code == 422
    assert repo.guardados == {} and settings.DNI_OBLIGATORIO is False


def test_get_settings_devuelve_los_interruptores():
    valores = correr(GetSettings(repo=_RepoMemoria(dni_required=True)).execute())
    assert valores["dni_required"] is True and valores["hcvet_integration_active"] is False


# --- Auditoría ---

def test_cada_cambio_queda_auditado_con_valor_anterior_y_autor():
    actor = uuid4()
    sesion = _SesionFalsa(GeneralSettingModel(key="dni_required", value=False))
    correr(PostgresSettingsRepository(session=sesion).save(
        {"dni_required": True, "hcvet_integration_active": True}, updated_by=actor))
    cambios = [o for o in sesion.agregados if isinstance(o, GeneralSettingChangeModel)]
    assert {(c.key, c.old_value, c.new_value, c.changed_by) for c in cambios} == {
        ("dni_required", False, True, actor),
        ("hcvet_integration_active", None, True, actor),
    }
    assert sesion.confirmada


def test_guardar_el_mismo_valor_no_audita():
    sesion = _SesionFalsa(GeneralSettingModel(key="dni_required", value=True))
    correr(PostgresSettingsRepository(session=sesion).save({"dni_required": True}, updated_by=uuid4()))
    assert not [o for o in sesion.agregados if isinstance(o, GeneralSettingChangeModel)]


def test_volver_al_valor_por_defecto_queda_auditado():
    sesion = _SesionFalsa(GeneralSettingModel(key="hcvet_integration_active", value=True))
    correr(PostgresSettingsRepository(session=sesion).save({"hcvet_integration_active": None}, updated_by=uuid4()))
    (cambio,) = [o for o in sesion.agregados if isinstance(o, GeneralSettingChangeModel)]
    assert (cambio.old_value, cambio.new_value) == (True, None)
    assert "hcvet_integration_active" not in sesion.filas


# --- Estado de conexión ---

@pytest.fixture
def configurado(monkeypatch):
    monkeypatch.setattr(settings, "HCVET_URL", "https://hcvet.ejemplo.test/v1")
    monkeypatch.setattr(settings, "HCVET_API_KEY", CLAVE_HCVET)
    monkeypatch.setattr(settings, "DATOSPERU_URL", "http://datosperu.ejemplo.test")
    monkeypatch.setattr(settings, "DATOSPERU_API_KEY", CLAVE_DP)


def _sin_claves(resultado: dict) -> None:
    texto = repr(resultado)
    assert CLAVE_HCVET not in texto and CLAVE_DP not in texto and "hcv_" not in texto


def test_hcvet_conectado_identifica_la_plataforma(configurado):
    vistas = []

    def responder(req: httpx.Request):
        vistas.append(req)
        return httpx.Response(200, json={"nombre_comercial": "Paku", "razon_social": "X", "ruc": "20615013898"})

    r = correr(integraciones.estado_hcvet(transport=httpx.MockTransport(responder)))
    assert r["estado"] == "ok" and r["plataforma"] == "Paku" and r["host"] == "hcvet.ejemplo.test"
    assert r["clave_configurada"] is True and r["integracion_activa"] is False
    assert vistas[0].method == "GET" and vistas[0].url.path == "/v1/centros/actual"
    _sin_claves(r)


def test_hcvet_con_clave_rechazada(configurado):
    r = correr(integraciones.estado_hcvet(transport=httpx.MockTransport(lambda _: httpx.Response(401))))
    assert r["estado"] == "clave_rechazada"
    _sin_claves(r)


def test_hcvet_caido(configurado):
    def falla(_):
        raise httpx.ConnectError("sin red")

    r = correr(integraciones.estado_hcvet(transport=httpx.MockTransport(falla)))
    assert r["estado"] == "no_disponible"


def test_sin_configurar_no_intenta_nada(monkeypatch):
    monkeypatch.setattr(settings, "HCVET_URL", "")
    monkeypatch.setattr(settings, "HCVET_API_KEY", "")
    monkeypatch.setattr(settings, "DATOSPERU_URL", "")

    def no_llamar(_):
        raise AssertionError("no debe llamar")

    assert correr(integraciones.estado_hcvet(transport=httpx.MockTransport(no_llamar)))["estado"] == "no_configurado"
    assert correr(integraciones.estado_datosperu(transport=httpx.MockTransport(no_llamar)))["estado"] == "no_configurado"


def test_datosperu_solo_consulta_health_sin_credencial(configurado):
    vistas = []

    def responder(req: httpx.Request):
        vistas.append(req)
        return httpx.Response(200, json={"status": "ok"})

    r = correr(integraciones.estado_datosperu(transport=httpx.MockTransport(responder)))
    assert r["estado"] == "ok" and r["clave_configurada"] is True and r["host"] == "datosperu.ejemplo.test"
    assert vistas[0].url.path == "/health" and "authorization" not in vistas[0].headers
    _sin_claves(r)


def test_datosperu_caido(configurado):
    r = correr(integraciones.estado_datosperu(transport=httpx.MockTransport(lambda _: httpx.Response(503))))
    assert r["estado"] == "no_disponible"
