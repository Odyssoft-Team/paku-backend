from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentUser, get_current_user, require_roles
from app.core.db import engine, get_async_session
from app.media.gcs import to_signed_read_url_or_none
from app.modules.pets.api.schemas import PetCreateIn, PetOut, UpdatePetIn, PatchPetOptionalIn
from app.modules.pets.app.use_cases import CreatePet, DeletePet, GetPet, ListPets, UpdatePet, PatchPetOptional
from app.modules.pets.domain.pet import Pet, PetRepository
from app.modules.pets.infra.postgres_pet_repository import PostgresPetRepository
from app.modules.catalog.infra.postgres_breed_repository import PostgresBreedRepository

router = APIRouter(tags=["pets"])
admin_router = APIRouter(tags=["pets-admin"])


def get_pet_repo(session: AsyncSession = Depends(get_async_session)) -> PetRepository:
    return PostgresPetRepository(session=session, engine=engine)


def get_breed_repo(session: AsyncSession = Depends(get_async_session)) -> PostgresBreedRepository:
    return PostgresBreedRepository(session=session, engine=engine)


def get_orders_repo(session: AsyncSession = Depends(get_async_session)):
    from app.modules.orders.infra.postgres_order_repository import PostgresOrderRepository

    return PostgresOrderRepository(session=session, engine=engine)


from app.modules.pets.domain.weight_policy import weight_editable_from  # noqa: E402


def _pet_to_out(pet: Pet, *, weight_locked: bool = False) -> PetOut:
    """Construye PetOut resolviendo photo_url (object key en BD) a una signed read URL fresca."""
    data = pet.__dict__.copy()
    data["photo_url"] = to_signed_read_url_or_none(pet.photo_url)
    data["weight_locked"] = weight_locked
    data["weight_editable_from"] = weight_editable_from(pet.weight_updated_at)
    return PetOut(**data)


async def _pets_to_out(pets: list[Pet], orders_repo) -> list[PetOut]:
    """PetOut con weight_locked resuelto en una sola query (mascotas con servicio solicitado)."""
    locked = await orders_repo.pets_with_requested_service(pet_ids=[p.id for p in pets])
    return [_pet_to_out(p, weight_locked=p.id in locked) for p in pets]


async def _hcvet(gancho: str, session: AsyncSession, current: CurrentUser, pet_id: UUID) -> None:
    """Feature 0030: avisa a la integración con HCVet. No falla nunca (ver ``hcvet.app.ganchos``)."""
    if current.role != "user":
        return
    from app.modules.hcvet.app import ganchos

    await getattr(ganchos, gancho)(session, current.id, pet_id)


@router.post("/pets", response_model=PetOut, status_code=status.HTTP_201_CREATED)
async def create_pet(
    payload: PetCreateIn,
    current: CurrentUser = Depends(get_current_user),
    repo: PetRepository = Depends(get_pet_repo),
    breed_repo: PostgresBreedRepository = Depends(get_breed_repo),
    session: AsyncSession = Depends(get_async_session),
) -> PetOut:
    pet = await CreatePet(repo=repo, breed_repo=breed_repo).execute(
        owner_id=current.id,
        name=payload.name,
        species=payload.species,
        breed_id=payload.breed_id,
        sex=payload.sex,
        birth_date=payload.birth_date,
        notes=payload.notes,
        sterilized=payload.sterilized,
        size=payload.size,
        weight_kg=payload.weight_kg,
        activity_level=payload.activity_level,
        coat_type=payload.coat_type,
        skin_sensitivity=payload.skin_sensitivity,
        bath_behavior=payload.bath_behavior,
        tolerates_drying=payload.tolerates_drying,
        tolerates_nail_clipping=payload.tolerates_nail_clipping,
        vaccines_up_to_date=payload.vaccines_up_to_date,
        grooming_frequency=payload.grooming_frequency,
        receive_reminders=payload.receive_reminders,
        antiparasitic=payload.antiparasitic,
        antiparasitic_interval=payload.antiparasitic_interval,
        special_shampoo=payload.special_shampoo,
    )
    await _hcvet("mascota_creada", session, current, pet.id)
    return _pet_to_out(pet)


@router.patch("/pets/{id}/optional", response_model=PetOut)
async def patch_pet_optional(
    id: UUID,
    payload: PatchPetOptionalIn,
    current: CurrentUser = Depends(get_current_user),
    repo: PetRepository = Depends(get_pet_repo),
    orders_repo=Depends(get_orders_repo),
    session: AsyncSession = Depends(get_async_session),
) -> PetOut:
    cambios = {k: v for k, v in payload.dict().items() if v is not None}
    pet = await PatchPetOptional(repo=repo).execute(
        pet_id=id,
        owner_id=current.id,
        **cambios,
    )
    # Feature 0030: de estos campos solo la esterilización es un dato general de HCVet; el resto es de grooming.
    if "sterilized" in cambios:
        await _hcvet("mascota_actualizada", session, current, pet.id)
    [out] = await _pets_to_out([pet], orders_repo)
    return out


@router.get("/pets", response_model=list[PetOut])
async def list_pets(
    limit: int = Query(default=7, ge=1, le=14, description="Maximum number of pets to return"),
    offset: int = Query(default=0, ge=0, description="Number of pets to skip"),
    current: CurrentUser = Depends(get_current_user),
    repo: PetRepository = Depends(get_pet_repo),
    orders_repo=Depends(get_orders_repo),
) -> list[PetOut]:
    pets = await ListPets(repo=repo).execute(
        owner_id=current.id,
        limit=limit,
        offset=offset,
    )
    return await _pets_to_out(pets, orders_repo)


@router.get("/pets/{id}", response_model=PetOut)
async def get_pet(
    id: UUID,
    current: CurrentUser = Depends(get_current_user),
    repo: PetRepository = Depends(get_pet_repo),
    session: AsyncSession = Depends(get_async_session),
) -> PetOut:
    """Dueño, groomer asignado a una orden activa de la mascota, o admin."""
    from app.modules.orders.infra.postgres_order_repository import PostgresOrderRepository

    orders_repo = PostgresOrderRepository(session=session, engine=engine)
    pet = await GetPet(repo=repo, orders_repo=orders_repo).execute(
        id, requester_id=current.id, requester_role=current.role,
    )
    [out] = await _pets_to_out([pet], orders_repo)
    return out


@router.put("/pets/{id}", response_model=PetOut)
async def update_pet(
    id: UUID,
    payload: UpdatePetIn,
    current: CurrentUser = Depends(get_current_user),
    repo: PetRepository = Depends(get_pet_repo),
    breed_repo: PostgresBreedRepository = Depends(get_breed_repo),
    orders_repo=Depends(get_orders_repo),
    session: AsyncSession = Depends(get_async_session),
) -> PetOut:
    antes = await repo.get_by_id(id)
    pet = await UpdatePet(repo=repo, breed_repo=breed_repo).execute(
        pet_id=id,
        owner_id=current.id,
        name=payload.name,
        breed_id=payload.breed_id,
        sex=payload.sex,
        birth_date=payload.birth_date,
        notes=payload.notes,
        photo_url=None,  # managed exclusively via POST /media/confirm-profile-photo
    )
    from app.modules.hcvet.domain.mascotas import cambiaron_datos_generales

    if antes is not None and cambiaron_datos_generales(antes, pet):
        await _hcvet("mascota_actualizada", session, current, pet.id)
    [out] = await _pets_to_out([pet], orders_repo)
    return out


@router.delete("/pets/{id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_pet(
    id: UUID,
    current: CurrentUser = Depends(get_current_user),
    repo: PetRepository = Depends(get_pet_repo),
    session: AsyncSession = Depends(get_async_session),
) -> None:
    pet = await repo.get_by_id(id)
    await DeletePet(repo=repo).execute(
        pet_id=id,
        user_id=current.id,
        role=getattr(current, "role", "owner"),
    )
    # Feature 0030: se desvincula de HCVet; HCVet conserva su identidad e historia (§8.6).
    if pet is not None:
        from app.modules.hcvet.app import ganchos

        await ganchos.mascota_eliminada(session, pet.owner_id, id)


# ------------------------------------------------------------------
# Admin
# ------------------------------------------------------------------

@admin_router.get("/users/{user_id}/pets", response_model=list[PetOut])
async def admin_list_user_pets(
    user_id: UUID,
    _: CurrentUser = Depends(require_roles("admin")),
    repo: PetRepository = Depends(get_pet_repo),
    orders_repo=Depends(get_orders_repo),
) -> list[PetOut]:
    pets = await ListPets(repo=repo).execute(owner_id=user_id, limit=100, offset=0)
    return await _pets_to_out(pets, orders_repo)
