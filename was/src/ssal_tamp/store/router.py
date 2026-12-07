"""/api/store routes. Endpoint logic is implemented by a separate task."""

from fastapi import APIRouter

router = APIRouter(prefix="/api/store", tags=["store"])
