from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, get_current_user
from app.core.db import engine, get_async_session
from app.modules.pet_records.api.schemas import PetRecordCreateIn, PetRecordCreateOut, PetRecordOut
from app.modules.pet_records.app.use_cases import CorrectRecord, CreateRecord, DeleteRecord, GetRecord, ListRecords
from app.modules.pet_records.domain.record import RecordRole, RecordType
from app.modules.pet_records.infra.postgres_pet_records_repository import PostgresPetRecordsRepository
from app.modules.pets.infra.postgres_pet_repository import PostgresPetRepository
from app.modules.orders.infra.postgres_order_repository import PostgresOrderRepository
from app.modules.store.infra.postgres_store_repository import PostgresStoreRepository
from app.modules.iam.infra.postgres_user_repository import PostgresUserRepository

router = APIRouter(tags=["pet_records"])


def get_records_repo(session: AsyncSession = Depends(get_async_session)) -> PostgresPetRecordsRepository:
    return PostgresPetRecordsRepository(session=session)


def get_pet_repo(session: AsyncSession = Depends(get_async_session)) -> PostgresPetRepository:
    return PostgresPetRepository(session=session, engine=engine)


def get_orders_repo(session: AsyncSession = Depends(get_async_session)) -> PostgresOrderRepository:
    return PostgresOrderRepository(session=session, engine=engine)


def get_store_repo(session: AsyncSession = Depends(get_async_session)) -> PostgresStoreRepository:
    return PostgresStoreRepository(session=session, engine=engine)


def get_users_repo(session: AsyncSession = Depends(get_async_session)) -> PostgresUserRepository:
    return PostgresUserRepository(session=session, engine=engine)


async def _to_out_with_names(
    records: list, users_repo: PostgresUserRepository, session: Optional[AsyncSession] = None
) -> list[PetRecordOut]:
    """Resuelve recorded_by_name en batch (una sola query) para no golpear la BD por fila.

    Con ``session``, agrega el estado de cada registro en HCVet (feature 0031)."""
    ids = [r.recorded_by_user_id for r in records if r.recorded_by_user_id is not None]
    names = await users_repo.get_names_by_ids(ids)
    estados: dict = {}
    if session is not None and records:
        from app.modules.hcvet.app import ganchos

        estados = await ganchos.estados_en_hcvet(session, [r.id for r in records])
    return [
        PetRecordOut(**r.__dict__, recorded_by_name=names.get(r.recorded_by_user_id), hcvet_status=estados.get(r.id))
        for r in records
    ]


# ---------------------------------------------------------------------------
# POST /pets/{pet_id}/records
# ---------------------------------------------------------------------------

@router.post(
    "/pets/{pet_id}/records",
    response_model=PetRecordCreateOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_record(
    pet_id: UUID,
    payload: PetRecordCreateIn,
    current: CurrentUser = Depends(get_current_user),
    records_repo: PostgresPetRecordsRepository = Depends(get_records_repo),
    pets_repo: PostgresPetRepository = Depends(get_pet_repo),
    orders_repo: PostgresOrderRepository = Depends(get_orders_repo),
    store_repo: PostgresStoreRepository = Depends(get_store_repo),
    users_repo: PostgresUserRepository = Depends(get_users_repo),
    session: AsyncSession = Depends(get_async_session),
) -> PetRecordCreateOut:
    """Registra en Paku (con las reglas de peso y cobro de siempre) y, si corresponde, encola su envío a HCVet
    (feature 0031). El envío nunca recalcula precios ni genera cobros: ``price_check`` sale solo de aquí."""
    result = await CreateRecord(
        records_repo=records_repo,
        pets_repo=pets_repo,
        orders_repo=orders_repo,
        store_repo=store_repo,
        users_repo=users_repo,
    ).execute(
        pet_id=pet_id,
        user_id=current.id,
        role=getattr(current, "role", "owner"),
        type=payload.type,
        occurred_at=payload.occurred_at,
        data=payload.data,
        title=payload.title,
        attachment_ids=payload.attachment_ids,
    )
    from app.modules.hcvet.app import ganchos

    await ganchos.registro_creado(session, result.record.id)
    [out] = await _to_out_with_names([result.record], users_repo, session)
    return PetRecordCreateOut(record=out, price_check=result.price_check)


# ---------------------------------------------------------------------------
# GET /pets/{pet_id}/records
# ---------------------------------------------------------------------------

@router.get(
    "/pets/{pet_id}/records",
    response_model=list[PetRecordOut],
)
async def list_records(
    pet_id: UUID,
    type: Optional[RecordType] = Query(None),
    date_from: Optional[datetime] = Query(None),
    date_to: Optional[datetime] = Query(None),
    recorded_by_role: Optional[RecordRole] = Query(None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current: CurrentUser = Depends(get_current_user),
    records_repo: PostgresPetRecordsRepository = Depends(get_records_repo),
    pets_repo: PostgresPetRepository = Depends(get_pet_repo),
    orders_repo: PostgresOrderRepository = Depends(get_orders_repo),
    users_repo: PostgresUserRepository = Depends(get_users_repo),
    session: AsyncSession = Depends(get_async_session),
    response: Response = None,
) -> list[PetRecordOut]:
    """Historial de la mascota, del más reciente al más antiguo.

    Feature 0031: para el dueño y el admin incluye, en vivo, los registros de otros establecimientos que HCVet devuelve
    con la autorización del cliente (``source = "hcvet"``, ``recorded_by_role = "external"``, solo lectura). La cabecera
    ``X-HCVet-History`` dice si se pudo: ``ok``, ``inactiva``, ``no_vinculada``, ``sin_autorizacion``, ``no_disponible``
    o ``no_aplica`` (groomer). Si HCVet no responde, se devuelve lo de Paku igual.
    """
    role = getattr(current, "role", "owner")
    use_case = ListRecords(records_repo=records_repo, pets_repo=pets_repo, orders_repo=orders_repo)
    filtros = dict(pet_id=pet_id, user_id=current.id, role=role, type=type, date_from=date_from, date_to=date_to,
                   recorded_by_role=recorded_by_role)
    externos, estado = [], "no_aplica"
    if role in ("admin", "user", "owner"):
        await use_case.execute(**filtros, limit=1, offset=0)  # permisos primero (404/403 como siempre)
        from app.modules.hcvet.app import ganchos
        from app.modules.pet_records.domain.consolidado import filtrar_externos

        externos, estado = await ganchos.historial_externo(session, pet_id)
        externos = filtrar_externos(externos, type=type.value if type else None, date_from=date_from,
                                    date_to=date_to, role=recorded_by_role.value if recorded_by_role else None)
    if response is not None:
        response.headers["X-HCVet-History"] = estado
    if not externos:
        records = await use_case.execute(**filtros, limit=limit, offset=offset)
        return await _to_out_with_names(records, users_repo, session)
    from app.modules.pet_records.domain.consolidado import mezclar

    locales = await use_case.execute(**filtros, limit=offset + limit, offset=0, max_limit=offset + limit)
    locales_out = [o.model_dump() for o in await _to_out_with_names(locales, users_repo, session)]
    return [PetRecordOut(**r) for r in mezclar(locales_out, externos, limit=limit, offset=offset)]


# ---------------------------------------------------------------------------
# GET /pets/{pet_id}/records/{record_id}
# ---------------------------------------------------------------------------

@router.get(
    "/pets/{pet_id}/records/{record_id}",
    response_model=PetRecordOut,
)
async def get_record(
    pet_id: UUID,
    record_id: UUID,
    current: CurrentUser = Depends(get_current_user),
    records_repo: PostgresPetRecordsRepository = Depends(get_records_repo),
    pets_repo: PostgresPetRepository = Depends(get_pet_repo),
) -> PetRecordOut:
    record = await GetRecord(
        records_repo=records_repo,
        pets_repo=pets_repo,
    ).execute(
        pet_id=pet_id,
        record_id=record_id,
        user_id=current.id,
        role=getattr(current, "role", "owner"),
    )
    return PetRecordOut(**record.__dict__)


# ---------------------------------------------------------------------------
# DELETE /pets/{pet_id}/records/{record_id}
# ---------------------------------------------------------------------------

@router.delete(
    "/pets/{pet_id}/records/{record_id}",
    response_model=PetRecordOut,
)
async def delete_record(
    pet_id: UUID,
    record_id: UUID,
    current: CurrentUser = Depends(get_current_user),
    records_repo: PostgresPetRecordsRepository = Depends(get_records_repo),
    pets_repo: PostgresPetRepository = Depends(get_pet_repo),
    session: AsyncSession = Depends(get_async_session),
) -> PetRecordOut:
    """Anula un registro propio (el dueño, solo los que hizo él; el admin, cualquiera de Paku). No se borra: queda con
    ``deleted_at`` y, si se compartió, se anula en HCVet con motivo (feature 0031). No cambia pesos ni cobros."""
    record = await DeleteRecord(
        records_repo=records_repo,
        pets_repo=pets_repo,
    ).execute(
        pet_id=pet_id,
        record_id=record_id,
        user_id=current.id,
        role=getattr(current, "role", "owner"),
    )
    from app.modules.hcvet.app import ganchos

    await ganchos.registro_eliminado(session, record_id)
    return PetRecordOut(**record.__dict__)


# ---------------------------------------------------------------------------
# POST /pets/{pet_id}/records/{record_id}/correction  (feature 0031)
# ---------------------------------------------------------------------------

@router.post(
    "/pets/{pet_id}/records/{record_id}/correction",
    response_model=PetRecordOut,
    status_code=status.HTTP_201_CREATED,
)
async def correct_record(
    pet_id: UUID,
    record_id: UUID,
    payload: PetRecordCreateIn,
    current: CurrentUser = Depends(get_current_user),
    records_repo: PostgresPetRecordsRepository = Depends(get_records_repo),
    pets_repo: PostgresPetRepository = Depends(get_pet_repo),
    users_repo: PostgresUserRepository = Depends(get_users_repo),
    session: AsyncSession = Depends(get_async_session),
) -> PetRecordOut:
    """Corrige un registro propio: crea uno nuevo del mismo tipo y anula el anterior (en Paku y en HCVet). El peso no se
    corrige (409 ``RECORD_WEIGHT_NOT_CORRECTABLE``): se registra uno nuevo o se anula."""
    _, nuevo = await CorrectRecord(records_repo=records_repo, pets_repo=pets_repo).execute(
        pet_id=pet_id,
        record_id=record_id,
        user_id=current.id,
        role=getattr(current, "role", "owner"),
        type=payload.type,
        occurred_at=payload.occurred_at,
        data=payload.data,
        title=payload.title,
        attachment_ids=payload.attachment_ids,
    )
    from app.modules.hcvet.app import ganchos

    await ganchos.registro_corregido(session, record_id, nuevo.id)
    [out] = await _to_out_with_names([nuevo], users_repo, session)
    return out
