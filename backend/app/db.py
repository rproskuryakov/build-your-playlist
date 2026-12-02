from collections.abc import Iterator

from pgvector.psycopg import register_vector
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import settings

_pool: ConnectionPool | None = None


def get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            settings.database_url,
            kwargs={"row_factory": dict_row},
            configure=register_vector,
            open=True,
        )
    return _pool


def get_conn() -> Iterator[Connection]:
    with get_pool().connection() as conn:
        yield conn
