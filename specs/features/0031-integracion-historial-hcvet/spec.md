---
feature: 0031-integracion-historial-hcvet
estado: in-progress   # implementada sin desplegar; migraciones c5e8a1d4f7b3 (Paku) y a8d3f6c1e7b2 (HCVet) sin aplicar
repos: [paku-backend, paku-web, paku-admin, hcvet-backend, hcvet-dev-frontend]
creado: 2026-11-28
---

# Integración de Pet-records con HCVet (bloque E)

Requerimientos: `specs/integracion-hcvet/PAKU-HCVET-REQUIREMENTS.md` §9, §10 y §11. HCVet: feature 0007 y
decisiones D-113 a D-116. Tareas: `PAKU-RECORDS-001` a `010` en `specs/integracion-hcvet/PAKU-HCVET-TASKS.md`. No migra
historiales existentes (bloque G).

## Escenarios

Registro (§9.2)
1. Un registro nuevo de Pet-records se guarda en Paku como siempre. Si la mascota está vinculada a HCVet y el dueño
   concedió `integracion_hcvet` y `registro_eventos`, se encola su envío; si no, no se envía nada.
2. El envío espera, sin gastar intentos, al vínculo del dueño y a que la mascota tenga su id de HCVet.
3. Va con `Idempotency-Key` estable, el mismo cuerpo en cada reintento y `referencia_externa = paku:pet_record:<id>`;
   un 409 por referencia ya registrada adopta el registro existente (sin duplicar).
4. HCVet caído: Pet-records funciona igual; se reintenta (hasta 8 intentos).

Mapeo (§9.3) y procedencia (§9.4)
5. Todos los tipos de Paku tienen destino (tabla en `hcvet/domain/historial.py`), sin `otro`; `nutrition` y `note` usan
   los tipos nuevos de HCVet. `datos` lleva todo el `data` de Paku y el tipo y título originales.
6. Autor declarado según quién registró en Paku (dueño → propietario, groomer, admin → administrativo, sistema →
   automatizado). Lo del dueño no lleva `profesional`; el del groomer, su `performed_by`.

Historial consolidado (§9.5)
7. `GET /pets/{id}/records` devuelve, para el dueño y el admin, lo de Paku y lo que HCVet tiene de otros
   establecimientos o del dueño (`source = "hcvet"`, `recorded_by_role = "external"`, procedencia, autor y profesional),
   del más reciente al más antiguo, con los mismos filtros y paginación. Lo que Paku envió no se repite.
8. Se consulta en vivo con caché de 60 s; no se guarda copia. Sin autorización de historial compartido, con la
   integración apagada, mascota no vinculada o HCVet caído, se devuelve lo de Paku; `X-HCVet-History` dice por qué.
9. Con acceso básico, HCVet solo devuelve lo de Paku (D-107): no aparece nada externo.

Anulación y corrección (§9.6)
10. Solo se anulan o corrigen registros propios: el dueño, los que registró él; el admin, cualquiera de Paku; los de
    otros establecimientos, nunca. Nada se borra: en Paku queda `deleted_at` y en HCVet se anula con motivo.
11. La corrección crea un registro nuevo del mismo tipo y anula el anterior, en Paku y en HCVet.
12. Si se anula o corrige antes de que el alta llegue a HCVet, no se envía lo anulado; si el alta pudo haber llegado
    (sin respuesta), se espera su resultado.
12b. (D-113) Anular o corregir en HCVet exige lo mismo que registrar: `integracion_hcvet` y `registro_eventos` concedidos
    y el vínculo no revocado. Si el dueño revoca, no se encola nada nuevo y lo ya encolado se cancela al procesarse
    (`SIN_CONSENTIMIENTO_EVENTOS`); lo ya registrado en HCVet se conserva y en Paku el registro se elimina igual.

Peso (§10)
13. `weight_record` se envía al historial de pesos de HCVet. El peso operativo (`pets.weight_kg`), la cotización, el
    bloqueo por servicio y `price_check` siguen solo en Paku, al registrar en Pet-records.
14. Ninguna sincronización, reintento ni peso externo cambia el peso operativo ni genera cobros.
15. El peso no se corrige (409 `RECORD_WEIGHT_NOT_CORRECTABLE`): se registra uno nuevo o se anula. Anular no cambia el
    peso operativo ni cobros ya calculados.

## Fuera de alcance

- Migrar los historiales existentes (bloque G).
- Detalle de un registro externo por id (`GET /pets/{id}/records/{rid}` sirve solo los de Paku).
- Pantalla de corrección en los frontends (la API existe).
