"""
Production billing, Stripe integration, security guards, public checkout,
webhook idempotency, and CLI/server readiness tests for TruthGPT Cloud.
"""

import copy
import hashlib
import hmac
import io
import json
import os
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from truthgpt_cloud.core import env as cloud_env  # noqa: E402
from truthgpt_cloud.core.tiers import CloudTier, get_tier_config  # noqa: E402
from truthgpt_cloud.billing.gateways import PaymentGatewayService  # noqa: E402
from truthgpt_cloud.billing.subscription import subscription_manager  # noqa: E402
from truthgpt_cloud.billing.token_packs import validate_token_pack_id  # noqa: E402
from truthgpt_cloud_server import app, print_billing_readiness  # noqa: E402


client = TestClient(app)


@pytest.fixture(autouse=True)
def _restore_shared_cloud_state(monkeypatch):
    """Snapshot and restore shared singleton subscription & gateway state across tests."""
    with subscription_manager._lock:
        users_snapshot = copy.deepcopy(subscription_manager._users)
        key_map_snapshot = copy.deepcopy(subscription_manager._api_key_to_user)
        events_snapshot = copy.deepcopy(subscription_manager._processed_stripe_events)

    orig_stripe = (
        PaymentGatewayService.STRIPE_SECRET_KEY,
        PaymentGatewayService.STRIPE_PUBLISHABLE_KEY,
        PaymentGatewayService.STRIPE_WEBHOOK_SECRET,
    )
    tracked_env_keys = (
        "TRUTHGPT_ENV",
        "TRUTHGPT_ADMIN_TOKEN",
        "TRUTHGPT_JWT_SECRET",
        "TRUTHGPT_BASE_URL",
        "TRUTHGPT_SUCCESS_URL",
        "TRUTHGPT_CANCEL_URL",
        "TRUTHGPT_ALLOW_FREE_PROMOS",
        "STRIPE_SECRET_KEY",
        "STRIPE_PUBLISHABLE_KEY",
        "STRIPE_WEBHOOK_SECRET",
    )
    for key in tracked_env_keys:
        if key in os.environ:
            monkeypatch.setenv(key, os.environ[key])
        else:
            monkeypatch.delenv(key, raising=False)

    yield

    PaymentGatewayService.STRIPE_SECRET_KEY = orig_stripe[0]
    PaymentGatewayService.STRIPE_PUBLISHABLE_KEY = orig_stripe[1]
    PaymentGatewayService.STRIPE_WEBHOOK_SECRET = orig_stripe[2]
    with subscription_manager._lock:
        subscription_manager._users = users_snapshot
        subscription_manager._api_key_to_user = key_map_snapshot
        subscription_manager._processed_stripe_events = events_snapshot
        subscription_manager._save_storage()


def _sign_stripe_payload(payload_bytes: bytes, secret: str, ts: int | None = None) -> str:
    timestamp = ts if ts is not None else int(time.time())
    signed_payload = f"{timestamp}.{payload_bytes.decode('utf-8')}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


class _MockHTTPResponse:
    def __init__(self, body: Dict[str, Any], status: int = 200):
        self._raw = json.dumps(body).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _configure_prod_env(monkeypatch, tmp_path: Path, stripe_key: str = "sk_live_test_1234567890"):
    monkeypatch.setattr(cloud_env, "_CLOUD_DIR", tmp_path)
    monkeypatch.setattr(cloud_env, "get_cloud_env_path", lambda: tmp_path / ".env")
    monkeypatch.setattr(PaymentGatewayService, "STRIPE_SECRET_KEY", None)
    monkeypatch.setattr(PaymentGatewayService, "STRIPE_PUBLISHABLE_KEY", None)
    monkeypatch.setattr(PaymentGatewayService, "STRIPE_WEBHOOK_SECRET", None)
    monkeypatch.setenv("TRUTHGPT_ENV", "production")
    monkeypatch.setenv("TRUTHGPT_ADMIN_TOKEN", "adm_prod_token_9876543210")
    monkeypatch.setenv("TRUTHGPT_JWT_SECRET", "jwt_prod_secret_at_least_32_characters_long")
    monkeypatch.setenv("STRIPE_SECRET_KEY", stripe_key)
    monkeypatch.setenv("STRIPE_PUBLISHABLE_KEY", "pk_live_test_1234567890")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_prod_secret_123456")
    monkeypatch.setenv("TRUTHGPT_BASE_URL", "https://cloud.truthgpt.test")
    monkeypatch.setenv("TRUTHGPT_ALLOW_FREE_PROMOS", "0")


def test_public_pages_and_dashboard_stripe_modal(monkeypatch, tmp_path):
    _configure_prod_env(monkeypatch, tmp_path)

    for path, marker in [
        ("/pricing", "register-checkout"),
        ("/checkout/success", "verify-session"),
        ("/checkout/cancel", "/pricing"),
        ("/portal", "portal-session"),
        ("/dashboard", "openStripeConfigModal"),
    ]:
        res = client.get(path)
        assert res.status_code == 200, f"{path} returned {res.status_code}"
        assert marker in res.text

    pub_cfg = client.get("/api/v1/cloud/billing/public-config")
    assert pub_cfg.status_code == 200
    data = pub_cfg.json()
    assert data["charges_real_money"] is True
    assert data["stripe_publishable_key"] == "pk_live_test_1234567890"
    assert "tiers" in data
    assert "token_packs" in data
    assert "sk_live_" not in pub_cfg.text


def test_production_security_guards_and_admin_auth(monkeypatch, tmp_path):
    _configure_prod_env(monkeypatch, tmp_path)

    # Admin-protected routes must reject missing/invalid X-Admin-Token
    assert client.get("/api/v1/cloud/dashboard/overview").status_code == 401
    assert client.get("/api/v1/cloud/billing/readiness").status_code == 401
    assert client.post("/api/v1/cloud/billing/admin/purge-demo").status_code == 401
    assert (
        client.post(
            "/api/v1/cloud/billing/charge-direct",
            json={"user_id": "usr_nonexistent", "amount_usd": 10.0},
        ).status_code
        == 401
    )

    admin_headers = {"X-Admin-Token": "adm_prod_token_9876543210"}
    readiness_res = client.get("/api/v1/cloud/billing/readiness", headers=admin_headers)
    assert readiness_res.status_code == 200
    assert readiness_res.json()["ready_for_live_charges"] is True

    # Non-admin signup with initial_tier=enterprise is forced to FREE in production
    signup_res = client.post(
        "/api/v1/cloud/auth/signup",
        json={"email": "attacker@example.com", "name": "Attacker", "initial_tier": "enterprise"},
    )
    assert signup_res.status_code == 200
    signup_data = signup_res.json()
    assert signup_data["tier"] == "free"
    user_id = signup_data["user_id"]
    api_key = signup_data["api_key"]

    # Unverified checkout/complete blocked in production
    comp_res = client.post(
        "/api/v1/cloud/billing/checkout/complete",
        json={"user_id": user_id, "tier_id": "enterprise", "amount_usd": 199.0},
    )
    assert comp_res.status_code == 402

    # Demo API key must be rejected in production and missing auth cannot fall back to usr_default_demo
    assert client.get("/api/v1/cloud/subscription/me").status_code == 401
    assert (
        client.get("/api/v1/cloud/subscription/me", headers={"X-API-Key": "tgpt_default_demo_key_000"}).status_code
        == 401
    )

    # /api/v1/auth/token requires valid API key in production and binds JWT tier to persisted tier
    assert client.post("/api/v1/auth/token", json={"user_id": user_id, "tier": "enterprise"}).status_code == 401
    tok_res = client.post(
        "/api/v1/auth/token",
        json={"user_id": user_id, "tier": "enterprise"},
        headers={"X-API-Key": api_key},
    )
    assert tok_res.status_code == 200
    assert tok_res.json()["tier"] == "free"

    # IDOR check: user A cannot read user B's subscription
    other = subscription_manager.register_user(email="victim@example.com", name="Victim", tier=CloudTier.FREE)
    idor_res = client.get(
        f"/api/v1/cloud/subscription/me?user_id={other.user_id}",
        headers={"X-API-Key": api_key},
    )
    assert idor_res.status_code == 403


def test_authoritative_pricing_and_promo_blocking_in_production(monkeypatch, tmp_path):
    _configure_prod_env(monkeypatch, tmp_path)
    captured_requests: List[Dict[str, Any]] = []

    def fake_urlopen(req, timeout=25):
        body = req.data.decode("utf-8") if req.data else ""
        params = urllib.parse.parse_qs(body)
        captured_requests.append(
            {
                "url": req.full_url,
                "method": req.get_method(),
                "headers": dict(req.header_items()),
                "params": params,
            }
        )
        return _MockHTTPResponse(
            {
                "id": "cs_live_mock_001",
                "url": "https://checkout.stripe.com/c/pay/cs_live_mock_001",
                "payment_status": "unpaid",
            }
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    # Attempting to tamper client-side amount_usd=0.01 for Pro monthly must charge authoritative tier price
    pro_monthly = get_tier_config(CloudTier.PRO).price_monthly_usd
    expected_cents = int(round(pro_monthly * 100))

    res = client.post(
        "/api/v1/cloud/auth/register-checkout",
        json={
            "email": "realbuyer@example.com",
            "name": "Real Buyer",
            "tier_id": "pro",
            "billing_cycle": "monthly",
            "amount_usd": 0.01,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["amount_usd"] == pytest.approx(pro_monthly)
    assert body["checkout_url"] == "https://checkout.stripe.com/c/pay/cs_live_mock_001"
    assert len(captured_requests) == 1
    assert captured_requests[0]["params"]["line_items[0][price_data][unit_amount]"] == [str(expected_cents)]
    assert captured_requests[0]["headers"].get("Authorization") == "Bearer sk_live_test_1234567890"

    # 100% sandbox promo code must NOT discount to $0 or grant free_signup in production
    promo_block = client.post(
        "/api/v1/cloud/auth/register-checkout",
        json={
            "email": "freeload@example.com",
            "name": "Freeload",
            "tier_id": "pro",
            "promo_code": "FREE100",
        },
    )
    assert promo_block.status_code == 200
    promo_data = promo_block.json()
    assert not promo_data.get("free_signup")
    assert promo_data["amount_usd"] == pytest.approx(pro_monthly)


def test_end_to_end_checkout_verify_and_idempotent_webhooks(monkeypatch, tmp_path):
    _configure_prod_env(monkeypatch, tmp_path, stripe_key="sk_test_mock_e2e_12345")
    wh_secret = "whsec_prod_secret_123456"
    pro_monthly = get_tier_config(CloudTier.PRO).price_monthly_usd
    amount_cents = int(round(pro_monthly * 100))

    user = subscription_manager.register_user(email="e2e@example.com", name="E2E Client", tier=CloudTier.FREE)
    session_id = "cs_test_e2e_999"

    def fake_urlopen(req, timeout=25):
        if f"/v1/checkout/sessions/{session_id}" in req.full_url:
            return _MockHTTPResponse(
                {
                    "id": session_id,
                    "object": "checkout.session",
                    "mode": "subscription",
                    "payment_status": "paid",
                    "amount_total": amount_cents,
                    "customer": "cus_e2e_999",
                    "subscription": "sub_e2e_999",
                    "payment_intent": "pi_e2e_999",
                    "customer_email": user.email,
                    "metadata": {
                        "user_id": user.user_id,
                        "tier_id": "pro",
                        "billing_cycle": "monthly",
                        "purchase_type": "subscription",
                    },
                }
            )
        raise AssertionError(f"Unexpected Stripe URL: {req.full_url}")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    # 1. User returns to /checkout/success and calls verify-session
    verify_res = client.get(f"/api/v1/cloud/billing/checkout/verify-session?session_id={session_id}")
    assert verify_res.status_code == 200
    v_data = verify_res.json()
    assert v_data["verified"] is True
    assert v_data["tier"] == "pro"
    assert v_data["api_key"] == user.api_keys[0]

    refreshed = subscription_manager.get_user(user.user_id)
    assert refreshed is not None
    assert refreshed.tier == CloudTier.PRO
    assert refreshed.stripe_customer_id == "cus_e2e_999"
    assert refreshed.stripe_subscription_id == "sub_e2e_999"
    assert len(refreshed.invoices) == 1

    # 2. Invalid webhook signature must be rejected (400)
    bad_wh = client.post(
        "/api/v1/cloud/billing/webhook/stripe",
        content=b"{}",
        headers={"Stripe-Signature": "t=12345,v1=deadbeef"},
    )
    assert bad_wh.status_code == 400

    # 3. Signed checkout.session.completed must be idempotent (still 1 invoice)
    evt_checkout = {
        "id": "evt_checkout_001",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": session_id,
                "payment_status": "paid",
                "amount_total": amount_cents,
                "customer": "cus_e2e_999",
                "subscription": "sub_e2e_999",
                "payment_intent": "pi_e2e_999",
                "metadata": {"user_id": user.user_id, "tier_id": "pro", "billing_cycle": "monthly"},
            }
        },
    }
    raw_checkout = json.dumps(evt_checkout).encode("utf-8")
    wh1 = client.post(
        "/api/v1/cloud/billing/webhook/stripe",
        content=raw_checkout,
        headers={"Stripe-Signature": _sign_stripe_payload(raw_checkout, wh_secret)},
    )
    assert wh1.status_code == 200
    assert len(subscription_manager.get_user(user.user_id).invoices) == 1

    # 4. Signed invoice.payment_succeeded for initial subscription_create must NOT double-invoice
    evt_initial_inv = {
        "id": "evt_inv_initial_001",
        "type": "invoice.payment_succeeded",
        "data": {
            "object": {
                "id": "in_initial_001",
                "customer": "cus_e2e_999",
                "subscription": "sub_e2e_999",
                "payment_intent": "pi_e2e_999",
                "amount_paid": amount_cents,
                "billing_reason": "subscription_create",
            }
        },
    }
    raw_init_inv = json.dumps(evt_initial_inv).encode("utf-8")
    wh2 = client.post(
        "/api/v1/cloud/billing/webhook/stripe",
        content=raw_init_inv,
        headers={"Stripe-Signature": _sign_stripe_payload(raw_init_inv, wh_secret)},
    )
    assert wh2.status_code == 200
    assert len(subscription_manager.get_user(user.user_id).invoices) == 1

    # 5. Subsequent monthly renewal (subscription_cycle) creates invoice #2
    evt_cycle = {
        "id": "evt_inv_cycle_002",
        "type": "invoice.payment_succeeded",
        "data": {
            "object": {
                "id": "in_cycle_002",
                "customer": "cus_e2e_999",
                "subscription": "sub_e2e_999",
                "payment_intent": "pi_cycle_002",
                "amount_paid": amount_cents,
                "billing_reason": "subscription_cycle",
            }
        },
    }
    raw_cycle = json.dumps(evt_cycle).encode("utf-8")
    wh3 = client.post(
        "/api/v1/cloud/billing/webhook/stripe",
        content=raw_cycle,
        headers={"Stripe-Signature": _sign_stripe_payload(raw_cycle, wh_secret)},
    )
    assert wh3.status_code == 200
    assert len(subscription_manager.get_user(user.user_id).invoices) == 2

    # 6. Payment failed sets past_due and blocks API quota
    evt_fail = {
        "id": "evt_inv_fail_003",
        "type": "invoice.payment_failed",
        "data": {"object": {"customer": "cus_e2e_999"}},
    }
    raw_fail = json.dumps(evt_fail).encode("utf-8")
    wh4 = client.post(
        "/api/v1/cloud/billing/webhook/stripe",
        content=raw_fail,
        headers={"Stripe-Signature": _sign_stripe_payload(raw_fail, wh_secret)},
    )
    assert wh4.status_code == 200
    assert subscription_manager.get_user(user.user_id).status == "past_due"

    chat_res = client.post(
        "/api/v1/cloud/chat",
        json={"user_id": user.user_id, "prompt": "Hola"},
        headers={"X-API-Key": user.api_keys[0]},
    )
    assert chat_res.status_code == 402


def test_off_session_charge_refund_portal_token_pack_and_cancel(monkeypatch, tmp_path):
    _configure_prod_env(monkeypatch, tmp_path, stripe_key="sk_test_mock_ops_12345")
    admin_headers = {"X-Admin-Token": "adm_prod_token_9876543210"}

    user = subscription_manager.register_user(email="ops@example.com", name="Ops Client", tier=CloudTier.PRO)
    with subscription_manager._lock:
        user.stripe_customer_id = "cus_ops_001"
        user.stripe_subscription_id = "sub_ops_001"
        subscription_manager._save_storage()

    stripe_calls: List[str] = []

    def fake_urlopen(req, timeout=25):
        stripe_calls.append(f"{req.get_method()} {req.full_url}")
        if req.full_url.endswith("/v1/customers/cus_ops_001"):
            return _MockHTTPResponse(
                {
                    "id": "cus_ops_001",
                    "invoice_settings": {"default_payment_method": "pm_saved_card_123"},
                }
            )
        if "/payment_methods" in req.full_url:
            return _MockHTTPResponse({"data": [{"id": "pm_saved_card_123"}]})
        if req.full_url.endswith("/v1/payment_intents"):
            assert any(k.lower() == "idempotency-key" for k, _ in req.header_items())
            return _MockHTTPResponse({"id": "pi_offsession_123", "status": "succeeded", "latest_charge": "ch_123"})
        if req.full_url.endswith("/v1/refunds"):
            return _MockHTTPResponse({"id": "re_mock_123", "status": "succeeded", "amount": 1500})
        if req.full_url.endswith("/v1/billing_portal/sessions"):
            return _MockHTTPResponse({"id": "bps_mock_123", "url": "https://billing.stripe.com/session/bps_mock_123"})
        if "/v1/subscriptions/sub_ops_001" in req.full_url:
            return _MockHTTPResponse({"id": "sub_ops_001", "status": "canceled", "cancel_at_period_end": False})
        raise AssertionError(f"Unexpected Stripe URL: {req.full_url}")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    user_headers = {"X-API-Key": user.api_keys[0]}

    # 1. Admin off-session saved card charge
    charge_res = client.post(
        "/api/v1/cloud/billing/charge-direct",
        json={"user_id": user.user_id, "amount_usd": 15.0, "description": "Cargo extra"},
        headers=admin_headers,
    )
    assert charge_res.status_code == 200, charge_res.text
    assert charge_res.json()["invoice"]["transaction_id"] == "pi_offsession_123"

    # 2. User token pack purchase using saved card (supports topup_pack_ alias)
    pack_cfg = validate_token_pack_id("topup_pack_starter")
    pack_res = client.post(
        "/api/v1/cloud/billing/token-packs/purchase",
        json={"user_id": user.user_id, "pack_id": "topup_pack_starter"},
        headers=user_headers,
    )
    assert pack_res.status_code == 200
    assert pack_res.json()["new_purchased_balance"] >= pack_cfg["tokens"]

    # 3. User invoice listing & plain-text receipt download
    inv_res = client.get(f"/api/v1/cloud/billing/invoices?user_id={user.user_id}", headers=user_headers)
    assert inv_res.status_code == 200
    invoices = inv_res.json()["invoices"]
    assert len(invoices) >= 2
    rec_res = client.get(
        f"/api/v1/cloud/billing/invoices/{invoices[0]['invoice_id']}/receipt?user_id={user.user_id}",
        headers=user_headers,
    )
    assert rec_res.status_code == 200
    assert "TRUTHGPT CLOUD" in rec_res.text
    assert "pi_offsession_123" in rec_res.text

    # 4. Customer Portal session
    portal_res = client.post(
        "/api/v1/cloud/billing/portal-session",
        json={"user_id": user.user_id},
        headers=user_headers,
    )
    assert portal_res.status_code == 200
    assert portal_res.json()["portal_url"] == "https://billing.stripe.com/session/bps_mock_123"

    # 5. Refund via admin
    refund_res = client.post(
        "/api/v1/cloud/billing/refund",
        json={"transaction_id": "pi_offsession_123", "amount_usd": 15.0},
        headers=admin_headers,
    )
    assert refund_res.status_code == 200
    assert refund_res.json()["invoices_updated"] >= 1

    # 6. Subscription cancel cancels remote Stripe subscription
    cancel_res = client.post(
        "/api/v1/cloud/subscription/cancel",
        json={"user_id": user.user_id, "reason": "No longer needed"},
        headers=user_headers,
    )
    assert cancel_res.status_code == 200
    assert any("DELETE" in c and "/v1/subscriptions/sub_ops_001" in c for c in stripe_calls)
    assert subscription_manager.get_user(user.user_id).status == "canceled"


def test_env_persistence_purge_demo_and_readiness_checks(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("STRIPE_SECRET_KEY=\nTRUTHGPT_BASE_URL=http://localhost:8080\n", encoding="utf-8")
    _configure_prod_env(monkeypatch, tmp_path)

    cloud_env.persist_env_updates(
        {"STRIPE_SECRET_KEY": "sk_live_updated_key", "NEW_KEY": "hello_world"},
        env_path=env_file,
    )
    written = env_file.read_text(encoding="utf-8")
    assert "STRIPE_SECRET_KEY=sk_live_updated_key" in written
    assert "NEW_KEY=hello_world" in written

    # Keep a real customer while purging seeded demo accounts
    real_user = subscription_manager.register_user(email="keepme@example.com", name="Keep Me", tier=CloudTier.FREE)
    admin_headers = {"X-Admin-Token": "adm_prod_token_9876543210"}

    # Ensure config endpoint persists cleanly into mocked tmp env path
    cfg_res = client.post(
        "/api/v1/cloud/billing/config",
        json={
            "stripe_secret_key": "sk_live_from_api",
            "stripe_publishable_key": "pk_live_from_api",
            "stripe_webhook_secret": "whsec_from_api",
            "base_url": "https://api.truthgpt.test",
            "test_after_save": False,
        },
        headers=admin_headers,
    )
    assert cfg_res.status_code == 200
    assert "STRIPE_SECRET_KEY=sk_live_from_api" in env_file.read_text(encoding="utf-8")

    purge_res = client.post("/api/v1/cloud/billing/admin/purge-demo", headers=admin_headers)
    assert purge_res.status_code == 200
    assert purge_res.json()["removed_count"] >= 1
    assert subscription_manager.get_user(real_user.user_id) is not None
    assert subscription_manager.get_user("usr_default_demo") is None

    # Server check helper validates live readiness once demos purged and keys/HTTPS set
    assert print_billing_readiness(strict=True) is True