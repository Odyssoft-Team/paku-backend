# Plan — 0031 Pet-records con HCVet

## hcvet-backend (feature 0007; prerrequisitos de 0002 y 0003)

`registrantes`: `TipoAutor`, `TrazabilidadMixin` (autor, referencia, anulación, `corrige_a_id`) y reglas comunes
(asignar autor, exigir registrante, anular). Eventos y pesos: anulación y corrección, listados solo vigentes, referencia
única entre vigentes, idempotencia en sus `POST`. Tipos `nutricion` y `nota`. `evento.corregir` en el acceso básico y
D-113 en `permisos`. Migración `a8d3f6c1e7b2`. hcvet-dev-frontend: tipos nuevos y autor declarado.

## paku-backend

| Archivo | Qué |
|---|---|
| `hcvet/domain/historial.py` | Mapeo de tipos y campos en ambos sentidos, autor, referencia, vista de lo externo (puro) |
| `hcvet/app/historial.py` | `ServicioHistorialHcvet` (ganchos, consolidado con caché) y `ProcesadorHistorial` |
| `hcvet/app/ganchos.py` | Ganchos a prueba de fallas para Pet-records |
| `hcvet/infra/*` | `hcvet_registros`; acceso a `pet_records`; POST/GET de eventos y pesos, anulación, corrección |
| `hcvet/app/servicio.py` | Delega `entidad = registro`; la revocación también cancela estas operaciones |
| `hcvet/domain/consentimientos.py` | `evento.corregir` en `ALCANCES_PAKU` |
| `pet_records/domain/record.py`, `consolidado.py` | Rol `external`; mezcla, filtros y paginación del consolidado |
| `pet_records/app/use_cases_impl/delete_record.py`, `correct_record.py` | Solo registros propios; corrección sin peso |
| `pet_records/api/*` | Campos nuevos opcionales, consolidado, `X-HCVet-History`, `POST …/correction`, ganchos |

Migración `c5e8a1d4f7b3` (revisa `b7d4f2a9c6e1`): solo `hcvet_registros`. **No aplicada.**

## Frontends

paku-web: tipos de `PetRecordOut` y procedencia en el historial de peso. paku-admin: tipos, etiqueta del rol `external`
y procedencia en el detalle del historial clínico. paku-vet-dev no usa Pet-records: sin cambios.

## Decisiones técnicas menores (tomadas)

- Consolidado en vivo con caché de 60 s en memoria (sin copia local); groomers ven solo lo de Paku.
- Ids estables (UUID5) para mostrar lo externo con el contrato actual.
- Dueño: solo anula o corrige lo que registró él (antes podía eliminar cualquier registro de su mascota).
- `weight_record` no se corrige; se anula o se registra otro.
- Si HCVet ya tenía la referencia (409), se adopta el registro existente.
