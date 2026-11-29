# Features

Una carpeta por feature: `NNNN-slug/` con `spec.md`, `plan.md`, `tasks.md`.

## Numeración

`NNNN` = correlativo global de 4 dígitos (`0001`, `0002`…), **por repo**.
El slug es corto y en kebab-case: `0007-culqi-checkout`.

## Ciclo de vida

1. `spec.md` — se escribe y se aprueba. Sin tech, sin código.
2. `plan.md` — se escribe y se aprueba. Cómo, archivos, riesgos.
3. `tasks.md` — checklist. Se marca durante la implementación.
4. Implementación → PR que referencia `specs/features/NNNN-slug/`.
5. Al mergear: `spec.md` pasa a estado `done`. Si cambió algo, se actualiza el spec (es el canon).

## Estado (frontmatter en spec.md)

`draft` → `approved` → `in-progress` → `done` · o `abandoned`.

## Índice

| # | Feature | Repo(s) | Estado |
|---|---------|---------|--------|
| 0001 | `wallet-culqi-customer` | paku-backend | in-progress |
| 0002 | `busqueda-direcciones` | paku-backend, paku-monorepo | in-progress |
| 0003 | `saldo-por-peso` | paku-backend, paku-admin, paku-web | in-progress |
| 0004 | `precios-por-pelaje` | paku-backend, paku-admin | in-progress |
| 0009 | `inventario` | paku-backend, paku-admin | in-progress |
| 0010 | `parametros-generales` | paku-backend, paku-admin | in-progress |
| 0011 | `clientes-crm` | paku-backend, paku-admin | in-progress |
| 0012 | `costo-groomer` | paku-backend, paku-admin | in-progress |
| 0013 | `campanas` | paku-backend, paku-admin, paku-monorepo | in-progress |
| 0014 | `dashboard-gerencial` | paku-backend, paku-admin | in-progress |
| 0015 | `capturas-inventario` | paku-backend, paku-admin | in-progress |
| 0016 | `reporte-ventas` | paku-backend, paku-admin | in-progress |
| 0017 | `resultados-campanas` | paku-backend, paku-admin | in-progress |
| 0018 | `correo-resend` | paku-backend, paku-admin | in-progress |
| 0019 | `simulador-servicio` | paku-backend, paku-admin | in-progress |
| 0020 | `boletas-nubefact` | paku-backend, paku-admin | abandoned (→ 0023) |
| 0021 | `inventario-compras-y-anulacion` | paku-backend, paku-admin | in-progress |
| 0022 | `libro-de-reclamaciones` | paku-backend, paku-web, paku-admin | in-progress |
| 0023 | `facturacion-intifact` | paku-backend, paku-admin, paku-web | in-progress |
| 0024 | `pnl-mensual` | paku-backend, paku-admin | in-progress |
| 0025 | `venta-con-insumos` | paku-backend, paku-web | in-progress |
| 0026 | `gastos-operativos` | paku-backend, paku-admin | in-progress |
| 0027 | `registro-con-dni` | paku-backend, paku-web, paku-vet-dev, datosperu-backend | in-progress (implementación completa; pendientes previos a producción B-P1–B-P5) |
| 0028 | `integracion-propietarios-hcvet` | paku-backend, paku-web, paku-vet-dev, paku-admin | in-progress (2026-11-29: 401 sin gastar intentos, logs visibles, cola en Paku Admin) |
| 0029 | `configuracion-integraciones` | paku-backend, paku-admin | in-progress (implementada; migración `a3c9e7f1b5d2` sin aplicar) |
| 0030 | `integracion-mascotas-hcvet` | paku-backend, paku-web, paku-vet-dev, hcvet-backend | in-progress (implementada y cerrada en implementación; D-108 a D-111 aprobadas; migraciones sin aplicar) |
| 0031 | `integracion-historial-hcvet` | paku-backend, paku-web, paku-admin, hcvet-backend | in-progress (implementada; migraciones sin aplicar) |

## Cross-repo

Una feature puede tocar varios repos. Vive en el `specs/` del repo donde está el grueso del trabajo;
si es dominio/API, va en `paku-backend`. El `plan.md` lista el impacto en cada repo.
