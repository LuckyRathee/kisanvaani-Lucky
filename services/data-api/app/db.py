"""Database access. Every query runs inside a transaction that first sets
who is asking, so Postgres row-level security decides what comes back."""
import os
from contextlib import contextmanager

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

pool = ConnectionPool(os.environ["DATABASE_URL"], min_size=1, max_size=10, open=False,
                      kwargs={"row_factory": dict_row})


@contextmanager
def as_user(user: dict | None):
    """Yield a cursor that runs as `user` ({"id", "role", "district"}).
    user=None means anonymous: public tables only, no private rows."""
    user = user or {}
    with pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "SELECT set_config('app.user_id', %s, true), set_config('app.role', %s, true), "
            "set_config('app.district', %s, true)",
            (user.get("id") or "", user.get("role") or "", user.get("district") or ""),
        )
        yield cur
