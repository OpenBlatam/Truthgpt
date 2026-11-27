"""
💳 TruthGPT Cloud - Subscription Manager & Token Accounting
Manages user accounts, tier entitlements, token quotas, invoices, and API key lifecycles.
"""

import os
import sys
import shutil
import tempfile
import time
import uuid
import logging
import threading
import hashlib
import inspect
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Any, Union, Tuple, Set

from ..core.tiers import CloudTier, get_tier_config
from ..core.env import is_production_mode, is_test_mode
from ..core.exceptions import (
    QuotaExceededError,
    TierUnauthorizedError,
    AuthenticationError,
    PaymentRequiredError,
    TruthGPTCloudError,
)
from ..core.interfaces import ISubscriptionManager
from .models import UsageRecord, Invoice, ApiKeyInfo, WebhookSubscription, UserSubscription
from ..storage import StorageBackend, AtomicJsonStorage, SqliteStorageBackend, MemoryStorageBackend
from .gateways import PaymentGatewayService

logger = logging.getLogger("TruthGPT.CloudBilling")

DEMO_SEED_USER_IDS: Set[str] = {
    "usr_default_demo",
    "usr_pro_sample",
    "usr_ultra_enterprise",
    "usr_enterprise_sample",
    "usr_truthgpt_user",
    "usr_churned_sample",
    "usr_at_risk_sample",
}

DEMO_SEED_API_KEYS: Set[str] = {
    "tgpt_cloud_live_demo_free_key_001",
    "tgpt_cloud_live_pro_sample_key_002",
    "tgpt_cloud_live_ultra_sovereign_003",
    "tgpt_cloud_live_enterprise_sample_004",
    "tgpt_cloud_live_truthgpt_user_key_777",
    "tgpt_cloud_live_biolab_revoked_key_005",
    "tgpt_cloud_live_fintech_key_006",
}


def _filter_dataclass_kwargs(cls: Any, raw: Dict[str, Any]) -> Dict[str, Any]:
    """Filter dictionary keys to valid constructor parameters for forward/backward compatibility."""
    if not isinstance(raw, dict):
        return {}
    valid = set(inspect.signature(cls.__init__).parameters.keys()) - {"self"}
    return {k: v for k, v in raw.items() if k in valid}


def mask_api_key(key: Optional[str], visible_chars: int = 4) -> str:
    """Mask an API key for safe presentation and logging."""
    if not key:
        return ""
    if len(key) <= visible_chars * 2:
        return "*" * len(key)
    return f"{key[:visible_chars*2]}...{key[-visible_chars:]}"


def hash_api_key(raw_key: str) -> str:
    """Compute deterministic SHA-256 hash of an API key."""
    if not raw_key:
        return ""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

from .token_packs import (
    TOKEN_PACK_CATALOG,
    get_token_pack_catalog,
    get_token_pack,
    validate_token_pack_id,
)
from .promo import (
    VALID_PROMO_CODES,
    calculate_promo_discount,
)
from .invoicing import (
    charge_user_handler,
    charge_usage_tokens_handler,
    get_user_invoices_handler,
    get_invoice_receipt_handler,
)
from .churn_lifecycle import (
    calculate_user_activity_metrics,
    compute_churn_and_usage_dashboard,
)


class SubscriptionManager(ISubscriptionManager):
    """
    Centralized subscription, accounting, and quota manager for TruthGPT Cloud.
    Persists data in pluggable storage backends (Atomic JSON, SQLite, In-Memory) for reliability across worker processes.
    Implements the canonical ISubscriptionManager interface contract.
    """

    def __init__(
        self,
        storage_path: Optional[str] = None,
        storage: Optional[Union[StorageBackend, AtomicJsonStorage]] = None,
    ):
        self._lock = threading.RLock()
        if storage is not None:
            self._storage = storage
            self.storage_path = getattr(storage, "filepath", getattr(storage, "file_path", getattr(storage, "db_path", None)))
        else:
            if storage_path == ":memory:":
                self.storage_path = ":memory:"
                self._storage = MemoryStorageBackend()
            else:
                if storage_path is None:
                    storage_path = os.environ.get("TRUTHGPT_STORAGE_PATH")
                    if not storage_path:
                        argv_str = " ".join(sys.argv).lower() if sys.argv else ""
                        main_file = sys.argv[0] if sys.argv else ""
                        is_testing = (
                            "PYTEST_CURRENT_TEST" in os.environ
                            or "pytest" in sys.modules
                            or "unittest" in sys.modules
                            or os.environ.get("TRUTHGPT_TEST_ENV") == "1"
                            or "test_" in os.path.basename(main_file).lower()
                            or os.path.basename(main_file).lower().startswith("test")
                            or "unittest" in argv_str
                            or "pytest" in argv_str
                            or any("test" in arg.lower() for arg in (sys.argv or []))
                        )
                        if is_testing:
                            test_dir = os.path.join(tempfile.gettempdir(), "truthgpt_test_storage")
                            os.makedirs(test_dir, exist_ok=True)
                            storage_path = os.path.join(test_dir, f"cloud_subscriptions_test_{os.getpid()}.json")
                            base_dir = os.path.dirname(os.path.abspath(__file__))
                            parent_dir = os.path.dirname(base_dir)
                            orig = os.path.join(parent_dir, "cloud_subscriptions_db.json")
                            if os.path.exists(orig):
                                shutil.copy2(orig, storage_path)
                        else:
                            base_dir = os.path.dirname(os.path.abspath(__file__))
                            parent_dir = os.path.dirname(base_dir)
                            storage_path = os.path.join(parent_dir, "cloud_subscriptions_db.json")
                self.storage_path = storage_path
                if storage_path == ":memory:":
                    self._storage = MemoryStorageBackend()
                else:
                    backend_type = os.environ.get("TRUTHGPT_STORAGE_BACKEND", "json").lower()
                    if backend_type == "sqlite":
                        if not (storage_path.endswith(".db") or storage_path.endswith(".sqlite")):
                            base_dir = os.path.dirname(os.path.abspath(storage_path))
                            storage_path = os.path.join(base_dir, "cloud_subscriptions_db.db")
                            self.storage_path = storage_path
                        self._storage = SqliteStorageBackend(storage_path)
                    else:
                        self._storage = AtomicJsonStorage(storage_path)

        self._users: Dict[str, UserSubscription] = {}
        self._api_key_to_user: Dict[str, str] = {}
        self._processed_stripe_events: Set[str] = set()
        self._load_storage()

    @property
    def storage(self) -> Union[StorageBackend, AtomicJsonStorage]:
        """Expose underlying persistent storage backend."""
        return self._storage

    def _load_storage(self) -> None:
        """Load persistent subscription records and initialize demo users if needed."""
        self._users = {}
        self._api_key_to_user = {}
        if hasattr(self._storage, "get_all"):
            raw_data = self._storage.get_all("subscriptions")
        elif hasattr(self._storage, "load"):
            raw_data = self._storage.load()
        else:
            raw_data = {}

        if raw_data:
            for uid, udata in raw_data.items():
                usage_dict = udata.get("usage", {})
                usage = UsageRecord(**_filter_dataclass_kwargs(UsageRecord, usage_dict)) if usage_dict else UsageRecord()
                invoices = [Invoice(**_filter_dataclass_kwargs(Invoice, inv)) for inv in udata.get("invoices", [])]
                tier_val = CloudTier(udata.get("tier", "free"))

                # Load api keys detail if present
                api_details = [
                    ApiKeyInfo(**_filter_dataclass_kwargs(ApiKeyInfo, d))
                    for d in udata.get("api_key_details", udata.get("api_keys_detail", []))
                ]

                user = UserSubscription(
                    user_id=udata["user_id"],
                    email=udata.get("email", ""),
                    name=udata.get("name", "TruthGPT User"),
                    tier=tier_val,
                    billing_cycle=udata.get("billing_cycle", "monthly"),
                    status=udata.get("status", "active"),
                    api_keys=udata.get("api_keys", []),
                    subscription_start_date=udata.get("subscription_start_date", ""),
                    next_billing_date=udata.get("next_billing_date", ""),
                    usage=usage,
                    invoices=invoices,
                    api_key_details=api_details,
                    custom_limits=udata.get("custom_limits"),
                    payment_method=udata.get("payment_method", "stripe_card"),
                    payment_details=udata.get("payment_details"),
                    balance_usd=float(udata.get("balance_usd", 0.0)),
                    total_billed_usd=float(udata.get("total_billed_usd", 0.0)),
                    auto_charge_enabled=bool(udata.get("auto_charge_enabled", True)),
                    billing_rate_per_1k_tokens_usd=float(udata.get("billing_rate_per_1k_tokens_usd", 0.002)),
                    billing_rate_per_verification_usd=float(udata.get("billing_rate_per_verification_usd", 0.01)),
                    billing_rate_per_swarm_agent_usd=float(udata.get("billing_rate_per_swarm_agent_usd", 0.02)),
                    last_active_at=float(udata.get("last_active_at")) if udata.get("last_active_at") is not None else getattr(usage, "last_reset_timestamp", time.time()),
                    created_at=udata.get("created_at", udata.get("subscription_start_date", datetime.now(timezone.utc).isoformat())),
                    churn_date=udata.get("churn_date"),
                    churn_reason=udata.get("churn_reason"),
                    churn_feedback=udata.get("churn_feedback"),
                    churn_status=udata.get("churn_status", "churned" if udata.get("status") in ["canceled", "cancelled"] else "active"),
                    total_requests=int(udata.get("total_requests", getattr(usage, "daily_request_count", 0))),
                    stripe_customer_id=udata.get("stripe_customer_id", (udata.get("payment_details") or {}).get("stripe_customer_id")),
                    stripe_subscription_id=udata.get("stripe_subscription_id"),
                    cancel_at_period_end=bool(udata.get("cancel_at_period_end", False)),
                )
                self._users[uid] = user
                for key in user.api_keys:
                    self._api_key_to_user[key] = uid
                    self._api_key_to_user[hash_api_key(key)] = uid

        if not is_production_mode() and os.environ.get("TRUTHGPT_DISABLE_DEMO_SEEDS") != "1":
            self._ensure_demo_users()
        self._sync_security_registry()

    def _sync_security_registry(self) -> None:
        """Synchronize loaded user API keys into the cryptographic security registry."""
        try:
            from ..security import cloud_security
            for uid, user in self._users.items():
                for key in user.api_keys:
                    cloud_security.register_existing_key(
                        raw_key=key,
                        user_id=uid,
                        name=f"{user.name} Key"
                    )
        except Exception as e:
            logger.debug(f"Security sync note: {e}")

    def _save_storage(self) -> None:
        """Save subscription records to persistent storage."""
        with self._lock:
            raw_data = {}
            for uid, user in self._users.items():
                data = user.to_dict()
                raw_data[uid] = data
            if hasattr(self._storage, "set_all"):
                self._storage.set_all("subscriptions", raw_data)
            elif hasattr(self._storage, "save"):
                self._storage.save(raw_data)

    def migrate_to_storage_backend(self, target_backend: StorageBackend) -> int:
        """
        Migrate all in-memory user subscriptions into a target StorageBackend (e.g. SQLite).
        Returns the number of user subscription records migrated.
        """
        raw_data = {uid: user.to_dict() for uid, user in self._users.items()}
        target_backend.set_all("subscriptions", raw_data)
        self._storage = target_backend
        self.storage_path = getattr(target_backend, "db_path", getattr(target_backend, "file_path", self.storage_path))
        return len(raw_data)

    def _ensure_demo_users(self) -> None:
        """Guarantee core default users exist in state with active billing and entitlements."""
        demo_accounts = [
            ("usr_default_demo", "demo@truthgpt.ai", "TruthGPT Explorer", CloudTier.PRO),
            ("usr_pro_sample", "researcher@frontier.ai", "Dr. Alexander Truth", CloudTier.PRO),
            ("usr_ultra_enterprise", "singularity@quantum.io", "Enterprise Sovereign", CloudTier.ULTRA),
            ("usr_enterprise_sample", "enterprise@truthgpt.ai", "TruthGPT Enterprise Corp", CloudTier.ENTERPRISE),
            ("usr_truthgpt_user", "user@truthgpt.ai", "TruthGPT User", CloudTier.PRO),
        ]
        modified = False
        for uid, email, name, tier in demo_accounts:
            if uid not in self._users:
                api_key = f"tgpt_cloud_live_{uuid.uuid4().hex[:16]}"
                init_invoices = []
                if tier != CloudTier.FREE:
                    tier_cfg = get_tier_config(tier)
                    init_invoices.append(Invoice(
                        invoice_id=f"inv_{uid[:10]}_init_001",
                        user_id=uid,
                        tier_id=tier.value,
                        amount_usd=tier_cfg.price_monthly_usd,
                        billing_cycle="monthly",
                        payment_method="stripe_card",
                        status="paid",
                        discount_applied_usd=0.0,
                        promo_code=None,
                        created_at=datetime.now(timezone.utc).isoformat()
                    ))
                user = UserSubscription(
                    user_id=uid,
                    email=email,
                    name=name,
                    tier=tier,
                    api_keys=[api_key],
                    usage=UsageRecord(),
                    invoices=init_invoices,
                    payment_method="stripe_card",
                    payment_details={"card_brand": "Visa", "last4": "4242", "status": "active"},
                    balance_usd=25.00 if uid == "usr_default_demo" else (100.0 if uid == "usr_truthgpt_user" else 0.0),
                    total_billed_usd=sum(inv.amount_usd for inv in init_invoices),
                    auto_charge_enabled=True,
                )
                self._users[uid] = user
                self._api_key_to_user[api_key] = uid
                self._api_key_to_user[hash_api_key(api_key)] = uid
                modified = True
            else:
                # Ensure existing usr_default_demo has pro tier and invoices if loaded from storage
                if uid == "usr_default_demo" and self._users[uid].tier == CloudTier.FREE:
                    self._users[uid].tier = CloudTier.PRO
                    if not self._users[uid].invoices:
                        self._users[uid].invoices.append(Invoice(
                            invoice_id="inv_demo_init_001",
                            user_id="usr_default_demo",
                            tier_id="pro",
                            amount_usd=19.99,
                            billing_cycle="monthly",
                            payment_method="stripe_card",
                            status="paid",
                            created_at=datetime.now(timezone.utc).isoformat()
                        ))
                    modified = True
        if modified:
            self._save_storage()

    def cleanup_test_accounts(self) -> int:
        """Remove temporary test accounts (any user whose id is not a canonical seed account)."""
        seed_uids = {
            "usr_default_demo",
            "usr_pro_sample",
            "usr_ultra_enterprise",
            "usr_enterprise_sample",
            "usr_truthgpt_user",
        }
        with self._lock:
            to_remove = [uid for uid in list(self._users.keys()) if uid not in seed_uids]
            for uid in to_remove:
                user = self._users.pop(uid, None)
                if user:
                    for key in user.api_keys:
                        self._api_key_to_user.pop(key, None)
                        self._api_key_to_user.pop(hash_api_key(key), None)
            if to_remove:
                self._save_storage()
            return len(to_remove)

    def purge_demo_accounts(self) -> int:
        """Remove all seeded demo/sample accounts before live production launch."""
        with self._lock:
            to_remove = [uid for uid in list(self._users.keys()) if uid in DEMO_SEED_USER_IDS]
            for uid in to_remove:
                user = self._users.pop(uid, None)
                if user:
                    for key in user.api_keys:
                        self._api_key_to_user.pop(key, None)
                        self._api_key_to_user.pop(hash_api_key(key), None)
            if to_remove:
                self._save_storage()
            return len(to_remove)

    def reset_to_seed_state(self) -> None:
        """Completely reset the in-memory database to seed state and wipe any lingering keys."""
        with self._lock:
            self._users.clear()
            self._api_key_to_user.clear()
            self._processed_stripe_events.clear()
            self._ensure_demo_users()
            self._save_storage()

    reset_to_seeds = reset_to_seed_state

    def create_user(
        self,
        email: str,
        name: str,
        tier: Union[str, CloudTier] = CloudTier.FREE,
        user_id: Optional[str] = None
    ) -> UserSubscription:
        """Register a new user account with default tier quota and primary API key."""
        if isinstance(tier, str):
            tier = CloudTier(tier.lower())

        user_id = user_id or f"usr_{uuid.uuid4().hex[:12]}"
        api_key = f"tgpt_cloud_live_{uuid.uuid4().hex[:24]}"

        with self._lock:
            if user_id in self._users:
                raise AuthenticationError(f"User ID {user_id} already exists.")

            user = UserSubscription(
                user_id=user_id,
                email=email,
                name=name,
                tier=tier,
                api_keys=[api_key],
                usage=UsageRecord()
            )
            self._users[user_id] = user
            self._api_key_to_user[api_key] = user_id
            self._api_key_to_user[hash_api_key(api_key)] = user_id
            self._save_storage()

        try:
            from ..security import cloud_security
            cloud_security.register_existing_key(
                raw_key=api_key,
                user_id=user_id,
                name=f"{name} Primary Key"
            )
            from ..telemetry import cloud_telemetry
            cloud_telemetry.record_audit_event("signup", user_id, {"email": email, "tier": user.tier.value})
        except Exception:
            pass

        return user

    register_user = create_user

    def get_user(self, user_id: str) -> Optional[UserSubscription]:
        """Retrieve user by user_id."""
        with self._lock:
            return self._users.get(user_id)

    get_subscription = get_user

    def get_user_by_email(self, email: str) -> Optional[UserSubscription]:
        """Retrieve user by email address (case-insensitive)."""
        clean_email = (email or "").strip().lower()
        if not clean_email:
            return None
        with self._lock:
            for u in self._users.values():
                if (u.email or "").strip().lower() == clean_email:
                    return u
            return None

    def get_user_by_stripe_customer(self, customer_id: str) -> Optional[UserSubscription]:
        """Retrieve user by Stripe customer ID."""
        if not customer_id:
            return None
        with self._lock:
            for u in self._users.values():
                if getattr(u, "stripe_customer_id", None) == customer_id:
                    return u
            return None

    def get_user_by_api_key(self, api_key: str) -> Optional[UserSubscription]:
        """Resolve user subscription from an API key (supports raw key or SHA-256 hash)."""
        if not api_key:
            return None
        if is_production_mode() and api_key in DEMO_SEED_API_KEYS:
            return None
        with self._lock:
            user_id = self._api_key_to_user.get(api_key)
            if not user_id:
                user_id = self._api_key_to_user.get(hash_api_key(api_key))
            if user_id:
                user = self.get_user(user_id)
                if user and is_production_mode() and user.user_id in DEMO_SEED_USER_IDS:
                    return None
                return user
            return None

    def generate_new_api_key(
        self,
        user_id: str,
        label: str = "Default Key",
        scopes: Optional[List[str]] = None
    ) -> str:
        """Generate a new dedicated API key for user, subject to tier limits."""
        user = self.get_user(user_id)
        if not user:
            raise AuthenticationError(f"Usuario {user_id} no encontrado.")

        tier_cfg = get_tier_config(user.tier)
        if len(user.api_keys) >= tier_cfg.dedicated_api_keys:
            raise TierUnauthorizedError(
                required_tier="pro" if user.tier == CloudTier.FREE else "ultra",
                current_tier=user.tier.value,
                feature=f"Límite de {tier_cfg.dedicated_api_keys} claves de API alcanzado"
            )

        new_key = f"tgpt_cloud_live_{uuid.uuid4().hex[:24]}"
        actual_scopes = scopes or ["inference", "verify", "swarm", "read"]

        if hasattr(user, "api_key_details"):
            user.api_key_details.append(
                ApiKeyInfo(key=new_key, key_id=f"key_{uuid.uuid4().hex[:8]}", label=label, scopes=actual_scopes)
            )
        user.api_keys.append(new_key)
        self._api_key_to_user[new_key] = user_id
        self._api_key_to_user[hash_api_key(new_key)] = user_id
        self._save_storage()

        try:
            from ..security import cloud_security, ApiKeyScope
            scope_enums = {ApiKeyScope(s) for s in actual_scopes if s in ApiKeyScope._value2member_map_}
            cloud_security.register_existing_key(
                raw_key=new_key,
                user_id=user_id,
                name=label,
                scopes=scope_enums or None
            )
            from ..telemetry import cloud_telemetry
            cloud_telemetry.record_audit_event("key_generated", user_id, {"label": label, "scopes": actual_scopes})
        except Exception:
            pass

        return new_key

    def revoke_api_key(self, user_id: str, api_key: str) -> bool:
        """Revoke an active API key."""
        user = self.get_user(user_id)
        if not user or api_key not in user.api_keys:
            return False
        user.api_keys.remove(api_key)
        if api_key in self._api_key_to_user:
            del self._api_key_to_user[api_key]
        self._api_key_to_user.pop(hash_api_key(api_key), None)
        self._save_storage()

        try:
            from ..security import cloud_security
            h = cloud_security.hash_key(api_key)
            cloud_security.revoke_key(h)
            from ..telemetry import cloud_telemetry
            cloud_telemetry.record_audit_event("key_revoked", user_id, {"key_prefix": api_key[:16] + "..."})
        except Exception:
            pass

        return True

    def rotate_api_key(
        self,
        user_id: str,
        old_api_key: str,
        label: Optional[str] = None
    ) -> Tuple[str, ApiKeyInfo]:
        """
        Atomically rotate an existing API key: creates a replacement key with the same scopes
        and revokes the old key without hitting tier key limits.
        """
        user = self.get_user(user_id)
        if not user or old_api_key not in user.api_keys:
            raise AuthenticationError(f"API key not found for user {user_id}")

        old_scopes = ["inference", "verify", "swarm", "read"]
        old_label = label or "Rotated Key"
        for detail in user.api_key_details:
            if detail.key == old_api_key:
                old_scopes = detail.scopes
                if not label and detail.label:
                    old_label = f"{detail.label} (Rotated)"
                break

        # Revoke old key first so tier limits are not exceeded
        self.revoke_api_key(user_id=user_id, api_key=old_api_key)
        # Generate new replacement key
        new_key = self.generate_new_api_key(user_id=user_id, label=old_label, scopes=old_scopes)

        new_detail = None
        for detail in user.api_key_details:
            if detail.key == new_key:
                new_detail = detail
                break

        if not new_detail:
            new_detail = ApiKeyInfo(key=new_key, label=old_label, scopes=old_scopes)

        return new_key, new_detail

    # Ergonomic alias
    generate_api_key = generate_new_api_key

    # ---------------------------------------------------------------------------
    # ISubscriptionManager Interface Implementations
    # ---------------------------------------------------------------------------

    def get_user_subscription(self, user_id: str) -> Optional[UserSubscription]:
        """Retrieve user subscription state (implements ISubscriptionManager)."""
        return self.get_user(user_id)

    def authenticate_api_key(self, api_key: str) -> Optional[UserSubscription]:
        """Validate API key and return authenticated user subscription (implements ISubscriptionManager)."""
        return self.get_user_by_api_key(api_key)

    def record_usage(
        self,
        user_id: str,
        tokens: int,
        verifications: int = 0,
    ) -> None:
        """Record token consumption and verification metrics (implements ISubscriptionManager)."""
        self.record_activity(
            user_id=user_id,
            tokens=tokens,
            operation="record_usage",
        )

    record_user_activity = record_usage

    def _is_stripe_ref_processed(self, *refs: Optional[str]) -> bool:
        """Check whether any Stripe event/session/invoice/payment_intent ID was already recorded."""
        clean_refs = [r for r in refs if r]
        if not clean_refs:
            return False
        with self._lock:
            for r in clean_refs:
                if r in self._processed_stripe_events:
                    return True
            for u in self._users.values():
                for inv in u.invoices:
                    inv_refs = {
                        getattr(inv, "stripe_session_id", None),
                        getattr(inv, "stripe_invoice_id", None),
                        getattr(inv, "stripe_payment_intent_id", None),
                    }
                    if any(r in inv_refs for r in clean_refs):
                        return True
        return False

    def _mark_stripe_refs_processed(self, *refs: Optional[str]) -> None:
        with self._lock:
            for r in refs:
                if r:
                    self._processed_stripe_events.add(r)

    def upgrade_subscription(
        self,
        user_id: str,
        target_tier: Optional[Union[CloudTier, str]] = None,
        billing_cycle: str = "monthly",
        payment_method: str = "stripe_card",
        promo_code: Optional[str] = None,
        new_tier: Optional[Any] = None,
        stripe_customer_id: Optional[str] = None,
        stripe_subscription_id: Optional[str] = None,
        verified_stripe_payment: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Upgrade or modify subscription tier, applying optional promo codes, and create invoice."""
        tier_to_apply = target_tier if target_tier is not None else new_tier
        if tier_to_apply is None:
            raise ValueError("target_tier or new_tier must be provided.")

        user = self.get_user(user_id)
        if not user:
            raise AuthenticationError(f"Usuario {user_id} no encontrado.")

        if isinstance(tier_to_apply, str):
            tier_to_apply = CloudTier(tier_to_apply.lower())

        target_cfg = get_tier_config(tier_to_apply)
        base_amount = target_cfg.price_yearly_usd if billing_cycle == "yearly" else target_cfg.price_monthly_usd

        # Apply promo code discount if provided
        final_amount, discount_usd, applied_promo = calculate_promo_discount(base_amount, promo_code)

        gw_meta: Dict[str, Any] = {}
        if stripe_customer_id or getattr(user, "stripe_customer_id", None):
            gw_meta["stripe_customer_id"] = stripe_customer_id or user.stripe_customer_id
        if verified_stripe_payment is not None:
            gw_meta["verified_stripe_payment"] = verified_stripe_payment
            if "amount_usd" in verified_stripe_payment and verified_stripe_payment["amount_usd"] is not None:
                final_amount = round(float(verified_stripe_payment["amount_usd"]), 2)
                discount_usd = max(0.0, round(base_amount - final_amount, 2))

        # Process payment gateway (or record verified Stripe checkout/webhook)
        payment_res = PaymentGatewayService.process_payment(
            user_id=user_id,
            amount_usd=final_amount,
            tier_id=tier_to_apply.value,
            billing_cycle=billing_cycle,
            payment_method=payment_method,
            description=f"Suscripción TruthGPT Cloud {target_cfg.name} ({billing_cycle})",
            metadata=gw_meta,
        )

        v_meta = verified_stripe_payment or {}
        now_dt = datetime.now(timezone.utc)
        next_dt = now_dt + timedelta(days=365 if billing_cycle == "yearly" else 30)

        # Create invoice record
        invoice = Invoice(
            invoice_id=payment_res["invoice_id"],
            user_id=user_id,
            tier_id=tier_to_apply.value,
            amount_usd=round(float(final_amount), 2),
            billing_cycle=billing_cycle,
            payment_method=payment_method,
            status="paid",
            discount_applied_usd=discount_usd,
            promo_code=applied_promo,
            created_at=now_dt.isoformat(),
            description=f"Suscripción TruthGPT Cloud {target_cfg.name} ({billing_cycle})",
            transaction_id=payment_res.get("transaction_id"),
            stripe_session_id=v_meta.get("session_id"),
            stripe_payment_intent_id=v_meta.get("payment_intent_id") or payment_res.get("metadata", {}).get("payment_intent_id"),
            stripe_invoice_id=v_meta.get("stripe_invoice_id"),
            is_sandbox=bool(payment_res.get("is_sandbox", False)),
        )

        # Update user tier, billing schedule & clear churn flags
        with self._lock:
            user.tier = tier_to_apply
            user.billing_cycle = billing_cycle
            user.status = "active"
            user.churn_status = "active"
            user.churn_date = None
            user.churn_reason = None
            user.churn_feedback = None
            user.cancel_at_period_end = False
            user.subscription_start_date = now_dt.isoformat()
            user.next_billing_date = next_dt.isoformat()
            if stripe_customer_id:
                user.stripe_customer_id = stripe_customer_id
            if stripe_subscription_id:
                user.stripe_subscription_id = stripe_subscription_id
            user.invoices.insert(0, invoice)
            user.total_billed_usd = round(
                sum(inv.amount_usd for inv in user.invoices if inv.status == "paid"),
                2,
            )
            user.usage.total_spent_usd = user.total_billed_usd
            user.usage.tokens_consumed_today = 0
            user.last_active_at = time.time()
            self._save_storage()

        try:
            from ..telemetry import cloud_telemetry
            cloud_telemetry.record_audit_event(
                "subscription_upgraded",
                user_id,
                {"tier": tier_to_apply.value, "amount_usd": final_amount, "discount_usd": discount_usd, "billing_cycle": billing_cycle}
            )
            from .webhooks import webhook_manager
            webhook_manager.emit_event(
                "subscription.upgraded",
                user_id,
                {"new_tier": tier_to_apply.value, "amount_usd": final_amount, "invoice_id": invoice.invoice_id}
            )
        except Exception:
            pass

        return {
            "success": True,
            "message": f"¡Suscripción actualizada exitosamente a {target_cfg.name}!",
            "user_id": user_id,
            "tier": tier_to_apply.value,
            "new_tier": tier_to_apply.value,
            "tier_name": target_cfg.name,
            "invoice": asdict(invoice),
            "payment_details": payment_res,
            "limits": {
                "daily_token_limit": target_cfg.daily_token_limit,
                "context_window": target_cfg.context_window_tokens,
                "max_swarm_agents": target_cfg.max_swarm_agents,
                "verification_level": f"Nivel {target_cfg.smt_z3_verification_depth}",
                "latency_tier": target_cfg.latency_tier
            }
        }

    def get_token_pack_catalog(self) -> List[Dict[str, Any]]:
        """Return the official catalog of top-up token packs."""
        return [dict(p) for p in TOKEN_PACK_CATALOG]

    def purchase_token_pack(
        self,
        user_id: str,
        pack_id: str,
        payment_method: str = "stripe_card",
        promo_code: Optional[str] = None,
        verified_stripe_payment: Optional[Dict[str, Any]] = None,
        stripe_customer_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Purchase on-demand top-up tokens for bursts of inference and formal proofs without tier modification.
        """
        user = self.get_user(user_id)
        if not user:
            user = self.get_user_by_api_key(user_id)
        if not user:
            raise AuthenticationError(f"Usuario {user_id} no encontrado.")

        pack = validate_token_pack_id(pack_id)
        canonical_pack_id = pack["pack_id"]
        base_amount = pack["price_usd"]
        final_amount, discount_usd, applied_promo = calculate_promo_discount(base_amount, promo_code)

        gw_meta: Dict[str, Any] = {}
        if stripe_customer_id or getattr(user, "stripe_customer_id", None):
            gw_meta["stripe_customer_id"] = stripe_customer_id or user.stripe_customer_id
        if verified_stripe_payment is not None:
            gw_meta["verified_stripe_payment"] = verified_stripe_payment
            if "amount_usd" in verified_stripe_payment and verified_stripe_payment["amount_usd"] is not None:
                final_amount = round(float(verified_stripe_payment["amount_usd"]), 2)
                discount_usd = max(0.0, round(base_amount - final_amount, 2))

        # Process payment gateway
        payment_res = PaymentGatewayService.process_payment(
            user_id=user.user_id,
            amount_usd=final_amount,
            tier_id=f"topup_{canonical_pack_id}",
            billing_cycle="one_time",
            payment_method=payment_method,
            description=f"Recarga {pack['name']} (+{pack['tokens']:,} tokens)",
            metadata=gw_meta,
        )

        v_meta = verified_stripe_payment or {}
        # Create invoice record
        invoice = Invoice(
            invoice_id=payment_res["invoice_id"],
            user_id=user.user_id,
            tier_id=f"topup_{canonical_pack_id}",
            amount_usd=round(float(final_amount), 2),
            billing_cycle="one_time",
            payment_method=payment_method,
            status="paid",
            discount_applied_usd=discount_usd,
            promo_code=applied_promo,
            created_at=datetime.now(timezone.utc).isoformat(),
            description=f"Recarga {pack['name']} (+{pack['tokens']:,} tokens)",
            transaction_id=payment_res.get("transaction_id"),
            stripe_session_id=v_meta.get("session_id"),
            stripe_payment_intent_id=v_meta.get("payment_intent_id") or payment_res.get("metadata", {}).get("payment_intent_id"),
            stripe_invoice_id=v_meta.get("stripe_invoice_id"),
            is_sandbox=bool(payment_res.get("is_sandbox", False)),
        )

        # Increment purchased tokens balances
        with self._lock:
            current_purchased = getattr(user.usage, "purchased_tokens_balance", 0)
            total_purchased = getattr(user.usage, "total_purchased_tokens", 0)
            user.usage.purchased_tokens_balance = current_purchased + pack["tokens"]
            user.usage.total_purchased_tokens = total_purchased + pack["tokens"]
            if stripe_customer_id:
                user.stripe_customer_id = stripe_customer_id
            user.invoices.insert(0, invoice)
            user.total_billed_usd = round(
                sum(inv.amount_usd for inv in user.invoices if inv.status == "paid"),
                2,
            )
            user.usage.total_spent_usd = user.total_billed_usd
            user.last_active_at = time.time()
            self._save_storage()

        try:
            from ..telemetry import cloud_telemetry
            cloud_telemetry.record_audit_event(
                "token_pack_purchased",
                user.user_id,
                {"pack_id": canonical_pack_id, "tokens_added": pack["tokens"], "amount_usd": final_amount, "new_balance": user.usage.purchased_tokens_balance}
            )
            from .webhooks import webhook_manager
            webhook_manager.emit_event(
                "subscription.top_up",
                user.user_id,
                {"pack_id": canonical_pack_id, "tokens_added": pack["tokens"], "new_balance": user.usage.purchased_tokens_balance, "invoice_id": invoice.invoice_id}
            )
        except Exception:
            pass

        return {
            "success": True,
            "message": f"¡Paquete {pack['name']} adquirido con éxito! Se han sumado {pack['tokens']:,} tokens a tu saldo.",
            "user_id": user.user_id,
            "pack_id": canonical_pack_id,
            "pack_name": pack["name"],
            "tokens_added": pack["tokens"],
            "new_purchased_balance": user.usage.purchased_tokens_balance,
            "invoice": asdict(invoice),
            "payment_details": payment_res
        }

    def credit_balance(
        self,
        user_id: str,
        amount_usd: float,
        description: str = "Recarga de saldo TruthGPT Cloud",
        payment_method: str = "stripe_card",
        verified_stripe_payment: Optional[Dict[str, Any]] = None,
        stripe_customer_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Add prepaid USD wallet balance and issue an invoice."""
        user = self.get_user(user_id) or self.get_user_by_api_key(user_id)
        if not user:
            raise AuthenticationError(f"Usuario {user_id} no encontrado.")
        if amount_usd <= 0:
            raise TruthGPTCloudError("El monto de recarga debe ser mayor que 0.", code="INVALID_AMOUNT", status_code=400)

        meta: Dict[str, Any] = {"purchase_type": "credit_topup"}
        if stripe_customer_id or getattr(user, "stripe_customer_id", None):
            meta["stripe_customer_id"] = stripe_customer_id or user.stripe_customer_id
        if verified_stripe_payment is not None:
            meta["verified_stripe_payment"] = verified_stripe_payment

        res = self.charge_user(
            user_id=user.user_id,
            amount_usd=amount_usd,
            description=description,
            payment_method=payment_method,
            metadata=meta,
        )
        with self._lock:
            user.balance_usd = round(float(getattr(user, "balance_usd", 0.0)) + float(amount_usd), 2)
            user.usage.balance_usd = user.balance_usd
            user.usage.credit_balance_usd = user.balance_usd
            if stripe_customer_id:
                user.stripe_customer_id = stripe_customer_id
            self._save_storage()
        res["new_balance_usd"] = user.balance_usd
        return res

    def fulfill_stripe_checkout(
        self,
        session_data: Dict[str, Any],
        event_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Idempotently fulfill a verified Stripe Checkout Session (subscription, token pack, or one-time charge).
        Safe to invoke from BOTH /checkout/verify-session and the Stripe webhook handler.
        """
        session_id = session_data.get("id") or session_data.get("session_id")
        payment_intent_id = session_data.get("payment_intent_id") or (
            session_data.get("payment_intent").get("id")
            if isinstance(session_data.get("payment_intent"), dict)
            else session_data.get("payment_intent")
        )
        cust_obj = session_data.get("customer")
        cust_id = session_data.get("customer_id") or (cust_obj.get("id") if isinstance(cust_obj, dict) else cust_obj)
        sub_obj = session_data.get("subscription")
        sub_id = session_data.get("subscription_id") or (sub_obj.get("id") if isinstance(sub_obj, dict) else sub_obj)

        meta = dict(session_data.get("metadata") or {})
        uid = session_data.get("client_reference_id") or meta.get("user_id")
        customer_email = (
            session_data.get("customer_email")
            or (session_data.get("customer_details") or {}).get("email")
            or meta.get("customer_email")
        )
        customer_name = (
            session_data.get("customer_name")
            or (session_data.get("customer_details") or {}).get("name")
            or meta.get("customer_name")
            or (customer_email.split("@")[0] if customer_email else "Cliente TruthGPT")
        )

        # Resolve or create user
        user = self.get_user(uid) if uid else None
        if not user and cust_id:
            user = self.get_user_by_stripe_customer(cust_id)
        if not user and customer_email:
            user = self.get_user_by_email(customer_email)
        if not user:
            email_to_use = customer_email or f"{uid or 'cliente'}@truthgpt.ai"
            user = self.create_user(
                email=email_to_use,
                name=customer_name,
                tier=CloudTier.FREE,
                user_id=uid if (uid and uid.startswith("usr_")) else None,
            )

        if self._is_stripe_ref_processed(event_id, session_id, payment_intent_id):
            return {
                "success": True,
                "already_processed": True,
                "user_id": user.user_id,
                "tier": user.tier.value,
                "status": user.status,
                "purchased_tokens_balance": getattr(user.usage, "purchased_tokens_balance", 0),
                "balance_usd": user.balance_usd,
            }

        amount_usd = session_data.get("amount_usd")
        if amount_usd is None:
            raw_amt = session_data.get("amount_total")
            if raw_amt is not None:
                amount_usd = round(float(raw_amt) / 100.0, 2)
            elif meta.get("amount_usd"):
                amount_usd = round(float(meta["amount_usd"]), 2)
            else:
                amount_usd = 0.0

        verified_info = {
            "session_id": session_id,
            "payment_intent_id": payment_intent_id,
            "charge_id": session_data.get("charge_id"),
            "stripe_customer_id": cust_id,
            "stripe_subscription_id": sub_id,
            "amount_usd": amount_usd,
        }

        tier_id = str(meta.get("tier_id") or "").strip().lower()
        pack_id = meta.get("pack_id") or (tier_id if (tier_id.startswith("pack_") or tier_id.startswith("topup_pack_")) else None)
        purchase_type = str(meta.get("purchase_type") or "").strip().lower()
        billing_cycle = str(meta.get("billing_cycle") or "monthly").strip().lower()
        promo_code = meta.get("promo_code")

        if pack_id or purchase_type == "token_pack":
            res = self.purchase_token_pack(
                user_id=user.user_id,
                pack_id=pack_id or tier_id,
                payment_method="stripe_card",
                promo_code=promo_code,
                verified_stripe_payment=verified_info,
                stripe_customer_id=cust_id,
            )
        elif tier_id in ("pro", "ultra", "enterprise", "free") and purchase_type != "custom":
            res = self.upgrade_subscription(
                user_id=user.user_id,
                target_tier=tier_id,
                billing_cycle=billing_cycle if billing_cycle in ("monthly", "yearly") else "monthly",
                payment_method="stripe_card",
                promo_code=promo_code,
                stripe_customer_id=cust_id,
                stripe_subscription_id=sub_id,
                verified_stripe_payment=verified_info,
            )
        else:
            desc = meta.get("description") or f"Pago TruthGPT Cloud ({tier_id or 'servicio'})"
            if purchase_type == "credit_topup":
                res = self.credit_balance(
                    user_id=user.user_id,
                    amount_usd=max(0.5, float(amount_usd)),
                    description=desc,
                    payment_method="stripe_card",
                    verified_stripe_payment=verified_info,
                    stripe_customer_id=cust_id,
                )
            else:
                res = self.charge_user(
                    user_id=user.user_id,
                    amount_usd=max(0.01, float(amount_usd)),
                    description=desc,
                    payment_method="stripe_card",
                    metadata={"verified_stripe_payment": verified_info, "stripe_customer_id": cust_id},
                )
                with self._lock:
                    if cust_id:
                        user.stripe_customer_id = cust_id
                    self._save_storage()

        self._mark_stripe_refs_processed(event_id, session_id, payment_intent_id)
        res["already_processed"] = False
        res["user_id"] = user.user_id
        res["tier"] = user.tier.value
        return res

    def record_stripe_renewal(
        self,
        customer_id: Optional[str],
        amount_usd: float,
        stripe_invoice_id: Optional[str] = None,
        payment_intent_id: Optional[str] = None,
        billing_reason: Optional[str] = None,
        subscription_id: Optional[str] = None,
        event_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Idempotently record a recurring Stripe invoice/charge payment."""
        if self._is_stripe_ref_processed(event_id, stripe_invoice_id, payment_intent_id):
            return {"success": True, "already_processed": True}

        user = (self.get_user(user_id) if user_id else None) or (
            self.get_user_by_stripe_customer(customer_id) if customer_id else None
        )
        if not user:
            return {"success": False, "reason": "user_not_found"}

        # If this invoice is the initial subscription_create and checkout.session.completed
        # already recorded the payment_intent or a matching invoice within the last 120s, skip duplicate.
        if billing_reason == "subscription_create":
            now_ts = time.time()
            for inv in user.invoices[:5]:
                if inv.stripe_session_id and abs(inv.amount_usd - amount_usd) < 0.02:
                    try:
                        inv_ts = datetime.fromisoformat(inv.created_at).timestamp()
                        if abs(now_ts - inv_ts) < 120:
                            self._mark_stripe_refs_processed(event_id, stripe_invoice_id, payment_intent_id)
                            return {"success": True, "already_processed": True, "dedup_reason": "subscription_create_checkout"}
                    except Exception:
                        pass

        if amount_usd <= 0:
            self._mark_stripe_refs_processed(event_id, stripe_invoice_id, payment_intent_id)
            return {"success": True, "zero_amount": True}

        res = self.charge_user(
            user_id=user.user_id,
            amount_usd=amount_usd,
            description="Renovación periódica Stripe TruthGPT Cloud",
            payment_method="stripe_card",
            metadata={
                "verified_stripe_payment": {
                    "stripe_invoice_id": stripe_invoice_id,
                    "payment_intent_id": payment_intent_id,
                    "stripe_customer_id": customer_id,
                    "stripe_subscription_id": subscription_id,
                }
            },
        )
        with self._lock:
            now_dt = datetime.now(timezone.utc)
            days = 365 if user.billing_cycle == "yearly" else 30
            user.next_billing_date = (now_dt + timedelta(days=days)).isoformat()
            user.status = "active"
            user.churn_status = "active"
            if subscription_id:
                user.stripe_subscription_id = subscription_id
            self._save_storage()

        self._mark_stripe_refs_processed(event_id, stripe_invoice_id, payment_intent_id)
        return res

    def handle_stripe_refund(
        self,
        payment_intent_id: Optional[str] = None,
        charge_id: Optional[str] = None,
        customer_id: Optional[str] = None,
        event_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Mark matching invoice refunded and recalculate user total_billed_usd."""
        if self._is_stripe_ref_processed(event_id):
            return {"success": True, "already_processed": True}

        updated = 0
        with self._lock:
            for user in self._users.values():
                if customer_id and getattr(user, "stripe_customer_id", None) != customer_id:
                    continue
                for inv in user.invoices:
                    if (
                        (payment_intent_id and inv.stripe_payment_intent_id == payment_intent_id)
                        or (charge_id and inv.transaction_id == charge_id)
                    ) and inv.status != "refunded":
                        inv.status = "refunded"
                        updated += 1
                if updated:
                    user.total_billed_usd = round(
                        sum(inv.amount_usd for inv in user.invoices if inv.status == "paid"),
                        2,
                    )
                    user.usage.total_spent_usd = user.total_billed_usd
            if updated:
                self._save_storage()

        if event_id:
            self._mark_stripe_refs_processed(event_id)
        return {"success": True, "refunded_invoices": updated}

    def charge_user(
        self,
        user_id: str,
        amount_usd: float,
        description: str = "TruthGPT Cloud Service Charge",
        payment_method: str = "stripe_card",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Directly charge a TruthGPT user for cloud service compute, inference, or custom features.
        Processes transaction through PaymentGatewayService and records an official invoice.
        """
        return charge_user_handler(
            subscription_manager=self,
            user_id=user_id,
            amount_usd=amount_usd,
            description=description,
            payment_method=payment_method,
            metadata=metadata,
        )

    def charge_usage_tokens(
        self,
        user_id: str,
        tokens_consumed: int,
        unit_price_per_1k_tokens: float = 0.002,
        description: Optional[str] = None,
        payment_method: str = "stripe_card",
    ) -> Dict[str, Any]:
        """
        Calculate cost for consumed tokens and execute an immediate metered charge for the TruthGPT user.
        """
        return charge_usage_tokens_handler(
            subscription_manager=self,
            user_id=user_id,
            tokens_consumed=tokens_consumed,
            unit_price_per_1k_tokens=unit_price_per_1k_tokens,
            description=description,
            payment_method=payment_method,
        )

    def get_user_invoices(self, user_id: str, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Retrieve paid invoices and billing receipts for a user."""
        return get_user_invoices_handler(
            subscription_manager=self,
            user_id=user_id,
            limit=limit,
        )

    def get_invoice_receipt(self, user_id: str, invoice_id: str) -> Optional[str]:
        """Generate official ASCII receipt for specified invoice."""
        return get_invoice_receipt_handler(
            subscription_manager=self,
            user_id=user_id,
            invoice_id=invoice_id,
        )

    def check_and_record_quota(
        self,
        user_id: str,
        estimated_tokens: int = 500,
        is_verification: bool = False,
        is_swarm: bool = False
    ) -> bool:
        """Verify that user has active standing and enough quota (daily or purchased top-up balance) and record token usage."""
        with self._lock:
            user = self.get_user(user_id)
            if not user:
                user = self.get_user_by_api_key(user_id)

            if not user:
                free_cfg = get_tier_config(CloudTier.FREE)
                if estimated_tokens > free_cfg.daily_token_limit:
                    raise QuotaExceededError(
                        message="Límite de tokens del plan gratuito superado. Regístrate y actualiza tu plan.",
                        limit=free_cfg.daily_token_limit,
                        consumed=0,
                    )
                return True

            if user.status in ("canceled", "cancelled", "suspended"):
                raise PaymentRequiredError(
                    message=f"La suscripción de {user.email or user.user_id} está {user.status}. Reactiva o adquiere un plan para continuar.",
                    user_id=user.user_id,
                    amount_due=get_tier_config(user.tier).price_monthly_usd,
                    reason=f"subscription_{user.status}",
                )
            if user.status == "past_due":
                raise PaymentRequiredError(
                    message="Tu último pago falló (suscripción vencida). Actualiza tu método de pago para continuar.",
                    user_id=user.user_id,
                    amount_due=get_tier_config(user.tier).price_monthly_usd,
                    reason="past_due",
                )

            tier_cfg = get_tier_config(user.tier)

            # Check daily reset (every 24 hours)
            now = time.time()
            if now - user.usage.last_reset_timestamp > 86400:
                user.usage.tokens_consumed_today = 0
                user.usage.daily_request_count = 0
                user.usage.last_reset_timestamp = now

            # Check token quota: daily quota + purchased top-up balance
            daily_remaining = max(0, tier_cfg.daily_token_limit - user.usage.tokens_consumed_today)
            purchased_balance = getattr(user.usage, "purchased_tokens_balance", 0)
            total_available = daily_remaining + purchased_balance

            if estimated_tokens > total_available:
                try:
                    from .webhooks import webhook_manager
                    webhook_manager.emit_event("quota.exceeded", user.user_id, {
                        "consumed": user.usage.tokens_consumed_today,
                        "limit": tier_cfg.daily_token_limit,
                        "purchased_balance": purchased_balance,
                        "requested_tokens": estimated_tokens
                    })
                except Exception:
                    pass
                raise QuotaExceededError(
                    message=(
                        f"Límite de tokens superado ({user.usage.tokens_consumed_today}/{tier_cfg.daily_token_limit}, saldo adicional: {purchased_balance:,}). "
                        f"Adquiere un paquete de tokens adicional (top-up) o actualiza tu suscripción a TruthGPT Pro o Ultra."
                    ),
                    limit=tier_cfg.daily_token_limit,
                    consumed=user.usage.tokens_consumed_today
                )

            # Record consumption
            prev_pct = (user.usage.tokens_consumed_today / max(1, tier_cfg.daily_token_limit))

            # Consume from daily limit first, then from purchased balance
            if user.usage.tokens_consumed_today < tier_cfg.daily_token_limit:
                daily_fill = min(estimated_tokens, tier_cfg.daily_token_limit - user.usage.tokens_consumed_today)
                user.usage.tokens_consumed_today += daily_fill
                excess = estimated_tokens - daily_fill
            else:
                excess = estimated_tokens

            if excess > 0:
                current_purchased = getattr(user.usage, "purchased_tokens_balance", 0)
                user.usage.purchased_tokens_balance = max(0, current_purchased - excess)

            user.usage.total_tokens_consumed += estimated_tokens
            user.usage.daily_request_count += 1
            user.total_requests = getattr(user, "total_requests", 0) + 1
            user.last_active_at = now
            if getattr(user, "churn_status", "active") == "at_risk":
                user.churn_status = "active"
            new_pct = (user.usage.tokens_consumed_today / max(1, tier_cfg.daily_token_limit))

            # Trigger warning event if 80% threshold crossed
            if prev_pct < 0.8 <= new_pct:
                try:
                    from .webhooks import webhook_manager
                    webhook_manager.emit_event("quota.warning", user.user_id, {
                        "consumed": user.usage.tokens_consumed_today,
                        "limit": tier_cfg.daily_token_limit,
                        "percentage": round(new_pct * 100, 1)
                    })
                except Exception:
                    pass

            if is_verification:
                user.usage.verifications_run += 1
            if is_swarm:
                user.usage.swarm_sessions_count += 1

            self._save_storage()
            return True

    def charge_tokens(
        self,
        user_id: str,
        token_count: int,
        description: str = "Token consumption",
        is_verification: bool = False,
        is_swarm: bool = False
    ) -> Dict[str, Any]:
        """
        Deduct token usage from user quota (daily allowance or purchased balance) and return transaction details.
        Raises QuotaExceededError if user does not have sufficient tokens.
        """
        self.check_and_record_quota(
            user_id=user_id,
            estimated_tokens=token_count,
            is_verification=is_verification,
            is_swarm=is_swarm
        )
        user = self.get_user(user_id) or self.get_user_by_api_key(user_id)
        tier_cfg = get_tier_config(user.tier if user else CloudTier.FREE)
        remaining_daily = max(0, tier_cfg.daily_token_limit - (user.usage.tokens_consumed_today if user else 0))
        purchased_balance = getattr(user.usage, "purchased_tokens_balance", 0) if user else 0
        return {
            "success": True,
            "user_id": user.user_id if user else user_id,
            "tokens_charged": token_count,
            "description": description,
            "remaining_daily_tokens": remaining_daily,
            "purchased_tokens_balance": purchased_balance,
            "total_available_tokens": remaining_daily + purchased_balance,
            "tier": user.tier.value if user else "free"
        }

    def verify_tier_access(
        self,
        user_id: str,
        feature: str,
        requested_depth: Optional[int] = None,
        requested_agents: Optional[int] = None
    ) -> bool:
        """
        Verify that user's subscription tier and active status grant access to requested feature/depth/agents.
        Raises TierUnauthorizedError or PaymentRequiredError if unauthorized.
        """
        user = self.get_user(user_id) or self.get_user_by_api_key(user_id)
        if user and user.status in ("canceled", "cancelled", "suspended", "past_due"):
            raise PaymentRequiredError(
                message=f"La cuenta se encuentra en estado '{user.status}'. Actualiza o reactiva tu suscripción.",
                user_id=user.user_id,
                reason=f"subscription_{user.status}",
            )
        tier = user.tier if user else CloudTier.FREE
        tier_cfg = get_tier_config(tier)

        if requested_depth is not None and requested_depth > tier_cfg.smt_z3_verification_depth:
            req_tier = "pro" if requested_depth == 2 else "ultra"
            raise TierUnauthorizedError(
                required_tier=req_tier,
                current_tier=tier.value,
                feature=f"Verificación SMT Nivel {requested_depth} (Plan actual permite Nivel {tier_cfg.smt_z3_verification_depth})"
            )

        if requested_agents is not None:
            if not tier_cfg.swarm_multi_agent and requested_agents > 1:
                raise TierUnauthorizedError(
                    required_tier="pro",
                    current_tier=tier.value,
                    feature="Enjambre Multi-Agente (Swarm no disponible en plan gratuito)"
                )
            if requested_agents > tier_cfg.max_swarm_agents:
                req_tier = "ultra" if requested_agents <= 20 else "enterprise"
                raise TierUnauthorizedError(
                    required_tier=req_tier,
                    current_tier=tier.value,
                    feature=f"Enjambre de {requested_agents} agentes (Plan actual limitado a {tier_cfg.max_swarm_agents})"
                )

        if feature == "paper_compiler" and tier == CloudTier.FREE:
            raise TierUnauthorizedError(
                required_tier="pro",
                current_tier=tier.value,
                feature="Compilación de técnicas SOTA Paper (Solo lectura en plan gratuito)"
            )

        return True


    def get_invoice_receipt(self, user_id: str, invoice_id: str) -> Optional[str]:
        """Generate official ASCII receipt for specified invoice."""
        user = self.get_user(user_id) or self.get_user_by_api_key(user_id)
        if not user:
            return None
        for inv in user.invoices:
            if inv.invoice_id == invoice_id:
                return inv.to_text_receipt()
        return None


    def get_user_status_summary(self, user_id: str) -> Dict[str, Any]:
        """Get comprehensive usage, tier, purchased balance, and remaining quota metrics for user."""
        user = self.get_user(user_id)
        if not user:
            user = self.get_user_by_api_key(user_id)
        if not user and not is_production_mode():
            user = self.get_user("usr_default_demo")
            if not user and os.environ.get("TRUTHGPT_DISABLE_DEMO_SEEDS") != "1":
                self._ensure_demo_users()
                user = self.get_user("usr_default_demo")
        if not user:
            user = UserSubscription(
                user_id=user_id or "usr_anonymous",
                email="",
                name="Guest User",
                tier=CloudTier.FREE,
                api_keys=[],
            )

        tier_cfg = get_tier_config(user.tier)
        remaining_daily = max(0, tier_cfg.daily_token_limit - user.usage.tokens_consumed_today)
        purchased_balance = getattr(user.usage, "purchased_tokens_balance", 0)
        total_available = remaining_daily + purchased_balance
        pct_used = min(100.0, (user.usage.tokens_consumed_today / max(1, tier_cfg.daily_token_limit)) * 100)

        return {
            "user_id": user.user_id,
            "email": user.email,
            "name": user.name,
            "tier": user.tier.value,
            "tier_name": tier_cfg.name,
            "tier_badge": tier_cfg.badge,
            "billing_cycle": user.billing_cycle,
            "status": user.status,
            "cancel_at_period_end": bool(getattr(user, "cancel_at_period_end", False)),
            "next_billing_date": getattr(user, "next_billing_date", ""),
            "balance_usd": round(float(getattr(user, "balance_usd", 0.0)), 2),
            "total_billed_usd": round(float(getattr(user, "total_billed_usd", 0.0)), 2),
            "has_stripe_customer": bool(getattr(user, "stripe_customer_id", None)),
            "has_active_stripe_subscription": bool(getattr(user, "stripe_subscription_id", None)),
            "api_keys": user.api_keys,
            "metrics": {
                "tokens_consumed_today": user.usage.tokens_consumed_today,
                "daily_token_limit": tier_cfg.daily_token_limit,
                "remaining_tokens": remaining_daily,
                "remaining_daily_tokens": remaining_daily,
                "purchased_tokens_balance": purchased_balance,
                "total_available_tokens": total_available,
                "percent_quota_used": round(pct_used, 1),
                "total_tokens_all_time": user.usage.total_tokens_consumed,
                "total_purchased_tokens": getattr(user.usage, "total_purchased_tokens", 0),
                "verifications_completed": user.usage.verifications_run,
                "swarm_runs": user.usage.swarm_sessions_count,
                "requests_today": user.usage.daily_request_count
            },
            "features": {
                "context_window": tier_cfg.context_window_tokens,
                "max_swarm_agents": tier_cfg.max_swarm_agents,
                "smt_verification_depth": tier_cfg.smt_z3_verification_depth,
                "proof_certificates": tier_cfg.proof_certificate_generation,
                "latency_tier": tier_cfg.latency_tier,
                "models": tier_cfg.available_models
            },
            "recent_invoices": [asdict(inv) for inv in user.invoices[:5]],
            "invoices": [asdict(inv) for inv in user.invoices]
        }


    def get_usage_analytics(self, user_id: str) -> Dict[str, Any]:
        """
        Generate detailed telemetry analytics and cost breakdown for user.
        """
        summary = self.get_user_status_summary(user_id)
        m = summary["metrics"]

        # Breakdown estimations
        prompt_tokens = int(m["total_tokens_all_time"] * 0.4)
        completion_tokens = int(m["total_tokens_all_time"] * 0.6)

        return {
            "user_id": user_id,
            "tier": summary["tier"],
            "tier_name": summary["tier_name"],
            "period": "current_billing_cycle",
            "tokens": {
                "total": m["total_tokens_all_time"],
                "today": m["tokens_consumed_today"],
                "remaining_today": m["remaining_tokens"],
                "estimated_prompt_tokens": prompt_tokens,
                "estimated_completion_tokens": completion_tokens,
                "daily_limit": m["daily_token_limit"]
            },
            "operations": {
                "formal_verifications": m["verifications_completed"],
                "swarm_sessions": m["swarm_runs"],
                "daily_requests": m["requests_today"]
            },
            "efficiency": {
                "quota_utilization_pct": m["percent_quota_used"],
                "cache_hit_savings_estimated_usd": round(m["verifications_completed"] * 0.002, 4)
            },
            "active_api_keys_count": len(summary["api_keys"]),
            "invoices_count": len(summary["invoices"])
        }

    def record_activity(self, user_id: str, tokens: int = 0, operation: str = "api_request") -> None:
        """Record real-time user activity, update last_active_at timestamp and reset at-risk churn status."""
        with self._lock:
            user = self.get_user(user_id) or self.get_user_by_api_key(user_id)
            if not user:
                return
            now = time.time()
            user.last_active_at = now
            user.total_requests = getattr(user, "total_requests", 0) + 1
            if getattr(user, "churn_status", "active") == "at_risk":
                user.churn_status = "active"
            if tokens > 0:
                user.usage.total_tokens_consumed += tokens
            self._save_storage()
        try:
            from ..telemetry import cloud_telemetry
            cloud_telemetry.record_audit_event("user_activity", user.user_id, {"operation": operation, "tokens": tokens})
        except Exception:
            pass

    def cancel_subscription(
        self,
        user_id: str,
        reason: str = "Usuario canceló suscripción",
        feedback: Optional[str] = None,
        cancel_remote: bool = True,
        at_period_end: bool = False,
    ) -> Dict[str, Any]:
        """
        Record subscription cancellation / churn event for a user and cancel any linked Stripe subscription.
        Updates user status to 'canceled', records churn reason and date, and emits webhook.
        """
        user = self.get_user(user_id) or self.get_user_by_api_key(user_id)
        if not user:
            raise AuthenticationError(f"Usuario {user_id} no encontrado.")

        remote_cancel_info: Optional[Dict[str, Any]] = None
        if cancel_remote and getattr(user, "stripe_subscription_id", None):
            try:
                remote_cancel_info = PaymentGatewayService.cancel_stripe_subscription(
                    user.stripe_subscription_id,
                    at_period_end=at_period_end,
                )
            except Exception as exc:
                logger.warning(f"Remote Stripe subscription cancellation note for {user.user_id}: {exc}")

        with self._lock:
            now_iso = datetime.now(timezone.utc).isoformat()
            if at_period_end:
                user.cancel_at_period_end = True
            else:
                user.status = "canceled"
                user.churn_status = "churned"
                user.cancel_at_period_end = False
                user.stripe_subscription_id = None
            user.churn_date = now_iso
            user.churn_reason = reason
            user.churn_feedback = feedback
            self._save_storage()

        try:
            from ..telemetry import cloud_telemetry
            cloud_telemetry.record_audit_event("subscription_canceled", user.user_id, {"reason": reason, "churn_date": now_iso, "at_period_end": at_period_end})
            from .webhooks import webhook_manager
            webhook_manager.emit_event("subscription.canceled", user.user_id, {"tier": user.tier.value, "reason": reason, "churn_date": now_iso, "at_period_end": at_period_end})
        except Exception:
            pass

        return {
            "success": True,
            "message": f"Suscripción del usuario {user.name} ({user.email}) {'programada para cancelar al final del período' if at_period_end else 'cancelada'}.",
            "user_id": user.user_id,
            "status": user.status,
            "churn_status": user.churn_status,
            "cancel_at_period_end": user.cancel_at_period_end,
            "churn_date": now_iso,
            "churn_reason": reason,
            "remote_stripe": remote_cancel_info,
        }

    def reactivate_subscription(
        self,
        user_id: str,
        target_tier: Optional[Union[str, CloudTier]] = None
    ) -> Dict[str, Any]:
        """
        Reactivate a canceled or churned user, clearing churn flags and restoring active status.
        """
        user = self.get_user(user_id) or self.get_user_by_api_key(user_id)
        if not user:
            raise AuthenticationError(f"Usuario {user_id} no encontrado.")

        with self._lock:
            user.status = "active"
            user.churn_status = "active"
            user.churn_date = None
            user.churn_reason = None
            user.churn_feedback = None
            user.last_active_at = time.time()
            if target_tier is not None:
                if isinstance(target_tier, str):
                    target_tier = CloudTier(target_tier.lower())
                user.tier = target_tier
            self._save_storage()

        try:
            from ..telemetry import cloud_telemetry
            cloud_telemetry.record_audit_event("subscription_reactivated", user.user_id, {"tier": user.tier.value})
            from .webhooks import webhook_manager
            webhook_manager.emit_event("subscription.reactivated", user.user_id, {"tier": user.tier.value})
        except Exception:
            pass

        return {
            "success": True,
            "message": f"¡Suscripción reactivada exitosamente para {user.name}!",
            "user_id": user.user_id,
            "status": "active",
            "churn_status": "active",
            "tier": user.tier.value
        }

    def get_churn_and_usage_dashboard(self) -> Dict[str, Any]:
        """
        Comprehensive executive analytics for who is using the platform and who stopped using it.
        Computes MRR, ARR, DAU, WAU, MAU, Churn Rate, At-Risk users, and recent transaction log.
        """
        return compute_churn_and_usage_dashboard(
            users=self._users,
            lock=self._lock,
            gateway_status=PaymentGatewayService.get_gateway_status(),
        )

    @classmethod
    def create_isolated(cls, seed_demo_users: bool = True) -> "SubscriptionManager":
        """Factory method to instantiate a fully isolated in-memory SubscriptionManager instance."""
        mgr = cls(storage_path=":memory:")
        if not seed_demo_users:
            mgr._users.clear()
            mgr._api_key_to_user.clear()
        return mgr

    def export_backup(self, backup_dir: Optional[str] = None) -> str:
        """Create a timestamped backup snapshot of current subscription database."""
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        if backup_dir is None:
            if self.storage_path and self.storage_path != ":memory:":
                base_dir = os.path.dirname(os.path.abspath(self.storage_path))
            else:
                base_dir = tempfile.gettempdir()
            backup_dir = os.path.join(base_dir, "backups")
        os.makedirs(backup_dir, exist_ok=True)
        backup_file = os.path.join(backup_dir, f"subscriptions_backup_{timestamp}.json")
        raw_data = {uid: user.to_dict() for uid, user in self._users.items()}
        import json
        with open(backup_file, "w", encoding="utf-8") as f:
            json.dump(raw_data, f, indent=2, ensure_ascii=False)
        logger.info(f"Exported subscriptions backup to {backup_file}")
        return backup_file

    def restore_backup(self, backup_path: str) -> bool:
        """Restore subscription records from a backup file."""
        import json
        if not os.path.exists(backup_path):
            raise FileNotFoundError(f"Backup file not found: {backup_path}")
        with open(backup_path, "r", encoding="utf-8") as f:
            raw_data = json.load(f)
        if not isinstance(raw_data, dict):
            raise ValueError("Invalid backup format: expected JSON object")
        self._users.clear()
        self._api_key_to_user.clear()
        for uid, udata in raw_data.items():
            usage_dict = udata.get("usage", {})
            usage = UsageRecord(**_filter_dataclass_kwargs(UsageRecord, usage_dict)) if usage_dict else UsageRecord()
            invoices = [Invoice(**_filter_dataclass_kwargs(Invoice, inv)) for inv in udata.get("invoices", [])]
            tier_val = CloudTier(udata.get("tier", "free"))
            api_details = [
                ApiKeyInfo(**_filter_dataclass_kwargs(ApiKeyInfo, d))
                for d in udata.get("api_key_details", udata.get("api_keys_detail", []))
            ]
            user = UserSubscription(
                user_id=udata["user_id"],
                email=udata.get("email", ""),
                name=udata.get("name", "TruthGPT User"),
                tier=tier_val,
                billing_cycle=udata.get("billing_cycle", "monthly"),
                status=udata.get("status", "active"),
                api_keys=udata.get("api_keys", []),
                subscription_start_date=udata.get("subscription_start_date", ""),
                next_billing_date=udata.get("next_billing_date", ""),
                usage=usage,
                invoices=invoices,
                api_key_details=api_details,
                custom_limits=udata.get("custom_limits"),
                payment_method=udata.get("payment_method", "stripe_card"),
                payment_details=udata.get("payment_details"),
                balance_usd=float(udata.get("balance_usd", 0.0)),
                total_billed_usd=float(udata.get("total_billed_usd", 0.0)),
                auto_charge_enabled=bool(udata.get("auto_charge_enabled", True)),
                billing_rate_per_1k_tokens_usd=float(udata.get("billing_rate_per_1k_tokens_usd", 0.002)),
                billing_rate_per_verification_usd=float(udata.get("billing_rate_per_verification_usd", 0.01)),
                billing_rate_per_swarm_agent_usd=float(udata.get("billing_rate_per_swarm_agent_usd", 0.02)),
                last_active_at=float(udata.get("last_active_at")) if udata.get("last_active_at") is not None else getattr(usage, "last_reset_timestamp", time.time()),
                created_at=udata.get("created_at", udata.get("subscription_start_date", datetime.now(timezone.utc).isoformat())),
                churn_date=udata.get("churn_date"),
                churn_reason=udata.get("churn_reason"),
                churn_feedback=udata.get("churn_feedback"),
                churn_status=udata.get("churn_status", "churned" if udata.get("status") in ["canceled", "cancelled"] else "active"),
                total_requests=int(udata.get("total_requests", getattr(usage, "daily_request_count", 0))),
                stripe_customer_id=udata.get("stripe_customer_id", (udata.get("payment_details") or {}).get("stripe_customer_id")),
                stripe_subscription_id=udata.get("stripe_subscription_id"),
                cancel_at_period_end=bool(udata.get("cancel_at_period_end", False)),
            )
            self._users[uid] = user
            for key in user.api_keys:
                self._api_key_to_user[key] = uid
                self._api_key_to_user[hash_api_key(key)] = uid
        self._save_storage()
        return True

    def compact_database(self) -> Dict[str, Any]:
        """Compact database by cleaning inactive keys and checking record consistency."""
        pruned_keys = 0
        for uid, user in self._users.items():
            if user.api_key_details:
                active_details = [k for k in user.api_key_details if getattr(k, "is_active", True)]
                pruned_keys += len(user.api_key_details) - len(active_details)
                user.api_key_details = active_details
        self._save_storage()
        return {
            "success": True,
            "total_users": len(self._users),
            "pruned_inactive_keys": pruned_keys,
            "storage_path": self.storage_path
        }

    def validate_database_integrity(self) -> Dict[str, Any]:
        """Audit database integrity: check orphaned keys, invalid tiers, and negative token balances."""
        issues = []
        for uid, user in self._users.items():
            if not isinstance(user.tier, CloudTier):
                issues.append(f"User {uid} has invalid tier type: {type(user.tier)}")
            for k in user.api_keys:
                if self._api_key_to_user.get(k) != uid:
                    issues.append(f"Key {k[:12]}... mapping mismatch for user {uid}")
            if user.usage.tokens_consumed_today < 0:
                issues.append(f"User {uid} has negative consumed tokens")
        return {
            "valid": len(issues) == 0,
            "total_users": len(self._users),
            "issues_count": len(issues),
            "issues": issues,
            "storage_path": self.storage_path
        }


# Global singleton instance
subscription_manager = SubscriptionManager()

__all__ = [
    "UsageRecord",
    "Invoice",
    "ApiKeyInfo",
    "WebhookSubscription",
    "UserSubscription",
    "SubscriptionManager",
    "subscription_manager",
    "DEMO_SEED_USER_IDS",
    "DEMO_SEED_API_KEYS",
    "mask_api_key",
    "hash_api_key",
    "TOKEN_PACK_CATALOG",
]
