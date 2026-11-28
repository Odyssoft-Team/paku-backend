"""Historial clínico de Paku en HCVet (feature 0031, REQUIREMENTS §9 y §10). Funciones puras.

Mapeo de tipos (§9.3), validado contra el código de ambos sistemas:

| Paku (``pet_records.type``) | HCVet                     | Nota |
|-----------------------------|---------------------------|------|
| ``check_up``                | evento ``consulta``       | |
| ``vaccine``                 | evento ``vacuna``         | ``next_dose_date`` → ``fecha_proxima`` |
| ``deworming``               | evento ``desparasitacion``| ``next_due_date`` → ``fecha_proxima`` |
| ``medication``              | evento ``tratamiento``    | |
| ``bath``, ``grooming``      | evento ``bano_grooming``  | el tipo de Paku viaja en ``datos.paku.tipo`` |
| ``disease_condition``       | evento ``enfermedad``     | |
| ``surgery``                 | evento ``cirugia``        | |
| ``study_test``              | evento ``diagnostico``    | |
| ``nutrition``               | evento ``nutricion``      | tipo nuevo de HCVet (D-115), no ``otro`` |
| ``note``                    | evento ``nota``           | tipo nuevo de HCVet (D-115) |
| ``weight_record``           | **peso** (``/pesos``)     | historial clínico; el peso operativo sigue en Paku (§10) |

Sin pérdida de información: ``datos`` lleva **todo** el ``data`` de Paku más ``paku`` (tipo y título originales); el
título va recortado a 150 en ``titulo`` y completo en ``datos.paku.titulo``.

Procedencia y autoría (§9.4): HCVet guarda la plataforma (registrante = Paku), la fecha del evento y la de registro;
Paku declara el autor (``autor_tipo``: propietario, groomer, administrativo, automatizado) y la referencia de origen
(``referencia_externa = paku:pet_record:<id>``). Lo que declara un dueño no lleva ``profesional``: no se presenta como
certificado por un veterinario. El ``profesional`` solo se envía cuando lo registra el groomer (``performed_by``).
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from typing import Any, Optional
from uuid import NAMESPACE_URL, UUID, uuid5

from app.core.timezone import LIMA_TZ

TIPO_A_HCVET = {
    "check_up": "consulta",
    "vaccine": "vacuna",
    "deworming": "desparasitacion",
    "medication": "tratamiento",
    "bath": "bano_grooming",
    "grooming": "bano_grooming",
    "disease_condition": "enfermedad",
    "surgery": "cirugia",
    "study_test": "diagnostico",
    "nutrition": "nutricion",
    "note": "nota",
}
PESO = "weight_record"
# HCVet → Paku para mostrar el historial consolidado. ``otro`` de otros establecimientos se muestra como nota.
TIPO_DESDE_HCVET = {
    "consulta": "check_up",
    "vacuna": "vaccine",
    "desparasitacion": "deworming",
    "tratamiento": "medication",
    "bano_grooming": "grooming",
    "enfermedad": "disease_condition",
    "cirugia": "surgery",
    "diagnostico": "study_test",
    "nutricion": "nutrition",
    "nota": "note",
    "otro": "note",
}
AUTOR_DESDE_ROL = {"owner": "propietario", "groomer": "groomer", "admin": "administrativo", "system": "automatizado"}
PROXIMA = {"vaccine": "next_dose_date", "deworming": "next_due_date"}
DESCRIPCION = ("text", "diagnosis", "result_summary", "notes")
PREFIJO_REFERENCIA = "paku:"

# Estados del registro de Paku en HCVet.
PENDIENTE = "pendiente"
SINCRONIZADO = "sincronizado"
FALLIDO = "fallido"
CONFLICTO = "conflicto"
ANULADO = "anulado"
CORREGIDO = "corregido"
CANCELADO = "cancelado"  # no llegó a HCVet y ya no hace falta (se eliminó antes de enviarse)

ENTIDAD_EVENTO = "evento"
ENTIDAD_PESO = "peso"


def referencia(record_id: UUID) -> str:
    return f"{PREFIJO_REFERENCIA}pet_record:{record_id}"


def es_de_paku(referencia_externa: Optional[str]) -> bool:
    return bool(referencia_externa) and referencia_externa.startswith(PREFIJO_REFERENCIA)


def entidad(tipo: str) -> Optional[str]:
    if tipo == PESO:
        return ENTIDAD_PESO
    return ENTIDAD_EVENTO if tipo in TIPO_A_HCVET else None


def _valor(v: Any) -> Any:
    return getattr(v, "value", v)


def _fecha_lima(momento: datetime) -> date:
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=timezone.utc)
    return momento.astimezone(LIMA_TZ).date()


def _fecha(valor: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(valor)[:10]) if valor else None
    except ValueError:
        return None


def _comunes(record: Any) -> dict[str, Any]:
    rol = _valor(record.recorded_by_role)
    cuerpo: dict[str, Any] = {
        "autor_tipo": AUTOR_DESDE_ROL.get(rol),
        "referencia_externa": referencia(record.id),
    }
    datos = record.data or {}
    if rol == "groomer" and isinstance(datos.get("performed_by"), str) and datos["performed_by"].strip():
        cuerpo["profesional"] = datos["performed_by"].strip()[:150]
    return cuerpo


def cuerpo_evento(record: Any) -> dict[str, Any]:
    """POST /mascotas/{id}/eventos para un registro de Paku que no es de peso."""
    tipo = _valor(record.type)
    datos = dict(record.data or {})
    fecha_evento = _fecha_lima(record.occurred_at)
    cuerpo = {
        "tipo": TIPO_A_HCVET[tipo],
        "titulo": (record.title or "").strip()[:150] or None,
        "fecha_evento": fecha_evento.isoformat(),
        "datos": {**datos, "paku": {"tipo": tipo, "titulo": record.title}},
        **_comunes(record),
    }
    descripcion = next((datos[k] for k in DESCRIPCION if isinstance(datos.get(k), str) and datos[k].strip()), None)
    if descripcion:
        cuerpo["descripcion"] = descripcion.strip()
    proxima = _fecha(datos.get(PROXIMA.get(tipo, "")))
    if proxima and proxima > fecha_evento:
        cuerpo["fecha_proxima"] = proxima.isoformat()
    if cuerpo["titulo"] is None and "descripcion" not in cuerpo:
        cuerpo["titulo"] = tipo.replace("_", " ").capitalize()
    return cuerpo


def cuerpo_peso(record: Any) -> dict[str, Any]:
    """POST /mascotas/{id}/pesos: el peso clínico. No toca el peso operativo ni reglas comerciales de Paku (§10)."""
    peso = round(float((record.data or {})["weight_kg"]), 3)
    return {"peso_kg": f"{peso:.3f}", "fecha": _fecha_lima(record.occurred_at).isoformat(), **_comunes(record)}


def cuerpo(record: Any) -> dict[str, Any]:
    return cuerpo_peso(record) if _valor(record.type) == PESO else cuerpo_evento(record)


# --- HCVet → vista de Paku (historial consolidado, §9.5) ---


def id_local(entidad_hcvet: str, hcvet_id: int) -> UUID:
    """Id estable para mostrar un registro de HCVet con el contrato de Paku (no se guarda: no es una copia)."""
    return uuid5(NAMESPACE_URL, f"hcvet:{entidad_hcvet}:{hcvet_id}")


def _momento(fecha_texto: str) -> datetime:
    return datetime.combine(date.fromisoformat(fecha_texto), time(12, 0), tzinfo=LIMA_TZ)


def _autor(r: dict) -> Optional[str]:
    registrante = r.get("registrante") or {}
    return r.get("autor_tipo") or ("propietario" if registrante.get("tipo") == "propietario" else None)


def _origen(r: dict) -> Optional[str]:
    registrante = r.get("registrante") or {}
    return registrante.get("centro_nombre") or ("Propietario" if registrante.get("tipo") == "propietario" else None)


def evento_como_registro(evento: dict, pet_id: UUID) -> dict[str, Any]:
    datos = dict(evento.get("datos") or {})
    paku = datos.pop("paku", None) or {}
    tipo = paku.get("tipo") or TIPO_DESDE_HCVET.get(evento.get("tipo") or "", "note")
    for clave in ("descripcion", "fecha_proxima"):
        if evento.get(clave):
            datos.setdefault(clave, evento[clave])
    profesional = (evento.get("registrante") or {}).get("profesional")
    if profesional:
        datos.setdefault("profesional", profesional)
    datos["hcvet_tipo"] = evento.get("tipo")
    registrado = evento.get("fecha_registro")
    return _vista(id_local("evento", evento["id"]), pet_id, tipo, evento.get("titulo") or paku.get("titulo")
                  or evento.get("tipo", "").replace("_", " ").capitalize(), evento["fecha_evento"], registrado,
                  datos, evento, profesional)


def peso_como_registro(peso: dict, pet_id: UUID) -> dict[str, Any]:
    profesional = (peso.get("registrante") or {}).get("profesional")
    return _vista(id_local("peso", peso["id"]), pet_id, PESO, f"Peso registrado: {peso['peso_kg']} kg", peso["fecha"],
                  None, {"weight_kg": peso["peso_kg"]}, peso, profesional)


def _vista(id_: UUID, pet_id: UUID, tipo: str, titulo: str, fecha: str, registrado: Optional[str], datos: dict,
           original: dict, profesional: Optional[str]) -> dict[str, Any]:
    ocurrido = _momento(fecha)
    creado = datetime.fromisoformat(registrado) if registrado else ocurrido
    return {
        "id": id_,
        "pet_id": pet_id,
        "type": tipo,
        "title": titulo,
        "occurred_at": ocurrido,
        "created_at": creado,
        "updated_at": creado,
        "recorded_by_user_id": None,
        "recorded_by_role": "external",
        "recorded_by_name": _origen(original),
        "data": datos,
        "attachment_ids": [],
        "deleted_at": None,
        "source": "hcvet",
        "origin_name": _origen(original),
        "author_type": _autor(original),
        "professional": profesional,
        "hcvet_id": original["id"],
    }
