"""Mascotas de Paku en HCVet (feature 0030, REQUIREMENTS §8). Funciones puras: sin base de datos ni HTTP.

Identidad (§8.1): la mascota se identifica en HCVet por el ``id`` que genera HCVet (``hcvet_mascota_id``), que no
cambia aunque cambie de propietario o de establecimiento. Paku conserva su propio ``pets.id`` (reservas, pagos,
historial, frontends): el vínculo ``hcvet_mascotas`` relaciona ambos sin reemplazar nada.

Matriz de datos generales (§8.4) — lo que viaja a HCVet:

| Paku (``pets``)  | HCVet (``mascotas``)  | Transformación                         | Sin dato en Paku          |
|------------------|-----------------------|----------------------------------------|---------------------------|
| ``name``         | ``nombre``            | recorte a 100                          | (obligatorio en ambos)    |
| ``species``      | ``especie``           | dog → perro, cat → gato                | (obligatorio en ambos)    |
| ``breed_name``   | ``raza``              | recorte a 100                          | se omite (HCVet D-109)    |
| ``sex``          | ``sexo``              | male → macho, female → hembra          | se omite                  |
| ``birth_date``   | ``fecha_nacimiento``  | fecha exacta                           | se omite (no se inventa)  |
| ``sterilized``   | ``esterilizado``      | igual                                  | se omite                  |
| —                | ``color``             | Paku no lo pide                        | se omite                  |
| —                | ``microchip``         | Paku no lo pide                        | se omite                  |
| dueño (users)    | principal             | ``dni_propietario_principal`` = DNI vinculado | —                  |

Al incorporar una mascota de HCVet se hace la transformación inversa; ``otro`` no se incorpora (Paku atiende perros
y gatos). Las razas de HCVet son texto libre: quedan en ``breed_name`` sin ``breed_id`` (el cliente puede elegir la
raza del catálogo después).

Datos que **no** viajan (§8.5), Paku los conserva:
- Operativos de grooming: tamaño, nivel de actividad, tipo de pelaje, comportamiento en el baño, tolera secado y corte
  de uñas, frecuencia de grooming, champú especial, perfume, recordatorios, notas.
- Proyección local de seguridad del servicio (operativos aunque tengan relación con la salud; se quedan en Paku y no
  reemplazan la historia clínica): sensibilidad de piel, reactivo, antecedentes de mordida, bozal, vacunas al día y
  antiparasitario (sí/no e intervalo).
- Clínicos (alergias, enfermedades, vacunas aplicadas, desparasitaciones, peso): son de la historia clínica y se
  integran en el bloque Pet-records; el peso tiene un tratamiento propio (§10).
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional

ESPECIE_A_HCVET = {"dog": "perro", "cat": "gato"}
ESPECIE_DESDE_HCVET = {v: k for k, v in ESPECIE_A_HCVET.items()}
SEXO_A_HCVET = {"male": "macho", "female": "hembra"}
SEXO_DESDE_HCVET = {v: k for k, v in SEXO_A_HCVET.items()}

# Estado del vínculo de una mascota de Paku con HCVet.
PENDIENTE = "pendiente"  # registro encolado (o esperando el vínculo del propietario)
SINCRONIZADO = "sincronizado"  # HCVet devolvió (o ya tenía) su identificador
FALLIDO = "fallido"
CONFLICTO = "conflicto"
DESVINCULADA = "desvinculada"  # el cliente la desvinculó o la eliminó en Paku; HCVet la conserva (§8.6)
ESTADOS = (PENDIENTE, SINCRONIZADO, FALLIDO, CONFLICTO, DESVINCULADA)

ORIGEN_PAKU = "paku"  # Paku la registró en HCVet
ORIGEN_HCVET = "hcvet"  # ya existía en HCVet y el cliente la incorporó o la vinculó

# Motivos (códigos estables, sin datos personales).
MASCOTA_ELIMINADA = "MASCOTA_ELIMINADA"
MASCOTA_DESVINCULADA = "MASCOTA_DESVINCULADA"
ESPERA_REGISTRO = "ESPERA_REGISTRO"
CAMBIOS_EN_HCVET = "CAMBIOS_EN_HCVET"  # HCVet tiene cambios más recientes (409 por datos_al): no se sobrescriben
POSIBLE_DUPLICADO = "POSIBLE_DUPLICADO"

CAMPOS_GENERALES = ("name", "species", "breed_name", "sex", "birth_date", "sterilized")


def ficha_para_hcvet(pet: Any) -> dict[str, Any]:
    """Datos generales de la mascota de Paku en el formato de HCVet, sin inventar lo que falta (HCVet D-109).

    No incluye el DNI: se agrega al enviar (``dni_propietario_principal`` = DNI vinculado del cliente).
    """
    especie = ESPECIE_A_HCVET.get(_valor(pet.species))
    if especie is None:
        raise ValueError("Especie no atendida por la integración.")
    ficha: dict[str, Any] = {"nombre": (pet.name or "").strip()[:100] or "Sin nombre", "especie": especie}
    if pet.breed_name and pet.breed_name.strip():
        ficha["raza"] = pet.breed_name.strip()[:100]
    sexo = SEXO_A_HCVET.get(_valor(pet.sex)) if pet.sex else None
    if sexo:
        ficha["sexo"] = sexo
    if pet.birth_date:
        ficha["fecha_nacimiento"] = pet.birth_date.isoformat()
    if pet.sterilized is not None:
        ficha["esterilizado"] = bool(pet.sterilized)
    return ficha


def cambios_para_hcvet(pet: Any) -> dict[str, Any]:
    """Cuerpo del PATCH: los datos generales vigentes en Paku y ``datos_al`` (cuándo cambiaron, HCVet D-110).

    Los que Paku no tiene no se envían: un PATCH no borra en HCVet lo que otra plataforma o el dueño completaron.
    """
    cuerpo = {k: v for k, v in ficha_para_hcvet(pet).items()}
    cuerpo["datos_al"] = _con_zona(pet.updated_at or datetime.now(timezone.utc)).isoformat()
    return cuerpo


def datos_paku_desde_hcvet(mascota: dict[str, Any]) -> dict[str, Any]:
    """Campos de ``Pet.new`` a partir de una mascota de HCVet (incorporación, §8.3). ValueError si es ``otro``."""
    especie = ESPECIE_DESDE_HCVET.get(mascota.get("especie") or "")
    if especie is None:
        raise ValueError("Paku solo incorpora perros y gatos.")
    nacimiento = mascota.get("fecha_nacimiento")
    return {
        "name": (mascota.get("nombre") or "").strip()[:200] or "Sin nombre",
        "species": especie,
        "breed_name": (mascota.get("raza") or None),
        "sex": SEXO_DESDE_HCVET.get(mascota.get("sexo") or ""),
        "birth_date": date.fromisoformat(nacimiento) if nacimiento else None,
        "sterilized": mascota.get("esterilizado"),
    }


def diferencias(pet: Any, mascota: dict[str, Any]) -> list[str]:
    """Campos generales en los que Paku y HCVet difieren (para mostrar cambios hechos en otras plataformas, §8.6).

    Un dato que falta en uno de los dos no cuenta como diferencia."""
    try:
        local = ficha_para_hcvet(pet)
    except ValueError:
        return []
    campos = []
    for campo in ("nombre", "especie", "raza", "sexo", "fecha_nacimiento", "esterilizado"):
        a, b = local.get(campo), mascota.get(campo)
        if a is not None and b is not None and str(a).strip().lower() != str(b).strip().lower():
            campos.append(campo)
    return campos


def cambiaron_datos_generales(antes: Any, despues: Any) -> bool:
    return any(_valor(getattr(antes, c, None)) != _valor(getattr(despues, c, None)) for c in CAMPOS_GENERALES)


def _valor(v: Any) -> Any:
    return getattr(v, "value", v)


def _con_zona(momento: datetime) -> datetime:
    return momento if momento.tzinfo else momento.replace(tzinfo=timezone.utc)


def especie_atendida(species: Optional[Any]) -> bool:
    return _valor(species) in ESPECIE_A_HCVET
