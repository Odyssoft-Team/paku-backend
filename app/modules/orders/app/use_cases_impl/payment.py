"""
Flujo de pago back-to-back: paku-backend orquesta el cobro contra culqi-python
en vez de depender de que el frontend confirme el resultado por su cuenta.

Ver plan de rediseño de pagos para el detalle completo del flujo y la resiliencia
ante caídas (estado "verifying" + cronjob de reconciliación en app/core/scheduler.py).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional
from uuid import UUID

from fastapi import HTTPException, status

from app.core.culqi_client import (
    CulqiAuthenticationRequired,
    CulqiChargeNotAttempted,
    CulqiChargeRejected,
    CulqiPythonClient,
    CulqiResultAmbiguous,
)
from app.modules.orders.domain.order import Order, PaymentMethod
from app.modules.orders.infra.postgres_order_repository import PostgresOrderRepository
from app.modules.iam.infra.postgres_user_repository import PostgresUserRepository
from app.modules.geo.infra.repository import PostgresDistrictRepository

logger = logging.getLogger(__name__)


async def _build_antifraud_details(
    *,
    users_repo: PostgresUserRepository,
    districts_repo: PostgresDistrictRepository,
    user_id: UUID,
    delivery_address_snapshot: Optional[dict],
) -> Optional[dict[str, str]]:
    """
    Arma antifraud_details para Culqi (reduce el fraud_score) a partir de datos que
    paku-backend ya tiene — el perfil del usuario y la dirección de entrega de la orden.
    El frontend ya no necesita mandar nada de esto (antes lo armaba él mismo para
    POST /api/culqi/charges).

    Best-effort: si falta algún dato requerido (perfil incompleto, sin dirección, etc.)
    devuelve None y el cobro sigue igual, solo sin esa señal — nunca bloquea el pago.
    """
    try:
        user = await users_repo.get_by_id(user_id)
        if user is None or not user.first_name or not user.last_name or not user.phone:
            return None
        if not delivery_address_snapshot:
            return None
        address_line = delivery_address_snapshot.get("address_line")
        district_id = delivery_address_snapshot.get("district_id")
        if not address_line or not district_id:
            return None
        district = await districts_repo.get_district(district_id)
        address_city = district.get("province_name") if district else None
        if not address_city:
            return None
        return _fit_antifraud_limits({
            "first_name": user.first_name,
            "last_name": user.last_name,
            "address": address_line,
            "address_city": address_city,
            "phone_number": user.phone,
        })
    except Exception:
        import logging
        logging.exception("Failed to build antifraud_details for user %s", user_id)
        return None


# Límites de AntifraudDetails en culqi-python (app/api/schemas.py): (mínimo, máximo) de caracteres.
# Un campo fuera de rango hace que culqi-python responda 422 y el cargo nunca llega a Culqi.
_ANTIFRAUD_LIMITS: dict[str, tuple[int, int]] = {
    "first_name": (2, 50),
    "last_name": (2, 50),
    "address": (5, 100),
    "address_city": (2, 30),
    "phone_number": (5, 15),
}


def _fit_antifraud_limits(details: dict[str, str]) -> Optional[dict[str, str]]:
    """
    Ajusta antifraud_details a los límites de culqi-python: recorta textos largos y quita espacios del
    teléfono. Si un campo no cabe ni así (nombre de 1 letra, teléfono de más de 15), devuelve None: el
    cobro sigue sin esa señal, igual que con el perfil incompleto.
    """
    out: dict[str, str] = {}
    for field, (min_len, max_len) in _ANTIFRAUD_LIMITS.items():
        value = str(details.get(field) or "").strip()
        if field == "phone_number":
            value = "".join(value.split())
            if len(value) > max_len:
                return None
        value = value[:max_len].strip()
        if len(value) < min_len:
            return None
        out[field] = value
    return out


def _payment_method_from_source_type(source_type: str) -> PaymentMethod:
    return PaymentMethod.yape if source_type == "yape" else PaymentMethod.card


async def _notify_payment_confirmed(orders_repo: PostgresOrderRepository, order: Order) -> None:
    """Best-effort, igual patrón que ConfirmOrderPayment — nunca bloquea la respuesta."""
    try:
        from app.core.db import engine
        from app.modules.notifications.infra.postgres_notification_repository import PostgresNotificationRepository
        from app.modules.notifications.app.use_cases import CreateNotification

        notifications_repo = PostgresNotificationRepository(session=orders_repo._session, engine=engine)
        await CreateNotification(repo=notifications_repo).execute(
            user_id=order.user_id,
            type="order_status",
            title="Pago confirmado",
            body="Tu pago fue procesado correctamente. Pronto asignaremos un groomer.",
            data={"order_id": str(order.id), "payment_status": order.payment_status.value},
        )
    except Exception as exc:
        import logging
        logging.exception("Failed to create payment confirmation notification: %s", exc)


async def _on_paid_via_gateway(orders_repo: PostgresOrderRepository, order: Order) -> None:
    """Pago confirmado por la pasarela: aviso al cliente y, si es un pedido de servicio, a los admins (C-20)."""
    from app.modules.orders.app.use_cases_impl.admin_notifications import notify_admins_order_paid

    await _notify_payment_confirmed(orders_repo, order)
    await notify_admins_order_paid(orders_repo, order)


def _source_type_from_source_id(source_id: str) -> str:
    """Réplica local de la clasificación que hace culqi-python (routes.py:_detect_source_type)."""
    if source_id.startswith("ype_"):
        return "yape"
    return "card"


def _resolve_payment_records(
    payments: Optional[list[dict]],
) -> tuple[str, Optional[dict]]:
    """Resuelve registros sin tratar un `failed` legado como rechazo probado.

    culqi-python actualmente guarda `status=failed` también para errores ambiguos,
    y su PaymentOut no devuelve `outcome`. Solo se considera definitivo si cada
    intento fallido trae explícitamente `outcome=rejected`.
    """
    if not payments:
        return "verifying", None

    successful = next(
        (
            payment
            for payment in payments
            if payment.get("status") == "success" and payment.get("culqi_charge_id")
        ),
        None,
    )
    if successful is not None:
        return "paid", successful

    if all(
        payment.get("status") == "failed" and payment.get("outcome") == "rejected"
        for payment in payments
    ):
        return "failed", payments[0]

    return "verifying", None


async def _assert_stock(order: Order, stock) -> None:
    """Feature 0025: no se cobra un servicio si algún insumo de su receta no alcanza (descontado lo ya vendido).
    409 OUT_OF_STOCK, antes de llamar a Culqi. Un ajuste por peso no consume insumos. Si la revisión misma falla,
    no bloquea el cobro (se registra en el log)."""
    if stock is None or order.parent_order_id is not None:
        return
    from app.modules.inventory.app.availability import out_of_stock_error

    try:
        missing = await stock.order_shortages(order)
    except Exception:
        logger.exception("pay: no se pudo revisar el stock de la orden %s", order.id)
        return
    if missing:
        raise out_of_stock_error(missing)


async def _assert_required_photos(order: Order, photos_repo) -> None:
    """Corte estético, desmotado extendido o revisión manual exigen fotos antes de pagar (0008)."""
    from app.modules.orders.domain.photo import OrderPhotoKind
    from app.modules.store.app.use_cases_impl.recommendation_snapshot import recommendation_of

    rec = recommendation_of(order.items_snapshot) or {}
    if not rec.get("requires_photos") or photos_repo is None:
        return
    if not await photos_repo.has_kind(order.id, OrderPhotoKind.pre_service):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
            "code": "PHOTOS_REQUIRED",
            "message": "Sube al menos una foto de tu mascota antes de pagar: la necesitamos para "
                       + ", ".join(rec.get("photo_addons") or ["preparar el servicio"]) + ".",
        })


@dataclass
class PayOrder:
    orders_repo: PostgresOrderRepository
    culqi_client: CulqiPythonClient
    users_repo: PostgresUserRepository
    districts_repo: PostgresDistrictRepository
    photos_repo: Optional[object] = None  # fotos previas requeridas (feature 0008)
    # Insumos (feature 0025): inventory StockAvailability. Si el servicio no se puede hacer, no se cobra.
    stock: Optional[object] = None

    async def execute(self, *, order_id: UUID, user_id: UUID, email: str, source_id: str) -> Order:
        try:
            order = await self.orders_repo.get_order(id=order_id, user_id=user_id)
        except ValueError as exc:
            if str(exc) == "order_not_found":
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found") from exc
            raise

        # Idempotente: si ya no está pending (paid/failed/verifying), no se reintenta el
        # cobro — se devuelve el estado actual tal cual.
        if order.payment_status.value != "pending":
            return order

        await _assert_required_photos(order, self.photos_repo)
        await _assert_stock(order, self.stock)

        amount_centavos = int(round(order.total_snapshot * 100))
        source_type = _source_type_from_source_id(source_id)
        payment_method = _payment_method_from_source_type(source_type)

        antifraud_details = await _build_antifraud_details(
            users_repo=self.users_repo,
            districts_repo=self.districts_repo,
            user_id=user_id,
            delivery_address_snapshot=order.delivery_address_snapshot,
        )

        # Antes del cargo: si queda en "verifying", la reconciliación debe consultar el mismo comercio.
        await self.orders_repo.set_payment_channel(
            id=order_id, user_id=user_id, channel=getattr(self.culqi_client, "channel", "web")
        )

        try:
            response = await self.culqi_client.create_charge(
                order_id=str(order.id),
                amount=amount_centavos,
                currency_code=order.currency,
                email=email,
                source_id=source_id,
                metadata={"user_id": str(user_id)},
                antifraud_details=antifraud_details,
            )
        except CulqiChargeRejected:
            return await self.orders_repo.fail_payment(id=order_id, user_id=user_id)
        except CulqiChargeNotAttempted as exc:
            # No hubo cargo: la orden sigue pending y el cliente puede reintentar. Antes caía en
            # "verifying" y la reconciliación nunca la resolvía (culqi-python no registra nada).
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail={
                    "code": "PAYMENT_PROVIDER_ERROR",
                    "message": "No pudimos procesar el pago. No se realizó ningún cobro; inténtalo de nuevo.",
                    "provider_status_code": exc.status_code,
                },
            ) from exc
        except CulqiAuthenticationRequired as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "PAYMENT_3DS_REQUIRED",
                    "message": "Tu banco pide una validación adicional (3D Secure) que aún no soportamos. "
                               "No se realizó ningún cobro; prueba con otra tarjeta o con Yape.",
                },
            ) from exc
        except CulqiResultAmbiguous:
            return await self._reconcile_or_mark_verifying(order_id=order_id, user_id=user_id)

        culqi_charge_id = response.get("id", "")
        paid_order = await self.orders_repo.confirm_payment(
            id=order_id,
            user_id=user_id,
            culqi_charge_id=culqi_charge_id,
            payment_method=payment_method,
        )
        await _on_paid_via_gateway(self.orders_repo, paid_order)
        return paid_order

    async def _reconcile_or_mark_verifying(self, *, order_id: UUID, user_id: UUID) -> Order:
        """
        No se pudo confirmar el resultado del cobro dentro de la misma request.
        Se intenta reconciliar una vez de inmediato (puede que culqi-python ya haya
        terminado de procesar aunque la respuesta original se haya perdido); si tampoco
        eso da una respuesta definitiva, la orden queda en "verifying" para que el
        cronjob de reconciliación siga intentando en segundo plano.
        """
        payments = await self.culqi_client.find_payments(order_id=str(order_id))
        resolution, payment = _resolve_payment_records(payments)
        if resolution == "paid" and payment is not None:
            payment_method = _payment_method_from_source_type(payment.get("source_type", "card"))
            paid_order = await self.orders_repo.confirm_payment(
                id=order_id,
                user_id=user_id,
                culqi_charge_id=payment["culqi_charge_id"],
                payment_method=payment_method,
            )
            await _on_paid_via_gateway(self.orders_repo, paid_order)
            return paid_order
        if resolution == "failed":
            return await self.orders_repo.fail_payment(id=order_id, user_id=user_id)

        return await self.orders_repo.set_verifying(id=order_id, user_id=user_id)


@dataclass
class ConfirmCashPayment:
    """
    Confirma un pago en efectivo, ejecutado por el groomer asignado al momento de la
    entrega. No pasa por Culqi — descentraliza el cobro hacia la operación física.
    """
    orders_repo: PostgresOrderRepository

    async def execute(self, *, order_id: UUID, groomer_id: UUID) -> Order:
        try:
            order = await self.orders_repo.confirm_cash_payment(id=order_id, groomer_id=groomer_id)
            await _notify_payment_confirmed(self.orders_repo, order)
            return order
        except ValueError as exc:
            if str(exc) == "order_not_found":
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found") from exc
            if str(exc) == "not_assigned_groomer":
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No tienes acceso a esta orden") from exc
            if str(exc) == "payment_already_processed":
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="El pago de esta orden ya fue procesado",
                ) from exc
            raise


@dataclass
class RegisterManualPayment:
    """Un admin registra un cobro hecho fuera de la app con una nota obligatoria (C-63): efectivo, transferencia u
    otro, o tarjeta / Yape cobrados por Culqi fuera del flujo (link de pago o panel; pagan comisión en el P&L). Solo
    órdenes no canceladas con pago pendiente o fallido —una en verificación puede estar cobrándose en Culqi— o para
    corregir un cobro ya registrado a mano."""
    orders_repo: PostgresOrderRepository

    async def execute(self, *, order_id: UUID, method: str, note: str, actor_id: UUID) -> Order:
        from app.modules.orders.domain.order import MANUAL_PAYMENT_METHODS, OrderStatus

        try:
            pay_method = PaymentMethod(method)
        except ValueError:
            pay_method = None
        if pay_method not in MANUAL_PAYMENT_METHODS:
            raise HTTPException(status_code=422, detail={
                "code": "PAYMENT_METHOD_INVALID",
                "message": "El cobro manual es en efectivo, transferencia, otro, o tarjeta / Yape por Culqi."})
        note = (note or "").strip()
        if len(note) < 3:
            raise HTTPException(status_code=422, detail={
                "code": "PAYMENT_NOTE_REQUIRED", "message": "Indica cómo se cobró (p. ej. número de operación)."})
        order = await self.orders_repo.get_order_admin(id=order_id)
        if order is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")
        if order.status == OrderStatus.cancelled:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
                "code": "ORDER_CANCELLED", "message": "La orden está cancelada: no se registra un cobro."})
        manual = order.payment_status.value == "paid" and order.payment_registered_at is not None
        if order.payment_status.value not in ("pending", "failed") and not manual:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
                "code": "PAYMENT_NOT_PENDING",
                "message": "La orden ya se pagó por la app o su pago se está verificando en Culqi.",
            })
        try:
            return await self.orders_repo.register_manual_payment(
                id=order_id, method=pay_method, note=note[:500], actor_id=actor_id)
        except ValueError as exc:   # cambió de estado entre la lectura y la escritura
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
                "code": "PAYMENT_NOT_PENDING", "message": "La orden ya está pagada o su pago se está verificando."},
            ) from exc
