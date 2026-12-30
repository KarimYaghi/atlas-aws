"""Async engine / session factory.

Two lifecycles live here:
- `get_engine()` / `get_session_factory()` — process-wide cache for the API,
  which runs a single long-lived event loop (uvicorn).
- `sessionmaker_scope()` — for the CLI, where every command is its own
  `asyncio.run()`: the engine is created AND disposed inside that loop.
  A module-cached engine must never cross event loops — asyncpg binds
  connections to the loop that created them ("Future attached to a
  different loop" on reuse, "Event loop is closed" on teardown).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from atlas.config import get_settings

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(get_engine(), expire_on_commit=False)
    return _session_factory


async def get_db_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency."""
    async with get_session_factory()() as session:
        yield session


def set_session_factory(factory: async_sessionmaker[AsyncSession]) -> None:
    """Test hook: point the app at a different database."""
    global _session_factory
    _session_factory = factory


@asynccontextmanager
async def sessionmaker_scope() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """A session factory scoped to the CURRENT event loop.

    If a factory was injected via set_session_factory (tests), it is yielded
    as-is and the caller's fixture owns its lifecycle. Otherwise a fresh
    engine is created inside the running loop and disposed before the loop
    exits — never cached at module level across loops.
    """
    if _session_factory is not None:
        yield _session_factory
        return
    engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()
