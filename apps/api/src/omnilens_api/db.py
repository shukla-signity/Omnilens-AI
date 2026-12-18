"""Database engine (connection pool) shared by the whole app."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine


def make_engine(url: str) -> AsyncEngine:
    # pool_pre_ping: test a pooled connection before handing it out, so a
    # restarted database doesn't surface as a broken-connection error.
    return create_async_engine(url, pool_pre_ping=True)


async def get_conn(request: Request) -> AsyncIterator[AsyncConnection]:
    """FastAPI dependency: borrow one connection from the pool for this request."""
    engine: AsyncEngine = request.app.state.engine
    async with engine.connect() as conn:
        yield conn


# Use as a parameter type in endpoints:  async def f(conn: Conn): ...
Conn = Annotated[AsyncConnection, Depends(get_conn)]
