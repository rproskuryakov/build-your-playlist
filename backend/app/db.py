from collections.abc import Iterator

from pgvector.psycopg import register_vector
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import settings

_pool: ConnectionPool | None = None


def configure(conn: Connection) -> None:
    """Set up each new pooled connection.

    JIT is off: search queries run in tens of milliseconds, and compiling them took
    ~400 ms whenever the planner's cost estimate crossed the JIT threshold (a prompt with
    a tempo range did). It is a session setting, so connection poolers accept it.
    """
    register_vector(conn)
    conn.execute("SET jit = off")
    conn.commit()  # the pool expects an idle connection back


def get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            settings.database_url,
            kwargs={"row_factory": dict_row},
            configure=configure,
            open=True,
        )
    return _pool


def get_conn() -> Iterator[Connection]:
    with get_pool().connection() as conn:
        yield conn
