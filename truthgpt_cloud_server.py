"""
🚀 TruthGPT Cloud - Production FastAPI Server Entrypoint
Refactored to modular architecture: imports and delegates to the canonical truthgpt_cloud.server subpackage.
Maintains 100% backward compatibility for all existing imports and test suites.
"""

import sys
from pathlib import Path

# Ensure paths
_current = Path(__file__).resolve().parent
if str(_current) not in sys.path:
    sys.path.insert(0, str(_current))

__test__ = False

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

# Canonical imports from truthgpt_cloud.server
from truthgpt_cloud.server import (
    app,
    create_app,
    resolve_user,
    require_tier,
    verify_api_key_or_token,
    billing_router,
    inference_router,
    verification_router,
    swarm_router,
    cache_router,
    papers_router,
    telemetry_router,
)
from truthgpt_cloud.server.models import (
    UserAuthRequest,
    UpgradeRequest,
    ChatCompletionRequest,
    BatchChatRequest,
    OpenAIChatMessage,
    OpenAIChatRequest,
    FormalVerifyRequest,
    BatchFormalVerifyRequest,
    ExportProofRequest,
    VerifyContractRequest,
    VerifyCertificateRequest,
    SwarmExecuteRequest,
    WebhookRegisterRequest,
    WebhookTestTriggerRequest,
    WebhookVerifyRequest,
    ApplyPaperRequest,
    IssueTokenRequest,
    RegisterAlertRuleRequest,
    TensorShapesVerifyRequest,
    NumericalStabilityVerifyRequest,
    AttentionInvariantsVerifyRequest,
    QuantizationSafetyVerifyRequest,
    OptimizerConvergenceVerifyRequest,
    MerkleExclusionRequest,
    SwarmDebateRequest,
    DifferentialPrivacyVerifyRequest,
    ExportSmt2Request,
    RawSmt2Request,
    ApplyPromoRequest,
    MatrixVerifyRequest,
    ODEVerifyRequest,
    LoopVerifyRequest,
    CodePurityVerifyRequest,
    SynthesizeTheoremRequest,
    SpectralNormVerifyRequest,
    LipschitzVerifyRequest,
    MOEVerifyRequest,
    ROPEVerifyRequest,
    FlashAttentionVerifyRequest,
    MicroscalingFP8VerifyRequest,
)

from truthgpt_cloud import (
    CloudTier,
    get_all_tiers,
    get_tier_config,
    subscription_manager,
    cloud_router,
    cloud_verifier,
    cloud_swarm,
    cloud_telemetry,
    proof_cache,
    token_bucket_limiter,
    get_all_papers,
    cloud_paper_compiler,
    webhook_manager,
    TruthGPTCloudClient,
    format_prometheus_metrics,
    create_session_jwt,
    verify_session_jwt,
    get_system_metrics,
    cloud_health_checker,
    cloud_secrets,
)


def print_billing_readiness(strict: bool = False) -> bool:
    """Print production billing readiness status and return whether live charges are ready."""
    from truthgpt_cloud.billing.subscription import DEMO_SEED_USER_IDS
    from truthgpt_cloud.core.env import get_billing_readiness_report, load_cloud_env

    load_cloud_env()
    demo_count = sum(1 for uid in getattr(subscription_manager, "_users", {}) if uid in DEMO_SEED_USER_IDS)
    report = get_billing_readiness_report(demo_accounts_count=demo_count)

    print("=" * 72)
    print(f">> [Billing Check] Entorno: {report['environment']} | Modo Stripe: {report['mode']}")
    print(f">> [URLs] Pricing: {report['urls']['pricing']}")
    print(f">> [URLs] Portal:  {report['urls']['portal']}")
    print(f">> [URLs] Admin:   {report['urls']['dashboard']}")
    print(f">> [URLs] Webhook: {report['urls']['stripe_webhook']}")
    print(
        f">> [Status] Test charges ready: {report['ready_for_test_charges']} | "
        f"Live charges ready: {report['ready_for_live_charges']}"
    )
    if report["blockers"]:
        print(">> [Blockers]")
        for blocker in report["blockers"]:
            print(f"   - [BLOCKED] {blocker}")
    if report["warnings"]:
        print(">> [Warnings]")
        for warning in report["warnings"]:
            print(f"   - [WARN] {warning}")
    print("=" * 72)
    if strict:
        return bool(report["ready_for_live_charges"])
    return bool(report["ready_for_live_charges"] or report["ready_for_test_charges"])


def start_server(host: str = "0.0.0.0", port: int = 8080):
    """Run TruthGPT Cloud FastAPI Server with Executive Dashboard and Payment Gateway."""
    import sys
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    print("=" * 72)
    print(f">> [TruthGPT Cloud] Server starting on http://localhost:{port}")
    print(f">> [Pricing]   Planes y Compra Publica: http://localhost:{port}/pricing")
    print(f">> [Portal]    Portal de Cliente:       http://localhost:{port}/portal")
    print(f">> [Dashboard] Panel Ejecutivo Admin:   http://localhost:{port}/dashboard")
    print(f">> [API Docs]  Swagger / OpenAPI:       http://localhost:{port}/docs")
    print("=" * 72)
    print_billing_readiness(strict=False)
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="TruthGPT Cloud Billing & Inference Server")
    parser.add_argument("--host", default="0.0.0.0", help="Host interface to bind")
    parser.add_argument("--port", type=int, default=8080, help="TCP port to listen on")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate Stripe and production billing readiness and exit",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Require live production readiness (sk_live_*, whsec_*, HTTPS, JWT, Admin Token) when used with --check",
    )
    cli_args = parser.parse_args()
    if cli_args.check:
        ready = print_billing_readiness(strict=cli_args.strict)
        sys.exit(0 if ready else 1)
    start_server(host=cli_args.host, port=cli_args.port)


__all__ = [
    "app",
    "create_app",
    "resolve_user",
    "require_tier",
    "verify_api_key_or_token",
    "start_server",
    "billing_router",
    "inference_router",
    "verification_router",
    "swarm_router",
    "cache_router",
    "papers_router",
    "telemetry_router",
    "UserAuthRequest",
    "UpgradeRequest",
    "ChatCompletionRequest",
    "BatchChatRequest",
    "OpenAIChatMessage",
    "OpenAIChatRequest",
    "FormalVerifyRequest",
    "BatchFormalVerifyRequest",
    "ExportProofRequest",
    "VerifyContractRequest",
    "VerifyCertificateRequest",
    "SwarmExecuteRequest",
    "WebhookRegisterRequest",
    "WebhookTestTriggerRequest",
    "WebhookVerifyRequest",
    "ApplyPaperRequest",
    "IssueTokenRequest",
    "RegisterAlertRuleRequest",
    "TensorShapesVerifyRequest",
    "NumericalStabilityVerifyRequest",
    "AttentionInvariantsVerifyRequest",
    "QuantizationSafetyVerifyRequest",
    "OptimizerConvergenceVerifyRequest",
    "MerkleExclusionRequest",
    "SwarmDebateRequest",
    "DifferentialPrivacyVerifyRequest",
    "ExportSmt2Request",
    "RawSmt2Request",
    "ApplyPromoRequest",
    "MatrixVerifyRequest",
    "ODEVerifyRequest",
    "LoopVerifyRequest",
    "CodePurityVerifyRequest",
    "SynthesizeTheoremRequest",
    "SpectralNormVerifyRequest",
    "LipschitzVerifyRequest",
    "MOEVerifyRequest",
    "ROPEVerifyRequest",
    "FlashAttentionVerifyRequest",
    "MicroscalingFP8VerifyRequest",
    "CloudTier",
    "get_all_tiers",
    "get_tier_config",
    "subscription_manager",
    "cloud_router",
    "cloud_verifier",
    "cloud_swarm",
    "cloud_telemetry",
    "proof_cache",
    "token_bucket_limiter",
    "get_all_papers",
    "cloud_paper_compiler",
    "webhook_manager",
    "TruthGPTCloudClient",
    "format_prometheus_metrics",
    "create_session_jwt",
    "verify_session_jwt",
    "get_system_metrics",
    "cloud_health_checker",
    "cloud_secrets",
]
