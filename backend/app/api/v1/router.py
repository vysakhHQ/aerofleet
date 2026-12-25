"""Top-level API v1 router."""

from fastapi import APIRouter

from app.api.v1 import alerts, auth, drones, health, telemetry, ws

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(drones.router)
api_router.include_router(telemetry.router)
api_router.include_router(alerts.router)
api_router.include_router(alerts.drone_alerts_router)
api_router.include_router(ws.router)
