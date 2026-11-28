"""Historial consolidado (feature 0031, REQUIREMENTS §9.5): lo de Paku más lo de otros establecimientos traído de HCVet.

Función pura: recibe los registros locales ya filtrados (los primeros ``offset + limit``) y la vista de HCVet, aplica a
la vista los mismos filtros, ordena del más reciente al más antiguo (como el listado actual) y pagina.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional


def _utc(momento: datetime) -> datetime:
    return momento if momento.tzinfo else momento.replace(tzinfo=timezone.utc)


def filtrar_externos(
    externos: list[dict[str, Any]], *, type: Optional[str], date_from: Optional[datetime],
    date_to: Optional[datetime], role: Optional[str],
) -> list[dict[str, Any]]:
    if role is not None and role != "external":
        return []
    salida = []
    for r in externos:
        if type is not None and r["type"] != type:
            continue
        if date_from is not None and _utc(r["occurred_at"]) < _utc(date_from):
            continue
        if date_to is not None and _utc(r["occurred_at"]) > _utc(date_to):
            continue
        salida.append(r)
    return salida


def mezclar(locales: list[dict[str, Any]], externos: list[dict[str, Any]], *, limit: int, offset: int
            ) -> list[dict[str, Any]]:
    """Orden cronológico inverso y estable (a igual fecha, primero lo de Paku); luego la página pedida."""
    todos = sorted(
        [(r, 0) for r in locales] + [(r, 1) for r in externos],
        key=lambda par: (-_utc(par[0]["occurred_at"]).timestamp(), par[1]),
    )
    return [r for r, _ in todos][offset:offset + limit]
