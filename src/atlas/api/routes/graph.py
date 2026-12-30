from typing import Any

from fastapi import APIRouter, Query

from atlas.api.deps import DbSession
from atlas.core.graph import GraphPayload, GraphStore
from atlas.core.registry import AccountRegistry

router = APIRouter(tags=["graph"])


@router.get("/accounts/{alias}/graph")
async def get_graph(
    alias: str,
    db: DbSession,
    services: str | None = Query(default=None, description="comma-separated, e.g. ec2,vpc"),
) -> GraphPayload:
    await AccountRegistry(db).get(alias)
    service_list = [s.strip() for s in services.split(",") if s.strip()] if services else None
    return await GraphStore(db).get_graph(alias, services=service_list)


@router.get("/accounts/{alias}/summary")
async def get_summary(alias: str, db: DbSession) -> dict[str, Any]:
    await AccountRegistry(db).get(alias)
    return await GraphStore(db).summary(alias)
