"""Interruptores de funcionalidad administrables desde Paku Admin (feature 0029).

El valor vive en ``general_settings`` (configuración persistente). Aquí se guarda la copia en memoria que lee el código
síncrono (``settings.DNI_OBLIGATORIO``, ``settings.HCVET_INTEGRACION_ACTIVA``). La refrescan:

- el middleware de cada petición, como máximo cada ``TTL_SEGUNDOS`` (``general_settings.app.flags.refrescar``);
- el job de HCVet antes de procesar la cola;
- el cambio desde Paku Admin, de inmediato en el proceso que lo atiende.

Así un cambio se aplica sin reiniciar el backend (en otro proceso, a más tardar en ``TTL_SEGUNDOS``). Mientras no se
haya leído la base, o si la lectura falla sin un valor previo, ambos quedan **apagados** (valor seguro).
Este módulo no importa nada de la aplicación: lo usa ``core.settings``.
"""
from __future__ import annotations

import time

TTL_SEGUNDOS = 10.0

# clave en general_settings → valor por defecto (apagado).
INTERRUPTORES: dict[str, bool] = {
    "hcvet_integration_active": False,
    "dni_required": False,
}

_valores: dict[str, bool] = dict(INTERRUPTORES)
_leido_en: float | None = None


def valor(clave: str) -> bool:
    return _valores.get(clave, INTERRUPTORES[clave])


def fijar(clave: str, activo: bool) -> None:
    """Valor en memoria (tras leer la base, o en pruebas)."""
    if clave not in INTERRUPTORES:
        raise KeyError(clave)
    _valores[clave] = bool(activo)


def cargar(leidos: dict[str, object], *, ahora: float | None = None) -> None:
    """Reemplaza los valores con lo leído de la base; lo ausente vuelve al valor por defecto (apagado)."""
    global _leido_en
    for clave, defecto in INTERRUPTORES.items():
        v = leidos.get(clave)
        _valores[clave] = v if isinstance(v, bool) else defecto
    _leido_en = time.monotonic() if ahora is None else ahora


def vencido(*, ahora: float | None = None) -> bool:
    if _leido_en is None:
        return True
    return ((time.monotonic() if ahora is None else ahora) - _leido_en) >= TTL_SEGUNDOS


def reiniciar() -> None:
    """Vuelve a los valores por defecto y obliga a leer la base (pruebas)."""
    global _leido_en
    _valores.clear()
    _valores.update(INTERRUPTORES)
    _leido_en = None
