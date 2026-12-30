from fastapi import APIRouter, HTTPException, Query

from atlas.api.deps import DbSession
from atlas.core.graph import GraphStore, NodeDetail, Page
from atlas.core.registry import AccountRegistry

router = APIRouter(tags=["resources"])


@router.get("/accounts/{alias}/resources")
async def list_resources(
    alias: str,
    db: DbSession,
    service: str | None = None,
    type: str | None = Query(default=None, alias="type"),
    region: str | None = None,
    state: str | None = None,
    tag: str | None = Query(default=None, description="K:V"),
    q: str | None = Query(default=None, description="name contains"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> Page:
    await AccountRegistry(db).get(alias)  # 404 on unknown alias
    tag_tuple: tuple[str, str] | None = None
    if tag:
        if ":" not in tag:
            raise HTTPException(status_code=422, detail="tag filter must be K:V")
        key, _, value = tag.partition(":")
        tag_tuple = (key, value)
    return await GraphStore(db).get_nodes(
        alias,
        service=service,
        resource_type=type,
        region=region,
        state=state,
        tag=tag_tuple,
        name_contains=q,
        limit=limit,
        offset=offset,
    )


@router.get("/accounts/{alias}/resources/{node_id:path}")
async def get_resource(alias: str, node_id: str, db: DbSession) -> NodeDetail:
    """node_id is a :path param — ARNs contain '/' and ':' (spec Section 9)."""
    await AccountRegistry(db).get(alias)
    return await GraphStore(db).get_node(node_id, alias)
