"""Shared FastAPI dependencies: DB session + static bearer token auth (spec Section 9)."""

import secrets
from typing import Annotated

from fastapi import Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from atlas.config import get_settings
from atlas.db.engine import get_db_session


def require_token(authorization: Annotated[str | None, Header()] = None) -> None:
    expected = get_settings().api_token
    if not expected:
        # never run unauthenticated — an unset token locks the API down
        raise HTTPException(status_code=503, detail="ATLAS_API_TOKEN is not configured")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    supplied = authorization.removeprefix("Bearer ").strip()
    if not secrets.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="invalid token")


DbSession = Annotated[AsyncSession, Depends(get_db_session)]
