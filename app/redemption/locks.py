from __future__ import annotations

from types import TracebackType

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine


class PostgresAdvisoryLock:
    """A session-level PostgreSQL advisory lock held on one connection."""

    def __init__(self, engine: Engine, key: int) -> None:
        if not -(2**63) <= key < 2**63:
            raise ValueError("PostgreSQL advisory lock key must fit signed BIGINT")
        self._engine = engine
        self._key = key
        self._connection: Connection | None = None
        self._acquired = False

    async def __aenter__(self) -> bool:
        self._connection = self._engine.connect()
        try:
            result = self._connection.execute(
                text("SELECT pg_try_advisory_lock(:lock_key)"),
                {"lock_key": self._key},
            )
            self._acquired = bool(result.scalar_one())
            return self._acquired
        except BaseException:
            self._connection.close()
            self._connection = None
            raise

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        connection = self._connection
        self._connection = None
        try:
            if self._acquired and connection is not None:
                connection.execute(
                    text("SELECT pg_advisory_unlock(:lock_key)"),
                    {"lock_key": self._key},
                )
        finally:
            self._acquired = False
            if connection is not None:
                connection.close()
