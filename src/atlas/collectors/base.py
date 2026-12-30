"""Collector base contract, registry, and runner (spec Section 7.1).

Runner flow:
1. resolve region list (account.regions, else config default)
2. create collection_run row, status `running`
3. ThreadPoolExecutor: one task per (collector, region); global collectors run
   once with region="global". boto3 sessions are NOT shared across threads —
   each task builds its own via SessionFactory.
4. failures become CollectorError entries, the run continues (P5)
5. bulk-insert nodes/edges (1000/batch), update run row with stats + errors
6. edge integrity pass: edges whose target_id has no node in this collection
   get properties.dangling = true — kept, dangling edges are information.
"""

import asyncio
import time
import uuid
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, ClassVar

import boto3
import structlog
from botocore.exceptions import ClientError
from pydantic import BaseModel, Field
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from atlas.aws.errors import classify_client_error
from atlas.aws.sessions import SessionFactory
from atlas.config import get_settings
from atlas.core.registry import Account
from atlas.core.schema import Edge, Node, RelationType, make_edge_id
from atlas.db.models import CollectionRunRow, EdgeRow, NodeRow
from atlas.logging import get_logger

log = get_logger(__name__)

INSERT_BATCH_SIZE = 1000


class CollectorError(BaseModel):
    service: str
    region: str
    api: str = ""
    error_code: str = ""
    message: str


class CollectionResult(BaseModel):
    nodes: list[Node] = Field(default_factory=list)
    edges: list[Edge] = Field(default_factory=list)
    errors: list[CollectorError] = Field(default_factory=list)


@dataclass
class CollectionContext:
    account: Account
    run_id: str
    collected_at: datetime


class Collector(ABC):
    service: ClassVar[str]
    regional: ClassVar[bool] = True  # False → run once with region="global"

    @abstractmethod
    def collect(
        self, session: boto3.Session, account_id: str, region: str, ctx: CollectionContext
    ) -> CollectionResult: ...


class ResourceFactory:
    """Stamps account/region/service/collection metadata onto Nodes and Edges
    so collectors only supply what varies per resource."""

    def __init__(self, service: str, account_id: str, region: str, ctx: CollectionContext) -> None:
        self.service = service
        self.account_id = account_id
        self.region = region
        self.ctx = ctx

    def node(
        self,
        id: str,
        resource_type: str,
        name: str,
        *,
        arn: str | None = None,
        state: str | None = None,
        tags: dict[str, str] | None = None,
        properties: dict[str, Any] | None = None,
        region: str | None = None,
        service: str | None = None,
    ) -> Node:
        return Node(
            id=id,
            account_id=self.account_id,
            region=region or self.region,
            service=service or self.service,
            resource_type=resource_type,
            name=name,
            arn=arn,
            state=state or None,
            tags=tags or {},
            properties=properties or {},
            collected_at=self.ctx.collected_at,
            collection_id=self.ctx.run_id,
        )

    def edge(
        self,
        source: str,
        relation: RelationType,
        target: str,
        properties: dict[str, Any] | None = None,
        qualifier: str | None = None,
    ) -> Edge:
        return Edge(
            id=make_edge_id(source, relation, target, qualifier),
            source_id=source,
            target_id=target,
            relation=relation,
            properties=properties or {},
            collected_at=self.ctx.collected_at,
            collection_id=self.ctx.run_id,
        )


class CollectorRegistry:
    def __init__(self) -> None:
        self._collectors: dict[str, type[Collector]] = {}

    def register(self, cls: type[Collector]) -> type[Collector]:
        self._collectors[cls.service] = cls
        return cls

    def all(self) -> list[type[Collector]]:
        return list(self._collectors.values())


default_registry = CollectorRegistry()


def register_collector(cls: type[Collector]) -> type[Collector]:
    return default_registry.register(cls)


def _run_one(
    collector_cls: type[Collector],
    region: str,
    account: Account,
    session_factory: SessionFactory,
    ctx: CollectionContext,
) -> CollectionResult:
    """One (collector, region) task. Never raises — errors become CollectorError (P5)."""
    task_log = log.bind(
        run_id=ctx.run_id, account=account.alias, region=region, service=collector_cls.service
    )
    try:
        # Global collectors still need a real region for their API endpoint.
        session_region = region if region != "global" else "us-east-1"
        session = session_factory.get_session(account, session_region)
        collector = collector_cls()
        result = collector.collect(session, account.account_id, region, ctx)
        task_log.info(
            "collector_finished",
            nodes=len(result.nodes),
            edges=len(result.edges),
            errors=len(result.errors),
        )
        return result
    except ClientError as err:
        aws_err = classify_client_error(err)
        task_log.warning("collector_failed", error=str(aws_err), code=aws_err.code)
        return CollectionResult(
            errors=[
                CollectorError(
                    service=collector_cls.service,
                    region=region,
                    api=aws_err.api,
                    error_code=aws_err.code,
                    message=str(aws_err),
                )
            ]
        )
    except Exception as err:  # deliberate catch-all: a task must never sink the run (P5)
        task_log.warning("collector_failed", error=str(err), error_type=type(err).__name__)
        return CollectionResult(
            errors=[
                CollectorError(service=collector_cls.service, region=region, message=str(err))
            ]
        )


class CollectionRunner:
    def __init__(
        self,
        db_sessionmaker: async_sessionmaker[AsyncSession],
        session_factory: SessionFactory | None = None,
        registry: CollectorRegistry | None = None,
        max_workers: int | None = None,
    ) -> None:
        self._db_sessionmaker = db_sessionmaker
        self._session_factory = session_factory or SessionFactory()
        self._registry = registry or default_registry
        self._max_workers = max_workers or get_settings().max_workers

    async def prepare(self, account: Account) -> str:
        """Create the collection_run row and return its id — lets callers
        (the API) hand back a run_id before the collection finishes."""
        run_id = str(uuid.uuid4())
        async with self._db_sessionmaker() as db:
            db.add(
                CollectionRunRow(
                    id=run_id, account_alias=account.alias, status="running", stats={}
                )
            )
            await db.commit()
        return run_id

    async def run(self, account: Account) -> str:
        """Prepare + execute a full collection. Returns the run id."""
        run_id = await self.prepare(account)
        await self.execute(account, run_id)
        return run_id

    async def execute(self, account: Account, run_id: str) -> None:
        """Execute a prepared collection run."""
        started = time.monotonic()
        collected_at = datetime.now(UTC)
        structlog.contextvars.bind_contextvars(run_id=run_id, account=account.alias)
        try:
            regions = account.regions or get_settings().default_region_list
            ctx = CollectionContext(account=account, run_id=run_id, collected_at=collected_at)
            tasks: list[tuple[type[Collector], str]] = []
            for collector_cls in self._registry.all():
                if collector_cls.regional:
                    tasks.extend((collector_cls, region) for region in regions)
                else:
                    tasks.append((collector_cls, "global"))

            log.info("collection_started", regions=regions, tasks=len(tasks))
            results = await self._execute(tasks, account, ctx)
            nodes, edges, errors = self._merge(results)
            # Post-merge IAM policy-access pass: needs every resource node, so it
            # runs once here rather than inside any single collector.
            from atlas.analysis.policy_access import policy_access_edges

            edges.extend(policy_access_edges(nodes, collected_at, run_id))
            await self._persist(run_id, account, nodes, edges, errors, started)
        except Exception as err:
            log.error("collection_crashed", error=str(err), error_type=type(err).__name__)
            async with self._db_sessionmaker() as db:
                run = await db.get(CollectionRunRow, run_id)
                if run is not None:
                    run.status = "failed"
                    run.finished_at = datetime.now(UTC)
                    run.errors = [
                        CollectorError(service="runner", region="-", message=str(err)).model_dump()
                    ]
                    await db.commit()
            raise
        finally:
            structlog.contextvars.unbind_contextvars("run_id", "account")

    async def _execute(
        self,
        tasks: list[tuple[type[Collector], str]],
        account: Account,
        ctx: CollectionContext,
    ) -> list[CollectionResult]:
        loop = asyncio.get_running_loop()
        with ThreadPoolExecutor(max_workers=self._max_workers) as pool:
            futures = [
                loop.run_in_executor(
                    pool, _run_one, collector_cls, region, account, self._session_factory, ctx
                )
                for collector_cls, region in tasks
            ]
            return list(await asyncio.gather(*futures))

    @staticmethod
    def _merge(
        results: list[CollectionResult],
    ) -> tuple[list[Node], list[Edge], list[CollectorError]]:
        """Dedupe by id (synthetic nodes like CIDRs recur across collectors)
        and flag dangling edges (spec 7.1 step 6)."""
        nodes_by_id: dict[str, Node] = {}
        edges_by_id: dict[str, Edge] = {}
        errors: list[CollectorError] = []
        for result in results:
            for node in result.nodes:
                nodes_by_id.setdefault(node.id, node)
            for edge in result.edges:
                edges_by_id.setdefault(edge.id, edge)
            errors.extend(result.errors)

        for edge in edges_by_id.values():
            if edge.target_id not in nodes_by_id or edge.source_id not in nodes_by_id:
                edge.properties["dangling"] = True
        return list(nodes_by_id.values()), list(edges_by_id.values()), errors

    async def _persist(
        self,
        run_id: str,
        account: Account,
        nodes: list[Node],
        edges: list[Edge],
        errors: list[CollectorError],
        started_monotonic: float,
    ) -> None:
        per_service: dict[str, dict[str, int]] = {}
        for node in nodes:
            svc = per_service.setdefault(node.service, {"nodes": 0})
            svc["nodes"] += 1

        async with self._db_sessionmaker() as db:
            for batch_start in range(0, len(nodes), INSERT_BATCH_SIZE):
                batch = nodes[batch_start : batch_start + INSERT_BATCH_SIZE]
                await db.execute(insert(NodeRow), [n.model_dump() for n in batch])
            for batch_start in range(0, len(edges), INSERT_BATCH_SIZE):
                edge_batch = edges[batch_start : batch_start + INSERT_BATCH_SIZE]
                await db.execute(
                    insert(EdgeRow),
                    [{**e.model_dump(), "relation": e.relation.value} for e in edge_batch],
                )

            run = await db.get(CollectionRunRow, run_id)
            assert run is not None
            run.finished_at = datetime.now(UTC)
            run.status = "partial" if errors else "success"
            run.stats = {
                "nodes": len(nodes),
                "edges": len(edges),
                "duration_s": round(time.monotonic() - started_monotonic, 2),
                "per_service": per_service,
            }
            run.errors = [e.model_dump() for e in errors]
            await db.commit()

        log.info(
            "collection_finished",
            status="partial" if errors else "success",
            nodes=len(nodes),
            edges=len(edges),
            errors=len(errors),
        )
