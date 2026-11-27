"""
🔐 TruthGPT Cloud - Environment, Deployment & Billing Readiness Helpers
Centralizes .env loading, environment mode detection, dynamic secrets lookup,
URL resolution, and live billing readiness diagnostics.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_CLOUD_DIR = Path(__file__).resolve().parent.parent
_OPT_DIR = _CLOUD_DIR.parent
_DEFAULT_JWT_PLACEHOLDER = "truthgpt-cloud-jwt-secret-change-me-in-production"
_KNOWN_FALLBACK_JWT = "tgpt_cloud_sovereign_jwt_secret_key_2026_x89"

_ENV_LOADED = False


def load_cloud_env(override: bool = False) -> Path:
    """
    Load .env files from truthgpt_cloud/.env, optimization_core/.env, and CWD.
    Returns the canonical truthgpt_cloud/.env path.
    """
    global _ENV_LOADED
    env_file = _CLOUD_DIR / ".env"
    try:
        from dotenv import load_dotenv

        for candidate in (env_file, _OPT_DIR / ".env", Path.cwd() / ".env"):
            if candidate.exists():
                load_dotenv(candidate, override=override)
    except Exception:
        pass
    _ENV_LOADED = True
    return env_file


def get_cloud_env_path() -> Path:
    """Return canonical path to truthgpt_cloud/.env."""
    return _CLOUD_DIR / ".env"


def persist_env_updates(updates: Dict[str, Optional[str]], env_path: Optional[Path] = None) -> Path:
    """
    Safely upsert key=value pairs into truthgpt_cloud/.env while preserving comments
    and existing unrelated configuration keys.
    """
    target = env_path or get_cloud_env_path()
    lines: List[str] = []
    if target.exists():
        lines = target.read_text(encoding="utf-8").splitlines()

    clean_updates: Dict[str, str] = {}
    for key, val in updates.items():
        if val is not None:
            clean_updates[key] = val.strip()

    updated_keys = set()
    new_lines: List[str] = []
    for line in lines:
        stripped = line.strip()
        matched_key = None
        for key in clean_updates:
            if stripped.startswith(f"{key}=") or stripped.startswith(f"# {key}="):
                if stripped.startswith(f"{key}="):
                    matched_key = key
                break
        if matched_key is not None:
            new_lines.append(f"{matched_key}={clean_updates[matched_key]}")
            updated_keys.add(matched_key)
        else:
            new_lines.append(line)

    for key, val in clean_updates.items():
        if key not in updated_keys:
            new_lines.append(f"{key}={val}")

    target.write_text("\n".join(new_lines).rstrip() + "\n", encoding="utf-8")
    return target


def is_test_mode() -> bool:
    """Return True when running inside pytest/unittest or TRUTHGPT_TEST_ENV=1."""
    if os.environ.get("TRUTHGPT_TEST_ENV") == "1":
        return True
    if "PYTEST_CURRENT_TEST" in os.environ:
        return True
    if "pytest" in sys.modules or "unittest" in sys.modules:
        return True
    main_file = os.path.basename(sys.argv[0]).lower() if sys.argv else ""
    return main_file.startswith("test_") or main_file.startswith("test")


def is_production_mode() -> bool:
    """
    Return True when production security and billing invariants must be strictly enforced.
    Enabled when TRUTHGPT_ENV=production, ENVIRONMENT=production, or when a live
    Stripe secret key (sk_live_...) is active outside explicit test environments.
    """
    env_val = (os.environ.get("TRUTHGPT_ENV") or os.environ.get("ENVIRONMENT") or "").strip().lower()
    if env_val == "production":
        return True
    if env_val in ("development", "test", "staging"):
        return False
    stripe_key = (os.environ.get("STRIPE_SECRET_KEY") or "").strip()
    if stripe_key.startswith("sk_live_") and not is_test_mode():
        return True
    return False


def is_strict_auth_enabled() -> bool:
    """Return True if API endpoints must reject unauthenticated callers."""
    if os.environ.get("TRUTHGPT_REQUIRE_AUTH") == "1":
        return True
    return is_production_mode()


def get_base_url(request: Optional[Any] = None) -> str:
    """
    Resolve the public base URL used for Stripe redirect URLs and webhook display.
    Prefers TRUTHGPT_BASE_URL when non-empty, then incoming Request base_url, then localhost:8080.
    """
    configured = (os.environ.get("TRUTHGPT_BASE_URL") or "").strip().rstrip("/")
    if request is not None:
        req_base = str(getattr(request, "base_url", "")).strip().rstrip("/")
        if req_base and (not configured or ("localhost" in configured and "localhost" not in req_base and "testserver" not in req_base)):
            return req_base
    if configured:
        return configured
    if request is not None:
        req_base = str(getattr(request, "base_url", "")).strip().rstrip("/")
        if req_base and "testserver" not in req_base:
            return req_base
    return "http://localhost:8080"


def get_success_url(session_placeholder: str = "{CHECKOUT_SESSION_ID}", request: Optional[Any] = None) -> str:
    """Resolve checkout success URL with Stripe {CHECKOUT_SESSION_ID} template support."""
    configured = (os.environ.get("TRUTHGPT_SUCCESS_URL") or "").strip()
    base = get_base_url(request=request)
    # Only honor TRUTHGPT_SUCCESS_URL verbatim if explicitly customized beyond localhost default
    if configured and ("localhost" not in configured or "localhost" in base):
        sep = "&" if "?" in configured else "?"
        if "{CHECKOUT_SESSION_ID}" in configured or "session_id=" in configured:
            return configured
        return f"{configured}{sep}session_id={session_placeholder}"
    return f"{base}/checkout/success?session_id={session_placeholder}"


def get_cancel_url(request: Optional[Any] = None) -> str:
    """Resolve checkout cancel URL."""
    configured = (os.environ.get("TRUTHGPT_CANCEL_URL") or "").strip()
    base = get_base_url(request=request)
    if configured and ("localhost" not in configured or "localhost" in base):
        return configured
    return f"{base}/checkout/cancel"


def get_jwt_secret() -> str:
    """Read current JWT signing secret dynamically from environment."""
    return (os.environ.get("TRUTHGPT_JWT_SECRET") or "").strip() or _KNOWN_FALLBACK_JWT


def has_secure_jwt_secret() -> bool:
    """Return True if TRUTHGPT_JWT_SECRET has been customized to a strong secret."""
    secret = (os.environ.get("TRUTHGPT_JWT_SECRET") or "").strip()
    return bool(
        secret
        and secret not in (_DEFAULT_JWT_PLACEHOLDER, _KNOWN_FALLBACK_JWT)
        and len(secret) >= 24
    )


def get_admin_token() -> Optional[str]:
    """Return configured TRUTHGPT_ADMIN_TOKEN if set, else None."""
    val = (os.environ.get("TRUTHGPT_ADMIN_TOKEN") or "").strip()
    return val or None


def get_billing_readiness_report(request: Optional[Any] = None, demo_accounts_count: Optional[int] = None) -> Dict[str, Any]:
    """
    Inspect all configuration, payment gateway, security, and storage settings
    to report whether TruthGPT Cloud is ready to charge real users safely.
    """
    load_cloud_env(override=False)

    sec_key = (os.environ.get("STRIPE_SECRET_KEY") or "").strip()
    pub_key = (os.environ.get("STRIPE_PUBLISHABLE_KEY") or "").strip()
    wh_sec = (os.environ.get("STRIPE_WEBHOOK_SECRET") or "").strip()
    base_url = get_base_url(request=request)
    admin_token = get_admin_token()
    jwt_ok = has_secure_jwt_secret()
    prod_mode = is_production_mode()
    storage_backend = (os.environ.get("TRUTHGPT_STORAGE_BACKEND") or "json").strip().lower()
    free_promos_allowed = os.environ.get("TRUTHGPT_ALLOW_FREE_PROMOS") == "1"

    is_live = sec_key.startswith("sk_live_")
    is_test = sec_key.startswith("sk_test_")
    mode = "live" if is_live else ("test" if is_test else "sandbox_simulated")

    blockers: List[str] = []
    warnings: List[str] = []

    if not sec_key:
        blockers.append("Falta STRIPE_SECRET_KEY (usa sk_test_... para pruebas reales o sk_live_... para dinero real).")
    elif not (is_live or is_test):
        blockers.append("STRIPE_SECRET_KEY no tiene formato válido de Stripe (debe iniciar con sk_test_ o sk_live_).")

    if not wh_sec:
        msg = "Falta STRIPE_WEBHOOK_SECRET (whsec_...) para verificar notificaciones seguras de Stripe."
        if is_live or prod_mode:
            blockers.append(msg)
        else:
            warnings.append(msg)

    if not pub_key:
        warnings.append("STRIPE_PUBLISHABLE_KEY (pk_...) no configurada (opcional para Checkout hospedado, recomendada).")

    if "localhost" in base_url or "127.0.0.1" in base_url or base_url.startswith("http://"):
        url_msg = f"TRUTHGPT_BASE_URL apunta a '{base_url}'. En producción usa tu dominio HTTPS público para webhooks y redirecciones."
        if is_live:
            warnings.append(url_msg)
        else:
            warnings.append(url_msg)

    if not jwt_ok:
        jwt_msg = "TRUTHGPT_JWT_SECRET usa el valor por defecto o es corto (<24 caracteres). Cámbialo por un secreto aleatorio."
        if is_live or prod_mode:
            blockers.append(jwt_msg)
        else:
            warnings.append(jwt_msg)

    if not admin_token:
        adm_msg = "TRUTHGPT_ADMIN_TOKEN no configurado: el panel /dashboard y endpoints administrativos no piden token."
        if is_live or prod_mode:
            blockers.append(adm_msg)
        else:
            warnings.append(adm_msg)

    if free_promos_allowed and (is_live or prod_mode):
        warnings.append("TRUTHGPT_ALLOW_FREE_PROMOS=1 está activo en producción (cupones de 100% descuento habilitados).")

    if demo_accounts_count is None:
        try:
            from ..billing.subscription import subscription_manager, DEMO_SEED_USER_IDS
            demo_accounts_count = sum(1 for uid in DEMO_SEED_USER_IDS if uid in subscription_manager._users)
        except Exception:
            demo_accounts_count = 0

    if demo_accounts_count > 0:
        warnings.append(
            f"Hay {demo_accounts_count} cuentas demo/semilla activas en la base de datos. Límpialas antes de lanzar a usuarios reales."
        )

    ready_for_test_charges = bool(is_test or is_live)
    ready_for_live_charges = bool(is_live and len(blockers) == 0)

    return {
        "mode": mode,
        "environment": "production" if prod_mode else "development",
        "ready_for_sandbox": True,
        "ready_for_test_charges": ready_for_test_charges,
        "ready_for_live_charges": ready_for_live_charges,
        "base_url": base_url,
        "urls": {
            "pricing": f"{base_url}/pricing",
            "portal": f"{base_url}/portal",
            "dashboard": f"{base_url}/dashboard",
            "stripe_webhook": f"{base_url}/api/v1/cloud/billing/webhook/stripe",
            "checkout_success": f"{base_url}/checkout/success",
        },
        "checks": {
            "stripe_secret_configured": bool(sec_key),
            "stripe_live_mode": is_live,
            "stripe_publishable_configured": bool(pub_key),
            "stripe_webhook_secret_configured": bool(wh_sec),
            "public_https_url": base_url.startswith("https://") and "localhost" not in base_url,
            "jwt_secret_customized": jwt_ok,
            "admin_token_configured": bool(admin_token),
            "storage_backend": storage_backend,
            "demo_accounts_remaining": demo_accounts_count,
        },
        "blockers": blockers,
        "warnings": warnings,
    }


load_cloud_env(override=False)

__all__ = [
    "load_cloud_env",
    "get_cloud_env_path",
    "persist_env_updates",
    "is_test_mode",
    "is_production_mode",
    "is_strict_auth_enabled",
    "get_base_url",
    "get_success_url",
    "get_cancel_url",
    "get_jwt_secret",
    "has_secure_jwt_secret",
    "get_admin_token",
    "get_billing_readiness_report",
]

