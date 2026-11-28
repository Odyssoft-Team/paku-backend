---
feature: 0030-integracion-mascotas-hcvet
estado: in-progress   # cerrada en implementación (2026-11-28, D-108 a D-111 aprobadas); falta desplegar: migraciones b7d4f2a9c6e1 (Paku) y f6b1d8a3c5e9 (HCVet) sin aplicar
repos: [paku-backend, paku-web, paku-vet-dev, hcvet-backend]
creado: 2026-11-28
---

# Integración de mascotas entre Paku y HCVet (bloque D)

Requerimientos: `specs/integracion-hcvet/PAKU-HCVET-REQUIREMENTS.md` §8 y §11. Decisiones de HCVet: D-107 (acceso básico,
aprobada por el usuario) y D-108 a D-112 (tomadas en este bloque; ver `hcvet-backend/DECISIONS.md`). Tareas:
`PAKU-PETS-001` a `PAKU-PETS-010` en `specs/integracion-hcvet/PAKU-HCVET-TASKS.md`. HCVet: feature 0006.

## Escenarios

Identidad (§8.1)
1. La mascota se identifica en HCVet por el `id` que genera HCVet; Paku lo guarda en `hcvet_mascotas` y conserva su
   `pets.id` (reservas, pagos, historial, frontends). Ni el DNI ni el nombre identifican a la mascota.

Registro (§8.2)
2. Con la integración autorizada, crear una mascota en Paku encola su registro en HCVet; sin autorizar, no se encola nada.
3. El registro espera, sin gastar intentos, a que el propietario quede vinculado.
4. Se envían solo los datos generales que Paku tiene (sin inventar raza, sexo, nacimiento ni esterilización; HCVet D-109).
5. El registro usa una `Idempotency-Key` estable y la misma ficha en todos los reintentos (D-112): nunca dos fichas.
6. Con acceso completo la asociación queda confirmada; con acceso básico HCVet la registra como **provisional** (D-107).
7. HCVet caído: la mascota en Paku no se ve afectada; el registro se reintenta (1 a 240 min, hasta 8 intentos).
8. Una mascota que ya estaba en Paku se registra solo si el cliente lo pide (podría existir en HCVet).

Mascotas previas en HCVet (§8.3)
9. Con acceso completo, el cliente ve sus mascotas de HCVet, cuáles ya están en Paku y cuáles puede agregar.
10. Agregar una crea la mascota en Paku con el mismo identificador de HCVet, sin crearla otra vez en HCVet; luego el
    cliente completa los datos de grooming.
11. Posibles duplicados: nada se fusiona solo. Un 409 al registrar queda como `POSIBLE_DUPLICADO`; el cliente puede
    indicar que su mascota de Paku es una ficha de HCVet (misma especie), y el registro pendiente se cancela.
12. Con acceso básico o la integración apagada no se consulta HCVet y se explica por qué.

Datos (§8.4, §8.5)
13. Matriz de campos en `app/modules/hcvet/domain/mascotas.py`. Los datos de grooming y la proyección local de
    seguridad (reactivo, mordidas, bozal, piel, vacunas al día, antiparasitario) se quedan en Paku.

Actualización y desvinculación (§8.6)
14. Cambiar nombre, raza, sexo, nacimiento o esterilización en Paku encola un PATCH con `datos_al`; varios cambios se
    agrupan.
15. Si HCVet tiene un cambio más reciente (otra plataforma o el dueño): 409, no se sobrescribe ni se reintenta
    (`CAMBIOS_EN_HCVET`); las diferencias se muestran al cliente.
16. Desvincular o eliminar en Paku no borra nada en HCVet. Volver a registrar una desvinculada reusa su ficha.
17. Revocar la integración cancela las operaciones de mascotas pendientes.

Continuidad (§11)
18. Ningún error de la integración rompe crear, editar o eliminar mascotas en Paku.

## Fuera de alcance

- Eventos, pesos e historial (bloque Pet-records).
- Transferencia de propietario, fallecimiento y anulación de fichas en HCVet (HCVet no tiene esos estados todavía; se
  definirán con su fase 3).
- Fusión de fichas duplicadas dentro de HCVet (se resuelve por soporte de HCVet).
- Registro automático de las mascotas anteriores a la autorización (migración, bloque G).
