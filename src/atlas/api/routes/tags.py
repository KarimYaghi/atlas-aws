"""Tag compliance API (Phase 6 spec Section 5).

GET  /accounts/{alias}/tag-compliance — coverage, offenders, value drift
GET  /accounts/{alias}/tag-policy     — the policy in force (account or default)
PUT  /accounts/{alias}/tag-policy     — set the account's own policy
DELETE /accounts/{alias}/tag-policy   — revert the account to the default
GET/PUT /tag-policy/default           — the global fallback policy
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from atlas.api.deps import DbSession
from atlas.core.graph import GraphStore
from atlas.core.registry import AccountRegistry
from atlas.tags.compliance import TagComplianceReport, compute_tag_compliance
from atlas.tags.policy import GLOBAL_ALIAS, TagPolicy, TagPolicyStore

router = APIRouter(tags=["tags"])


@router.get("/accounts/{alias}/tag-compliance")
async def get_tag_compliance(alias: str, db: DbSession) -> TagComplianceReport:
    await AccountRegistry(db).get(alias)  # 404 on unknown alias
    store = GraphStore(db)
    payload = await store.get_graph(alias)  # NoCollectionError → 404
    policy, source = await TagPolicyStore(db).resolve(alias)
    return compute_tag_compliance(alias, payload.collection_id, payload.nodes, policy, source)


@router.get("/accounts/{alias}/tag-policy")
async def get_tag_policy(alias: str, db: DbSession) -> dict[str, Any]:
    await AccountRegistry(db).get(alias)
    policy, source = await TagPolicyStore(db).resolve(alias)
    return {"policy": policy.model_dump() if policy else None, "source": source}


@router.put("/accounts/{alias}/tag-policy")
async def put_tag_policy(alias: str, policy: TagPolicy, db: DbSession) -> dict[str, Any]:
    await AccountRegistry(db).get(alias)
    await TagPolicyStore(db).set(alias, policy)
    return {"policy": policy.model_dump(), "source": "account"}


@router.delete("/accounts/{alias}/tag-policy")
async def delete_tag_policy(alias: str, db: DbSession) -> dict[str, Any]:
    await AccountRegistry(db).get(alias)
    deleted = await TagPolicyStore(db).delete(alias)
    return {"deleted": deleted}


@router.get("/tag-policy/default")
async def get_default_policy(db: DbSession) -> dict[str, Any]:
    policy = await TagPolicyStore(db).get(GLOBAL_ALIAS)
    return {"policy": policy.model_dump() if policy else None, "source": "default"}


@router.put("/tag-policy/default")
async def put_default_policy(policy: TagPolicy, db: DbSession) -> dict[str, Any]:
    await TagPolicyStore(db).set(GLOBAL_ALIAS, policy)
    return {"policy": policy.model_dump(), "source": "default"}
