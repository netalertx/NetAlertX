"""
Single source of truth for the Events/Sessions/AppEvents/Notifications/Plugins_*
column lists - used by both the runtime backfill loop (db_upgrade.ensure_table_columns())
and the CI drift-check test (test/db/test_schema_drift_guard.py) against
server/db/schema/app.sql, per scan-pipeline-hardening.md Design §3.

Unlike Devices (server/database.py's ~18 ensure_column() calls, unrelated to
this file), Events/Sessions/Notifications have no drop/recreate safety net
and previously had zero ensure_column() calls at all - app.sql was the only
definition of their schema, with nothing to catch it drifting from what the
rest of the code expects. This is additive/detection-and-backfill only; it
doesn't change any column's meaning or add new columns beyond what app.sql
already defines today.

AppEvents is included here too (for the drift-check test's benefit, since
app.sql also defines it and workflows/app_events.py's inline CREATE TABLE is
a second definition worth keeping in sync), but is NOT part of the runtime
backfill loop in database.py's initDB() - AppEvent_obj.__init__() already
unconditionally drops and recreates the table on every startup, making its
drift harmless the same way ensure_CurrentScan() does for CurrentScan. Found
this while implementing the backfill loop, not before - the correction is
recorded in scan-pipeline-hardening.md.

Column types for the first four tables are copied verbatim from
server/db/schema/app.sql's CREATE TABLE statements - keep in sync if that file
changes, the drift-check test will fail loudly if it doesn't.

Plugins_Objects, Plugins_Events and Plugins_History are the reverse: their
column list, types and constraints are defined once in PLUGINS_COLUMN_SPEC,
plugins_table_sql() renders their CREATE TABLE statement, and app.sql's
generated Plugins_* block is rewritten from it by
server/db/sync_plugins_tables_sql.py.
"""

EVENTS_COLUMNS = {
    "eveMac": "STRING (50)",
    "eveIp": "STRING (50)",
    "eveDateTime": "DATETIME",
    "eveEventType": "STRING (30)",
    "eveAdditionalInfo": "STRING (250)",
    "evePendingAlertEmail": "BOOLEAN",
    "evePairEventRowid": "INTEGER",
}

SESSIONS_COLUMNS = {
    "sesMac": "STRING (50)",
    "sesIp": "STRING (50)",
    "sesEventTypeConnection": "STRING (30)",
    "sesDateTimeConnection": "DATETIME",
    "sesEventTypeDisconnection": "STRING (30)",
    "sesDateTimeDisconnection": "DATETIME",
    "sesStillConnected": "BOOLEAN",
    "sesAdditionalInfo": "STRING (250)",
}

APPEVENTS_COLUMNS = {
    "index": "INTEGER",
    "guid": "TEXT",
    "appEventProcessed": "BOOLEAN",
    "dateTimeCreated": "TEXT",
    "objectType": "TEXT",
    "objectGuid": "TEXT",
    "objectPlugin": "TEXT",
    "objectPrimaryId": "TEXT",
    "objectSecondaryId": "TEXT",
    "objectForeignKey": "TEXT",
    "objectIndex": "TEXT",
    "objectIsNew": "BOOLEAN",
    "objectIsArchived": "BOOLEAN",
    "objectStatusColumn": "TEXT",
    "objectStatus": "TEXT",
    "appEventType": "TEXT",
    "helper1": "TEXT",
    "helper2": "TEXT",
    "helper3": "TEXT",
    "extra": "TEXT",
}

NOTIFICATIONS_COLUMNS = {
    "index": "INTEGER",
    "guid": "TEXT",
    "dateTimeCreated": "TEXT",
    "dateTimePushed": "TEXT",
    "status": "TEXT",
    "json": "TEXT",
    "text": "TEXT",
    "html": "TEXT",
    "publishedVia": "TEXT",
    "extra": "TEXT",
}

# (column, type, constraints) for Plugins_Objects, Plugins_Events and
# Plugins_History, in table order. The scan* columns follow objectGuid in the
# same order as plugin_helper.SCAN_FIELDS_DB_COLUMNS.
PLUGINS_COLUMN_SPEC = (
    ("index", "INTEGER", ""),
    ("plugin", "TEXT", "NOT NULL"),
    ("objectPrimaryId", "TEXT", "NOT NULL"),
    ("objectSecondaryId", "TEXT", "NOT NULL"),
    ("dateTimeCreated", "TEXT", "NOT NULL"),
    ("dateTimeChanged", "TEXT", "NOT NULL"),
    ("watchedValue1", "TEXT", "NOT NULL"),
    ("watchedValue2", "TEXT", "NOT NULL"),
    ("watchedValue3", "TEXT", "NOT NULL"),
    ("watchedValue4", "TEXT", "NOT NULL"),
    ("status", "TEXT", "NOT NULL"),
    ("extra", "TEXT", "NOT NULL"),
    ("userData", "TEXT", "NOT NULL"),
    ("foreignKey", "TEXT", "NOT NULL"),
    ("syncHubNodeName", "TEXT", ""),
    ("helpVal1", "TEXT", ""),
    ("helpVal2", "TEXT", ""),
    ("helpVal3", "TEXT", ""),
    ("helpVal4", "TEXT", ""),
    ("objectGuid", "TEXT", ""),
    ("scanPresence", "TEXT", ""),
    ("scanCreatesDevice", "TEXT", ""),
    ("scanNotificationMode", "TEXT", ""),
    ("scanSite", "TEXT", ""),
    ("scanParentMAC", "TEXT", ""),
    ("scanParentPort", "TEXT", ""),
    ("scanVendor", "TEXT", ""),
    ("scanName", "TEXT", ""),
    ("scanType", "TEXT", ""),
    ("scanSSID", "TEXT", ""),
    ("scanVlan", "TEXT", ""),
    ("scanLastConnection", "TEXT", ""),
    ("scanLastQuery", "TEXT", ""),
    ("scanSyncHubNode", "TEXT", ""),
    ("scanFavorite", "TEXT", ""),
    ("scanStaticIP", "TEXT", ""),
    ("scanIsNew", "TEXT", ""),
    ("scanIsArchived", "TEXT", ""),
)

PLUGINS_COLUMNS = {name: column_type for name, column_type, _ in PLUGINS_COLUMN_SPEC}

PLUGINS_TABLES = ("Plugins_Objects", "Plugins_Events", "Plugins_History")

PLUGINS_TABLE_CONSTRAINTS = ('PRIMARY KEY("index" AUTOINCREMENT)',)

_QUOTED_COLUMN_NAMES = frozenset({"index", "status"})


def plugins_table_sql(table, if_not_exists=True):
    """Return the CREATE TABLE statement for one of the Plugins_* tables,
    rendered from PLUGINS_COLUMN_SPEC. Raises ValueError for any other table."""
    if table not in PLUGINS_TABLES:
        raise ValueError(f"'{table}' is not one of {PLUGINS_TABLES}")

    lines = []
    for name, column_type, constraints in PLUGINS_COLUMN_SPEC:
        quoted = f'"{name}"' if name in _QUOTED_COLUMN_NAMES else name
        lines.append(f"    {quoted} {column_type} {constraints}".rstrip())
    lines.extend(f"    {constraint}" for constraint in PLUGINS_TABLE_CONSTRAINTS)

    prefix = "CREATE TABLE IF NOT EXISTS" if if_not_exists else "CREATE TABLE"
    return f"{prefix} {table}(\n" + ",\n".join(lines) + "\n);"


# Table name -> {column_name: sql_type}. Drives both the backfill loop and
# the drift-detection test - the one place these tables' expected
# column lists are written down in Python. Plugins_Objects, Plugins_Events and
# Plugins_History share one column list (PLUGINS_COLUMN_SPEC).
TABLE_COLUMNS = {
    "Events": EVENTS_COLUMNS,
    "Sessions": SESSIONS_COLUMNS,
    "AppEvents": APPEVENTS_COLUMNS,
    "Notifications": NOTIFICATIONS_COLUMNS,
    **{table: PLUGINS_COLUMNS for table in PLUGINS_TABLES},
}
