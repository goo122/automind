"""Top-level API router aggregator."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.after_sales import router as after_sales_router
from app.api.v1.agent import router as agent_router
from app.api.v1.analytics import router as analytics_router
from app.api.v1.audit import router as audit_router
from app.api.v1.auth import router as auth_router
from app.api.v1.delivery import router as delivery_router
from app.api.v1.enterprise import router as enterprise_router
from app.api.v1.health import router as health_router
from app.api.v1.inbox import router as inbox_router
from app.api.v1.knowledge import router as knowledge_router
from app.api.v1.models import router as models_router
from app.api.v1.platform import router as platform_router
from app.api.v1.projects import router as projects_router
from app.api.v1.qa import router as qa_router
from app.api.v1.tenants import router as tenants_router
from app.api.v1.vehicles import router as vehicles_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(inbox_router)
api_router.include_router(auth_router)
api_router.include_router(platform_router)
api_router.include_router(tenants_router)
api_router.include_router(projects_router)
api_router.include_router(models_router)
api_router.include_router(knowledge_router)
api_router.include_router(qa_router)
api_router.include_router(analytics_router)
api_router.include_router(vehicles_router)
api_router.include_router(agent_router)
api_router.include_router(after_sales_router)
api_router.include_router(delivery_router)
api_router.include_router(enterprise_router)
api_router.include_router(audit_router)
