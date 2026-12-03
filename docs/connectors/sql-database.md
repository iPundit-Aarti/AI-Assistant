# SQL database connector

The connector reads a table or a `SELECT` query and turns each result row into a
short knowledge document. This task implements knowledge mode only; personal
datasets are a separate feature.

Configure:

- `database_type`: `postgres`, `mysql` (also MariaDB), `sqlserver`, or `oracle`.
- `host`, optional `port`, and `database`. The default ports are 5432, 3306,
  1433, and 1521 respectively. For Oracle, `database` is the service name.
- Exactly one of `table_name` or `query`. A table may include a schema, such
  as `public.products`. A query must be a single `SELECT`.
- `primary_key_column`: a column returned by the table or query; it becomes the
  stable document ID.
- `updated_at_column`: optional timestamp column for incremental sync. Without
  it, each sync lists all rows.
- `template`: a Python-style format string using result column names, for
  example `Product {sku}: {description}. Price {price}. Status {status}.`.
  `NULL` values render as empty text.

Store `username` and `password` in the source's encrypted secrets fields, not
in the settings or query. Use a database account with `SELECT` access only.
Test connection checks that the configured source can be read. For Postgres,
MySQL, and SQL Server it also attempts a temporary-table write in a transaction
that is rolled back; a successful temporary write produces a warning. Oracle's
read-only privileges are not verified automatically.

The drivers are `asyncpg` (Postgres), `aiomysql` (MySQL/MariaDB), `pyodbc`
(SQL Server), and `oracledb` (Oracle). SQL Server additionally requires
Microsoft ODBC Driver 18 to be installed on the machine running Lumen. The
connector uses Oracle's Python driver in thin mode.

Example table settings:

```json
{
  "database_type": "postgres",
  "host": "db.example",
  "port": 5432,
  "database": "warehouse",
  "table_name": "public.products",
  "primary_key_column": "id",
  "updated_at_column": "updated_at",
  "template": "Product {sku}: {description}. Price {price}."
}
```

With `updated_at_column`, the connector queries rows updated since the previous
scan's start time, so changes made during a sync are picked up on the next
sync. Without it, each sync lists and fetches all rows. The daily deletion
check also lists all current primary keys.
