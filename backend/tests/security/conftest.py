"""Security tests (task 11.2). Those that need Postgres use the integration fixtures and
skip, like them, when `LUMEN_TEST_DATABASE_URL` isn't set.

One file per row of DESIGN §19.1; `test_threat_map.py` lists them and checks that each
file exists. Where an earlier task already tested a control, its test is imported into the
row's file and runs there too, so each file shows the whole control for its row."""

from ..integration.conftest import admin_url, fresh_database  # noqa: F401 (fixtures)
