"""Cobros por canal: la web y la app son comercios distintos en Culqi (cada uno con su culqi-python)."""
import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core import payment_channel
from app.core.culqi_client import CulqiPythonClient
from app.core.settings import settings
from app.modules.wallet.app.use_cases import AddCard, ListCards, RemoveCard, SetDefaultCard
from app.modules.wallet.domain.card import Card
from app.modules.wallet.infra.models import WalletCardModel
from app.modules.wallet.infra.postgres_card_repository import PostgresCardRepository

from tests.unit.test_order_pay_ambiguous import _pay_order, _silence_notifications, _execute
from tests.unit.test_wallet_add_card import (
    _FakeCardsRepository,
    _FakeCulqiClient,
    _FakeCustomersRepository,
    _FakeUsersRepository,
    _user,
)


@pytest.fixture
def app_configured(monkeypatch):
    monkeypatch.setattr(settings, "CULQI_PYTHON_APP_BASE_URL", "http://culqi-backend-app:8080")
    monkeypatch.setattr(settings, "CULQI_PYTHON_APP_SERVICE_API_KEY", "app-service-key")


@pytest.fixture
def app_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "CULQI_PYTHON_APP_BASE_URL", "")
    monkeypatch.setattr(settings, "CULQI_PYTHON_APP_SERVICE_API_KEY", "")


# ── Resolución del canal ─────────────────────────────────────────────────────


@pytest.mark.parametrize("raw", ["app", "APP", " app "])
def test_app_header_selects_app_channel_when_configured(app_configured, raw):
    assert payment_channel.resolve_channel(raw) == "app"


@pytest.mark.parametrize("raw", [None, "", "web", "otro"])
def test_missing_or_unknown_header_is_web(app_configured, raw):
    assert payment_channel.resolve_channel(raw) == "web"


def test_app_falls_back_to_web_until_its_culqi_python_is_configured(app_not_configured):
    # Las apps instaladas tokenizan con la llave de la web: sin el segundo culqi-python, siguen por la web.
    assert payment_channel.resolve_channel("app") == "web"


def test_providers_and_order_channel_defaults():
    assert payment_channel.provider_for("web") == "culqi"
    assert payment_channel.provider_for("app") == "culqi_app"
    assert payment_channel.channel_of(None) == "web"
    assert payment_channel.channel_of("app") == "app"


def test_client_uses_the_culqi_python_of_its_channel(app_configured, monkeypatch):
    monkeypatch.setattr(settings, "CULQI_PYTHON_BASE_URL", "http://culqi-backend:8080")
    monkeypatch.setattr(settings, "CULQI_PYTHON_SERVICE_API_KEY", "web-service-key")
    web, app = CulqiPythonClient("web"), CulqiPythonClient("app")
    assert (web.channel, web._base_url, web._api_key) == ("web", "http://culqi-backend:8080", "web-service-key")
    assert (app.channel, app._base_url, app._api_key) == ("app", "http://culqi-backend-app:8080", "app-service-key")
    assert CulqiPythonClient().channel == "web"


# ── Tarjetas ────────────────────────────────────────────────────────────────


def test_add_card_from_app_creates_its_own_customer_and_card_provider():
    user_id = uuid4()
    culqi_client = _FakeCulqiClient()
    culqi_client.channel = "app"
    customers_repo = _FakeCustomersRepository()
    cards_repo = _FakeCardsRepository()
    card = asyncio.run(
        AddCard(
            repo=cards_repo,
            customers_repo=customers_repo,
            users_repo=_FakeUsersRepository(_user(user_id)),
            culqi_client=culqi_client,
        ).execute(user_id=user_id, token_id="tkn_test_1234567890123456", expiration_month=8, expiration_year=2027)
    )
    assert card.provider == "culqi_app"
    assert customers_repo.created == [(user_id, "culqi_app")]
    assert len(culqi_client.customer_calls) == 1


def _card(user_id, provider, card_id, *, is_default=False):
    return Card.new(
        user_id=user_id,
        provider=provider,
        payment_method_id=card_id,
        brand="visa",
        last4="4242",
        exp_month=8,
        exp_year=2027,
        is_default=is_default,
        culqi_card_id=card_id,
    )


def test_each_channel_only_sees_and_manages_its_own_cards(tmp_path):
    async def run():
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'wallet-channels.db'}")
        async with engine.begin() as connection:
            await connection.run_sync(WalletCardModel.__table__.create)

        user_id = uuid4()
        async with AsyncSession(engine, expire_on_commit=False) as session:
            repo = PostgresCardRepository(session=session, engine=engine)
            web_card = await repo.add_card(_card(user_id, "culqi", "crd_test_web000000000001", is_default=True))
            app_card = await repo.add_card(_card(user_id, "culqi_app", "crd_test_app000000000001", is_default=True))
            app_card2 = await repo.add_card(_card(user_id, "culqi_app", "crd_test_app000000000002"))

            web_list = await ListCards(repo=repo).execute(user_id=user_id, channel="web")
            app_list = await ListCards(repo=repo).execute(user_id=user_id, channel="app")
            assert [c.id for c in web_list] == [web_card.id]
            assert {c.id for c in app_list} == {app_card.id, app_card2.id}

            # La app no puede tocar tarjetas de la web.
            with pytest.raises(Exception) as exc:
                await SetDefaultCard(repo=repo).execute(card_id=web_card.id, user_id=user_id, channel="app")
            assert getattr(exc.value, "status_code", None) == 404
            with pytest.raises(Exception) as exc:
                await RemoveCard(repo=repo).execute(card_id=web_card.id, user_id=user_id, channel="app")
            assert getattr(exc.value, "status_code", None) == 404

            # Cambiar la predeterminada en la app no quita la de la web.
            await SetDefaultCard(repo=repo).execute(card_id=app_card2.id, user_id=user_id, channel="app")
            by_id = {c.id: c for c in await repo.list_cards(user_id)}
            assert by_id[web_card.id].is_default is True
            assert by_id[app_card.id].is_default is False
            assert by_id[app_card2.id].is_default is True

        await engine.dispose()

    asyncio.run(run())


# ── Cobro ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("channel", ["web", "app"])
def test_pay_records_the_channel_before_charging(monkeypatch, channel):
    _silence_notifications(monkeypatch)
    user_id, orders_repo, culqi_client, use_case = _pay_order()
    culqi_client.channel = channel
    order = _execute(use_case, user_id)
    assert orders_repo.channel == channel
    assert order.payment_channel == channel
    assert culqi_client.create_calls == 1


def test_reconciliation_job_queries_the_channel_of_each_order(monkeypatch, app_configured):
    """El cronjob de "verifying" consulta el culqi-python del canal guardado en cada orden."""
    monkeypatch.setattr(settings, "DATABASE_URL", "sqlite+aiosqlite://")
    from app.core import scheduler

    queried = []

    class _Client:
        def __init__(self, channel="web"):
            self.channel = channel

        async def find_payments(self, *, order_id):
            queried.append((order_id, self.channel))
            return None  # sigue ambiguo: no cambia nada

    web_order = SimpleNamespace(id=uuid4(), user_id=uuid4(), payment_channel=None, updated_at=None)
    app_order = SimpleNamespace(id=uuid4(), user_id=uuid4(), payment_channel="app", updated_at=None)

    class _Repo:
        def __init__(self, **_kwargs):
            pass

        async def list_verifying_orders(self):
            from datetime import datetime, timezone

            now = datetime.now(timezone.utc)
            web_order.updated_at = app_order.updated_at = now
            return [web_order, app_order]

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

    import app.core.culqi_client as culqi_module
    import app.modules.orders.infra.postgres_order_repository as repo_module

    monkeypatch.setattr(culqi_module, "CulqiPythonClient", _Client)
    monkeypatch.setattr(repo_module, "PostgresOrderRepository", _Repo)
    monkeypatch.setattr(scheduler, "AsyncSessionLocal", lambda: _Session())

    asyncio.run(scheduler._reconcile_verifying_payments_job())
    assert queried == [(str(web_order.id), "web"), (str(app_order.id), "app")]
