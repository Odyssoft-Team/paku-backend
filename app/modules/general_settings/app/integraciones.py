"""Estado de conexión con HCVet y Datos Perú para Paku Admin (feature 0029). Nunca expone credenciales.

- HCVet: ``GET {HCVET_URL}/centros/actual`` con la API Key (solo lectura). Confirma a la vez que el servicio responde y
  que la clave es válida, y devuelve el nombre de la plataforma dueña de la clave.
- Datos Perú: ``GET {DATOSPERU_URL}/health`` (sin credencial). Datos Perú no tiene una ruta que valide la clave de
  cliente sin consumir una consulta de DNI, así que de la clave solo se informa si está configurada.

De cada URL solo se muestra el host. Las respuestas no incluyen la clave ni parte de ella.
"""
from __future__ import annotations

from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from app.core.settings import settings
from app.modules.hcvet.infra.cliente import ClienteHcvet, ConfiguracionHcvet, ErrorHcvet

TIMEOUT_SEGUNDOS = 5.0

OK = "ok"
NO_CONFIGURADO = "no_configurado"
CLAVE_RECHAZADA = "clave_rechazada"
NO_DISPONIBLE = "no_disponible"
ERROR = "error"


def _host(url: str) -> Optional[str]:
    return urlparse(url).netloc or None if url else None


async def estado_hcvet(*, transport: Optional[httpx.AsyncBaseTransport] = None) -> dict[str, Any]:
    config = ConfiguracionHcvet(settings.HCVET_URL, settings.HCVET_API_KEY, min(settings.HCVET_TIMEOUT_SEGUNDOS,
                                                                                TIMEOUT_SEGUNDOS))
    resultado: dict[str, Any] = {
        "servicio": "hcvet",
        "host": _host(config.url),
        "url_configurada": bool(config.url),
        "clave_configurada": bool(config.api_key),
        "integracion_activa": settings.HCVET_INTEGRACION_ACTIVA,
        "estado": NO_CONFIGURADO,
        "detalle": None,
        "plataforma": None,
    }
    if not config.completa:
        resultado["detalle"] = "Falta HCVET_URL o HCVET_API_KEY en el entorno del backend."
        return resultado
    try:
        centro = await ClienteHcvet(config, transport=transport).centro_actual()
    except ErrorHcvet as error:
        if error.status == 401:
            resultado["estado"], resultado["detalle"] = CLAVE_RECHAZADA, error.mensaje
        elif error.reintentable:
            resultado["estado"], resultado["detalle"] = NO_DISPONIBLE, error.mensaje
        else:
            resultado["estado"], resultado["detalle"] = ERROR, error.mensaje
        return resultado
    resultado["estado"] = OK
    resultado["plataforma"] = centro.get("nombre_comercial")
    return resultado


async def estado_datosperu(*, transport: Optional[httpx.AsyncBaseTransport] = None) -> dict[str, Any]:
    url = settings.DATOSPERU_URL
    resultado: dict[str, Any] = {
        "servicio": "datosperu",
        "host": _host(url),
        "url_configurada": bool(url),
        "clave_configurada": bool(settings.DATOSPERU_API_KEY),
        "dni_obligatorio": settings.DNI_OBLIGATORIO,
        "estado": NO_CONFIGURADO,
        "detalle": None,
    }
    if not url or not settings.DATOSPERU_API_KEY:
        resultado["detalle"] = "Falta DATOSPERU_URL o DATOSPERU_API_KEY en el entorno del backend."
        return resultado
    try:
        async with httpx.AsyncClient(timeout=min(settings.DATOSPERU_TIMEOUT_SEGUNDOS, TIMEOUT_SEGUNDOS),
                                     transport=transport) as http:
            respuesta = await http.get(url + "/health")
    except httpx.HTTPError:
        resultado["estado"], resultado["detalle"] = NO_DISPONIBLE, "No se pudo conectar con Datos Perú."
        return resultado
    if respuesta.status_code != 200:
        resultado["estado"], resultado["detalle"] = NO_DISPONIBLE, f"Datos Perú respondió {respuesta.status_code}."
        return resultado
    resultado["estado"] = OK
    resultado["detalle"] = "Servicio disponible. La clave se valida en la primera consulta de DNI (no gasta consultas aquí)."
    return resultado
