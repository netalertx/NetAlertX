"""
Rewrites the generated Plugins_Objects / Plugins_Events / Plugins_History block
in server/db/schema/app.sql from PLUGINS_COLUMN_SPEC (server/db/schema_columns.py).
app.sql stays committed literal SQL because the first-run entrypoint pipes it
straight into sqlite3. Manual dev-time step after editing PLUGINS_COLUMN_SPEC,
matching sync_device_filter_columns_config.py - not run at app startup.

Usage: python3 server/db/sync_plugins_tables_sql.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.schema_columns import PLUGINS_TABLES, plugins_table_sql  # noqa: E402

APP_SQL_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "schema", "app.sql"
)

BEGIN_MARKER = (
    "-- BEGIN GENERATED Plugins_* tables - edit PLUGINS_COLUMN_SPEC in "
    "server/db/schema_columns.py, then run python3 server/db/sync_plugins_tables_sql.py"
)
END_MARKER = "-- END GENERATED Plugins_* tables"


def render_plugins_block():
    """Return the marker-delimited SQL block holding the three Plugins_* CREATE TABLE statements."""
    statements = "\n".join(plugins_table_sql(table, if_not_exists=False) for table in PLUGINS_TABLES)
    return f"{BEGIN_MARKER}\n{statements}\n{END_MARKER}"


def sync_app_sql(app_sql_path=APP_SQL_PATH):
    """Rewrite the generated block in the given app.sql to match the spec; return True if the file changed.
    Raises ValueError when the begin/end markers are missing."""
    with open(app_sql_path, "r", encoding="utf-8") as f:
        content = f.read()

    start = content.find(BEGIN_MARKER)
    end = content.find(END_MARKER)
    if start == -1 or end == -1 or end < start:
        raise ValueError(f"Generated-block markers not found in {app_sql_path}")

    end += len(END_MARKER)
    updated = content[:start] + render_plugins_block() + content[end:]
    if updated == content:
        return False

    with open(app_sql_path, "w", encoding="utf-8") as f:
        f.write(updated)
    return True


if __name__ == "__main__":
    if sync_app_sql():
        print("app.sql Plugins_* block updated to match PLUGINS_COLUMN_SPEC.")
    else:
        print("app.sql Plugins_* block already matches PLUGINS_COLUMN_SPEC - no change.")
