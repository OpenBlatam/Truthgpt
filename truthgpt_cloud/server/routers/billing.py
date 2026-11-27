"""
💳 TruthGPT Cloud Server - Billing, Stripe Checkout, Webhooks & Customer Portal Router
Handles public pricing/checkout pages, Stripe Live/Test Checkout verification,
signed webhooks, subscriptions, token packs, invoices, receipts, and admin monetization APIs.
"""

import json
import logging
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

from ..dashboard_html import get_dashboard_html
from ..dependencies import (
    is_admin_authenticated,
    require_admin,
    resolve_effective_user_id,
    resolve_user,
)
from ..models import (
    ApplyPromoRequest,
    BillingConfigUpdateRequest,
    CancelSubscriptionRequest,
    CheckoutCompleteRequest,
    CheckoutSessionRequest,
    DirectChargeRequest,
    IssueTokenRequest,
    PaymentLinkRequest,
    PortalSessionRequest,
    ReactivateSubscriptionRequest,
    RefundPaymentRequest,
    RegisterCheckoutRequest,
    TokenPackPurchaseRequest,
    UpgradeRequest,
    UserAuthRequest,
    WebhookRegisterRequest,
    WebhookTestTriggerRequest,
    WebhookVerifyRequest,
)
from ..portal_html import (
    get_checkout_cancel_html,
    get_checkout_success_html,
    get_customer_portal_html,
    get_pricing_html,
)
from ...billing.gateways import PaymentGatewayService
from ...billing.promo import calculate_promo_discount
from ...billing.subscription import DEMO_SEED_USER_IDS, subscription_manager
from ...billing.token_packs import get_token_pack_catalog, validate_token_pack_id
from ...billing.webhooks import webhook_manager
from ...core.env import get_billing_readiness_report, is_production_mode, is_strict_auth_enabled
from ...core.exceptions import PaymentError, PaymentRequiredError, TruthGPTCloudError
from ...core.tiers import CloudTier, get_all_tiers, get_tier_config
from ...rate_limiting import token_bucket_limiter
from ...security.manager import create_session_jwt

logger = logging.getLogger("TruthGPT.CloudServerBilling")

router = APIRouter(tags=["Billing & Subscriptions"])


def _resolve_authoritative_checkout(
    tier_id: Optional[str],
    pack_id: Optional[str],
    billing_cycle: str,
    promo_code: Optional[str],
    custom_amount_usd: Optional[float],
    allow_free_promos: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Compute server-authoritative pricing for subscriptions, token packs, or custom top-ups.
    Prevents client-side price tampering on paid tiers and packs.
    """
    raw_tier = (tier_id or "").strip().lower()
    raw_pack = (pack_id or "").strip().lower()
    cycle = (billing_cycle or "monthly").strip().lower()

    if raw_pack or raw_tier.startswith("pack_") or raw_tier.startswith("topup_pack_"):
        pack = validate_token_pack_id(raw_pack or raw_tier)
        base = float(pack["price_usd"])
        final_amt, discount_usd, applied_promo = calculate_promo_discount(
            base, promo_code, allow_free_promos=allow_free_promos
        )
        return {
            "purchase_type": "token_pack",
            "tier_id": pack["pack_id"],
            "pack_id": pack["pack_id"],
            "billing_cycle": "one_time",
            "product_name": f"{pack['name']} (+{pack['tokens']:,} tokens)",
            "base_amount_usd": base,
            "amount_usd": final_amt,
            "discount_usd": discount_usd,
            "promo_code": applied_promo,
        }

    if raw_tier in ("free", "pro", "ultra", "enterprise"):
        tier_enum = CloudTier(raw_tier)
        cfg = get_tier_config(tier_enum)
        if tier_enum == CloudTier.FREE:
            return {
                "purchase_type": "free",
                "tier_id": "free",
                "pack_id": None,
                "billing_cycle": "monthly",
                "product_name": cfg.name,
                "base_amount_usd": 0.0,
                "amount_usd": 0.0,
                "discount_usd": 0.0,
                "promo_code": None,
            }
        base = cfg.price_yearly_usd if cycle == "yearly" else cfg.price_monthly_usd
        final_amt, discount_usd, applied_promo = calculate_promo_discount(
            base, promo_code, allow_free_promos=allow_free_promos
        )
        return {
            "purchase_type": "subscription",
            "tier_id": tier_enum.value,
            "pack_id": None,
            "billing_cycle": "yearly" if cycle == "yearly" else "monthly",
            "product_name": f"TruthGPT Cloud {cfg.name} ({'Anual' if cycle == 'yearly' else 'Mensual'})",
            "base_amount_usd": base,
            "amount_usd": final_amt,
            "discount_usd": discount_usd,
            "promo_code": applied_promo,
        }

    # Custom amount / prepaid credit top-up
    amt = float(custom_amount_usd or 0.0)
    if amt < 0.50:
        raise HTTPException(
            status_code=400,
            detail=f"El monto personalizado mínimo es $0.50 USD (recibido: ${amt:.2f}).",
        )
    return {
        "purchase_type": "credit_topup" if raw_tier == "credit_topup" else "custom",
        "tier_id": raw_tier or "custom",
        "pack_id": None,
        "billing_cycle": "one_time",
        "product_name": "TruthGPT Cloud Credit / Custom Service",
        "base_amount_usd": round(amt, 2),
        "amount_usd": round(amt, 2),
        "discount_usd": 0.0,
        "promo_code": None,
    }


# ---------------------------------------------------------------------------
# ⚙️ Admin Configuration & Readiness Diagnostics
# ---------------------------------------------------------------------------

@router.post("/api/v1/cloud/billing/config")
async def update_billing_config_endpoint(
    req: BillingConfigUpdateRequest,
    _admin: bool = Depends(require_admin),
):
    """Update Stripe & production credentials dynamically in memory and persist to .env."""
    status = PaymentGatewayService.update_stripe_credentials(
        secret_key=req.stripe_secret_key,
        publishable_key=req.stripe_publishable_key,
        webhook_secret=req.stripe_webhook_secret,
        base_url=req.base_url,
        admin_token=req.admin_token,
        jwt_secret=req.jwt_secret,
        persist_to_env=True,
    )
    test_res = None
    if req.test_after_save and (req.stripe_secret_key or PaymentGatewayService.is_stripe_configured()):
        test_res = PaymentGatewayService.test_stripe_connection()
    return {
        "success": True,
        "message": "Credenciales de pasarela actualizadas exitosamente.",
        "gateways": status,
        "test_connection": test_res,
    }


@router.get("/api/v1/cloud/billing/test-connection")
async def test_stripe_connection_endpoint(_admin: bool = Depends(require_admin)):
    """Test connection with Stripe API using currently configured STRIPE_SECRET_KEY."""
    return PaymentGatewayService.test_stripe_connection()


@router.get("/api/v1/cloud/billing/readiness")
async def billing_readiness_endpoint(
    request: Request,
    _admin: bool = Depends(require_admin),
):
    """Inspect live payment, webhook, URL, and security readiness for production charging."""
    demo_count = sum(1 for uid in DEMO_SEED_USER_IDS if uid in subscription_manager._users)
    return get_billing_readiness_report(request=request, demo_accounts_count=demo_count)


@router.post("/api/v1/cloud/billing/admin/purge-demo")
async def purge_demo_accounts_endpoint(_admin: bool = Depends(require_admin)):
    """Remove seeded demo accounts from subscription storage before going live."""
    removed = subscription_manager.purge_demo_accounts()
    return {
        "success": True,
        "removed_count": removed,
        "message": f"Se eliminaron {removed} cuentas demo de la base de datos.",
    }


@router.get("/api/v1/cloud/billing/public-config")
async def get_public_billing_config(request: Request):
    """Public safe billing configuration for customer pricing/checkout UI (no secrets exposed)."""
    gw = PaymentGatewayService.get_gateway_status(request=request)["stripe"]
    return {
        "success": True,
        "stripe_mode": gw["mode"],
        "stripe_publishable_key": PaymentGatewayService.get_stripe_publishable_key(),
        "charges_real_money": gw["charges_real_money"],
        "tiers": get_all_tiers(),
        "token_packs": get_token_pack_catalog(),
    }


# ---------------------------------------------------------------------------
# 🛒 Public Pricing, Token Packs & Self-Service Checkout
# ---------------------------------------------------------------------------

@router.get("/pricing", response_class=HTMLResponse)
@router.get("/checkout", response_class=HTMLResponse)
@router.get("/buy", response_class=HTMLResponse)
@router.get("/plans", response_class=HTMLResponse)
async def serve_pricing_page():
    """Serve public SaaS pricing and Stripe Checkout onboarding page."""
    return HTMLResponse(content=get_pricing_html(), status_code=200)


@router.get("/checkout/success", response_class=HTMLResponse)
async def serve_checkout_success_page():
    """Serve Stripe Checkout return verification & API key reveal page."""
    return HTMLResponse(content=get_checkout_success_html(), status_code=200)


@router.get("/checkout/cancel", response_class=HTMLResponse)
async def serve_checkout_cancel_page():
    """Serve Stripe Checkout cancellation page."""
    return HTMLResponse(content=get_checkout_cancel_html(), status_code=200)


@router.get("/portal", response_class=HTMLResponse)
@router.get("/account", response_class=HTMLResponse)
@router.get("/billing", response_class=HTMLResponse)
async def serve_customer_portal_page():
    """Serve customer self-service subscription, invoice, and API key portal."""
    return HTMLResponse(content=get_customer_portal_html(), status_code=200)


@router.get("/api/v1/cloud/tiers")
async def list_tiers():
    """Retrieve all available subscription plans and comparison matrix."""
    return {
        "success": True,
        "tiers": get_all_tiers(),
        "gemini_comparison": {
            "truthgpt_pro_vs_gemini_advanced": "TruthGPT Pro includes Z3 SMT Mathematical Verification & DbC Contracts not present in Gemini Advanced.",
            "truthgpt_ultra_vs_gemini_ultra": "TruthGPT Ultra features Quantum Consensus Ensemble across multiple frontier LLMs + 2M context + Zero-Queue inference.",
        },
    }


@router.get("/api/v1/cloud/billing/token-packs")
async def list_token_packs():
    """Retrieve all available on-demand token top-up packs."""
    return {
        "success": True,
        "token_packs": get_token_pack_catalog(),
    }


@router.post("/api/v1/cloud/auth/register-checkout")
async def register_and_create_checkout(req: RegisterCheckoutRequest, request: Request):
    """
    Self-service onboarding endpoint: registers (or resolves) customer by email on FREE tier
    and returns either immediate FREE credentials or a Stripe Checkout URL for paid plans/packs.
    """
    email = (req.email or "").strip()
    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="Correo electrónico inválido.")

    pricing = _resolve_authoritative_checkout(
        tier_id=req.tier_id,
        pack_id=req.pack_id,
        billing_cycle=req.billing_cycle,
        promo_code=req.promo_code,
        custom_amount_usd=req.amount_usd,
    )

    existing = subscription_manager.get_user_by_email(email)
    is_new_user = existing is None
    if existing:
        user = existing
    else:
        user = subscription_manager.register_user(
            email=email,
            name=(req.name or "Cliente TruthGPT").strip(),
            tier=CloudTier.FREE,
        )

    if pricing["purchase_type"] == "free":
        if not is_new_user:
            raise HTTPException(
                status_code=409,
                detail="Este correo ya tiene una cuenta registrada. Inicia sesión en /portal con tu API Key.",
            )
        return {
            "success": True,
            "free_signup": True,
            "user_id": user.user_id,
            "tier": user.tier.value,
            "api_key": user.api_keys[0] if user.api_keys else None,
            "amount_usd": 0.0,
        }

    # Handle 100%-discount promo code ONLY when allowed (non-production or explicit TRUTHGPT_ALLOW_FREE_PROMOS=1)
    if pricing["amount_usd"] <= 0:
        if pricing["purchase_type"] == "token_pack":
            res = subscription_manager.purchase_token_pack(
                user_id=user.user_id,
                pack_id=pricing["pack_id"],
                promo_code=pricing["promo_code"],
            )
        else:
            res = subscription_manager.upgrade_subscription(
                user_id=user.user_id,
                target_tier=pricing["tier_id"],
                billing_cycle=pricing["billing_cycle"],
                promo_code=pricing["promo_code"],
            )
        return {
            "success": True,
            "free_signup": True,
            "user_id": user.user_id,
            "tier": user.tier.value,
            "api_key": user.api_keys[0] if (is_new_user and user.api_keys) else None,
            "amount_usd": 0.0,
            "invoice": res.get("invoice"),
        }

    session_res = PaymentGatewayService.create_checkout_session(
        user_id=user.user_id,
        tier_id=pricing["tier_id"],
        amount_usd=pricing["amount_usd"],
        billing_cycle=pricing["billing_cycle"],
        customer_email=user.email,
        stripe_customer_id=getattr(user, "stripe_customer_id", None),
        success_url=req.success_url,
        cancel_url=req.cancel_url,
        metadata={
            "purchase_type": pricing["purchase_type"],
            "pack_id": pricing["pack_id"] or "",
            "promo_code": pricing["promo_code"] or "",
            "product_name": pricing["product_name"],
            "customer_name": user.name,
            "customer_email": user.email,
        },
        request=request,
    )
    session_res["user_id"] = user.user_id
    session_res["pack_id"] = pricing["pack_id"]
    return session_res


@router.get("/api/v1/cloud/billing/checkout/verify-session")
async def verify_checkout_session_endpoint(session_id: str = Query(...)):
    """
    Verify a Stripe Checkout Session directly against Stripe API and idempotently
    fulfill the user's subscription, token pack, or credit top-up.
    """
    session_data = PaymentGatewayService.retrieve_checkout_session(session_id)
    if session_data.get("payment_status") not in ("paid", "no_payment_required"):
        raise PaymentRequiredError(
            message=f"La sesión de pago aún no está liquidada (estado: {session_data.get('payment_status')}).",
            reason="unpaid_checkout_session",
        )

    fulfill_res = subscription_manager.fulfill_stripe_checkout(session_data)
    user = subscription_manager.get_user(fulfill_res["user_id"])

    # Reveal API key on first verification or within 10 minutes of invoice issuance
    reveal_key: Optional[str] = None
    if user and user.api_keys:
        if not fulfill_res.get("already_processed"):
            reveal_key = user.api_keys[0]
        elif user.invoices:
            try:
                inv_ts = datetime.fromisoformat(user.invoices[0].created_at).timestamp()
                if abs(datetime.now(timezone.utc).timestamp() - inv_ts) <= 600:
                    reveal_key = user.api_keys[0]
            except Exception:
                pass

    return {
        "success": True,
        "verified": True,
        "already_processed": fulfill_res.get("already_processed", False),
        "session_id": session_id,
        "user_id": fulfill_res["user_id"],
        "tier": user.tier.value if user else fulfill_res.get("tier"),
        "purchased_tokens_balance": getattr(user.usage, "purchased_tokens_balance", 0) if user else 0,
        "balance_usd": user.balance_usd if user else 0.0,
        "api_key": reveal_key,
        "invoice": fulfill_res.get("invoice"),
    }


@router.post("/api/v1/cloud/billing/checkout/complete")
async def complete_checkout_endpoint(
    req: CheckoutCompleteRequest,
    x_admin_token: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    """
    Complete an interactive checkout payment.
    - If a Stripe session_id (cs_live_/cs_test_) is supplied, verifies it against Stripe API first.
    - In live/production mode without a verified Stripe session, requires admin authorization.
    - In sandbox mode without STRIPE_SECRET_KEY, records sandbox confirmation for testing.
    """
    if req.session_id and (req.session_id.startswith("cs_live_") or req.session_id.startswith("cs_test_")):
        session_data = PaymentGatewayService.retrieve_checkout_session(req.session_id)
        if session_data.get("payment_status") not in ("paid", "no_payment_required"):
            raise PaymentRequiredError(
                message="La sesión de Stripe no está pagada.",
                user_id=req.user_id,
                amount_due=req.amount_usd,
            )
        fulfill_res = subscription_manager.fulfill_stripe_checkout(session_data)
        user = subscription_manager.get_user(fulfill_res["user_id"])
        return {
            "success": True,
            "message": "¡Pago verificado en Stripe y suscripción activada!",
            "invoice": fulfill_res.get("invoice"),
            "user_id": fulfill_res["user_id"],
            "tier": user.tier.value if user else "pro",
            "api_key": user.api_keys[0] if (user and user.api_keys and not fulfill_res.get("already_processed")) else None,
        }

    # Prevent unauthenticated users from self-upgrading for free when Stripe / Production is active
    if PaymentGatewayService.is_stripe_configured() or is_production_mode():
        if not is_admin_authenticated(x_admin_token=x_admin_token, authorization=authorization):
            raise HTTPException(
                status_code=402,
                detail="Se requiere verificar una sesión pagada en Stripe (session_id) o autorización de administrador.",
            )

    raw_tier = (req.tier_id or "pro").strip().lower()
    user = subscription_manager.get_user(req.user_id) or subscription_manager.get_user_by_api_key(req.user_id)
    if not user:
        email = req.customer_email or f"{req.user_id}@truthgpt.ai"
        name = req.customer_name or f"Cliente {req.user_id}"
        user = subscription_manager.register_user(email=email, name=name, tier=CloudTier.FREE)

    if raw_tier.startswith("pack_") or raw_tier.startswith("topup_pack_"):
        pack_res = subscription_manager.purchase_token_pack(
            user_id=user.user_id,
            pack_id=raw_tier,
            payment_method=req.payment_method or "stripe_card",
        )
        return {
            "success": True,
            "message": pack_res["message"],
            "invoice": pack_res.get("invoice"),
            "user_id": user.user_id,
            "tier": user.tier.value,
            "purchased_tokens_balance": pack_res.get("new_purchased_balance"),
            "api_key": user.api_keys[0] if user.api_keys else None,
        }

    try:
        tier_enum = CloudTier(raw_tier)
    except Exception:
        tier_enum = CloudTier.PRO

    desc = req.description or f"TruthGPT Cloud {tier_enum.value.upper()} ({req.billing_cycle or 'mensual'})"
    charge_res = subscription_manager.charge_user(
        user_id=user.user_id,
        amount_usd=req.amount_usd,
        description=desc,
        payment_method=req.payment_method or "stripe_card",
        metadata={"allow_sandbox": not PaymentGatewayService.is_stripe_configured()},
    )

    if user.tier != tier_enum:
        subscription_manager.upgrade_subscription(
            user_id=user.user_id,
            target_tier=tier_enum,
            billing_cycle=req.billing_cycle or "monthly",
            payment_method=req.payment_method or "stripe_card",
            verified_stripe_payment={"amount_usd": 0.0, "session_id": f"sandbox_link_{user.user_id}"}
            if PaymentGatewayService.is_stripe_configured()
            else None,
        )

    subscription_manager.record_activity(user.user_id)

    return {
        "success": True,
        "message": f"¡Pago de ${req.amount_usd:.2f} USD completado con éxito! Suscripción activada.",
        "invoice": charge_res.get("invoice"),
        "user_id": user.user_id,
        "tier": user.tier.value,
        "api_key": user.api_keys[0] if user.api_keys else None,
    }


# ---------------------------------------------------------------------------
# 🔐 Auth, Signup, Subscriptions & API Keys
# ---------------------------------------------------------------------------

@router.post("/api/v1/auth/token")
async def issue_token(
    req: IssueTokenRequest,
    x_api_key: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    """
    Mint a stateless JWT session token for user authentication.
    In production mode, requires valid API key (matching user_id) or admin authorization,
    and binds the JWT tier to the user's real persisted subscription tier.
    """
    admin_ok = is_admin_authenticated(x_admin_token=x_admin_token, authorization=authorization)
    supplied_key = req.api_key or x_api_key
    user = subscription_manager.get_user(req.user_id)

    if supplied_key:
        key_user = subscription_manager.get_user_by_api_key(supplied_key)
        if not key_user or (req.user_id and key_user.user_id != req.user_id and not admin_ok):
            raise HTTPException(status_code=401, detail="API key inválida o no corresponde al user_id.")
        user = key_user
    elif is_production_mode() and not admin_ok:
        raise HTTPException(
            status_code=401,
            detail="En producción debes enviar api_key o X-API-Key válida para emitir un token JWT.",
        )

    effective_tier = user.tier.value if user else (req.tier or "free")
    if not is_production_mode() and not user:
        effective_tier = req.tier or "pro"

    try:
        token = create_session_jwt(
            user_id=user.user_id if user else req.user_id,
            tier=effective_tier,
            scopes=req.scopes,
            expires_in_seconds=req.expires_in_seconds or 3600,
        )
        return {
            "success": True,
            "token_type": "Bearer",
            "access_token": token,
            "expires_in": req.expires_in_seconds or 3600,
            "user_id": user.user_id if user else req.user_id,
            "tier": effective_tier,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post("/api/v1/cloud/auth/signup")
async def signup_user(
    req: UserAuthRequest,
    x_admin_token: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    """
    Register a new user in TruthGPT Cloud with API keys.
    In production mode, non-admin signups are always initialized on FREE tier (upgrades require Stripe payment).
    """
    admin_ok = is_admin_authenticated(x_admin_token=x_admin_token, authorization=authorization)
    existing = subscription_manager.get_user_by_email(req.email)
    if existing and is_production_mode() and not admin_ok:
        raise HTTPException(
            status_code=409,
            detail="Ya existe una cuenta registrada con este correo electrónico.",
        )

    if is_production_mode() and not admin_ok:
        tier_enum = CloudTier.FREE
    else:
        try:
            tier_enum = CloudTier(req.initial_tier.lower())
        except ValueError:
            tier_enum = CloudTier.FREE

    user = subscription_manager.register_user(
        email=req.email,
        name=req.name,
        tier=tier_enum,
    )
    return {
        "success": True,
        "user_id": user.user_id,
        "api_key": user.api_keys[0],
        "tier": user.tier.value,
        "message": "User registered successfully in TruthGPT Cloud.",
    }


@router.get("/api/v1/cloud/subscription/me")
async def get_subscription(
    user_id: str = Query("usr_default_demo"),
    auth_user: str = Depends(resolve_user),
    x_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """Get current subscription metrics, quotas, token balances and invoices."""
    uid = resolve_effective_user_id(user_id, auth_user, x_api_key, authorization, x_admin_token)
    summary = subscription_manager.get_user_status_summary(uid)
    return {"success": True, "subscription": summary}


@router.post("/api/v1/cloud/subscription/upgrade")
async def upgrade_tier(
    req: UpgradeRequest,
    auth_user: str = Depends(resolve_user),
    x_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """Upgrade or change user subscription tier (charges saved Stripe card or sandbox)."""
    uid = resolve_effective_user_id(req.user_id, auth_user, x_api_key, authorization, x_admin_token)
    try:
        tier_enum = CloudTier(req.target_tier.lower())
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid tier: {req.target_tier}")

    try:
        result = subscription_manager.upgrade_subscription(
            user_id=uid,
            target_tier=tier_enum,
            billing_cycle=req.billing_cycle,
            payment_method=req.payment_method,
        )
        return result
    except (PaymentRequiredError, PaymentError):
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/api/v1/cloud/billing/token-packs/purchase")
async def purchase_token_pack_endpoint(
    req: TokenPackPurchaseRequest,
    auth_user: str = Depends(resolve_user),
    x_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """Purchase a top-up token pack for an account (or initiate Checkout if card not saved)."""
    uid = resolve_effective_user_id(req.user_id, auth_user, x_api_key, authorization, x_admin_token)
    return subscription_manager.purchase_token_pack(
        user_id=uid,
        pack_id=req.pack_id,
        payment_method=req.payment_method,
        promo_code=req.promo_code,
    )


@router.post("/api/v1/cloud/subscription/generate-key")
async def generate_api_key(
    user_id: str = Query("usr_default_demo"),
    auth_user: str = Depends(resolve_user),
    x_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """Generate a new dedicated API key for user under their tier allotment."""
    uid = resolve_effective_user_id(user_id, auth_user, x_api_key, authorization, x_admin_token)
    try:
        new_key = subscription_manager.generate_new_api_key(uid)
        return {"success": True, "api_key": new_key}
    except TruthGPTCloudError:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/api/v1/cloud/subscription/revoke-key")
async def revoke_api_key(
    user_id: str = Query("usr_default_demo"),
    api_key: str = Query(...),
    auth_user: str = Depends(resolve_user),
    x_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """Revoke an active API key."""
    uid = resolve_effective_user_id(user_id, auth_user, x_api_key, authorization, x_admin_token)
    success = subscription_manager.revoke_api_key(uid, api_key)
    return {"success": success, "message": "Key revoked" if success else "Key not found"}


@router.post("/api/v1/cloud/subscription/apply-promo")
async def apply_promo_endpoint(
    req: ApplyPromoRequest,
    auth_user: str = Depends(resolve_user),
    x_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """Apply a promo code to upgrade a subscription with discount."""
    uid = resolve_effective_user_id(req.user_id, auth_user, x_api_key, authorization, x_admin_token)
    return subscription_manager.upgrade_subscription(
        user_id=uid,
        target_tier=req.target_tier,
        billing_cycle=req.billing_cycle or "monthly",
        promo_code=req.promo_code,
    )


@router.get("/api/v1/cloud/billing/invoices")
async def list_user_invoices_endpoint(
    user_id: str = Query("usr_default_demo"),
    limit: int = Query(50, ge=1, le=200),
    auth_user: str = Depends(resolve_user),
    x_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """List invoices for the authenticated user."""
    uid = resolve_effective_user_id(user_id, auth_user, x_api_key, authorization, x_admin_token)
    return {"success": True, "invoices": subscription_manager.get_user_invoices(uid, limit=limit)}


@router.get("/api/v1/cloud/billing/invoices/{invoice_id}/receipt")
async def get_invoice_receipt_endpoint(
    invoice_id: str,
    user_id: str = Query("usr_default_demo"),
    auth_user: str = Depends(resolve_user),
    x_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """Render official text receipt for an invoice owned by the user."""
    uid = resolve_effective_user_id(user_id, auth_user, x_api_key, authorization, x_admin_token)
    receipt = subscription_manager.get_invoice_receipt(uid, invoice_id)
    if not receipt:
        raise HTTPException(status_code=404, detail="Factura no encontrada.")
    return PlainTextResponse(receipt, media_type="text/plain")


@router.get("/api/v1/cloud/usage/analytics")
async def get_usage_analytics_endpoint(
    user_id: str = Query("usr_default_demo"),
    auth_user: str = Depends(resolve_user),
    x_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """Retrieve detailed token consumption, cost analytics, and operations breakdown."""
    uid = resolve_effective_user_id(user_id, auth_user, x_api_key, authorization, x_admin_token)
    analytics = subscription_manager.get_usage_analytics(uid)
    return {"success": True, "analytics": analytics}


@router.get("/api/v1/cloud/rate-limits/{user_id}")
async def get_rate_limit_status_endpoint(user_id: str):
    """Retrieve current rate limit status and quota balance for a user."""
    sub = subscription_manager.get_subscription(user_id)
    tier = sub.tier if sub is not None else CloudTier.FREE
    tier_cfg = get_tier_config(tier)
    tokens = token_bucket_limiter.get_user_tokens(user_id, max_capacity=float(tier_cfg.requests_per_minute))
    return {
        "success": True,
        "user_id": user_id,
        "tier": tier_cfg.tier_id.value,
        "requests_per_minute_capacity": tier_cfg.requests_per_minute,
        "available_tokens": round(tokens, 2),
        "is_active": getattr(sub, "is_active", True) if sub is not None else True,
    }


# ---------------------------------------------------------------------------
# 🔔 Webhooks (Developer Subscriptions)
# ---------------------------------------------------------------------------

@router.get("/api/v1/cloud/webhooks")
async def list_webhooks(
    user_id: str = Query("usr_default_demo"),
    auth_user: str = Depends(resolve_user),
    x_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """List registered webhooks for a user."""
    uid = resolve_effective_user_id(user_id, auth_user, x_api_key, authorization, x_admin_token)
    subs = webhook_manager.list_user_webhooks(uid)
    return {"success": True, "webhooks": [asdict(s) for s in subs]}


@router.post("/api/v1/cloud/webhooks")
async def register_webhook(
    req: WebhookRegisterRequest,
    auth_user: str = Depends(resolve_user),
    x_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """Register a new developer webhook URL."""
    uid = resolve_effective_user_id(req.user_id, auth_user, x_api_key, authorization, x_admin_token)
    sub = webhook_manager.register_webhook(uid, req.target_url, req.subscribed_events)
    return {"success": True, "webhook": asdict(sub)}


@router.post("/api/v1/cloud/webhooks/verify")
@router.post("/api/v1/cloud/webhooks/verify-signature")
async def verify_webhook_endpoint(req: WebhookVerifyRequest):
    """Verify the authenticity of a TruthGPT webhook payload signature."""
    is_valid = webhook_manager.verify_webhook_signature(
        payload_data=req.payload,
        signature_header=req.signature,
        secret=req.secret or "tgpt_global_webhook_secret",
    )
    return {"success": True, "is_valid": is_valid, "verified": is_valid}


@router.delete("/api/v1/cloud/webhooks/{webhook_id}")
async def delete_webhook(webhook_id: str, _auth_user: str = Depends(resolve_user)):
    """Delete a registered webhook."""
    deleted = webhook_manager.delete_webhook(webhook_id)
    return {"success": deleted, "message": "Webhook deleted" if deleted else "Webhook not found"}


@router.post("/api/v1/cloud/webhooks/test-trigger")
async def test_trigger_webhook(
    req: WebhookTestTriggerRequest,
    auth_user: str = Depends(resolve_user),
    x_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """Emit a test webhook event."""
    uid = resolve_effective_user_id(req.user_id, auth_user, x_api_key, authorization, x_admin_token)
    evt = webhook_manager.emit_event(req.event_type, uid, req.data or {"message": "Test webhook event"})
    return {"success": True, "event": asdict(evt)}


test_trigger_webhook.__test__ = False


# ---------------------------------------------------------------------------
# 💾 Storage Maintenance & Backup (Admin)
# ---------------------------------------------------------------------------

@router.post("/api/v1/cloud/storage/maintenance/backup")
async def trigger_storage_backup_endpoint(_admin: bool = Depends(require_admin)):
    """Trigger point-in-time backup snapshot of the subscriptions database."""
    backup_path = subscription_manager.export_backup()
    return {"success": True, "backup_path": backup_path}


@router.post("/api/v1/cloud/storage/maintenance/compact")
async def trigger_storage_compact_endpoint(_admin: bool = Depends(require_admin)):
    """Prune inactive API keys and compact the storage backend."""
    return subscription_manager.compact_database()


# ---------------------------------------------------------------------------
# 📊 Executive Analytics & Churn Dashboard (Admin)
# ---------------------------------------------------------------------------

@router.get("/api/v1/cloud/dashboard/overview")
async def get_dashboard_overview(_admin: bool = Depends(require_admin)):
    """Retrieve comprehensive monetization KPIs, active users, churned users, and revenue metrics."""
    return subscription_manager.get_churn_and_usage_dashboard()


@router.get("/dashboard", response_class=HTMLResponse)
@router.get("/admin", response_class=HTMLResponse)
@router.get("/api/v1/cloud/dashboard", response_class=HTMLResponse)
async def serve_dashboard():
    """Serve the TruthGPT Cloud Executive Monetization and Churn Analytics Web Dashboard."""
    return HTMLResponse(content=get_dashboard_html(), status_code=200)


@router.get("/api/v1/cloud/billing/status")
@router.get("/api/v1/cloud/gateways/status")
async def get_gateway_status_endpoint(request: Request):
    """Check payment gateway configuration (Stripe Live/Test/Sandbox, Crypto, Wire)."""
    return {"success": True, "gateways": PaymentGatewayService.get_gateway_status(request=request)}


# ---------------------------------------------------------------------------
# 💳 Live Stripe Checkout, Payment Links, Direct Charges & Refunds
# ---------------------------------------------------------------------------

@router.post("/api/v1/cloud/billing/checkout-session")
async def create_checkout_session_endpoint(
    req: CheckoutSessionRequest,
    request: Request,
    x_admin_token: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    """
    Create a Stripe Checkout session with server-authoritative pricing for subscriptions,
    token packs, or custom top-ups.
    """
    user = subscription_manager.get_user(req.user_id) or subscription_manager.get_user_by_api_key(req.user_id)
    email = req.customer_email or (user.email if user else None)

    admin_ok = is_admin_authenticated(x_admin_token=x_admin_token, authorization=authorization)
    pricing = _resolve_authoritative_checkout(
        tier_id=req.tier_id,
        pack_id=req.pack_id,
        billing_cycle=req.billing_cycle,
        promo_code=req.promo_code,
        custom_amount_usd=req.amount_usd,
        allow_free_promos=True if admin_ok else None,
    )

    if pricing["amount_usd"] <= 0:
        raise HTTPException(
            status_code=400,
            detail="El plan gratuito no requiere checkout. Selecciona Pro, Ultra, Enterprise o un Paquete de Tokens.",
        )

    res = PaymentGatewayService.create_checkout_session(
        user_id=user.user_id if user else req.user_id,
        tier_id=pricing["tier_id"],
        amount_usd=pricing["amount_usd"],
        billing_cycle=pricing["billing_cycle"],
        customer_email=email,
        stripe_customer_id=getattr(user, "stripe_customer_id", None) if user else None,
        success_url=req.success_url,
        cancel_url=req.cancel_url,
        metadata={
            "purchase_type": pricing["purchase_type"],
            "pack_id": pricing["pack_id"] or "",
            "promo_code": pricing["promo_code"] or "",
            "product_name": pricing["product_name"],
            "customer_name": req.customer_name or (user.name if user else ""),
        },
        request=request,
    )
    return res


@router.post("/api/v1/cloud/billing/payment-link")
async def create_payment_link_endpoint(
    req: PaymentLinkRequest,
    request: Request,
    _admin: bool = Depends(require_admin),
):
    """Generate an immediate shareable payment link for custom amounts, token packs or enterprise invoices."""
    user = (
        subscription_manager.get_user(req.user_id) or subscription_manager.get_user_by_api_key(req.user_id)
        if req.user_id
        else None
    )
    return PaymentGatewayService.create_payment_link(
        amount_usd=req.amount_usd,
        description=req.description,
        user_id=user.user_id if user else req.user_id,
        customer_email=req.customer_email or (user.email if user else None),
        stripe_customer_id=getattr(user, "stripe_customer_id", None) if user else None,
        request=request,
    )


@router.post("/api/v1/cloud/billing/portal-session")
async def create_portal_session_endpoint(
    req: PortalSessionRequest,
    request: Request,
    auth_user: str = Depends(resolve_user),
    x_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """Generate a self-service customer billing portal session."""
    uid = resolve_effective_user_id(req.user_id, auth_user, x_api_key, authorization, x_admin_token)
    user = subscription_manager.get_user(uid) or subscription_manager.get_user_by_api_key(uid)
    cust_id = getattr(user, "stripe_customer_id", None) if user else None
    return PaymentGatewayService.create_customer_portal_session(
        user_id=uid,
        customer_id=cust_id,
        return_url=req.return_url,
        customer_email=user.email if user else None,
        request=request,
    )


@router.post("/api/v1/cloud/billing/charge-direct")
async def charge_direct_endpoint(
    req: DirectChargeRequest,
    _admin: bool = Depends(require_admin),
):
    """Directly execute a charge (off-session saved Stripe card or sandbox) and issue a paid invoice."""
    try:
        res = subscription_manager.charge_user(
            user_id=req.user_id,
            amount_usd=req.amount_usd,
            description=req.description or "TruthGPT Cloud Service Charge",
            payment_method=req.payment_method or "stripe_card",
        )
        return res
    except (PaymentRequiredError, PaymentError):
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/api/v1/cloud/billing/refund")
async def refund_payment_endpoint(
    req: RefundPaymentRequest,
    _admin: bool = Depends(require_admin),
):
    """Execute a refund on Stripe (or sandbox) and mark the corresponding invoice refunded."""
    ref = PaymentGatewayService.refund_payment(
        transaction_id=req.transaction_id,
        amount_usd=req.amount_usd,
        reason=req.reason or "requested_by_customer",
    )
    inv_res = subscription_manager.handle_stripe_refund(
        payment_intent_id=req.transaction_id if req.transaction_id.startswith("pi_") else None,
        charge_id=req.transaction_id,
    )
    return {**ref, "invoices_updated": inv_res.get("refunded_invoices", 0)}


@router.post("/api/v1/cloud/billing/webhook/stripe")
async def stripe_webhook_endpoint(request: Request):
    """
    Process official Stripe webhook events idempotently with strict HMAC-SHA256 verification.
    Handles checkout.session.completed, invoice.payment_succeeded, invoice.payment_failed,
    customer.subscription.updated, customer.subscription.deleted, and charge.refunded.
    """
    body_bytes = await request.body()
    sig_header = request.headers.get("Stripe-Signature")
    wh_secret = PaymentGatewayService.get_stripe_webhook_secret()

    if PaymentGatewayService.is_stripe_live_mode() and not wh_secret:
        logger.error("Stripe live mode active without STRIPE_WEBHOOK_SECRET; rejecting webhook.")
        raise HTTPException(
            status_code=500,
            detail="STRIPE_WEBHOOK_SECRET no está configurado en el servidor.",
        )

    if wh_secret:
        sig_ok, sig_reason = PaymentGatewayService.verify_stripe_webhook_signature(
            payload_bytes=body_bytes,
            sig_header=sig_header,
            webhook_secret=wh_secret,
        )
        if not sig_ok:
            logger.warning(f"Stripe webhook signature rejected: {sig_reason}")
            raise HTTPException(status_code=400, detail=sig_reason)

    try:
        payload_data = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
    except Exception:
        raise HTTPException(status_code=400, detail="Payload JSON de webhook inválido.")

    event_id = payload_data.get("id")
    event_type = payload_data.get("type", "unknown")
    event_obj = (payload_data.get("data") or {}).get("object", {})

    if event_type in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
        payment_status = event_obj.get("payment_status", "paid")
        if payment_status in ("paid", "no_payment_required"):
            subscription_manager.fulfill_stripe_checkout(event_obj, event_id=event_id)

    elif event_type in ("invoice.payment_succeeded", "invoice.paid"):
        cust_id = event_obj.get("customer")
        amount_paid = event_obj.get("amount_paid") or event_obj.get("amount_due") or event_obj.get("amount")
        amount_usd = round((amount_paid / 100.0), 2) if amount_paid else 0.0
        pi_id = event_obj.get("payment_intent")
        sub_id = event_obj.get("subscription")
        billing_reason = event_obj.get("billing_reason")
        if cust_id:
            subscription_manager.record_stripe_renewal(
                customer_id=cust_id,
                amount_usd=amount_usd,
                stripe_invoice_id=event_obj.get("id"),
                payment_intent_id=pi_id,
                billing_reason=billing_reason,
                subscription_id=sub_id,
                event_id=event_id,
            )

    elif event_type == "charge.succeeded":
        # Only process standalone charges not already linked to a Stripe Invoice
        if not event_obj.get("invoice"):
            cust_id = event_obj.get("customer")
            uid_meta = (event_obj.get("metadata") or {}).get("user_id")
            amount_raw = event_obj.get("amount")
            amount_usd = round((amount_raw / 100.0), 2) if amount_raw else 0.0
            if (cust_id or uid_meta) and amount_usd > 0:
                subscription_manager.record_stripe_renewal(
                    customer_id=cust_id,
                    user_id=uid_meta,
                    amount_usd=amount_usd,
                    payment_intent_id=event_obj.get("payment_intent") or event_obj.get("id"),
                    event_id=event_id,
                )

    elif event_type in ("invoice.payment_failed", "charge.failed"):
        cust_id = event_obj.get("customer")
        user = subscription_manager.get_user_by_stripe_customer(cust_id) if cust_id else None
        if user:
            with subscription_manager._lock:
                user.status = "past_due"
                user.churn_status = "at_risk"
                subscription_manager._save_storage()
            try:
                webhook_manager.emit_event(
                    "invoice.payment_failed",
                    user.user_id,
                    {"customer_id": cust_id, "event_id": event_id},
                )
            except Exception:
                pass

    elif event_type == "customer.subscription.updated":
        cust_id = event_obj.get("customer")
        user = subscription_manager.get_user_by_stripe_customer(cust_id) if cust_id else None
        if user:
            stripe_status = event_obj.get("status", "active")
            meta_tier = ((event_obj.get("metadata") or {}).get("tier_id") or "").lower()
            with subscription_manager._lock:
                user.stripe_subscription_id = event_obj.get("id") or user.stripe_subscription_id
                user.cancel_at_period_end = bool(event_obj.get("cancel_at_period_end", False))
                if stripe_status in ("active", "trialing"):
                    user.status = "active"
                    user.churn_status = "active"
                elif stripe_status in ("past_due", "unpaid", "incomplete"):
                    user.status = "past_due"
                    user.churn_status = "at_risk"
                elif stripe_status in ("canceled", "incomplete_expired"):
                    user.status = "canceled"
                    user.churn_status = "churned"
                if meta_tier in ("free", "pro", "ultra", "enterprise"):
                    user.tier = CloudTier(meta_tier)
                subscription_manager._save_storage()

    elif event_type in ("customer.subscription.deleted", "customer.subscription.canceled"):
        cust_id = event_obj.get("customer")
        user_to_cancel = subscription_manager.get_user_by_stripe_customer(cust_id) if cust_id else None
        if user_to_cancel:
            subscription_manager.cancel_subscription(
                user_id=user_to_cancel.user_id,
                reason="Cancelación recibida desde Stripe Subscription",
                cancel_remote=False,
            )

    elif event_type == "charge.refunded":
        subscription_manager.handle_stripe_refund(
            payment_intent_id=event_obj.get("payment_intent"),
            charge_id=event_obj.get("id"),
            customer_id=event_obj.get("customer"),
            event_id=event_id,
        )

    return {"success": True, "event_type": event_type, "processed": True}


# ---------------------------------------------------------------------------
# 🔴 Churn Management & Customer Retention Endpoints
# ---------------------------------------------------------------------------

@router.post("/api/v1/cloud/subscription/cancel")
async def cancel_subscription_endpoint(
    req: CancelSubscriptionRequest,
    auth_user: str = Depends(resolve_user),
    x_api_key: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """Cancel subscription (and remote Stripe subscription if linked) and record customer churn."""
    uid = resolve_effective_user_id(req.user_id, auth_user, x_api_key, authorization, x_admin_token)
    try:
        return subscription_manager.cancel_subscription(
            user_id=uid,
            reason=req.reason or "Usuario canceló suscripción",
            feedback=req.feedback,
            at_period_end=bool(req.at_period_end),
        )
    except TruthGPTCloudError:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/api/v1/cloud/subscription/reactivate")
async def reactivate_subscription_endpoint(
    req: ReactivateSubscriptionRequest,
    x_admin_token: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    """Reactivate a canceled/churned user back to active standing."""
    admin_ok = is_admin_authenticated(x_admin_token=x_admin_token, authorization=authorization)
    if is_production_mode() and not admin_ok:
        raise HTTPException(
            status_code=402,
            detail="Para reactivar una suscripción paga en producción completa un nuevo Stripe Checkout en /pricing.",
        )
    try:
        return subscription_manager.reactivate_subscription(
            user_id=req.user_id,
            target_tier=req.target_tier,
        )
    except TruthGPTCloudError:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


__all__ = ["router"]
