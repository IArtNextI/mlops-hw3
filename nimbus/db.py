"""Connection pools for the main DB and the vector store, plus migrations."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool, PoolClosed, PoolTimeout

MIGRATIONS = Path(__file__).with_name("migrations")


class VectorStoreUnavailable(RuntimeError):
    """The vector store cannot be reached; callers degrade instead of failing."""


def main_db_url() -> str:
    return os.environ.get("NIMBUS_DB_URL", "postgresql://nimbus:nimbus@localhost:5432/nimbus")


def vector_db_url() -> str:
    return os.environ.get("NIMBUS_VECTOR_DB_URL", "postgresql://vectors:vectors@localhost:5433/vectors")


async def _configure(conn: AsyncConnection) -> None:
    await conn.set_autocommit(True)


class Database:
    def __init__(self, main_url: str | None = None, vec_url: str | None = None):
        self.main = AsyncConnectionPool(main_url or main_db_url(), min_size=1, max_size=20, open=False,
                                        kwargs={"row_factory": dict_row}, configure=_configure, timeout=10)
        self.vec = AsyncConnectionPool(vec_url or vector_db_url(), min_size=0, max_size=10, open=False,
                                       kwargs={"row_factory": dict_row, "connect_timeout": 3},
                                       configure=_configure, timeout=3)

    async def open(self, wait: bool = True) -> None:
        await self.main.open(wait=wait, timeout=60)
        try:
            await self.vec.open(wait=False)
        except Exception:  # vector store may be down: the app still starts (degraded)
            pass

    async def close(self) -> None:
        await self.main.close()
        await self.vec.close()

    async def migrate(self) -> dict:
        applied = {"main": await _migrate(self.main, MIGRATIONS / "main", 727001)}
        try:
            applied["vec"] = await _migrate(self.vec, MIGRATIONS / "vec", 727002)
        except Exception as exc:
            applied["vec_error"] = f"{type(exc).__name__}: {exc}"[:300]
        return applied


async def _migrate(pool: AsyncConnectionPool, folder: Path, lock_id: int) -> list[str]:
    done: list[str] = []
    async with pool.connection() as conn:
        await conn.execute("SELECT pg_advisory_lock(%s)", (lock_id,))
        try:
            await conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY,"
                               " applied_at timestamptz NOT NULL DEFAULT now())")
            have = {r["version"] for r in await (await conn.execute("SELECT version FROM schema_migrations")).fetchall()}
            for path in sorted(folder.glob("*.sql")):
                if path.name in have:
                    continue
                async with conn.transaction():
                    await conn.execute(path.read_text())
                    await conn.execute("INSERT INTO schema_migrations(version) VALUES (%s)", (path.name,))
                done.append(path.name)
        finally:
            await conn.execute("SELECT pg_advisory_unlock(%s)", (lock_id,))
    return done


@asynccontextmanager
async def vec_connection(db: Database):
    """Vector-store connection; connection-level failures become VectorStoreUnavailable."""
    try:
        async with db.vec.connection(timeout=3) as conn:
            yield conn
    except (psycopg.OperationalError, PoolTimeout, PoolClosed, OSError) as exc:
        raise VectorStoreUnavailable(f"{type(exc).__name__}: {exc}"[:300]) from exc
