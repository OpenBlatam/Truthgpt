# Checklist de Salida a Producción — Cobros TruthGPT Cloud

Esta guía resume los pasos exactos para pasar de entorno sandbox/local a cobros reales con **Stripe** y habilitar el alta pública de clientes en **TruthGPT Cloud**.

---

## 1. Variables de Entorno Requeridas

Configura `truthgpt_cloud/.env` (puedes partir de `truthgpt_cloud/.env.example`) o inyecta estas variables en tu servicio:

| Variable | Valor recomendado en producción | Notas |
| --- | --- | --- |
| `TRUTHGPT_ENV` | `production` | Activa guards estrictos: autenticación obligatoria, bloquea promos 100% gratis (`FREE100`, `SINGULARITY100`), rechaza claves demo y exige `X-Admin-Token` en rutas administrativas. |
| `STRIPE_SECRET_KEY` | `sk_live_...` | Llave secreta de producción de Stripe (o `sk_test_...` para pruebas end-to-end reales con tarjetas de prueba). |
| `STRIPE_PUBLISHABLE_KEY` | `pk_live_...` | Llave pública de Stripe correspondiente al mismo entorno. |
| `STRIPE_WEBHOOK_SECRET` | `whsec_...` | Secreto de firma del webhook de Stripe para verificar `Stripe-Signature`. |
| `TRUTHGPT_BASE_URL` | `https://api.tudominio.com` | URL pública HTTPS sin barra final; define `success_url`, `cancel_url` y `return_url` del Portal. |
| `TRUTHGPT_ADMIN_TOKEN` | Secreto aleatorio (≥32 chars) | Protege `/dashboard` APIs (`/dashboard/overview`, `/billing/config`, `/billing/charge-direct`, `/billing/refund`, `/billing/admin/purge-demo`). |
| `TRUTHGPT_JWT_SECRET` | Secreto aleatorio (≥32 chars) | Firma tokens JWT; nunca usar el valor por defecto en producción. |
| `TRUTHGPT_STORAGE_BACKEND` | `sqlite` | Evita colisiones de archivo JSON en despliegues con tráfico real. |
| `TRUTHGPT_STORAGE_PATH` | `./truthgpt_cloud/cloud_subscriptions_prod.db` | Ruta de la base SQLite de suscripciones e invoices. |
| `TRUTHGPT_DISABLE_DEMO_SEEDS` | `1` | Evita sembrar usuarios ficticios en bases nuevas. |
| `TRUTHGPT_ALLOW_FREE_PROMOS` | `0` | Mantiene deshabilitados cupones de 100% descuento en producción. |
| `TRUTHGPT_CORS_ORIGINS` | `https://tudominio.com,https://api.tudominio.com` | Orígenes permitidos por CORS (no usar `*` en producción). |

---

## 2. Configurar Webhook en Stripe Dashboard

Crea un endpoint en **Stripe Dashboard → Developers → Webhooks**:

- **Endpoint URL:** `https://api.tudominio.com/api/v1/cloud/billing/webhook/stripe`
- **Eventos recomendados:**
  - `checkout.session.completed`
  - `invoice.payment_succeeded`
  - `invoice.payment_failed`
  - `customer.subscription.deleted`
  - `charge.succeeded`
  - `charge.refunded`
- Copia el **Signing secret** (`whsec_...`) y guárdalo en `STRIPE_WEBHOOK_SECRET`.

---

## 3. Rutas Listas para Usuarios y Administración

| Ruta | Uso | Acceso |
| --- | --- | --- |
| `GET /pricing` | Página pública de compra de suscripciones (`Starter`, `Pro`, `Ultra`, `Enterprise`) y paquetes de tokens | Pública |
| `GET /checkout/success` | Verificación automática post-checkout (`verify-session`) y entrega inmediata de API Key | Pública |
| `GET /checkout/cancel` | Página de retorno si el usuario cancela en Stripe Checkout | Pública |
| `GET /portal` | Portal self-service del cliente (ver uso, facturas/recibos, comprar token packs, abrir Stripe Customer Portal, cancelar) | Cliente (API Key / JWT) |
| `GET /dashboard` | Panel ejecutivo de MRR, ARR, churn, configuración Stripe (`openStripeConfigModal`), alta manual de clientes y purga demo | Admin (`X-Admin-Token`) |

---

## 4. Verificación Previa al Lanzamiento

Ejecuta el chequeo integrado antes de abrir tráfico:

```bash
python truthgpt_cloud_server.py --check
# Modo estricto para exigir live charges ready:
python truthgpt_cloud_server.py --check --strict
```

O desde la CLI:

```bash
truth cloud billing-check
```

Si migraste una base previa con cuentas seed de demostración, ejecútalo desde el botón **Purgar Cuentas Demo** en `/dashboard` o mediante:

```bash
curl -X POST https://api.tudominio.com/api/v1/cloud/billing/admin/purge-demo \
  -H "X-Admin-Token: TU_ADMIN_TOKEN"
```

---

## 5. Prueba Smoke de Compra Real / Test

1. Abre `https://api.tudominio.com/pricing`.
2. Registra correo y nombre, elige un plan y completa el pago en Stripe Checkout.
3. Confirma redirección a `/checkout/success?session_id=...` y verifica que:
   - Se muestra tu `tgpt_...` API Key de cliente.
   - El tier del usuario cambió en `cloud_subscriptions_prod.db` sin duplicar facturas cuando llegue el webhook `checkout.session.completed` / `invoice.payment_succeeded`.
   - `/portal` carga el estado real, recibos y botón **Gestionar Método de Pago en Stripe**.

