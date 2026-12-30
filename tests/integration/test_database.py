import psycopg

from tieout import config


def test_database_is_postgres_17() -> None:
    with psycopg.connect(config.database_url(), connect_timeout=5) as conn:
        assert conn.info.server_version // 10000 == 17
