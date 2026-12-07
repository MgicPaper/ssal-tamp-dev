"""/api/public routes. Endpoint logic is implemented by a separate task."""

from fastapi import APIRouter

router = APIRouter(prefix="/api/public", tags=["public"])
