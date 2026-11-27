"""
🔑 TruthGPT Cloud Server - FastAPI Dependency Injection & Auth Guards
Handles JWT verification, API key extraction, admin authorization, tier authorization, and IDOR protection.
"""

import hmac
from typing import Optional
from fastapi import Header, HTTPException, Depends

from ..billing.subscription import subscription_manager
from ..security.manager import verify_session_jwt
from ..core.tiers import CloudTier
from ..core.env import get_admin_token, is_production_mode, is_strict_auth_enabled
from ..core.exceptions import AuthenticationError, PermissionDeniedError, TierUnauthorizedError


def is_admin_authenticated(
    x_admin_token: Optional[str] = None,
    authorization: Optional[str] = None,
) -> bool:
    """
    Check whether caller possesses valid administrative privileges.
    If TRUTHGPT_ADMIN_TOKEN is configured, requires constant-time token match.
    If TRUTHGPT_ADMIN_TOKEN is unset, allows only in non-production mode.
    """
    configured = get_admin_token()
    if configured:
        candidate = (x_admin_token or "").strip()
        if not candidate and authorization and authorization.startswith("Bearer "):
            candidate = authorization[7:].strip()
        return bool(candidate and hmac.compare_digest(candidate, configured))
    return not is_production_mode()


async def require_admin(
    x_admin_token: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
) -> bool:
    """FastAPI dependency enforcing admin authorization on privileged management & billing endpoints."""
    configured = get_admin_token()
    if configured:
        if not is_admin_authenticated(x_admin_token=x_admin_token, authorization=authorization):
            raise HTTPException(
                status_code=401,
                detail="Autorización de administrador requerida. Envía la cabecera X-Admin-Token válida.",
            )
        return True

    if is_production_mode():
        raise HTTPException(
            status_code=403,
            detail="Endpoint administrativo bloqueado en producción hasta configurar TRUTHGPT_ADMIN_TOKEN en .env.",
        )
    return True


async def resolve_user(
    x_api_key: Optional[str] = Header(None),
    x_user_id: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
) -> str:
    """
    Resolve authenticated user from JWT Bearer token or API key.
    - Rejects explicitly presented invalid/revoked API keys or expired/forged JWTs with 401.
    - In strict/production mode, requires valid authentication (no silent fallback to demo account).
    - In dev/test mode, falls back to 'usr_default_demo' for unauthenticated exploratory requests.
    """
    user_id: Optional[str] = None
    admin_ok = bool(get_admin_token() and is_admin_authenticated(x_admin_token, authorization))

    if authorization and authorization.startswith("Bearer "):
        token = authorization[7:].strip()
        if token.startswith("eyJ"):
            payload = verify_session_jwt(token)
            user_id = payload.get("sub")
            if not user_id:
                raise AuthenticationError("Token JWT no contiene identificador 'sub'.")
        elif token.startswith("tgpt_"):
            user = subscription_manager.get_user_by_api_key(token)
            if not user:
                raise AuthenticationError("Clave de API Bearer inválida o revocada.")
            user_id = user.user_id
        elif admin_ok:
            user_id = x_user_id or "usr_default_demo"
        else:
            raise AuthenticationError("Formato de token Bearer no válido.")

    elif x_api_key:
        cleaned_key = x_api_key.strip()
        user = subscription_manager.get_user_by_api_key(cleaned_key)
        if not user and not is_strict_auth_enabled() and cleaned_key == "tgpt_cloud_live_demo":
            user = subscription_manager.get_user("usr_default_demo")
        if not user:
            raise AuthenticationError("Clave de API (X-API-Key) inválida o revocada.")
        user_id = user.user_id

    elif x_user_id:
        if is_strict_auth_enabled() and not admin_ok:
            raise AuthenticationError("En modo producción se requiere X-API-Key o Authorization: Bearer.")
        user = subscription_manager.get_user(x_user_id.strip())
        if user:
            user_id = user.user_id

    if not user_id:
        if is_strict_auth_enabled() and not admin_ok:
            raise AuthenticationError(
                "Autenticación requerida. Incluye tu clave en X-API-Key o Authorization: Bearer <API_KEY>."
            )
        user_id = "usr_default_demo"

    # Record real-time user activity for active usage & churn analytics
    try:
        subscription_manager.record_activity(user_id)
    except Exception:
        pass

    return user_id


def resolve_effective_user_id(
    requested_user_id: Optional[str],
    auth_user: str,
    x_api_key: Optional[str] = None,
    authorization: Optional[str] = None,
    x_admin_token: Optional[str] = None,
) -> str:
    """
    Prevent IDOR impersonation: if the caller authenticated with an API key or JWT
    (and is not an admin), always enforce the authenticated user's ID rather than
    letting a request body `user_id` overwrite it.
    """
    has_explicit_auth = bool(x_api_key or (authorization and authorization.startswith("Bearer ")))
    is_admin = bool(get_admin_token() and is_admin_authenticated(x_admin_token, authorization))
    if has_explicit_auth and not is_admin:
        cleaned_req = (requested_user_id or "").strip()
        if (
            cleaned_req
            and cleaned_req not in ("usr_default_demo", auth_user)
            and cleaned_req != (x_api_key or "").strip()
        ):
            if is_strict_auth_enabled():
                raise PermissionDeniedError("No tienes permiso para acceder o modificar la cuenta de otro usuario.")
        return auth_user
    if requested_user_id and requested_user_id != "usr_default_demo":
        return requested_user_id
    return auth_user


def require_tier(required_tier: CloudTier):
    """FastAPI dependency factory enforcing a minimum subscription tier."""
    async def dependency(user_id: str = Depends(resolve_user)):
        user = subscription_manager.get_user(user_id)
        current_tier = user.tier if user else CloudTier.FREE
        tier_hierarchy = {
            CloudTier.FREE: 0,
            CloudTier.PRO: 1,
            CloudTier.ULTRA: 2,
            CloudTier.ENTERPRISE: 3,
        }
        if tier_hierarchy.get(current_tier, 0) < tier_hierarchy.get(required_tier, 0):
            raise TierUnauthorizedError(
                required_tier=required_tier.value,
                current_tier=current_tier.value,
                feature="Tier Protected Endpoint",
            )
        return user_id
    return dependency


verify_api_key_or_token = resolve_user

__all__ = [
    "is_admin_authenticated",
    "require_admin",
    "resolve_user",
    "resolve_effective_user_id",
    "require_tier",
    "verify_api_key_or_token",
]
