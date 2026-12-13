from fastapi import APIRouter

from app.api.routes import (
    chat,
    health,
    metrics,
    portal_admin,
    portal_audit,
    portal_auth,
    portal_billing,
    portal_governance,
    portal_keys,
    portal_members,
    portal_playground,
    portal_routing,
    portal_service_accounts,
    portal_usage,
    portal_webhooks,
    stripe_webhooks,
    usage,
)

api_router = APIRouter()
api_router.include_router(chat.router)
api_router.include_router(health.router)
api_router.include_router(usage.router)
api_router.include_router(portal_auth.router)
api_router.include_router(portal_governance.router)
api_router.include_router(portal_admin.router)
api_router.include_router(portal_audit.router)
api_router.include_router(portal_members.router)
api_router.include_router(portal_playground.router)
api_router.include_router(portal_keys.router)
api_router.include_router(portal_usage.router)
api_router.include_router(portal_billing.router)
api_router.include_router(portal_routing.router)
api_router.include_router(portal_service_accounts.router)
api_router.include_router(portal_webhooks.router)
api_router.include_router(stripe_webhooks.router)
api_router.include_router(metrics.router)
