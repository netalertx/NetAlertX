"""
Shared in-memory database factories and helpers for NetAlertX unit tests.

Import from any test subdirectory with:

    import sys, os
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
    from db_test_helpers import make_db, insert_device, minutes_ago, DummyDB, down_event_macs, make_device_dict, sync_insert_devices
    from db_test_helpers import make_current_scan_dict, insert_current_scan_row_from_dict
    from db_test_helpers import make_plugin_db, make_plugin_dict, make_plugin_event_row, seed_plugin_object, plugin_history_rows, plugin_objects_rows, PluginFakeDB
    from db_test_helpers import make_history_db, make_app_db
    from db_test_helpers import APP_SQL_PATH, no_report_on, PLUGIN_RESULT_BASE_ROW, PLUGIN_RESULT_HELP_VALUES, PLUGIN_RESULT_SCAN_VALUES
"""

import sqlite3
import sys
import os
from datetime import datetime, timezone, timedelta

# Make the 'server' package importable when this module is loaded directly.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
sys.path.append(os.path.join(os.path.dirname(__file__), "..", "server", "plugins"))
from db.db_helper import get_table_json  # noqa: E402
from db.db_upgrade import ensure_views  # noqa: E402
from db.schema_columns import plugins_table_sql  # noqa: E402
from plugin_helper import SCAN_FIELDS_NAMES  # noqa: E402
from db.db_history import ensure_deviceshistory_table, ensure_deviceshistory_triggers  # noqa: E402


# ---------------------------------------------------------------------------
# DDL
# ---------------------------------------------------------------------------

CREATE_DEVICES = """
    CREATE TABLE IF NOT EXISTS Devices (
        devMac                 TEXT PRIMARY KEY COLLATE NOCASE,
        devName                TEXT,
        devOwner               TEXT,
        devType                TEXT,
        devVendor              TEXT,
        devFavorite            INTEGER DEFAULT 0,
        devGroup               TEXT,
        devComments            TEXT,
        devFirstConnection     TEXT,
        devLastConnection      TEXT,
        devLastIP              TEXT,
        devPrimaryIPv4         TEXT,
        devPrimaryIPv6         TEXT,
        devVlan                TEXT,
        devForceStatus         TEXT,
        devStaticIP            BOOLEAN DEFAULT (0) NOT NULL CHECK (devStaticIP IN (0, 1)),
        devScan                INTEGER DEFAULT 1,
        devLogEvents           INTEGER DEFAULT 1,
        devAlertEvents         INTEGER DEFAULT 1,
        devAlertDown           INTEGER,             -- intentionally nullable
        devCanSleep            INTEGER DEFAULT 0,
        devSkipRepeated        INTEGER DEFAULT 0,
        devLastNotification    TEXT,
        devPresentLastScan     INTEGER DEFAULT 0,
        devIsNew               INTEGER DEFAULT 0,
        devLocation            TEXT,
        devIsArchived          INTEGER DEFAULT 0,
        devParentMAC           TEXT,
        devParentPort          TEXT,
        devIcon                TEXT,
        devGUID                TEXT,
        devSite                TEXT,
        devSSID                TEXT,
        devSyncHubNode         TEXT,
        devSourcePlugin        TEXT,
        devCustomProps         TEXT,
        devFQDN                TEXT,
        devParentRelType       TEXT,
        devReqNicsOnline       INTEGER DEFAULT 0,
        devMacSource           TEXT,
        devNameSource          TEXT,
        devFQDNSource          TEXT,
        devLastIPSource        TEXT,
        devVendorSource        TEXT,
        devSSIDSource          TEXT,
        devParentMACSource     TEXT,
        devParentPortSource    TEXT,
        devParentRelTypeSource TEXT,
        devVlanSource          TEXT
    )
"""

# Includes evePairEventRowid — required by insert_events().
CREATE_EVENTS = """
    CREATE TABLE IF NOT EXISTS Events (
        eveMac               TEXT,
        eveIp                TEXT,
        eveDateTime          TEXT,
        eveEventType         TEXT,
        eveAdditionalInfo    TEXT,
        evePendingAlertEmail INTEGER,
        evePairEventRowid    INTEGER
    )
"""

CREATE_CURRENT_SCAN = """
    CREATE TABLE IF NOT EXISTS CurrentScan (
        scanMac              TEXT COLLATE NOCASE,
        scanLastIP           TEXT COLLATE NOCASE,
        scanVendor           TEXT,
        scanSourcePlugin     TEXT,
        scanName             TEXT,
        scanLastQuery        TEXT,
        scanLastConnection   TEXT,
        scanSyncHubNode      TEXT,
        scanSite             TEXT,
        scanSSID             TEXT,
        scanParentMAC        TEXT,
        scanParentPort       TEXT,
        scanType             TEXT,
        scanCreatesDevice    INTEGER NOT NULL DEFAULT 1,
        scanNotificationMode TEXT NOT NULL DEFAULT 'normal',
        scanPresence         INTEGER NOT NULL DEFAULT 1 CHECK (scanPresence IN (0, 1)),
        scanFavorite         BOOLEAN CHECK (scanFavorite IN (0, 1)),
        scanStaticIP         BOOLEAN CHECK (scanStaticIP IN (0, 1)),
        scanIsNew            BOOLEAN CHECK (scanIsNew IN (0, 1)),
        scanIsArchived       BOOLEAN CHECK (scanIsArchived IN (0, 1))
    )
"""

CREATE_SETTINGS = """
    CREATE TABLE IF NOT EXISTS Settings (
        setKey   TEXT PRIMARY KEY,
        setValue TEXT
    )
"""

CREATE_ONLINE_HISTORY = """
    CREATE TABLE IF NOT EXISTS Online_History (
        "index"         INTEGER,
        scanDate        TEXT,
        onlineDevices   INTEGER,
        downDevices     INTEGER,
        allDevices      INTEGER,
        archivedDevices INTEGER,
        offlineDevices  INTEGER,
        PRIMARY KEY("index" AUTOINCREMENT)
    )
"""

CREATE_SESSIONS = """
    CREATE TABLE IF NOT EXISTS Sessions (
        sesMac                    TEXT,
        sesIp                     TEXT,
        sesEventTypeConnection    TEXT,
        sesDateTimeConnection     TEXT,
        sesEventTypeDisconnection TEXT,
        sesDateTimeDisconnection  TEXT,
        sesStillConnected         INTEGER,
        sesAdditionalInfo         TEXT
    )
"""

# Mirrors server/workflows/app_events.py's create_app_events_table() exactly
# (including the quoted identifiers, needed since "index" is a SQL keyword).
CREATE_APP_EVENTS = """
    CREATE TABLE IF NOT EXISTS "AppEvents" (
        "index"             INTEGER PRIMARY KEY AUTOINCREMENT,
        "guid"              TEXT UNIQUE,
        "appEventProcessed" BOOLEAN,
        "dateTimeCreated"   TEXT,
        "objectType"        TEXT,
        "objectGuid"        TEXT,
        "objectPlugin"      TEXT,
        "objectPrimaryId"   TEXT,
        "objectSecondaryId" TEXT,
        "objectForeignKey"  TEXT,
        "objectIndex"       TEXT,
        "objectIsNew"       BOOLEAN,
        "objectIsArchived"  BOOLEAN,
        "objectStatusColumn" TEXT,
        "objectStatus"      TEXT,
        "appEventType"      TEXT,
        "helper1"           TEXT,
        "helper2"           TEXT,
        "helper3"           TEXT,
        "extra"             TEXT
    )
"""


# ---------------------------------------------------------------------------
# DB factory
# ---------------------------------------------------------------------------

def make_db(sleep_minutes: int = 30) -> sqlite3.Connection:
    """
    Return a fully seeded in-memory SQLite connection with DevicesView built.

    Builds all required tables (Devices, Events, CurrentScan, Settings) and
    calls ensure_views() so DevicesView is immediately queryable.
    """
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute(CREATE_DEVICES)
    cur.execute(CREATE_EVENTS)
    cur.execute(CREATE_CURRENT_SCAN)
    cur.execute(CREATE_SETTINGS)
    cur.execute(CREATE_SESSIONS)
    cur.execute(CREATE_ONLINE_HISTORY)
    cur.execute(
        "INSERT OR REPLACE INTO Settings (setKey, setValue) VALUES (?, ?)",
        ("NTFPRCS_sleep_time", str(sleep_minutes)),
    )
    conn.commit()
    ensure_views(cur)
    conn.commit()
    return conn


def make_history_db(dev_hist_days: int = 14,
                    tracked: str = "['devName', 'devVendor', 'devLastIP', 'devNameSource']") -> sqlite3.Connection:
    """
    Return an in-memory SQLite connection with DevicesHistory fully set up.

    Extends make_db() by adding the DevicesHistory table, indexes, and the
    AFTER UPDATE / AFTER INSERT triggers. Settings rows for DEV_HIST_DAYS
    and DEV_HIST_TRACKED are pre-inserted.

    DEV_HIST_TRACKED is stored as a Python list literal string (e.g.
    \"['devName','devVendor']\") matching the settings engine and the SQLite
    trigger's instr(..., '''field''') membership check.

    Args:
        dev_hist_days: Value for DEV_HIST_DAYS setting (0 disables tracking).
        tracked:       Python list literal string for DEV_HIST_TRACKED.
    """
    conn = make_db()
    cur = conn.cursor()
    cur.execute(
        "INSERT OR REPLACE INTO Settings (setKey, setValue) VALUES (?, ?)",
        ("DEV_HIST_DAYS", str(dev_hist_days)),
    )
    cur.execute(
        "INSERT OR REPLACE INTO Settings (setKey, setValue) VALUES (?, ?)",
        ("DEV_HIST_TRACKED", tracked),
    )
    conn.commit()
    ensure_deviceshistory_table(cur)
    conn.commit()
    ensure_deviceshistory_triggers(cur)
    conn.commit()
    return conn


def make_app_db(path: str) -> sqlite3.Connection:
    """
    Create a database file with the real schema from app.sql and return a connection.

    For tests that depend on the real constraints, or on code that opens the
    database by its path.
    """
    conn = sqlite3.connect(path)
    with open(APP_SQL_PATH, encoding="utf-8") as f:
        conn.executescript(f.read())
    return conn


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------

def minutes_ago(n: int) -> str:
    """Return a UTC timestamp string for *n* minutes ago."""
    dt = datetime.now(timezone.utc) - timedelta(minutes=n)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def now_utc() -> str:
    """Return the current UTC timestamp as a string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------------------
# Device row factory
# ---------------------------------------------------------------------------

def insert_device(
    cur,
    mac: str,
    *,
    alert_down,
    present_last_scan: int = 0,
    can_sleep: int = 0,
    last_connection: str | None = None,
    last_ip: str = "192.168.1.1",
    force_status: str | None = None,
) -> None:
    """
    Insert a minimal Devices row.

    Parameters
    ----------
    alert_down:
        Value for devAlertDown. Pass ``None`` to store SQL NULL (tests the
        IFNULL coercion regression), ``0`` for disabled, ``1`` for enabled.
    present_last_scan:
        ``1`` = device was seen last scan (about to go down transition).
        ``0`` = device was already absent last scan.
    can_sleep:
        ``1`` enables the sleeping window for this device.
    last_connection:
        ISO-8601 UTC string; defaults to 60 minutes ago when omitted.
    last_ip:
        Value stored in devLastIP.
    force_status:
        Value for devForceStatus (``'online'``, ``'offline'``, or ``None``/
        ``'dont_force'``).
    """
    cur.execute(
        """
        INSERT INTO Devices
            (devMac, devAlertDown, devPresentLastScan, devCanSleep,
             devLastConnection, devLastIP, devIsArchived, devIsNew, devForceStatus)
        VALUES (?, ?, ?, ?, ?, ?, 0, 0, ?)
        """,
        (mac, alert_down, present_last_scan, can_sleep,
         last_connection or minutes_ago(60), last_ip, force_status),
    )


def insert_session(
    conn,
    mac: str,
    connected: str | None,
    disconnected: str | None,
    *,
    still_connected: int = 0,
) -> None:
    """
    Insert one Sessions row, with the event types the scan writes for it.

    Parameters
    ----------
    connected, disconnected:
        UTC timestamp strings, or ``None`` when that event was never recorded
        (stored as ``'<missing event>'`` with a NULL time).
    still_connected:
        ``1`` = the session is still open: its disconnection is not missing, so
        both the event type and the time stay NULL.
    """
    if disconnected:
        disconnection_type = "Disconnected"
    else:
        disconnection_type = None if still_connected else "<missing event>"

    conn.execute(
        """
        INSERT INTO Sessions (sesMac, sesIp, sesEventTypeConnection, sesDateTimeConnection,
                              sesEventTypeDisconnection, sesDateTimeDisconnection, sesStillConnected)
        VALUES (?, '192.168.1.10', ?, ?, ?, ?, ?)
        """,
        (
            mac,
            "Connected" if connected else "<missing event>",
            connected,
            disconnection_type,
            disconnected,
            still_connected,
        ),
    )
    conn.commit()


def make_device_dict(mac: str = "aa:bb:cc:dd:ee:ff", **overrides) -> dict:
    """
    Return a fully-populated Devices row dict with safe defaults.

    Mirrors every column in CREATE_DEVICES so callers can be inserted
    directly via sync_insert_devices() or similar helpers.  Pass keyword
    arguments to override any individual field.

    Computed/view-only columns (devStatus, devIsSleeping, devFlapping,
    rowid, …) are intentionally absent — tests that need to verify they are
    dropped should add them after calling this function.
    """
    base = {
        "devMac":                 mac,
        "devName":                "Test Device",
        "devOwner":               "",
        "devType":                "",
        "devVendor":              "Acme",
        "devFavorite":            0,
        "devGroup":               "",
        "devComments":            "",
        "devFirstConnection":     "2024-01-01 00:00:00",
        "devLastConnection":      "2024-01-02 00:00:00",
        "devLastIP":              "192.168.1.10",
        "devPrimaryIPv4":         "192.168.1.10",
        "devPrimaryIPv6":         "",
        "devVlan":                "",
        "devForceStatus":         "",
        "devStaticIP":            0,
        "devScan":                1,
        "devLogEvents":           1,
        "devAlertEvents":         1,
        "devAlertDown":           1,
        "devCanSleep":            0,
        "devSkipRepeated":        0,
        "devLastNotification":    "",
        "devPresentLastScan":     1,
        "devIsNew":               0,
        "devLocation":            "",
        "devIsArchived":          0,
        "devParentMAC":           "",
        "devParentPort":          "",
        "devIcon":                "",
        "devGUID":                "test-guid-1",
        "devSite":                "",
        "devSSID":                "",
        "devSyncHubNode":         "node1",
        "devSourcePlugin":        "",
        "devCustomProps":         "",
        "devFQDN":                "",
        "devParentRelType":       "",
        "devReqNicsOnline":       0,
        "devMacSource":           "",
        "devNameSource":          "",
        "devFQDNSource":          "",
        "devLastIPSource":        "",
        "devVendorSource":        "",
        "devSSIDSource":          "",
        "devParentMACSource":     "",
        "devParentPortSource":    "",
        "devParentRelTypeSource": "",
        "devVlanSource":          "",
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Sync insert helper (shared by test/plugins/test_sync_insert.py and
# test/plugins/test_sync_protocol.py — mirrors sync.py's insert block)
# ---------------------------------------------------------------------------

def sync_insert_devices(
    conn: sqlite3.Connection,
    device_data: list,
    existing_macs: set | None = None,
    behavior: str = "copy-new",
) -> int:
    """
    Schema-aware device write mirroring sync.py's Mode-3 SYNC_BEHAVIOR block.

    Parameters
    ----------
    conn:
        In-memory (or real) SQLite connection with Devices and Events tables.
    device_data:
        List of device dicts as received from table_devices.json or a node log.
    existing_macs:
        Set of MAC addresses already present in Devices.  Used to compute
        genuinely new MACs for the Events INSERT and (for ``copy-new``) to
        filter write candidates.  Pass ``None`` to treat every device as new.
    behavior:
        One of ``"copy-new"`` (default), ``"carbon-copy"``, or
        ``"hub-defaults"``.

        ``copy-new``    — INSERT OR IGNORE for new MACs only (current default).
        ``carbon-copy`` — UPSERT (INSERT … ON CONFLICT DO UPDATE) for all MACs.
        ``hub-defaults``— skip write entirely; hub pipeline handles new devices
                          and their Events rows.

    Returns the number of device rows written (0 for ``hub-defaults``).
    Side-effect: inserts an Events row with eveEventType='New Device' for each
    genuinely new MAC when behavior is ``copy-new`` or ``carbon-copy``.
    """
    if not device_data or behavior == "hub-defaults":
        return 0

    cursor = conn.cursor()

    # Genuinely new MACs — drives the Events INSERT for both non-hub-defaults modes.
    new_devices = (
        [d for d in device_data if d["devMac"] not in existing_macs]
        if existing_macs is not None
        else list(device_data)
    )

    # Fire "New Device" events before the Devices INSERT pre-seeds the table.
    if new_devices:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        cursor.executemany(
            """INSERT OR IGNORE INTO Events
               (eveMac, eveIp, eveDateTime, eveEventType, eveAdditionalInfo, evePendingAlertEmail)
               VALUES (?, ?, ?, 'New Device', ?, 1)""",
            [(d["devMac"], d.get("devLastIP", ""), now, d.get("devVendor", ""))
             for d in new_devices],
        )

    if behavior == "copy-new":
        candidates = new_devices
    else:  # carbon-copy — process all devices
        candidates = list(device_data)

    if not candidates:
        conn.commit()
        return 0

    cursor.execute("PRAGMA table_info(Devices)")
    db_columns = {row[1] for row in cursor.fetchall()}

    insert_cols  = [k for k in candidates[0].keys() if k in db_columns]
    columns      = ", ".join(insert_cols)
    placeholders = ", ".join("?" for _ in insert_cols)

    if behavior == "carbon-copy":
        _CARBON_COPY_SKIP = {"devMac", "devPresentLastScan"}
        update_cols   = [col for col in insert_cols if col not in _CARBON_COPY_SKIP]
        update_clause = ", ".join(f"{col}=excluded.{col}" for col in update_cols)
        sql = (
            f"INSERT INTO Devices ({columns}) VALUES ({placeholders}) "
            f"ON CONFLICT(devMac) DO UPDATE SET {update_clause}"
        )
    else:
        sql = f"INSERT OR IGNORE INTO Devices ({columns}) VALUES ({placeholders})"

    values = [tuple(d.get(col) for col in insert_cols) for d in candidates]
    cursor.executemany(sql, values)
    conn.commit()
    return len(values)


# ---------------------------------------------------------------------------
# Assertion helpers
# ---------------------------------------------------------------------------

def down_event_macs(cur) -> set:
    """Return the set of MACs that have a 'Device Down' event row (lowercased)."""
    cur.execute("SELECT eveMac FROM Events WHERE eveEventType = 'Device Down'")
    return {r["eveMac"].lower() for r in cur.fetchall()}


def insert_device_from_dict(conn: sqlite3.Connection, device: dict) -> None:
    """Insert a device dict (as produced by make_device_dict) into Devices.

    Uses INSERT OR IGNORE so duplicate MACs are silently skipped.  Accepts any
    subset of Devices columns — only keys present in the table are written.
    """
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(Devices)")
    db_columns = {row[1] for row in cur.fetchall()}

    cols = [k for k in device.keys() if k in db_columns]
    placeholders = ", ".join("?" for _ in cols)
    col_list = ", ".join(cols)
    values = [device[c] for c in cols]

    cur.execute(
        f"INSERT OR IGNORE INTO Devices ({col_list}) VALUES ({placeholders})",
        values,
    )
    conn.commit()


def insert_pending_event(conn: sqlite3.Connection, mac: str, event_type: str, minutes_old: int) -> None:
    """Insert an Events row that still waits to be reported, dated *minutes_old* minutes ago (UTC)."""
    conn.execute(
        """
        INSERT INTO Events (eveMac, eveDateTime, eveEventType, evePendingAlertEmail)
        VALUES (?, ?, ?, 1)
        """,
        (mac, minutes_ago(minutes_old), event_type),
    )
    conn.commit()


def make_current_scan_dict(mac: str = "aa:bb:cc:dd:ee:ff", **overrides) -> dict:
    """
    Return a CurrentScan row dict with safe defaults matching the real
    schema's defaults (scanCreatesDevice=1, scanNotificationMode='normal',
    scanPresence=1 — i.e. today's unconditional behavior for a plugin that
    never heard of these columns). Pass keyword arguments to override.
    """
    base = {
        "scanMac":              mac,
        "scanLastIP":           "192.168.1.10",
        "scanVendor":           "Acme",
        "scanSourcePlugin":     "ARPSCAN",
        "scanName":             "Test Device",
        "scanLastQuery":        "2024-01-02 00:00:00",
        "scanLastConnection":   "2024-01-02 00:00:00",
        "scanSyncHubNode":      "",
        "scanSite":             "",
        "scanSSID":             "",
        "scanParentMAC":        "",
        "scanParentPort":       "",
        "scanType":             "",
        "scanCreatesDevice":    1,
        "scanNotificationMode": "normal",
        "scanPresence":         1,
    }
    base.update(overrides)
    return base


def insert_current_scan_row_from_dict(conn: sqlite3.Connection, row: dict) -> None:
    """Insert a CurrentScan row dict (as produced by make_current_scan_dict).

    No dedup/uniqueness — CurrentScan legitimately holds multiple rows per
    MAC (one per contributing plugin), unlike Devices. Accepts any subset of
    CurrentScan columns; only keys present in the table are written.
    """
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(CurrentScan)")
    db_columns = {r[1] for r in cur.fetchall()}

    cols = [k for k in row.keys() if k in db_columns]
    placeholders = ", ".join("?" for _ in cols)
    col_list = ", ".join(cols)
    values = [row[c] for c in cols]

    cur.execute(
        f"INSERT INTO CurrentScan ({col_list}) VALUES ({placeholders})",
        values,
    )
    conn.commit()


# ---------------------------------------------------------------------------
# DummyDB — minimal wrapper used by scan.session_events helpers
# ---------------------------------------------------------------------------

class DummyDB:
    """
    Minimal DB wrapper that satisfies the interface expected by
    ``session_events.insert_events()`` and related helpers.
    """

    def __init__(self, conn: sqlite3.Connection):
        self.sql = conn.cursor()
        self._conn = conn

    def commitDB(self) -> None:
        self._conn.commit()

    def read(self, query, *args):
        """Mirror database.py's Database.read(): execute a SELECT and fetch all rows."""
        self.sql.execute(query, args)
        return self.sql.fetchall()

    def get_table_as_json(self, sqlQuery, parameters=None):
        """Mirror database.py's Database.get_table_as_json(): execute a SELECT and return its rows as a json_obj."""
        return get_table_json(self.sql, sqlQuery, parameters)


# ---------------------------------------------------------------------------
# Plugin tables DDL & helpers  (used by test/server/test_plugin_history_filtering.py)
# ---------------------------------------------------------------------------

# Path to the committed app.sql, for tests that check its generated content
# against a runtime-built schema (e.g. test/db/test_plugins_table_ddl.py,
# test/db/test_plugins_tables_scan_columns.py).
APP_SQL_PATH = os.path.join(os.path.dirname(__file__), "..", "server", "db", "schema", "app.sql")

# Shared row-shape fixtures for the 9/13/27/31-column contract execute_plugin()
# parses from both a script's result file and an app-db-query/sqlite-db-query
# result set - used by test/server/test_plugin_script_result_scan_fields.py
# and test_plugin_query_data_sources_scan_fields.py, which exercise the same
# row shapes against two different data sources.
PLUGIN_RESULT_BASE_ROW = ["aa:bb:cc:dd:ee:01", "", "2026-01-01 00:00:00", "w1", "w2", "w3", "w4", "extra", "fk"]
PLUGIN_RESULT_HELP_VALUES = ["h1", "h2", "h3", "h4"]
PLUGIN_RESULT_SCAN_VALUES = [f"scan-{name}" for name in SCAN_FIELDS_NAMES]


def no_report_on(key, default=""):
    """Monkeypatch target for get_setting_value: no statuses produce Plugins_Events rows.

    Accepts `default` to match the real get_setting_value(key, default="")
    signature - process_plugin_events() calls it with an explicit
    `default=None` for the optional IMPORT_ON setting, and a mock narrower
    than the function it replaces breaks on that call with a TypeError.
    """
    if key.endswith("_REPORT_ON"):
        return []
    return default


CREATE_PLUGINS_OBJECTS = plugins_table_sql("Plugins_Objects")

CREATE_PLUGINS_EVENTS = plugins_table_sql("Plugins_Events")

CREATE_NOTIFICATIONS = """
CREATE TABLE IF NOT EXISTS "Notifications" (
    "index"           INTEGER,
    "guid"            TEXT UNIQUE,
    "dateTimeCreated" TEXT,
    "dateTimePushed"  TEXT,
    "status"          TEXT,
    "json"            TEXT,
    "text"            TEXT,
    "html"            TEXT,
    "publishedVia"    TEXT,
    "extra"           TEXT,
    PRIMARY KEY("index" AUTOINCREMENT)
);
"""


def insert_notification(
    conn,
    guid: str,
    *,
    status: str = "new",
    published_via: str | None = None,
    json_val: str = "{}",
    text: str = "t",
    html: str = "h",
) -> None:
    """
    Insert a minimal Notifications row.

    Parameters
    ----------
    status:
        Value for the status column (``'new'`` or ``'processed'``).
    published_via:
        Raw publishedVia value - a JSON array string (e.g. ``'["SMTP"]'``),
        ``""``, or ``None`` for SQL NULL.
    json_val, text, html:
        Placeholder content for the json/text/html columns.
    """
    conn.execute(
        """
        INSERT INTO Notifications (guid, dateTimeCreated, dateTimePushed, status, json, text, html, publishedVia, extra)
        VALUES (?, '2026-01-01 00:00:00', '', ?, ?, ?, ?, ?, '')
        """,
        (guid, status, json_val, text, html, published_via),
    )
    conn.commit()


CREATE_PLUGINS_HISTORY = plugins_table_sql("Plugins_History")


class PluginFakeSQL:
    """Wraps a sqlite3.Cursor to provide the interface plugin.py expects."""
    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, sql, params=None):
        if params:
            return self._cursor.execute(sql, params)
        return self._cursor.execute(sql)

    def executemany(self, sql, params_list):
        return self._cursor.executemany(sql, params_list)


class PluginFakeDB:
    """Minimal DB facade expected by process_plugin_events."""
    def __init__(self, conn):
        self.sql_connection = conn
        self.sql = PluginFakeSQL(conn.cursor())

    def get_sql_array(self, query):
        cur = self.sql_connection.cursor()
        cur.execute(query)
        return cur.fetchall()

    def commitDB(self):
        self.sql_connection.commit()


def make_plugin_db() -> tuple:
    """
    Return a (PluginFakeDB, connection) backed by an in-memory SQLite
    database with all three plugin tables created.
    """
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        CREATE_PLUGINS_OBJECTS + CREATE_PLUGINS_EVENTS + CREATE_PLUGINS_HISTORY
    )
    conn.commit()
    db = PluginFakeDB(conn)
    return db, conn


def make_plugin_dict(prefix: str, watched_columns=None) -> dict:
    """Return a minimal plugin dict compatible with process_plugin_events."""
    return {
        "unique_prefix": prefix,
        "settings": [
            {
                "function": "WATCH",
                "value": watched_columns or ["watchedValue1"],
            },
        ],
    }


def make_plugin_event_row(prefix: str, primary_id: str, secondary_id="sec",
                          watched1="val1", watched2="", watched3="",
                          watched4="", changed="2026-01-01 00:00:00",
                          extra="", user_data="", foreign_key="",
                          status="not-processed", help_val1=None, help_val4=None,
                          sync_hub_node_name=None, scan_fields=None):
    """Build a tuple mimicking a raw plugin output row (19 base columns, then the ScanFields values).

    sync_hub_node_name: pass a node name (e.g. "Node_1") to simulate a row received
    from another NetAlertX instance via the SYNC plugin, rather than a local one.

    scan_fields: optional {ScanFields attribute name: wire value} (e.g. {"name": "nas"});
    every attribute not listed carries the "null" (not supplied) sentinel.
    """
    scan_fields = scan_fields or {}
    scan_values = tuple(scan_fields.get(name, "null") for name in SCAN_FIELDS_NAMES)
    return (
        0,              # index (placeholder, not used for events)
        prefix,         # plugin
        primary_id,
        secondary_id,
        changed,        # dateTimeCreated
        changed,        # dateTimeChanged
        watched1,
        watched2,
        watched3,
        watched4,
        status,
        extra,
        user_data,
        foreign_key,
        sync_hub_node_name,
        help_val1,
        None,           # helpVal2
        None,           # helpVal3
        help_val4,
    ) + scan_values


def seed_plugin_object(cur, prefix: str, primary_id: str,
                       secondary_id="sec", watched1="val1",
                       status="watched-not-changed",
                       changed="2026-01-01 00:00:00",
                       watched2="", sync_hub_node_name=None):
    """Insert a row into Plugins_Objects to simulate a pre-existing object.

    sync_hub_node_name: pass a node name (e.g. "Node_1") to simulate a pre-existing
    object that originated from another NetAlertX instance via the SYNC plugin,
    rather than this node's own local collection.
    """
    cur.execute(
        """INSERT INTO Plugins_Objects
           (plugin, objectPrimaryId, objectSecondaryId, dateTimeCreated,
            dateTimeChanged, watchedValue1, watchedValue2, watchedValue3,
            watchedValue4, status, extra, userData, foreignKey, syncHubNodeName)
           VALUES (?, ?, ?, ?, ?, ?, ?, '', '', ?, '', '', '', ?)""",
        (prefix, primary_id, secondary_id, changed, changed, watched1, watched2, status, sync_hub_node_name),
    )


def plugin_history_rows(conn, prefix: str):
    """Return all Plugins_History rows for a given plugin prefix."""
    cur = conn.cursor()
    cur.execute(
        "SELECT * FROM Plugins_History WHERE plugin = ?", (prefix,)
    )
    return cur.fetchall()


def plugin_events_rows(conn, prefix: str):
    """Return all Plugins_Events rows for a given plugin prefix."""
    cur = conn.cursor()
    cur.execute(
        "SELECT * FROM Plugins_Events WHERE plugin = ?", (prefix,)
    )
    return cur.fetchall()


def plugin_objects_rows(conn, prefix: str):
    """Return all Plugins_Objects rows for a given plugin prefix."""
    cur = conn.cursor()
    cur.execute(
        "SELECT * FROM Plugins_Objects WHERE plugin = ?", (prefix,)
    )
    return cur.fetchall()
