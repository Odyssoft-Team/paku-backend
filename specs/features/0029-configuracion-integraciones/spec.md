---
feature: 0029-configuracion-integraciones
estado: in-progress   # implementada; migración a3c9e7f1b5d2 sin aplicar
repos: [paku-backend, paku-admin]
creado: 2026-11-28
---

# Interruptores de integración administrables desde Paku Admin

Pedido del usuario (2026-11-28): trasladar `HCVET_INTEGRACION_ACTIVA` y `DNI_OBLIGATORIO` a la configuración
persistente, reutilizando el módulo de configuración (feature 0010), con cambios sin reiniciar y auditados, y mostrar el
estado de conexión con HCVet y Datos Perú sin exponer credenciales. Ambos apagados al inicio.

## Escenarios

1. Sin cambios del admin, ambos interruptores están apagados (no hay filas: valen su valor por defecto).
2. El admin enciende uno en Configuración › Parámetros › Integraciones: se aplica sin reiniciar el backend (de inmediato
   en el proceso que atiende; en otros, a más tardar en 10 s).
3. Solo se aceptan `true`/`false` (o `null` para volver al valor por defecto); otro valor → 422 `SETTING_INVALID` y no se
   guarda ningún cambio de esa solicitud.
4. Cada cambio de valor guardado deja un registro de solo inserción: clave, valor anterior, valor nuevo, quién y cuándo.
   Guardar el mismo valor no deja registro.
5. Si la base no se puede leer, los interruptores conservan el último valor leído (o quedan apagados si nunca se leyó).
6. `GET /admin/settings/integrations` muestra, para HCVet y Datos Perú, el host, si hay clave configurada y el resultado
   de una prueba de conexión; nunca la clave ni parte de ella.
   - HCVet: `GET /centros/actual` con la API Key (valida servicio y clave; devuelve el nombre de la plataforma).
   - Datos Perú: `GET /health` sin credencial (no hay forma de validar la clave sin gastar una consulta de DNI).
7. Las variables de entorno `HCVET_INTEGRACION_ACTIVA` y `DNI_OBLIGATORIO` dejan de leerse.

## Fuera de alcance

- Mover las URL y claves de HCVet o Datos Perú a la base: siguen en el entorno del servidor (son credenciales).
