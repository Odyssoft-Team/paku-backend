"""Canal de pago: la web y la app de clientes son comercios distintos en Culqi.

Culqi afilia la web y la app por separado, cada una con sus propias llaves. Un token, un Customer o
una Card creados con las llaves de un comercio no sirven en el otro, así que todo lo que toca Culqi
(guardar tarjeta, cobrar, reconciliar) se hace con el culqi-python del canal que corresponde:

- "web": paku-web y cualquier cliente que no se identifique (comportamiento anterior).
- "app": la app de clientes, que manda la cabecera `X-Paku-Channel: app`.

Si el culqi-python de la app no está configurado (CULQI_PYTHON_APP_*), el canal "app" se trata como
"web". Así el backend se puede desplegar antes que el segundo culqi-python, y las apps instaladas que
todavía tokenizan con la llave de la web siguen funcionando.
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import Header

from app.core.settings import settings

PaymentChannel = Literal["web", "app"]

CHANNEL_HEADER = "X-Paku-Channel"

# `provider` de wallet_cards / user_payment_customers por canal. "culqi" es el valor histórico (web).
_PROVIDERS: dict[str, str] = {"web": "culqi", "app": "culqi_app"}


def app_channel_configured() -> bool:
    return bool(settings.CULQI_PYTHON_APP_BASE_URL and settings.CULQI_PYTHON_APP_SERVICE_API_KEY)


def resolve_channel(raw: Optional[str]) -> PaymentChannel:
    if (raw or "").strip().lower() == "app" and app_channel_configured():
        return "app"
    return "web"


def provider_for(channel: PaymentChannel) -> str:
    return _PROVIDERS[channel]


def channel_of(order_channel: Optional[str]) -> PaymentChannel:
    """Canal guardado en una orden; las anteriores a este cambio (None) se cobraron por la web."""
    return "app" if order_channel == "app" else "web"


async def get_payment_channel(
    x_paku_channel: Optional[str] = Header(default=None, alias=CHANNEL_HEADER),
) -> PaymentChannel:
    """Dependencia de FastAPI: canal de la petición según la cabecera X-Paku-Channel."""
    return resolve_channel(x_paku_channel)
