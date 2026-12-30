"""Apply SQL migrations in order, each in its own transaction.

Run with: python -m tieout.db.migrate
"""

from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from tieout import config

MIGRATIONS = Path(__file__).parent / "migrations"
LOCK_ID = 7_346_001  # any fixed number: stops two runs from overlapping


def _ensure_role(conn: psycopg.Connection, name: str, url: str) -> None:
    """Create a login that can do only what the migrations grant it."""
    settings = conninfo_to_dict(url)
    if settings.get("user") != name:
        raise RuntimeError(f"Expected the database user {name}, got {settings.get('user')}.")
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone()
    conn.execute(
        sql.SQL("{} ROLE {} LOGIN PASSWORD {}").format(
            sql.SQL("ALTER" if exists else "CREATE"),
            sql.Identifier(name),
            sql.Literal(settings.get("password")),
        )
    )


def migrate(owner_url: str, app_url: str, eval_url: str) -> list[str]:
    """Bring the database up to date and return the names of the migrations applied."""
    applied: list[str] = []
    with psycopg.connect(owner_url, autocommit=True, connect_timeout=5) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_ID,))
        with conn.transaction():
            _ensure_role(conn, "tieout_app", app_url)
            _ensure_role(conn, "tieout_eval", eval_url)
            # Its own schema, so the grants on public never reach it.
            conn.execute("CREATE SCHEMA IF NOT EXISTS migrations")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS migrations.applied ("
                "name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
        done = {row[0] for row in conn.execute("SELECT name FROM migrations.applied")}
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name in done:
                continue
            with conn.transaction():
                conn.execute(path.read_bytes())
                conn.execute("INSERT INTO migrations.applied (name) VALUES (%s)", (path.name,))
            applied.append(path.name)
    return applied


def main() -> None:
    applied = migrate(config.database_url(), config.app_database_url(), config.eval_database_url())
    print("\n".join(f"applied {name}" for name in applied) or "already up to date")


if __name__ == "__main__":
    main()
