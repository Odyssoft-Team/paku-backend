"""Parámetros generales de la empresa (feature 0010). Una sola empresa: un valor por parámetro.

Cada parámetro tiene tipo, valor por defecto y validación aquí; en la BD solo se guardan los que el admin
cambió (`general_settings`, clave → valor JSON). Algunos son de solo lectura porque el código depende de
ellos (zona horaria, moneda, tiempo para pagar = vida del carrito) y cambiarlos no tendría efecto.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

from app.modules.cart.domain.cart import CART_TTL_HOURS
from app.modules.inventory.domain.snapshots import DEFAULT_FREQUENCY, FREQUENCIES


class SettingInvalid(ValueError):
    def __init__(self, key: str, message: str) -> None:
        super().__init__(message)
        self.key = key
        self.message = message


@dataclass(frozen=True)
class SettingField:
    key: str
    section: str
    label: str
    type: str                    # text | ruc | email | phone | time | percent | int | amount | choice | boolean | readonly
    default: Any = None
    editable: bool = True
    help: Optional[str] = None
    min: Optional[float] = None
    max: Optional[float] = None
    options: Optional[dict[str, str]] = None   # choice: valor → etiqueta


SECTIONS: dict[str, str] = {
    "company": "Empresa",
    "operation": "Operación",
    "booking": "Reservas",
    "inventory": "Inventario",
    "finance": "Finanzas",
    "taxes": "Impuestos",
    "integrations": "Integraciones",
}

FIELDS: tuple[SettingField, ...] = (
    SettingField("company_name", "company", "Nombre comercial", "text", default="Paku"),
    SettingField("company_ruc", "company", "RUC", "ruc", default="20615013898"),
    SettingField("contact_phone", "company", "Teléfono de contacto", "phone"),
    SettingField("contact_email", "company", "Correo de contacto", "email"),
    SettingField("company_legal_name", "company", "Razón social", "text", default="SMARTPETSOLUTIONS S.A.C.",
                 help="Aparece en cada hoja del Libro de Reclamaciones."),
    SettingField("company_address", "company", "Domicilio", "text",
                 default="Av. San Borja Sur 586, Dpto. 902, San Borja, Lima, Perú",
                 help="Aparece en cada hoja del Libro de Reclamaciones."),
    SettingField("complaints_email", "company", "Correo que recibe los reclamos", "email",
                 default="admin@paku.com.pe", help="Recibe un aviso por cada hoja del Libro de Reclamaciones."),
    SettingField("timezone", "operation", "Zona horaria", "readonly", default="America/Lima", editable=False,
                 help="Fija: todo el negocio corre en hora de Lima."),
    SettingField("currency", "operation", "Moneda", "readonly", default="PEN", editable=False,
                 help="Fija: los precios y cobros son en soles (S/)."),
    SettingField("business_hours_open", "operation", "Hora de apertura", "time"),
    SettingField("business_hours_close", "operation", "Hora de cierre", "time"),
    SettingField("igv_percent", "operation", "IGV (%)", "percent", default=18, min=0, max=100,
                 help="Referencial para reportes; los precios ya lo incluyen."),
    SettingField("booking_min_days_ahead", "booking", "Anticipación mínima para reservar (días)", "int",
                 default=0, min=0, max=30, help="0 = se puede reservar para hoy."),
    SettingField("reservation_ttl_minutes", "booking", "Tiempo para pagar una reserva (minutos)", "readonly",
                 default=CART_TTL_HOURS * 60, editable=False,
                 help="Es la vida del carrito: la reserva vence con él."),
    SettingField("inventory_snapshot_frequency", "inventory", "Captura automática del inventario", "choice",
                 default=DEFAULT_FREQUENCY, options=FREQUENCIES,
                 help="Guarda el estado del inventario al terminar el día de corte (hora de Lima)."),
    # Comisión de la pasarela (feature 0024): costo del servicio en el P&L. Vacío = no configurada.
    SettingField("pos_fee_card_percent", "finance", "Comisión de Culqi con tarjeta (%)", "percent", min=0, max=20,
                 help="Como la publica Culqi (inafecta a IGV). Se aplica al total cobrado con tarjeta. Vacío = no se calcula."),
    SettingField("pos_fee_card_fixed", "finance", "Comisión fija de Culqi con tarjeta (S/ por cobro)", "amount",
                 min=0, max=50,
                 help="El monto fijo por transacción, en soles (Culqi lo publica en dólares: US$ 0.20 ≈ S/ 0.75). "
                      "Vacío = 0."),
    SettingField("pos_fee_yape_percent", "finance", "Comisión de Culqi con Yape (%)", "percent", min=0, max=20,
                 help="Como la publica Culqi (inafecta a IGV). Se aplica al total cobrado con Yape. Vacío = no se calcula."),
    # Impuesto a la renta (feature 0026): % sobre la utilidad antes de impuestos en el P&L. Vacío = no se calcula.
    SettingField("income_tax_percent", "taxes", "Impuesto a la renta (%)", "percent", default=10, min=0, max=50,
                 help="Se aplica en el P&L sobre la utilidad antes de impuestos (ventas − costo del servicio − gastos). "
                      "Régimen MYPE: 10 % (confirmar el tramo con el contador). Con pérdida, 0."),
    SettingField("pos_fee_yape_fixed", "finance", "Comisión fija de Culqi con Yape (S/ por cobro)", "amount",
                 min=0, max=50, help="Monto fijo por transacción en soles, si Culqi lo cobra. Vacío = 0."),
    # Interruptores (feature 0029). Antes variables de entorno; se aplican sin reiniciar (app.core.flags) y cada cambio
    # queda auditado en general_settings_changes. Apagados por defecto.
    SettingField("hcvet_integration_active", "integrations", "Integración con HCVet activa", "boolean", default=False,
                 help="Encendida, Paku envía a HCVet los propietarios y mascotas de quienes lo autorizaron. "
                      "Apagada, se guardan las decisiones y las operaciones pendientes y no se envía nada."),
    SettingField("dni_required", "integrations", "DNI obligatorio para clientes", "boolean", default=False,
                 help="Encendido, un cliente sin DNI debe registrarlo en «Mi perfil» antes de reservar. "
                      "Activarlo cuando la web y la app lo pidan como obligatorio."),
)
FIELDS_BY_KEY: dict[str, SettingField] = {f.key: f for f in FIELDS}

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE = re.compile(r"^\+?[0-9 ()-]{6,20}$")
_TIME = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def validate_value(key: str, value: Any) -> Any:
    """Valor normalizado para guardar, o `SettingInvalid`. `None` (o texto vacío) vuelve al valor por defecto."""
    field = FIELDS_BY_KEY.get(key)
    if field is None:
        raise SettingInvalid(key, f"Parámetro desconocido: {key}.")
    if not field.editable:
        raise SettingInvalid(key, f"«{field.label}» no se puede cambiar.")
    if isinstance(value, str):
        value = value.strip()
    if value is None or value == "":
        return None
    if field.type in ("text", "ruc", "email", "phone", "time", "choice") and not isinstance(value, str):
        raise SettingInvalid(key, f"«{field.label}» debe ser texto.")
    if field.type == "text" and len(value) > 200:
        raise SettingInvalid(key, f"«{field.label}» admite hasta 200 caracteres.")
    if field.type == "ruc" and not (value.isdigit() and len(value) == 11):
        raise SettingInvalid(key, "El RUC tiene 11 dígitos.")
    if field.type == "email" and not _EMAIL.match(value):
        raise SettingInvalid(key, "Correo inválido.")
    if field.type == "phone" and not _PHONE.match(value):
        raise SettingInvalid(key, "Teléfono inválido.")
    if field.type == "choice" and value not in (field.options or {}):
        raise SettingInvalid(key, f"«{field.label}»: usa una de " + ", ".join(field.options or {}) + ".")
    if field.type == "time" and not _TIME.match(value):
        raise SettingInvalid(key, f"«{field.label}» va en formato HH:MM (24 h).")
    if field.type == "boolean":
        if not isinstance(value, bool):
            raise SettingInvalid(key, f"«{field.label}» debe ser verdadero o falso.")
        return value
    if field.type in ("percent", "int", "amount"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SettingInvalid(key, f"«{field.label}» debe ser un número.")
        if field.type == "int" and int(value) != value:
            raise SettingInvalid(key, f"«{field.label}» debe ser un número entero.")
        if (field.min is not None and value < field.min) or (field.max is not None and value > field.max):
            raise SettingInvalid(key, f"«{field.label}» va de {field.min:g} a {field.max:g}.")
        value = int(value) if field.type == "int" else float(value)
    return value


def resolve(stored: dict[str, Any]) -> dict[str, Any]:
    """Valor efectivo de cada parámetro: lo guardado, o su valor por defecto."""
    return {
        f.key: (stored[f.key] if f.editable and stored.get(f.key) is not None else f.default)
        for f in FIELDS
    }


def check_consistency(values: dict[str, Any]) -> None:
    """Reglas entre parámetros (sobre los valores efectivos)."""
    open_, close = values.get("business_hours_open"), values.get("business_hours_close")
    if open_ and close and open_ >= close:
        raise SettingInvalid("business_hours_close", "La hora de cierre debe ser posterior a la de apertura.")
