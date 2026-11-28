# Plan — 0029 interruptores de integración

## paku-backend

| Archivo | Qué |
|---|---|
| `app/core/flags.py` | Copia en memoria de los interruptores (apagados por defecto, vencimiento de 10 s); sin dependencias |
| `app/core/settings.py` | `DNI_OBLIGATORIO` y `HCVET_INTEGRACION_ACTIVA` pasan a ser propiedades que leen `flags` (el código existente no cambia) |
| `general_settings/domain/settings.py` | Sección `integrations`, tipo `boolean`, campos `hcvet_integration_active` y `dni_required` |
| `general_settings/app/flags.py` | `refrescar()` (lee la base si venció; si falla, conserva lo que había) y `aplicar()` tras guardar |
| `general_settings/app/integraciones.py` | Estado de conexión con HCVet y Datos Perú, sin credenciales |
| `general_settings/infra/models.py` y repositorio | `general_settings_changes` (solo inserción) en la misma transacción que el cambio |
| `general_settings/api/router.py` | `GET /admin/settings/changes`, `GET /admin/settings/integrations` |
| `app/main.py` | Middleware que llama a `refrescar()` en cada petición |
| `hcvet/app/servicio.py` | El job de la cola llama a `refrescar()` antes de mirar el interruptor |

Migración `a3c9e7f1b5d2` (revisa `f4b2c8e1a7d3`): solo crea `general_settings_changes`. **No aplicada.** El contenedor
de Paku corre `alembic upgrade head` al iniciar: se aplicará en el próximo despliegue.

## paku-admin

`lib/services/settings.ts` (tipos `boolean`, cambios, estado) y `app/dashboard/configuracion/parametros/page.tsx`
(interruptores, «Probar conexión», últimos cambios).

## Decisiones técnicas menores (tomadas)

- Propiedades en `settings` en vez de cambiar cada uso: el código síncrono (validaciones de perfil) sigue igual.
- Vencimiento de 10 s: un solo proceso (uvicorn sin workers) lo ve al instante; varios, en 10 s.
- La auditoría es genérica: registra cualquier parámetro de la configuración general, no solo los interruptores.
