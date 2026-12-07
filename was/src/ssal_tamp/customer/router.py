"""Customer routes: /api/stamps (claim) and /api/me (stamp cards, coupons).
Endpoint logic is implemented by a separate task."""

from fastapi import APIRouter

stamps_router = APIRouter(prefix="/api/stamps", tags=["stamps"])
me_router = APIRouter(prefix="/api/me", tags=["me"])
