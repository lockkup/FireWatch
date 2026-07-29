from fastapi import APIRouter

from app.api.endpoints.ai_inference import router as ai_inference_router
from app.api.endpoints.area_types import router as area_types_router
from app.api.endpoints.auth import router as auth_router
from app.api.endpoints.burn_permissions import router as burn_permissions_router
from app.api.endpoints.fire_alerts import router as fire_alerts_router
from app.api.endpoints.monitoring_areas import router as monitoring_areas_router
from app.api.endpoints.monitoring_zones import router as monitoring_zones_router
from app.api.endpoints.operations import router as operations_router
from app.api.endpoints.permanent_heat_sources import router as permanent_heat_sources_router

api_router = APIRouter()
api_router.include_router(auth_router)
api_router.include_router(area_types_router)
api_router.include_router(monitoring_areas_router)
api_router.include_router(monitoring_zones_router)
api_router.include_router(permanent_heat_sources_router)
api_router.include_router(burn_permissions_router)
api_router.include_router(fire_alerts_router)
api_router.include_router(operations_router)
api_router.include_router(ai_inference_router)
