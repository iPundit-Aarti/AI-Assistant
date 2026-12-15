"""Security tests (task 11.2). Those that need Postgres use the integration fixtures and
skip, like them, when `LUMEN_TEST_DATABASE_URL` isn't set."""

from ..integration.conftest import admin_url, fresh_database  # noqa: F401 (fixtures)
