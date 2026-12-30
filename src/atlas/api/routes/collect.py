import asyncio
import contextlib

from fastapi import APIRouter, HTTPException

from atlas.api.deps import DbSession
from atlas.collectors.base import CollectionRunner
from atlas.core.graph import CollectionRun, GraphStore
from atlas.core.registry import AccountRegistry
from atlas.db.engine import get_session_factory

router = APIRouter(tags=["collect"])

# keep references so background collections aren't garbage-collected mid-run
_background_tasks: set[asyncio.Task[None]] = set()


@router.post("/accounts/{alias}/collect", status_code=202)
async def start_collection(alias: str, db: DbSession) -> dict[str, str]:
    account = await AccountRegistry(db).get(alias)
    store = GraphStore(db)
    if await store.running_collection(alias) is not None:
        raise HTTPException(status_code=409, detail=f"collection already running for {alias!r}")

    runner = CollectionRunner(get_session_factory())
    run_id = await runner.prepare(account)

    async def _execute() -> None:
        # a crash is already recorded as status=failed on the run row
        with contextlib.suppress(Exception):
            await runner.execute(account, run_id)

    task = asyncio.create_task(_execute())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return {"run_id": run_id}


@router.get("/runs/{run_id}")
async def get_run(run_id: str, db: DbSession) -> CollectionRun:
    run = await GraphStore(db).get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"unknown run {run_id!r}")
    return run
