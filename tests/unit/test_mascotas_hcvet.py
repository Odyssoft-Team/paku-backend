"""Feature 0030: mascotas de Paku en HCVet (bloque D). HCVet simulado con httpx.MockTransport; sin base de datos ni
llamadas o credenciales reales."""
from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from app.modules.hcvet.app.mascotas import ErrorMascotas, ServicioMascotasHcvet
from app.modules.hcvet.domain import consentimientos as c
from app.modules.hcvet.domain import mascotas as m
from app.modules.hcvet.domain import sincronizacion as s
from test_integracion_hcvet import (  # dobles del bloque C
    AHORA,
    ALTA_OK,
    DNI,
    VINCULO_BASICO,
    CONFLICTO_DNI,
    HcvetSimulado,
    RepoFalso,
    Reloj,
    correr,
    procesador,
    servicio,
    usuario,
)

FICHA_HCVET = {"id": 321, "nombre": "Luna", "especie": "gato", "raza": "Siamés", "sexo": "hembra",
               "fecha_nacimiento": "2021-03-04", "esterilizado": True, "asociacion_provisional": False,
               "procedencia": {"centro_id": 2, "centro_nombre": "Clínica Huellas"}, "propietarios": []}


class RepoMascotas(RepoFalso):
    def __init__(self):
        super().__init__()
        self.pets: dict = {}
        self.vinculos_m: dict = {}

    def agregar_pet(self, owner_id, **cambios):
        base = dict(id=uuid4(), owner_id=owner_id, name="Firulais", species="dog", breed_name="Mestizo",
                    sex="male", birth_date=None, sterilized=None, updated_at=AHORA - timedelta(minutes=5),
                    deleted_at=None, created_at=AHORA - timedelta(days=1))
        base.update(cambios)
        pet = SimpleNamespace(**base)
        self.pets[pet.id] = pet
        return pet

    async def mascota(self, pet_id):
        return self.pets.get(pet_id)

    async def mascotas_de(self, user_id):
        return [p for p in self.pets.values() if p.owner_id == user_id and p.deleted_at is None]

    async def vinculo_mascota(self, pet_id, *, bloquear=False):
        return self.vinculos_m.get(pet_id)

    async def vinculos_mascotas(self, user_id):
        return [f for f in self.vinculos_m.values() if f.user_id == user_id]

    async def guardar_vinculo_mascota(self, fila):
        self.vinculos_m[fila.pet_id] = fila

    async def crear_mascota(self, pet):
        self.pets[pet.id] = SimpleNamespace(
            id=pet.id, owner_id=pet.owner_id, name=pet.name, species=pet.species.value, breed_name=pet.breed_name,
            sex=pet.sex.value if pet.sex else None, birth_date=pet.birth_date, sterilized=pet.sterilized,
            updated_at=pet.updated_at, deleted_at=None, created_at=pet.created_at)

    def de_mascota(self, pet_id, tipo=None):
        return [o for o in self.ops if o.entidad == s.ENTIDAD_MASCOTA and o.payload.get("pet_id") == str(pet_id)
                and (tipo is None or o.tipo == tipo)]


def mascotas(repo, hcvet=None, activa=True, reloj=None):
    return ServicioMascotasHcvet(repo, activa=activa, cliente=hcvet.cliente() if hcvet else None,
                                 ahora=reloj or Reloj())


def cliente_con_integracion(decisiones=None):
    repo = RepoMascotas()
    u = repo.agregar_usuario(usuario())
    correr(servicio(repo).decidir(u.id, decisiones or [c.Decision(t, True, c.VERSION_TEXTOS) for t in c.TIPOS],
                                  canal="web", ip=None, user_agent=None))
    return repo, u


def vinculado(repo, u, acceso="completo"):
    respuestas = {("POST", "/propietarios"): ALTA_OK} if acceso == "completo" else {
        ("POST", "/propietarios"): CONFLICTO_DNI, ("POST", f"/propietarios/{DNI}/autorizaciones"): VINCULO_BASICO}
    correr(procesador(repo, HcvetSimulado(respuestas)).procesar())
    assert repo.vinculos[u.id].estado == s.VINCULADO and repo.vinculos[u.id].acceso == acceso


def registrada(id_=321, provisional=False):
    return httpx.Response(201, json={**FICHA_HCVET, "id": id_, "asociacion_provisional": provisional})


# --- Continuidad comercial (§11) ---

def test_un_error_de_la_integracion_no_rompe_la_operacion_de_mascotas(monkeypatch):
    from app.modules.hcvet.app import ganchos

    class Roto:
        async def al_crear(self, *_):
            raise RuntimeError("base caída")

    class Sesion:
        revertida = False

        async def rollback(self):
            Sesion.revertida = True

    monkeypatch.setattr(ganchos, "_servicio", lambda _s: Roto())
    correr(ganchos.mascota_creada(Sesion(), uuid4(), uuid4()))  # no lanza
    assert Sesion.revertida


# --- Dominio: matriz de campos (§8.4) ---

def test_la_ficha_no_inventa_datos_que_paku_no_tiene():
    pet = SimpleNamespace(name=" Toby ", species="dog", breed_name=None, sex=None, birth_date=None, sterilized=None)
    assert m.ficha_para_hcvet(pet) == {"nombre": "Toby", "especie": "perro"}


def test_la_ficha_mapea_los_datos_generales():
    pet = SimpleNamespace(name="Luna", species="cat", breed_name="Siamés", sex="female",
                          birth_date=date(2021, 3, 4), sterilized=False)
    assert m.ficha_para_hcvet(pet) == {"nombre": "Luna", "especie": "gato", "raza": "Siamés", "sexo": "hembra",
                                       "fecha_nacimiento": "2021-03-04", "esterilizado": False}


def test_los_datos_de_grooming_no_viajan():
    pet = SimpleNamespace(name="Luna", species="cat", breed_name=None, sex=None, birth_date=None, sterilized=None,
                          size="small", coat_type="long", reactive=True, bite_history=True, notes="muerde",
                          fragrance=True)
    assert set(m.ficha_para_hcvet(pet)) == {"nombre", "especie"}


def test_incorporar_hace_la_transformacion_inversa():
    assert m.datos_paku_desde_hcvet(FICHA_HCVET) == {
        "name": "Luna", "species": "cat", "breed_name": "Siamés", "sex": "female",
        "birth_date": date(2021, 3, 4), "sterilized": True}
    with pytest.raises(ValueError):
        m.datos_paku_desde_hcvet({**FICHA_HCVET, "especie": "otro"})


def test_diferencias_solo_cuenta_datos_presentes_en_ambos():
    pet = SimpleNamespace(name="Luna", species="cat", breed_name=None, sex="female", birth_date=None, sterilized=None)
    assert m.diferencias(pet, {**FICHA_HCVET, "nombre": "Lunita"}) == ["nombre"]


# --- Registro desde Paku (§8.2) ---

def test_sin_autorizar_la_integracion_no_se_encola_nada():
    repo = RepoMascotas()
    u = repo.agregar_usuario(usuario())
    pet = repo.agregar_pet(u.id)
    assert correr(mascotas(repo).al_crear(u.id, pet.id)) is False
    assert repo.ops == [] and repo.vinculos_m == {}


def test_al_crear_se_encola_el_registro_y_espera_el_vinculo_del_propietario():
    repo, u = cliente_con_integracion()
    pet = repo.agregar_pet(u.id)
    assert correr(mascotas(repo).al_crear(u.id, pet.id)) is True
    (op,) = repo.de_mascota(pet.id)
    assert (op.tipo, op.estado, repo.vinculos_m[pet.id].estado) == (s.REGISTRO_MASCOTA, s.PENDIENTE, m.PENDIENTE)
    # El alta del propietario aún no se procesó: la mascota espera sin gastar intentos.
    hcvet = HcvetSimulado({("POST", "/propietarios"): httpx.Response(503)})
    correr(procesador(repo, hcvet).procesar())
    assert (op.estado, op.motivo, op.intentos) == (s.PENDIENTE, s.ESPERA_VINCULO, 0)
    assert hcvet.cuerpos("POST", "/mascotas") == []


def test_registra_con_idempotency_key_y_guarda_el_id_de_hcvet():
    repo, u = cliente_con_integracion()
    vinculado(repo, u)
    pet = repo.agregar_pet(u.id, birth_date=date(2022, 5, 1))
    correr(mascotas(repo).al_crear(u.id, pet.id))
    hcvet = HcvetSimulado({("POST", "/mascotas"): registrada(321)})

    correr(procesador(repo, hcvet).procesar())

    (op,) = repo.de_mascota(pet.id)
    assert op.estado == s.SINCRONIZADO and op.id_externo == "321"
    fila = repo.vinculos_m[pet.id]
    assert (fila.estado, fila.hcvet_mascota_id, fila.origen, fila.provisional) == (m.SINCRONIZADO, 321, "paku", False)
    (cuerpo,) = hcvet.cuerpos("POST", "/mascotas")
    assert cuerpo == {"nombre": "Firulais", "especie": "perro", "raza": "Mestizo", "sexo": "macho",
                      "fecha_nacimiento": "2022-05-01", "dni_propietario_principal": DNI}
    assert hcvet.solicitudes[-1].headers["Idempotency-Key"] == op.clave_idempotencia
    assert repo.pets[pet.id].id == pet.id  # el id de Paku no cambia (§8.2)


def test_con_acceso_basico_tambien_registra_y_queda_provisional():
    repo, u = cliente_con_integracion()
    vinculado(repo, u, acceso="basico")
    pet = repo.agregar_pet(u.id)
    correr(mascotas(repo).al_crear(u.id, pet.id))
    correr(procesador(repo, HcvetSimulado({("POST", "/mascotas"): registrada(400, provisional=True)})).procesar())
    fila = repo.vinculos_m[pet.id]
    assert (fila.estado, fila.hcvet_mascota_id, fila.provisional) == (m.SINCRONIZADO, 400, True)


def test_un_reintento_lleva_la_misma_ficha_y_la_misma_clave():
    repo, u = cliente_con_integracion()
    vinculado(repo, u)
    pet = repo.agregar_pet(u.id)
    correr(mascotas(repo).al_crear(u.id, pet.id))
    reloj = Reloj()
    hcvet = HcvetSimulado({("POST", "/mascotas"): [httpx.Response(503), registrada(321)]})

    correr(procesador(repo, hcvet, reloj).procesar())
    (op,) = repo.de_mascota(pet.id)
    assert (op.estado, op.reintentable, repo.vinculos_m[pet.id].estado) == (s.FALLIDO, True, m.PENDIENTE)
    pet.name = "Otro nombre"  # el cliente edita la mascota entre intentos
    reloj.avanzar(minutes=2)
    correr(procesador(repo, hcvet, reloj).procesar())

    primero, segundo = hcvet.cuerpos("POST", "/mascotas")
    assert primero == segundo and segundo["nombre"] == "Firulais"
    claves = {r.headers["Idempotency-Key"] for r in hcvet.solicitudes if r.url.path.endswith("/mascotas")}
    assert claves == {op.clave_idempotencia}
    assert op.estado == s.SINCRONIZADO


def test_un_conflicto_queda_como_posible_duplicado_sin_reintentar():
    repo, u = cliente_con_integracion()
    vinculado(repo, u)
    pet = repo.agregar_pet(u.id)
    correr(mascotas(repo).al_crear(u.id, pet.id))
    correr(procesador(repo, HcvetSimulado({("POST", "/mascotas"): httpx.Response(409, json={"detail": "x"})})).procesar())
    (op,) = repo.de_mascota(pet.id)
    assert (op.estado, op.motivo, op.reintentable) == (s.CONFLICTO, m.POSIBLE_DUPLICADO, False)
    assert repo.vinculos_m[pet.id].estado == m.CONFLICTO


def test_hcvet_caido_no_afecta_la_mascota_en_paku():
    repo, u = cliente_con_integracion()
    vinculado(repo, u)
    pet = repo.agregar_pet(u.id)
    correr(mascotas(repo).al_crear(u.id, pet.id))
    correr(procesador(repo, HcvetSimulado({("POST", "/mascotas"): httpx.ConnectError("caído")})).procesar())
    assert repo.pets[pet.id].deleted_at is None and repo.vinculos_m[pet.id].estado == m.PENDIENTE


def test_con_la_integracion_apagada_no_se_envia_nada():
    repo, u = cliente_con_integracion()
    pet = repo.agregar_pet(u.id)
    correr(mascotas(repo).al_crear(u.id, pet.id))
    hcvet = HcvetSimulado()
    assert correr(procesador(repo, hcvet, activa=False).procesar()) == {"tomadas": 0}
    assert hcvet.solicitudes == []


# --- Actualización (§8.6) ---

def _sincronizada(repo, u, **pet):
    vinculado(repo, u)
    mascota = repo.agregar_pet(u.id, **pet)
    correr(mascotas(repo).al_crear(u.id, mascota.id))
    correr(procesador(repo, HcvetSimulado({("POST", "/mascotas"): registrada(321)})).procesar())
    return mascota


def test_un_cambio_de_datos_generales_se_envia_con_datos_al():
    repo, u = cliente_con_integracion()
    pet = _sincronizada(repo, u)
    pet.name, pet.updated_at = "Toby", AHORA
    assert correr(mascotas(repo).al_actualizar(u.id, pet.id)) is True
    correr(mascotas(repo).al_actualizar(u.id, pet.id))  # se agrupa
    assert len(repo.de_mascota(pet.id, s.ACTUALIZACION_MASCOTA)) == 1
    hcvet = HcvetSimulado({("PATCH", "/mascotas/321"): httpx.Response(200, json=FICHA_HCVET)})
    correr(procesador(repo, hcvet).procesar())
    (cuerpo,) = hcvet.cuerpos("PATCH", "/mascotas/321")
    assert cuerpo["nombre"] == "Toby" and cuerpo["datos_al"] == AHORA.isoformat()
    assert repo.de_mascota(pet.id, s.ACTUALIZACION_MASCOTA)[0].estado == s.SINCRONIZADO


def test_si_hcvet_tiene_cambios_mas_recientes_no_se_sobrescriben():
    repo, u = cliente_con_integracion()
    pet = _sincronizada(repo, u)
    correr(mascotas(repo).al_actualizar(u.id, pet.id))
    correr(procesador(repo, HcvetSimulado({("PATCH", "/mascotas/321"): httpx.Response(409, json={})})).procesar())
    (op,) = repo.de_mascota(pet.id, s.ACTUALIZACION_MASCOTA)
    assert (op.estado, op.motivo, op.reintentable) == (s.CONFLICTO, m.CAMBIOS_EN_HCVET, False)
    assert repo.vinculos_m[pet.id].motivo == m.CAMBIOS_EN_HCVET


def test_la_actualizacion_espera_al_registro():
    repo, u = cliente_con_integracion()
    vinculado(repo, u)
    pet = repo.agregar_pet(u.id)
    correr(mascotas(repo).al_crear(u.id, pet.id))
    correr(mascotas(repo).al_actualizar(u.id, pet.id))
    correr(procesador(repo, HcvetSimulado({("POST", "/mascotas"): httpx.Response(503)})).procesar())
    (act,) = repo.de_mascota(pet.id, s.ACTUALIZACION_MASCOTA)
    assert (act.estado, act.motivo, act.intentos) == (s.PENDIENTE, m.ESPERA_REGISTRO, 0)


# --- Desvincular y eliminar (§8.6) ---

def test_eliminar_en_paku_desvincula_sin_tocar_hcvet():
    repo, u = cliente_con_integracion()
    pet = _sincronizada(repo, u)
    correr(mascotas(repo).al_actualizar(u.id, pet.id))
    assert correr(mascotas(repo).al_eliminar(u.id, pet.id)) is True
    assert repo.vinculos_m[pet.id].estado == m.DESVINCULADA
    assert repo.vinculos_m[pet.id].hcvet_mascota_id == 321  # se conserva la referencia
    assert repo.de_mascota(pet.id, s.ACTUALIZACION_MASCOTA)[0].estado == s.CANCELADO
    hcvet = HcvetSimulado()
    correr(procesador(repo, hcvet).procesar())
    assert not [r for r in hcvet.solicitudes if r.method == "DELETE"]


def test_volver_a_registrar_una_desvinculada_reusa_su_ficha():
    repo, u = cliente_con_integracion()
    pet = _sincronizada(repo, u)
    correr(mascotas(repo).desvincular(u.id, pet.id))
    antes = len(repo.ops)
    vista = correr(mascotas(repo).registrar(u.id, pet.id))
    assert vista["hcvet"]["estado"] == m.SINCRONIZADO and vista["hcvet"]["hcvet_mascota_id"] == 321
    assert len(repo.ops) == antes  # no se crea otra ficha en HCVet


def test_revocar_la_integracion_cancela_las_operaciones_de_mascotas():
    repo, u = cliente_con_integracion()
    vinculado(repo, u)
    pet = repo.agregar_pet(u.id)
    correr(mascotas(repo).al_crear(u.id, pet.id))
    correr(servicio(repo).decidir(u.id, [c.Decision(c.INTEGRACION, False, c.VERSION_TEXTOS)], canal="web",
                                  ip=None, user_agent=None))
    assert repo.de_mascota(pet.id)[0].estado == s.CANCELADO


# --- Registro explícito de mascotas que ya estaban en Paku ---

def test_registrar_una_mascota_existente_y_reintentar_con_la_misma_clave():
    repo, u = cliente_con_integracion()
    vinculado(repo, u)
    pet = repo.agregar_pet(u.id)
    correr(mascotas(repo).registrar(u.id, pet.id))
    with pytest.raises(ErrorMascotas) as ya:
        correr(mascotas(repo).registrar(u.id, pet.id))
    assert ya.value.code == "PET_ALREADY_LINKED"
    correr(procesador(repo, HcvetSimulado({("POST", "/mascotas"): httpx.Response(422, json={"detail": []})})).procesar())
    (op,) = repo.de_mascota(pet.id)
    assert op.estado == s.FALLIDO and repo.vinculos_m[pet.id].estado == m.FALLIDO
    clave = op.clave_idempotencia
    correr(mascotas(repo).registrar(u.id, pet.id))
    assert repo.de_mascota(pet.id) == [op] and op.clave_idempotencia == clave and op.estado == s.PENDIENTE


def test_registrar_sin_autorizacion_o_de_otro_cliente():
    repo = RepoMascotas()
    u = repo.agregar_usuario(usuario())
    pet = repo.agregar_pet(u.id)
    with pytest.raises(ErrorMascotas) as sin:
        correr(mascotas(repo).registrar(u.id, pet.id))
    assert sin.value.code == "HCVET_NOT_AUTHORIZED"
    with pytest.raises(ErrorMascotas) as ajena:
        correr(mascotas(repo).registrar(uuid4(), pet.id))
    assert ajena.value.status == 404


# --- Mascotas previas en HCVet (§8.3) ---

LISTA = {("GET", f"/propietarios/{DNI}/mascotas"): httpx.Response(200, json={
    "propietario": {}, "mascotas": [FICHA_HCVET, {**FICHA_HCVET, "id": 322, "nombre": "Kiwi", "especie": "otro"}]})}


def test_lista_las_mascotas_de_hcvet_y_cuales_ya_estan_en_paku():
    repo, u = cliente_con_integracion()
    pet = _sincronizada(repo, u)
    vista = correr(mascotas(repo, HcvetSimulado(LISTA)).listar(u.id))
    assert vista["hcvet"]["consultado"] is True
    luna, kiwi = vista["hcvet"]["mascotas"]
    assert (luna["pet_id"], luna["incorporable"]) == (pet.id, False)  # 321 ya está vinculada
    assert (kiwi["pet_id"], kiwi["incorporable"]) == (None, False)  # Paku atiende perros y gatos
    assert vista["mascotas"][0]["hcvet"]["diferencias"] == ["nombre", "especie", "raza", "sexo"]


def test_con_hcvet_caido_se_listan_igual_las_mascotas_de_paku():
    repo, u = cliente_con_integracion()
    _sincronizada(repo, u)
    hcvet = HcvetSimulado({("GET", f"/propietarios/{DNI}/mascotas"): httpx.ConnectError("caído")})
    vista = correr(mascotas(repo, hcvet).listar(u.id))
    assert vista["hcvet"] == {"consultado": False, "motivo": s.HCVET_NO_DISPONIBLE, "mascotas": []}
    assert len(vista["mascotas"]) == 1


@pytest.mark.parametrize("acceso, activa, motivo", [("basico", True, s.ACCESO_BASICO_MOTIVO),
                                                     ("completo", False, s.INTEGRACION_INACTIVA)])
def test_sin_acceso_completo_o_apagada_no_consulta_hcvet(acceso, activa, motivo):
    repo, u = cliente_con_integracion()
    vinculado(repo, u, acceso=acceso)
    hcvet = HcvetSimulado(LISTA)
    vista = correr(mascotas(repo, hcvet, activa=activa).listar(u.id))
    assert vista["hcvet"]["motivo"] == motivo and hcvet.solicitudes == []


def test_incorporar_crea_la_mascota_en_paku_con_el_id_de_hcvet():
    repo, u = cliente_con_integracion()
    vinculado(repo, u)
    hcvet = HcvetSimulado({("GET", "/mascotas/321"): httpx.Response(200, json=FICHA_HCVET)})
    vista = correr(mascotas(repo, hcvet).incorporar(u.id, 321))
    pet = repo.pets[vista["pet_id"]]
    assert (pet.name, pet.species, pet.sex, pet.birth_date) == ("Luna", "cat", "female", date(2021, 3, 4))
    fila = repo.vinculos_m[pet.id]
    assert (fila.hcvet_mascota_id, fila.origen, fila.estado) == (321, m.ORIGEN_HCVET, m.SINCRONIZADO)
    assert hcvet.cuerpos("POST", "/mascotas") == []  # no se crea otra vez en HCVet
    with pytest.raises(ErrorMascotas) as dos:
        correr(mascotas(repo, hcvet).incorporar(u.id, 321))
    assert dos.value.code == "HCVET_PET_ALREADY_IN_PAKU"


def test_incorporar_requiere_acceso_completo_y_perro_o_gato():
    repo, u = cliente_con_integracion()
    vinculado(repo, u, acceso="basico")
    with pytest.raises(ErrorMascotas) as basico:
        correr(mascotas(repo, HcvetSimulado()).incorporar(u.id, 321))
    assert basico.value.code == s.ACCESO_BASICO_MOTIVO
    repo2, u2 = cliente_con_integracion()
    vinculado(repo2, u2)
    otro = HcvetSimulado({("GET", "/mascotas/322"): httpx.Response(200, json={**FICHA_HCVET, "especie": "otro"})})
    with pytest.raises(ErrorMascotas) as especie:
        correr(mascotas(repo2, otro).incorporar(u2.id, 322))
    assert especie.value.status == 422


def test_vincular_resuelve_un_duplicado_sin_crear_otra_ficha():
    repo, u = cliente_con_integracion()
    vinculado(repo, u)
    pet = repo.agregar_pet(u.id, species="cat", name="Luna")
    correr(mascotas(repo).al_crear(u.id, pet.id))  # registro encolado que crearía una ficha duplicada
    hcvet = HcvetSimulado({("GET", "/mascotas/321"): httpx.Response(200, json=FICHA_HCVET)})
    vista = correr(mascotas(repo, hcvet).vincular_existente(u.id, pet.id, 321))
    assert vista["hcvet"]["hcvet_mascota_id"] == 321 and vista["hcvet"]["origen"] == m.ORIGEN_HCVET
    assert repo.de_mascota(pet.id, s.REGISTRO_MASCOTA)[0].estado == s.CANCELADO


def test_vincular_rechaza_otra_especie():
    repo, u = cliente_con_integracion()
    vinculado(repo, u)
    pet = repo.agregar_pet(u.id, species="dog")
    hcvet = HcvetSimulado({("GET", "/mascotas/321"): httpx.Response(200, json=FICHA_HCVET)})
    with pytest.raises(ErrorMascotas) as error:
        correr(mascotas(repo, hcvet).vincular_existente(u.id, pet.id, 321))
    assert error.value.code == "SPECIES_MISMATCH"
