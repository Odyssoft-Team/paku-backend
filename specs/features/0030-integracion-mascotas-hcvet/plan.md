# Plan — 0030 integración de mascotas con HCVet

## hcvet-backend (feature 0006)

- Reglas de acceso (`acceso/reglas.py`, `acceso/permisos.py`): `Acceso.PROPIO` y `cargar_basicos` (D-107); vínculos
  provisionales visibles solo para el dueño y la plataforma que registró.
- Mascotas: procedencia (`registrada_por_centro_id`), `actualizado_en`, `provisional` en el vínculo; campos opcionales
  (D-109); actualización por plataformas con `mascota.actualizar` y `datos_al` (D-110); confirmación por el dueño y
  automática al otorgar acceso completo (D-111); `Idempotency-Key` en `POST /v1/mascotas` (D-112).
- Eventos y pesos: con acceso propio, solo los registros de la plataforma.
- Migración `f6b1d8a3c5e9` (revisa `e5a9c3f7d2b4`). **No aplicada.**
- hcvet-dev-frontend: tipos y vistas con campos sin dato, procedencia y asociación provisional.

## paku-backend

| Archivo | Qué |
|---|---|
| `hcvet/domain/mascotas.py` | Matriz de campos, estados, motivos y transformaciones (puro) |
| `hcvet/app/mascotas.py` | `ServicioMascotasHcvet` (ganchos, acciones del cliente, listado) y `ProcesadorMascotas` |
| `hcvet/app/ganchos.py` | Llamados desde `pets` tras confirmar; nunca propagan errores |
| `hcvet/infra/models.py`, `repositorio.py`, `cliente.py` | `hcvet_mascotas`; acceso a `pets`; POST/PATCH/GET de mascotas en HCVet |
| `hcvet/app/servicio.py` | El procesador delega las operaciones `entidad = mascota`; la revocación también las cancela |
| `hcvet/api/router.py`, `schemas.py` | Rutas `/users/me/hcvet/mascotas…` |
| `pets/api/router.py` | Ganchos en crear, editar (solo datos generales) y eliminar |
| `hcvet/domain/consentimientos.py` | `mascota.actualizar` agregado a `ALCANCES_PAKU` |

Reutiliza del bloque C: `hcvet_operaciones` (outbox), estados, esperas, reintentos, `FOR UPDATE SKIP LOCKED`, la
clasificación de fallas y la API de administración de la cola.

Migración `b7d4f2a9c6e1` (revisa `a3c9e7f1b5d2`): solo `hcvet_mascotas`. **No aplicada** (el contenedor la aplicará al
iniciar en el próximo despliegue).

## paku-web y paku-vet-dev

Lógica pura `describirMascota` y `motivoMascotasHcvet` (idéntica en ambos), servicio de API y sección «Tus mascotas en
HCVet» dentro de «Historial clínico». Prueba: `pnpm test:hcvet` (paku-web).

## Decisiones técnicas menores (tomadas)

- La ficha del primer intento se guarda en la operación (sin DNI) para reintentar con el mismo cuerpo.
- Las mascotas anteriores a la autorización no se registran solas (evita duplicados con fichas que ya existían).
- Incorporar requiere acceso completo y especie perro o gato; la raza de HCVet queda como texto, sin `breed_id`.
- `vincular` exige misma especie; nombre y raza no se comparan.
- Una ficha de HCVet se vincula a una sola mascota activa por cliente (índice único parcial).
- El listado consulta HCVet en vivo y, si falla, muestra lo de Paku.
