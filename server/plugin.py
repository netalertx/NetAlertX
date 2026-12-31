import os
import sqlite3
import json
import subprocess
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed


# Register NetAlertX modules
import conf
from const import pluginsPath, logPath, applicationPath, reportTemplatesPath
from logger import mylog, Logger
from helper import get_file_content, get_setting, get_setting_value
from utils.datetime_utils import timeNowUTC
from app_state import updateState
from db.db_helper import write_transaction
from api import update_api
from utils.plugin_utils import (
    logEventStatusCounts,
    get_plugin_setting_obj,
    print_plugin_info,
    list_to_csv,
    combine_plugin_objects,
    resolve_wildcards_arr,
    handle_empty,
    decode_and_rename_files,
    get_sync_hub_node_name,
    primary_id_is_mac
)
from models.notification_instance import NotificationInstance
from messaging.in_app import write_notification
from models.user_events_queue_instance import UserEventsQueueInstance
from utils.crypto_utils import generate_deterministic_guid
from plugin_helper import (
    normalize_mac,
    sanitize_plugin_text,
    RESULT_COLUMN_COUNTS,
    RESULT_HELP_COLUMNS,
    scan_values_from_columns,
    SCAN_FIELDS_DB_COLUMNS,
    SCAN_FIELDS_NAMES,
    SCAN_FIELDS_TO_CURRENTSCAN_COLUMN,
)

# SQL fragments for the eighteen scan* columns on Plugins_Objects,
# Plugins_Events and Plugins_History. Built from SCAN_FIELDS_DB_COLUMNS so all four
# INSERT/UPDATE statements below list the same columns in the same order.
_SCAN_FIELDS_COLUMNS_SQL = ", ".join(f'"{column}"' for column in SCAN_FIELDS_DB_COLUMNS)
_SCAN_FIELDS_PLACEHOLDERS_SQL = ", ".join(["?"] * len(SCAN_FIELDS_DB_COLUMNS))
_SCAN_FIELDS_SET_SQL = ", ".join(f'"{column}" = ?' for column in SCAN_FIELDS_DB_COLUMNS)

# Column list for loading existing Plugins_Objects rows: the 19 base columns,
# then the scan* columns, so a loaded row has the same layout as an event row
# and does not depend on the table's physical column order.
_PLUGIN_OBJECT_BASE_COLUMNS = (
    "index", "plugin", "objectPrimaryId", "objectSecondaryId", "dateTimeCreated",
    "dateTimeChanged", "watchedValue1", "watchedValue2", "watchedValue3",
    "watchedValue4", "status", "extra", "userData", "foreignKey",
    "syncHubNodeName", "helpVal1", "helpVal2", "helpVal3", "helpVal4",
)
_PLUGIN_OBJECT_LOAD_COLUMNS_SQL = ", ".join(
    f'"{column}"' for column in _PLUGIN_OBJECT_BASE_COLUMNS + SCAN_FIELDS_DB_COLUMNS
)


# -------------------------------------------------------------------------------
class plugin_manager:
    def __init__(self, db, all_plugins):
        self.db = db
        self.all_plugins = all_plugins
        self.plugin_states = {}
        self.plugin_checks = {}

        # object cache of settings and schedules for faster lookups
        self._cache = {}
        self._build_cache()

        # Make sure log level is initialized correctly
        Logger(get_setting_value("LOG_LEVEL"))

    def _build_cache(self):
        """Build a cache of settings and schedules for faster lookups."""
        self._cache["settings"] = {
            p["unique_prefix"]: {
                "RUN": get_plugin_setting_obj(p, "RUN"),
                "CMD": get_plugin_setting_obj(p, "CMD"),
            }
            for p in self.all_plugins
        }
        self._cache["schedules"] = {s.service: s for s in conf.mySchedules}

    def clear_cache(self):
        """Force rebuild of the cache (e.g. after config reload)."""
        self._cache = {}
        self._build_cache()

    # -------------------------------------------------------------------------------
    def run_plugin_scripts(self, runType):
        # Header
        updateState("Run: Plugins")

        mylog("debug", f"[Plugins] Check if any plugins need to be executed on run type: {runType}")

        for plugin in self.all_plugins:
            shouldRun = False
            prefix = plugin["unique_prefix"]

            # 🔹 Lookup RUN setting from cache instead of calling get_plugin_setting_obj each time
            run_setting = self._cache["settings"].get(prefix, {}).get("RUN")

            if run_setting is not None and run_setting["value"] == runType:
                if runType != "schedule":
                    shouldRun = True
                elif runType == "schedule":
                    # run if overdue scheduled time
                    # 🔹 Lookup schedule from cache instead of scanning conf.mySchedules
                    schd = self._cache["schedules"].get(prefix)
                    if schd:
                        # Check if schedule overdue
                        shouldRun = schd.runScheduleCheck()

            if shouldRun:
                # Header
                updateState(f"Plugin: {prefix}")

                print_plugin_info(plugin, ["display_name"])

                # 🔹 CMD also retrieved from cache
                cmd_setting = self._cache["settings"].get(prefix, {}).get("CMD")

                print_str = cmd_setting["value"] if cmd_setting else None

                mylog("debug", f"[Plugins] CMD: {print_str}")

                execute_plugin(self.db, self.all_plugins, plugin)

                # Update plugin states in app_state
                current_plugin_state = self.get_plugin_states(prefix)  # get latest plugin state

                # mylog('debug', f'current_plugin_state: {current_plugin_state}')

                updateState(pluginsStates={prefix: current_plugin_state.get(prefix, {})})

                # update last run time
                if runType == "schedule":
                    schd = self._cache["schedules"].get(prefix)
                    if schd:
                        # note the last time the scheduled plugin run was executed
                        schd.last_run = timeNowUTC(as_string=False)

    # ===============================================================================
    # Handling of  user initialized front-end events
    # ===============================================================================
    def check_and_run_user_event(self):
        """
        Process user events from the execution queue log file and notify the user about executed events.
        """
        execution_log = UserEventsQueueInstance()

        # Track whether to show notification for executed events
        executed_events = []

        # Read the log file to get the lines
        lines = execution_log.read_log()
        if not lines:
            mylog("debug", ["[check_and_run_user_event] User Execution Queue is empty"])
            return  # Exit early if the log file is empty
        else:
            mylog("debug", "[check_and_run_user_event] Process User Execution Queue:" + ", ".join(map(str, lines)))

        for line in lines:
            # Extract event name and parameters from the log line
            columns = line.strip().split("|")[2:4]

            event, param = "", ""
            if len(columns) == 2:
                event, param = columns

            # Process each event type
            if event == "test":
                self.handle_test(param)
                executed_events.append(f"test with param {param}")
                execution_log.finalize_event("test")
            elif event == "run":
                self.handle_run(param)
                executed_events.append(f"run with param {param}")
                execution_log.finalize_event("run")
            elif event == "update_api":
                # async handling
                update_api(self.db, self.all_plugins, False, param.split(","), True)

            else:
                mylog("minimal", f"[check_and_run_user_event] WARNING: Unhandled event in execution queue: {event} | {param}")
                execution_log.finalize_event(
                    event
                )  # Finalize unknown events to remove them

        # Notify user about executed events (if applicable)
        if len(executed_events) > 0 and executed_events:
            executed_events_message = ', '.join(executed_events)
            mylog('minimal', ['[check_and_run_user_event] INFO: Executed events: ', executed_events_message])
            write_notification(f"[Ad-hoc events] Events executed: {executed_events_message}", "interrupt", timeNowUTC())

        return

    # -------------------------------------------------------------------------------
    def handle_run(self, runType):

        mylog('minimal', ['[', timeNowUTC(), '] START Run: ', runType])

        # run the plugin
        for plugin in self.all_plugins:
            if plugin["unique_prefix"] == runType:
                pluginName = plugin["unique_prefix"]

                execute_plugin(self.db, self.all_plugins, plugin)

                # Update plugin states in app_state
                current_plugin_state = self.get_plugin_states(
                    pluginName
                )  # get latest plugin state
                updateState(
                    pluginsStates={pluginName: current_plugin_state.get(pluginName, {})}
                )

        mylog('minimal', ['[', timeNowUTC(), '] END Run: ', runType])

        return

    # -------------------------------------------------------------------------------
    def handle_test(self, runType):
        mylog('minimal', ['[', timeNowUTC(), '] [Test] START Test: ', runType])

        # Prepare test samples
        sample_json = json.loads(
            get_file_content(reportTemplatesPath + "webhook_json_sample.json")
        )[0]["body"]["attachments"][0]["text"]

        # Create fake notification
        notification = NotificationInstance(self.db)
        notificationObj = notification.create(sample_json, "")

        # Run test
        self.handle_run(runType)

        # Save notification
        notificationObj.upsert()

        mylog("minimal", ["[Test] END Test: ", runType])

        return

    # -------------------------------------------------------------------------------
    def get_plugin_states(self, plugin_name=None):
        """
        Returns plugin state summary suitable for updateState(..., pluginsStates=...).
        If plugin_name is provided, only calculates stats for that plugin.
        Structure per plugin:
        {
            "lastDataChange": str,
            "totalObjects": int,
            "newObjects": int,
            "changedObjects": int,
            "stateUpdated": str
        }
        """
        sql = self.db.sql
        plugin_states = {}
        now_str = timeNowUTC()

        if plugin_name:  # Only compute for single plugin
            sql.execute(
                """
                SELECT MAX(dateTimeChanged) AS last_changed,
                    COUNT(*) AS total_objects,
                    SUM(CASE WHEN dateTimeCreated = dateTimeChanged THEN 1 ELSE 0 END) AS new_objects
                FROM Plugins_Objects
                WHERE plugin = ?
            """,
                (plugin_name,),
            )
            row = sql.fetchone()
            last_changed, total_objects, new_objects = row if row else ("", 0, 0)
            new_objects = new_objects or 0  # ensure it's int
            changed_objects = total_objects - new_objects

            plugin_states[plugin_name] = {
                "lastDataChange": last_changed or "",
                "totalObjects": total_objects or 0,
                "newObjects": new_objects or 0,
                "changedObjects": changed_objects or 0,
                "stateUpdated": now_str
            }

            # Save in memory
            self.plugin_states[plugin_name] = plugin_states[plugin_name]

        else:  # Compute for all plugins (full refresh)
            sql.execute("""
                SELECT plugin,
                    MAX(dateTimeChanged) AS last_changed,
                    COUNT(*) AS total_objects,
                    SUM(CASE WHEN dateTimeCreated = dateTimeChanged THEN 1 ELSE 0 END) AS new_objects
                FROM Plugins_Objects
                GROUP BY plugin
            """)
            for plugin, last_changed, total_objects, new_objects in sql.fetchall():
                new_objects = new_objects or 0  # ensure it's int
                changed_objects = total_objects - new_objects
                plugin_states[plugin] = {
                    "lastDataChange": last_changed or "",
                    "totalObjects": total_objects or 0,
                    "newObjects": new_objects or 0,
                    "changedObjects": changed_objects or 0,
                    "stateUpdated": now_str
                }

            # Save in memory
            self.plugin_states = plugin_states

        return plugin_states


# -------------------------------------------------------------------------------
class plugin_param:
    def __init__(self, param, plugin, db):
        mylog("debug", f"[Plugins] Resolving param: {param}")

        paramValuesCount = 1

        #  Get setting value
        if param["type"] == "setting":
            inputValue = get_setting(param["value"])

            if inputValue is not None:
                setVal = inputValue["setValue"]  # setting value
                setTyp = inputValue["setType"]  # setting type

                setTypJSN = json.loads(setTyp.replace('"', '"').replace("'", '"'))

                mylog("debug", f"[Plugins] setTyp: {setTyp}")
                mylog("debug", f"[Plugins] setTypJSN: {setTypJSN}")

                dataType = setTypJSN["dataType"]

                mylog("debug", f"[Plugins] dType: {dataType}")

                if dataType == "array":
                    # setVal is the setting's raw stored value, which for an
                    # array-type setting is its string representation (see
                    # setting_value_to_python_type()'s own isinstance(set_value, str)
                    # branch in server/helper.py) - len(setVal) on that string counts
                    # characters, not list elements, wildly inflating the
                    # timeoutMultiplier below (e.g. 35x instead of 2x for two
                    # subnets). Parse it the same way before counting.
                    if isinstance(setVal, str):
                        try:
                            paramValuesCount = len(json.loads(setVal.replace("'", '"')))
                        except json.JSONDecodeError:
                            paramValuesCount = 1
                    else:
                        paramValuesCount = len(setVal)

                if dataType in ["string", "integer", "boolean"]:
                    resolved = setVal

                elif dataType == "array":
                    #  make them safely passable to a python or linux script
                    resolved = list_to_csv(setVal)

                else:
                    mylog("none", "[Plugins] ⚠ ERROR: Parameter probably not converted.")
                    return json.dumps(setVal)

        #  Get SQL result
        if param["type"] == "sql":
            inputValue = db.get_sql_array(param["value"])

            # store number of returned values
            paramValuesCount = len(inputValue)

            #  make them safely passable to a python or linux script
            resolved = list_to_csv(inputValue)

        mylog("debug", f"[Plugins] Resolved value: {resolved}")

        #  Handle timeout multiplier if script executes multiple time
        multiplyTimeout = False
        if "timeoutMultiplier" in param and param["timeoutMultiplier"]:
            multiplyTimeout = True

        #  Handle base64 encoding
        encodeToBase64 = False
        if "base64" in param and param["base64"]:
            encodeToBase64 = True

        mylog("debug", f"[Plugins] Convert to Base64: {encodeToBase64}")
        if encodeToBase64:
            resolved = base64.b64encode(resolved.encode("ascii")).decode("ascii")
            mylog("debug", f"[Plugins] base64 value: {resolved}")

        self.resolved = resolved
        self.inputValue = inputValue
        self.base64 = encodeToBase64
        self.name = param["name"]
        self.type = param["type"]
        self.value = param["value"]
        self.paramValuesCount = paramValuesCount
        self.multiplyTimeout = multiplyTimeout


# Function to run a plugin command
def run_plugin(command, set_RUN_TIMEOUT, plugin):
    try:
        return subprocess.check_output(
            command,
            universal_newlines=True,
            stderr=subprocess.STDOUT,
            timeout=set_RUN_TIMEOUT,
        )
    except subprocess.CalledProcessError as e:
        mylog("none", [e.output])
        mylog("none", f"[Plugins] Plugin {plugin['unique_prefix']} exited non-zero - see output above, or set LOG_LEVEL=debug for more detail.")
        return None
    except subprocess.TimeoutExpired:
        mylog("none", f"[Plugins] ⚠ ERROR - TIMEOUT - the plugin {plugin['unique_prefix']} forcefully terminated as timeout reached. Increase TIMEOUT setting and scan interval.")
        return None


# -------------------------------------------------------------------------------
def _trusted_script_sql_params(local_sql_params: list, node_sql_params: list, subprocess_ok: bool) -> list:
    """Combine a script plugin's local and node-sync rows into what this cycle can trust.

    Node-sync rows (received from another NetAlertX instance via the SYNC plugin, identified
    by ".encoded."/".decoded." in the result filename) are independent of this node's own
    subprocess health and are always included. Local rows (from this node's own result file)
    are only included when the subprocess completed without crashing/timing out this cycle -
    otherwise decode_and_rename_files() may have re-read a *stale* local result file left over
    from the last successful cycle (local result files are never deleted between cycles, for
    the SYNC plugin to forward), and those rows weren't actually produced this run.
    """
    return node_sql_params + (local_sql_params if subprocess_ok else [])


def _plugin_produced_no_output(data_source: str, sql_params: list, subprocess_ok: bool) -> bool:
    """True when execute_plugin() has nothing trustworthy to pass to process_plugin_events().

    For "script", sql_params is assumed already filtered by _trusted_script_sql_params() -
    any rows still present here are trustworthy regardless of subprocess_ok, so a non-empty
    result always means "has output." An empty result still counts as a legitimate "found
    nothing this cycle" success when the subprocess didn't crash/time out, so previously-
    tracked objects can correctly transition to "missing-in-last-scan". Every other
    data_source has no subprocess step and already returns early on its own failures before
    reaching this check, so it keeps the original zero-rows-means-skip behavior.
    """
    if len(sql_params) > 0:
        return False
    return not (data_source == "script" and subprocess_ok)


def _collision_winner(group: list):
    """Pick the one event to keep from a group of events sharing an idsHash.

    Local wins outright over sync when the group is a genuine mix of both -
    a node's own direct observation of a device is authoritative over any
    remote node's view of it, regardless of timestamp. That preference only
    applies when there's something to prefer local *over*; a group that's
    local-only (the original single-local-run duplicate this mechanism was
    first built to catch) or sync-only (a same-source backlog duplicate, or
    two different SYNC nodes reporting the same device) has no cross-source
    distinction to make, so the most recently reported entry among the
    candidates wins. An exact dateTimeChanged tie breaks on each event's
    position in the original group order (earliest wins) - positions are
    recorded in one enumerate() pass rather than calling group.index(ev)
    from inside the max() key, which would re-scan the group once per
    candidate.
    """
    positions = {ev: i for i, ev in enumerate(group)}
    local_events = [ev for ev in group if not ev.syncHubNodeName]
    sync_events = [ev for ev in group if ev.syncHubNodeName]
    candidates = local_events if (local_events and sync_events) else group
    return max(candidates, key=lambda ev: (ev.changed, -positions[ev]))


def resolve_duplicate_identities(pluginEvents: list, pluginPref: str) -> list:
    """Collapse every group of events sharing an idsHash down to one winner,
    logging every discarded loser - replaces the original Sept 2026 guard,
    which rejected the plugin's *entire* run (persisting nothing, for any
    device in the batch) the instant two events shared an idsHash.

    idsHash is hash((primaryId, secondaryId)) only; it deliberately doesn't
    encode syncHubNodeName, so two events can legitimately collide without
    either side having a bug: a hub's local scan and a SYNC node both seeing
    the same device in one cycle, two different SYNC nodes seeing the same
    device, or - the case that motivated the original guard - a hub whose own
    schedule is slower than a SYNC node's delivery cadence accumulating more
    than one backlog file from that node between its own runs, with the same
    node reporting the same device across two of them. None of these should
    discard anything beyond the colliding identity itself, let alone every
    other, unrelated device happening to be in the same run's batch.
    """
    by_hash = {}
    for ev in pluginEvents:
        by_hash.setdefault(ev.idsHash, []).append(ev)

    result = []
    for group in by_hash.values():
        if len(group) == 1:
            result.append(group[0])
            continue

        winner = _collision_winner(group)
        result.append(winner)
        winner_source = repr(winner.syncHubNodeName) if winner.syncHubNodeName else "local"
        for loser in group:
            if loser is winner:
                continue
            loser_source = repr(loser.syncHubNodeName) if loser.syncHubNodeName else "local"
            mylog(
                "none",
                f"[Plugins] {pluginPref}: identity collision on "
                f"({loser.primaryId!r}, {loser.secondaryId!r}) - keeping "
                f"{winner_source} entry (watched1={winner.watched1!r}), discarding "
                f"{loser_source} entry (watched1={loser.watched1!r}, changed={loser.changed!r}).",
            )

    return result


def _query_row_to_event_params(plugin, row):
    """Build the event tuple for one app-db-query / sqlite-db-query result row.

    A row has 9, 13, 27 or 31 columns (the same shapes a script plugin may
    print: the 9 mandatory ones, plus helpVal1-4, plus the ScanFields values -
    the first fourteen, or all eighteen). The tuple has the 19 base values
    followed by the eighteen scan values, ready for plugin_object_class; values
    a row does not carry are the "null" (not supplied) sentinel. Returns None
    for a row of any other length or without a primary id.
    """
    if len(row) not in RESULT_COLUMN_COUNTS or row[0] in ["", "null"]:
        return None

    base_params = [
        0,  # "index" placeholder
        plugin["unique_prefix"],  # "plugin"
        row[0],  # "objectPrimaryId"
        handle_empty(row[1]),  # "objectSecondaryId"
        "null",  # "dateTimeCreated" placeholder
        row[2],  # "dateTimeChanged"
        row[3],  # "watchedValue1"
        row[4],  # "watchedValue2"
        handle_empty(row[5]),  # "watchedValue3"
        handle_empty(row[6]),  # "watchedValue4"
        "not-processed",  # "status" placeholder
        row[7],  # "extra"
        "null",  # "userData" placeholder
        row[8],  # "foreignKey"
        "null",  # "syncHubNodeName" - only supported with scripts
    ]

    if len(row) >= RESULT_HELP_COLUMNS:
        base_params.extend(row[9:RESULT_HELP_COLUMNS])  # "helpVal1-4"
    else:
        base_params.extend(["null"] * 4)

    base_params.extend(scan_values_from_columns(row))

    return tuple(base_params)


def execute_plugin(db, all_plugins, plugin):
    """Run the plugin's CMD setting (script or SQL), then load its result files -
    including ones received from sync nodes - into the plugin tables."""
    sql = db.sql

    # ------- necessary settings check  --------
    set = get_plugin_setting_obj(plugin, "CMD")

    #  handle missing "function":"CMD" setting
    if set is None:
        return

    set_CMD = set["value"]

    # Replace hardcoded /app paths with environment-aware path
    if "/app/server/plugins" in set_CMD:
        set_CMD = set_CMD.replace("/app/server/plugins", str(pluginsPath))
    if "/app/" in set_CMD:
        set_CMD = set_CMD.replace("/app/", f"{applicationPath}/")

    set = get_plugin_setting_obj(plugin, "RUN_TIMEOUT")

    #  handle missing "function":"<unique_prefix>_TIMEOUT" setting
    if set is None:
        set_RUN_TIMEOUT = 10
    else:
        try:
            set_RUN_TIMEOUT = int(set["value"])
        except (ValueError, TypeError, KeyError) as e:
            mylog("none", [f"[Plugins] ⚠ ERROR converting timeout for {plugin['unique_prefix']}: {e}, value was: {set.get('value')}"])
            set_RUN_TIMEOUT = 10

    #  Prepare custom params
    params = []

    if "params" in plugin:
        for param in plugin["params"]:
            tempParam = plugin_param(param, plugin, db)

            if tempParam.resolved is None:
                mylog("none", f'[Plugins] The parameter "name":"{tempParam.name}" for "value": {tempParam.value} was resolved as None')

            else:
                # params.append( [param["name"], resolved] )
                params.append([tempParam.name, tempParam.resolved])

                if tempParam.multiplyTimeout:
                    set_RUN_TIMEOUT = set_RUN_TIMEOUT * tempParam.paramValuesCount

                    mylog("debug", f'[Plugins] The parameter "name":"{param["name"]}" will multiply timeout {tempParam.paramValuesCount}x. Total timeout: {set_RUN_TIMEOUT}s')

    mylog("debug", f"[Plugins] Timeout: {set_RUN_TIMEOUT}")

    # build SQL query parameters to insert into the DB
    sqlParams = []
    local_collection_fresh = False

    # Whether the script subprocess completed without crashing/timing out.
    # Only meaningful for data_source == "script" - other data sources have
    # no subprocess step and already return early on their own failures, so
    # this stays True (unused) for them.
    subprocess_ok = True

    # script
    if plugin["data_source"] == "script":
        # ------- prepare params --------
        # prepare command from plugin settings, custom parameters
        command = resolve_wildcards_arr(set_CMD.split(), params)

        # Execute command
        mylog("verbose", f"[Plugins] Executing: {set_CMD}")
        mylog("debug", f"[Plugins] Resolved : {command}")

        # A zero exit code alone is insufficient: some scripts can leave an
        # old result file untouched. Require a newly written local result,
        # including a valid empty result.
        local_result_path = os.path.join(logPath, "plugins",
                                         f"last_result.{plugin['unique_prefix']}.log")

        def result_signature():
            try:
                stat = os.stat(local_result_path)
                return stat.st_ino, stat.st_mtime_ns, stat.st_size
            except FileNotFoundError:
                return None

        previous_result = result_signature()

        # Using ThreadPoolExecutor to handle concurrent subprocesses
        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = [
                executor.submit(run_plugin, command, set_RUN_TIMEOUT, plugin)
            ]  # Submit the command as a future

            for future in as_completed(futures):
                output = future.result()  # Get the output or error
                if output is None:
                    subprocess_ok = False
                else:
                    mylog("verbose", [f"[Plugins] Output: {output}"])

        current_result = result_signature()
        local_collection_fresh = (
            subprocess_ok and current_result is not None and current_result != previous_result
        )

        # Initialize newLines
        newLines = []

        # Create the file path
        file_dir = logPath + "/plugins"
        file_prefix = f"last_result.{plugin['unique_prefix']}"

        # Decode files, rename them, and get the list of files, this will return all files starting with the prefix, even if they are not encoded
        files_to_process = decode_and_rename_files(file_dir, file_prefix)

        # Node-sync rows (from another NetAlertX instance via the SYNC plugin) are kept
        # separate from this node's own local-subprocess rows, so a crashed/timed-out
        # local subprocess can't discard node data that has nothing to do with it -
        # see _trusted_script_sql_params().
        local_sql_params = []
        node_sql_params = []

        for filename in files_to_process:
            full_path = os.path.join(file_dir, filename)

            mylog("debug", [f'[Plugins] Processing file "{full_path}"'])

            is_node_file = ".encoded." in filename or ".decoded." in filename

            # Open the decrypted file and process its contents
            with open(full_path, "r") as f:
                newLines = f.read().split("\n")

                # if the script produced some output, clean it up to ensure it's the correct format
                # cleanup - select only lines containing a separator to filter out unnecessary data
                newLines = list(filter(lambda x: "|" in x, newLines))

                # e.g. Node_1 from last_result.<prefix>.decoded.Node_1.1.log
                tmp_SyncHubNodeName = get_sync_hub_node_name(filename)

                for line in newLines:
                    columns = line.split("|")
                    # A line has 9, 13, 27 or 31 columns (27 and 31 = the 13 plus
                    # the first fourteen / all eighteen ScanFields values, in
                    # SCAN_FIELDS_NAMES order). Any other length is a corrupted
                    # line: log it and skip it.
                    if len(columns) not in RESULT_COLUMN_COUNTS:
                        mylog("none", f"[Plugins] Wrong number of input values, must be 9, 13, 27 or 31, got {len(columns)} from: {line}")
                        continue  # Skip lines with incorrect number of columns

                    # Common part of the SQL parameters
                    base_params = [
                        0,  # "index" placeholder
                        plugin[
                            "unique_prefix"
                        ],  # "plugin" column value from the plugin dictionary
                        columns[0],  # "objectPrimaryId" value from columns list
                        columns[1],  # "objectSecondaryId" value from columns list
                        "null",  # Placeholder for "dateTimeCreated" column
                        columns[2],  # "dateTimeChanged" value from columns list
                        columns[3],  # "watchedValue1" value from columns list
                        columns[4],  # "watchedValue2" value from columns list
                        columns[5],  # "watchedValue3" value from columns list
                        columns[6],  # "watchedValue4" value from columns list
                        "not-processed",  # "status" column (placeholder)
                        columns[7],  # "extra" value from columns list
                        "null",  # Placeholder for "userData" column
                        columns[8],  # "foreignKey" value from columns list
                        tmp_SyncHubNodeName,  # Sync Hub Node name
                    ]

                    # Extend the common part with the helpVal values if there are 13 or more columns
                    if len(columns) >= RESULT_HELP_COLUMNS:
                        base_params.extend(
                            [
                                columns[9],  # "HelpVal1" value from columns list
                                columns[10],  # "HelpVal2" value from columns list
                                columns[11],  # "HelpVal3" value from columns list
                                columns[12],  # "HelpVal4" value from columns list
                            ]
                        )
                    elif len(columns) == 9:
                        # add padding
                        base_params.extend(
                            [
                                "null",  # "HelpVal1"
                                "null",  # "HelpVal2"
                                "null",  # "HelpVal3"
                                "null",  # "HelpVal4"
                            ]
                        )

                    # Add the eighteen ScanFields values. A line carries none (9/13)
                    # or only the first fourteen (27); the rest are "null" (meaning
                    # "not supplied", not "empty").
                    base_params.extend(scan_values_from_columns(columns))

                    # Create a tuple containing values to be inserted into the database.
                    # Each value corresponds to a column in the table in the order of the columns.
                    # must match the Plugins_Objects and Plugins_Events database tables and can be used as input for the plugin_object_class.

                    # Append the final parameters to the local or node-sync list
                    (node_sql_params if is_node_file else local_sql_params).append(tuple(base_params))

            # Delete only files received from other nodes (identified by .encoded. or .decoded. in the name).
            # Local result files (e.g. last_result.ARPSCAN.log) are overwritten each cycle and must
            # survive so the SYNC plugin can read and forward them to the hub.
            if is_node_file and os.path.exists(full_path):
                os.remove(full_path)
                mylog("verbose", f"[Plugins] Processed and deleted node-sync file: {full_path}")

        sqlParams = _trusted_script_sql_params(local_sql_params, node_sql_params, subprocess_ok)

    # app-db-query
    if plugin["data_source"] == "app-db-query":
        # replace single quotes wildcards
        q = set_CMD.replace("{s-quote}", "'")

        # Execute command
        mylog("verbose", f"[Plugins] Executing: {q}")

        # set_CMD should contain a SQL query
        arr = db.get_sql_array(q)

        for row in arr:
            event_params = _query_row_to_event_params(plugin, row)
            if event_params is None:
                mylog("none", "[Plugins] Skipped invalid sql result")
            else:
                sqlParams.append(event_params)

    # sqlite-db-query
    if plugin["data_source"] == "sqlite-db-query":
        # replace single quotes wildcards
        # set_CMD should contain a SQL query
        q = set_CMD.replace("{s-quote}", "'")

        # Execute command
        mylog("verbose", f"[Plugins] Executing: {q}")

        # ------- necessary settings check  --------
        set = get_plugin_setting_obj(plugin, "DB_PATH")

        #  handle missing "function":"DB_PATH" setting
        if set is None:
            mylog("none", "[Plugins] ⚠ ERROR: DB_PATH setting for plugin type sqlite-db-query missing.")
            return

        fullSqlitePath = set["value"]

        #  try attaching the sqlite DB
        try:
            sql.execute(
                "ATTACH DATABASE '" + fullSqlitePath + "' AS EXTERNAL_" + plugin["unique_prefix"]
            )
            try:
                arr = db.get_sql_array(q)
            finally:
                sql.execute("DETACH DATABASE EXTERNAL_" + plugin["unique_prefix"])

        except sqlite3.Error as e:
            mylog("none", f"[Plugins] ⚠ ERROR: DB_PATH setting ({fullSqlitePath}) for plugin {plugin['unique_prefix']}. Did you mount it correctly?")
            mylog("none", f"[Plugins] ⚠ ERROR: ATTACH DATABASE failed with SQL ERROR: {e}")
            return

        if arr is None:
            return

        for row in arr:
            event_params = _query_row_to_event_params(plugin, row)
            if event_params is None:
                mylog("none", "[Plugins] Skipped invalid sql result")
            else:
                sqlParams.append(event_params)

        # A successful query may legitimately return zero rows. Do not count
        # a nonempty result consisting entirely of invalid plugin rows.
        local_collection_fresh = not arr or bool(sqlParams)

    # check if the subprocess / SQL query failed / there was no valid output
    if _plugin_produced_no_output(plugin["data_source"], sqlParams, subprocess_ok):
        mylog("none", f'[Plugins] No output received from the plugin "{plugin["unique_prefix"]}"')

    else:
        mylog("verbose", f"[Plugins] SUCCESS for {plugin['unique_prefix']} received {len(sqlParams)} entries")
        # mylog('debug',   ['[Plugins] sqlParam entries: ', sqlParams])

        # create objects
        process_plugin_events(db, plugin, sqlParams, local_collection_ok=subprocess_ok)

        # update API endpoints
        endpoints = [
            "plugins_events",
            "plugins_objects",
            "plugins_history",
            "appevents",
        ]

        # check if we need to update devices api endpoint as well to prevent long user waits on Loading...
        userUpdatedDevices = UserEventsQueueInstance().has_update_devices()

        mylog("verbose", f"[Plugins] Should I update API (userUpdatedDevices): {userUpdatedDevices}")

        if userUpdatedDevices:
            endpoints += ["devices"]

        update_api(db, all_plugins, True, endpoints, userUpdatedDevices)

    # A successful local collection establishes freshness even when an empty
    # SQLite result skips event processing. Synced rows alone do not count.
    if plugin.get("plugin_type") == "device_scanner" and local_collection_fresh:
        updateState(pluginsStates={
            plugin["unique_prefix"]: {
                "lastSuccessTimestamp": int(timeNowUTC(as_string=False).timestamp())
            }
        })

    return


# -------------------------------------------------------------------------------
# Check if watched values changed for the given plugin
def process_plugin_events(db, plugin, plugEventsArr, local_collection_ok: bool = True):
    """Reconcile plugEventsArr against existing Plugins_Objects rows for this plugin.

    local_collection_ok: False means this node's own local collection failed this
    cycle (e.g. a crashed script subprocess) - existing objects with no
    syncHubNodeName (this node's own, not a remote SYNC node's) are left untouched
    by the missing-in-last-scan transition below, since we have no trustworthy
    information about them this cycle, not evidence they're actually gone. Always
    True for data sources with no subprocess step (app-db-query, sqlite-db-query).
    """
    sql = db.sql

    # Access the connection from the DB instance
    conn = db.sql_connection

    pluginPref = plugin["unique_prefix"]

    mylog("verbose", f"[Plugins] Processing        : {pluginPref}")

    try:
        with write_transaction(conn):
            pluginObjects = []
            pluginEvents = []

            #  Create plugin objects from existing database entries
            plugObjectsArr = db.get_sql_array(
                f"SELECT {_PLUGIN_OBJECT_LOAD_COLUMNS_SQL} FROM Plugins_Objects where plugin = '" + str(pluginPref) + "'"
            )

            for obj in plugObjectsArr:
                pluginObjects.append(plugin_object_class(plugin, obj))

            # create plugin objects from events - will be processed to find existing objects
            for eve in plugEventsArr:
                pluginEvents.append(plugin_object_class(plugin, eve))

            mylog("debug", f"[Plugins] Existing objects from Plugins_Objects: {len(pluginObjects)}")
            mylog("debug", f"[Plugins] Logged events from the plugin run    : {len(pluginEvents)}")

            # Resolve any identity collision (two events sharing an idsHash -
            # same-source backlog duplicate, cross-source duplicate, or two
            # different SYNC nodes reporting the same device) down to one
            # winner per identity, logging every loser - see
            # resolve_duplicate_identities()'s docstring. Never rejects the
            # run's batch; a run with no collision is unaffected.
            pluginEvents = resolve_duplicate_identities(pluginEvents, pluginPref)

            # idsHash -> index into pluginObjects, built once so the reconciliation
            # passes below are O(len(pluginEvents) + len(pluginObjects)) instead of
            # O(len(pluginEvents) * len(pluginObjects)). At production scale (10k+
            # devices, tens of thousands of Plugins_Objects rows for a single
            # plugin) the any()/nested-loop version this replaced was a real
            # quadratic cost paid on every plugin run.
            object_index_by_hash = {obj.idsHash: i for i, obj in enumerate(pluginObjects)}

            #  Loop thru all current events and update the status to "exists" if the event matches an existing object
            index = 0
            for tmpObjFromEvent in pluginEvents:
                #  compare hash of the IDs for uniqueness
                if tmpObjFromEvent.idsHash in object_index_by_hash:
                    pluginEvents[index].status = "exists"
                index += 1

            # Loop thru events and check if the ones that exist have changed in the watched columns
            # if yes update status accordingly
            index = 0
            for tmpObjFromEvent in pluginEvents:
                if tmpObjFromEvent.status == "exists":
                    #  compare hash of the changed watched columns for uniqueness - make sure you compare the values with the same idsHash before checking watchedHash
                    matchedObj = pluginObjects[object_index_by_hash[tmpObjFromEvent.idsHash]]
                    if matchedObj.watchedHash != tmpObjFromEvent.watchedHash:
                        pluginEvents[index].status = "watched-changed"

                    else:
                        pluginEvents[index].status = "watched-not-changed"
                index += 1

            # Track objects whose state actually changed this cycle
            # (only these will be recorded in Plugins_History)
            changed_this_cycle = set()

            # Objects left completely untouched below because local collection
            # failed this cycle - excluded from every persistence list further
            # down, not just the missing-transition. Without this, a local object
            # still carrying status "new" from its creation cycle (not yet
            # reconfirmed by a second successful local cycle) would be unchanged
            # by every loop below and fall into objects_to_insert again -
            # Plugins_Objects has no UNIQUE constraint on (plugin, objectPrimaryId,
            # objectSecondaryId), only an autoincrement index, so that silently
            # creates a duplicate row instead of failing loudly.
            preserved_local_hashes = set()

            # idsHash set for this cycle's events, built once so the missing-check
            # below is a set lookup instead of a nested scan over pluginEvents.
            event_hashes = {e.idsHash for e in pluginEvents}

            # Loop thru events and check if previously available objects are missing
            for tmpObj in pluginObjects:
                # Local collection failed this cycle - a local-origin object (no
                # syncHubNodeName) has no trustworthy information this cycle, so
                # leave it exactly as-is rather than infer it's missing. A remote
                # (SYNC-delivered) object is unaffected by this node's own
                # subprocess health and still reconciles normally below.
                if not local_collection_ok and not tmpObj.syncHubNodeName:
                    preserved_local_hashes.add(tmpObj.idsHash)
                    continue

                if tmpObj.idsHash not in event_hashes:
                    # if wasn't missing before, mark as changed
                    if tmpObj.status != "missing-in-last-scan":
                        tmpObj.changed = timeNowUTC()
                        tmpObj.status = "missing-in-last-scan"
                        changed_this_cycle.add(tmpObj.idsHash)
                    # mylog('debug', [f'[Plugins] Missing from last scan (PrimaryID | SecondaryID): {tmpObj.primaryId} | {tmpObj.secondaryId}'])

            # Merge existing plugin objects with newly discovered ones and update existing ones with new values
            for tmpObjFromEvent in pluginEvents:
                # set "new" status for new objects and append
                if tmpObjFromEvent.status == "not-processed":
                    # This is a new object as it was not discovered as "exists" previously
                    tmpObjFromEvent.status = "new"
                    changed_this_cycle.add(tmpObjFromEvent.idsHash)

                    pluginObjects.append(tmpObjFromEvent)
                # update data of existing objects
                else:
                    obj_index = object_index_by_hash.get(tmpObjFromEvent.idsHash)
                    if obj_index is not None:
                        plugObj = pluginObjects[obj_index]
                        if (
                            plugObj.status == "missing-in-last-scan" or tmpObjFromEvent.status == "watched-changed"
                        ):
                            changed_this_cycle.add(tmpObjFromEvent.idsHash)
                        pluginObjects[obj_index] = combine_plugin_objects(
                            plugObj, tmpObjFromEvent
                        )
                        # idsHash doesn't encode syncHubNodeName, so a remote
                        # event can collide here with a preserved (untouched)
                        # local object's identity - the merge above just
                        # replaced it with a fresh, trustworthy, event-sourced
                        # object, so it must no longer be treated as "left
                        # untouched" by the persistence loop below.
                        preserved_local_hashes.discard(tmpObjFromEvent.idsHash)

            # Update the DB
            # ----------------------------
            # Update the Plugin_Objects
            # Create lists to hold the data for bulk insertion
            objects_to_insert = []
            events_to_insert = []
            history_to_insert = []
            objects_to_update = []

            # only generate events that we want to be notified on (we only need to do this once as all plugObj have the same prefix)
            statuses_to_report_on = get_setting_value(pluginPref + "_REPORT_ON")

            for plugObj in pluginObjects:
                # Left untouched above because local collection failed this cycle -
                # don't re-persist it at all, not even as a no-op update (see
                # preserved_local_hashes).
                if plugObj.idsHash in preserved_local_hashes:
                    continue

                #  keep old createdTime time if the plugObj already was created before.
                # A freshly built event object (index == 0) has no real dateTimeCreated
                # yet (plugObj.created is the "null" placeholder - see base_params in
                # execute_plugin()), so changed stands in for it. A DB-loaded row -
                # including a stale duplicate frozen at status "new" - already has a
                # real dateTimeCreated and must keep it, not have it stomped by today's
                # changed timestamp on every reconciliation pass.
                createdTime = (
                    plugObj.changed if plugObj.status == "new" and not plugObj.index else plugObj.created
                )
                # Column order: the 18 base values, the eighteen ScanFields
                # values, then objectGuid (no Index).
                scan_field_values = tuple(getattr(plugObj, name) for name in SCAN_FIELDS_NAMES)

                values = (
                    plugObj.pluginPref,
                    plugObj.primaryId,
                    plugObj.secondaryId,
                    createdTime,
                    plugObj.changed,
                    plugObj.watched1,
                    plugObj.watched2,
                    plugObj.watched3,
                    plugObj.watched4,
                    plugObj.status,
                    plugObj.extra,
                    plugObj.userData,
                    plugObj.foreignKey,
                    plugObj.syncHubNodeName,
                    plugObj.helpVal1,
                    plugObj.helpVal2,
                    plugObj.helpVal3,
                    plugObj.helpVal4,
                ) + scan_field_values + (plugObj.objectGUID,)

                # plugObj.index is the real Plugins_Objects autoincrement PK for an
                # object loaded from the DB at the top of this function, and the
                # literal placeholder 0 for one freshly built from this cycle's own
                # event (see base_params in execute_plugin()). status == "new" alone
                # isn't enough to mean "needs an INSERT" - a stale duplicate row
                # (Plugins_Objects has no UNIQUE constraint on identity, only the
                # autoincrement index) can already have a real index yet still carry
                # a frozen "new" status if object_index_by_hash's one-index-per-hash
                # map happened to point at a different duplicate this cycle. Without
                # this check, that row's status never changes it away from "new"
                # either, so it would be inserted again as a brand new row every
                # single cycle, forever, instead of updated in place.
                if plugObj.status == "new" and not plugObj.index:
                    objects_to_insert.append(values)
                else:
                    objects_to_update.append(
                        values + (plugObj.index,)
                    )  # Include index for UPDATE

                # Report only on an actual transition this cycle, not on every cycle a
                # reportable status happens to still hold - matching history_to_insert's
                # existing changed_this_cycle gate just below. Without this, any object
                # whose status change is "sticky" (never re-evaluated once set, e.g.
                # missing-in-last-scan) - most of all a stale duplicate idsHash row
                # object_index_by_hash never looks up again (see the objects_to_insert
                # guard above) - would re-generate a Plugins_Events row, and therefore a
                # fresh user notification, on every single cycle forever instead of once
                # on the transition that actually earned it.
                if plugObj.status in statuses_to_report_on and plugObj.idsHash in changed_this_cycle:
                    events_to_insert.append(values)

                # Only record history for objects that actually changed this cycle
                if plugObj.idsHash in changed_this_cycle:
                    history_to_insert.append(values)

            mylog("debug", f"[Plugins] pluginEvents      count: {len(pluginEvents)}")
            mylog("debug", f"[Plugins] pluginObjects     count: {len(pluginObjects)}")

            mylog("debug", f"[Plugins] events_to_insert  count: {len(events_to_insert)}")
            mylog("debug", f"[Plugins] history_to_insert count: {len(history_to_insert)}")
            mylog("debug", f"[Plugins] objects_to_insert count: {len(objects_to_insert)}")
            mylog("debug", f"[Plugins] objects_to_update count: {len(objects_to_update)}")

            mylog("trace", f"[Plugins] objects_to_update: {objects_to_update}")
            mylog("trace", f"[Plugins] events_to_insert: {events_to_insert}")
            mylog("trace", f"[Plugins] history_to_insert: {history_to_insert}")

            logEventStatusCounts("pluginEvents", pluginEvents)
            logEventStatusCounts("pluginObjects", pluginObjects)

            # Bulk insert objects
            if objects_to_insert:
                sql.executemany(
                    f"""
                    INSERT INTO Plugins_Objects
                    ("plugin", "objectPrimaryId", "objectSecondaryId", "dateTimeCreated",
                    "dateTimeChanged", "watchedValue1", "watchedValue2", "watchedValue3",
                    "watchedValue4", "status", "extra", "userData", "foreignKey", "syncHubNodeName",
                    "helpVal1", "helpVal2", "helpVal3", "helpVal4",
                    {_SCAN_FIELDS_COLUMNS_SQL},
                    "objectGuid")
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, {_SCAN_FIELDS_PLACEHOLDERS_SQL}, ?)
                    """,
                    objects_to_insert,
                )

            # Bulk update objects
            if objects_to_update:
                sql.executemany(
                    f"""
                    UPDATE Plugins_Objects
                    SET "plugin" = ?, "objectPrimaryId" = ?, "objectSecondaryId" = ?, "dateTimeCreated" = ?,
                        "dateTimeChanged" = ?, "watchedValue1" = ?, "watchedValue2" = ?, "watchedValue3" = ?,
                        "watchedValue4" = ?, "status" = ?, "extra" = ?, "userData" = ?, "foreignKey" = ?, "syncHubNodeName" = ?,
                        "helpVal1" = ?, "helpVal2" = ?, "helpVal3" = ?, "helpVal4" = ?,
                        {_SCAN_FIELDS_SET_SQL},
                        "objectGuid" = ?
                    WHERE "index" = ?
                    """,
                    objects_to_update,
                )

            # Bulk insert events
            if events_to_insert:
                sql.executemany(
                    f"""
                    INSERT INTO Plugins_Events
                    ("plugin", "objectPrimaryId", "objectSecondaryId", "dateTimeCreated",
                    "dateTimeChanged", "watchedValue1", "watchedValue2", "watchedValue3",
                    "watchedValue4", "status", "extra", "userData", "foreignKey", "syncHubNodeName",
                    "helpVal1", "helpVal2", "helpVal3", "helpVal4",
                    {_SCAN_FIELDS_COLUMNS_SQL},
                    "objectGuid")
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, {_SCAN_FIELDS_PLACEHOLDERS_SQL}, ?)
                    """,
                    events_to_insert,
                )

            # Bulk insert history entries
            if history_to_insert:
                sql.executemany(
                    f"""
                    INSERT INTO Plugins_History
                    ("plugin", "objectPrimaryId", "objectSecondaryId", "dateTimeCreated",
                    "dateTimeChanged", "watchedValue1", "watchedValue2", "watchedValue3",
                    "watchedValue4", "status", "extra", "userData", "foreignKey", "syncHubNodeName",
                    "helpVal1", "helpVal2", "helpVal3", "helpVal4",
                    {_SCAN_FIELDS_COLUMNS_SQL},
                    "objectGuid")
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, {_SCAN_FIELDS_PLACEHOLDERS_SQL}, ?)
                    """,
                    history_to_insert,
                )

    except Exception as e:
        mylog("none", f"[Plugins] ⚠ ERROR: {e}")
        raise

    # Perform database table mapping if enabled for the plugin
    # get_setting_value(default=None) distinguishes "IMPORT_ON never declared"
    # (None, always import) from "declared and turned off" (falsy). Gate is
    # scoped to CurrentScan specifically - it must not skip mapping to any
    # other destination table.
    import_on_key = pluginPref + "_IMPORT_ON"
    import_on = get_setting_value(import_on_key, default=None)
    import_disabled = import_on is not None and not import_on
    skip_currentscan_promotion = import_disabled and plugin.get("mapped_to_table") == "CurrentScan"

    if skip_currentscan_promotion:
        mylog("debug", f"[Plugins] {import_on_key} is disabled - skipping table mapping for {pluginPref} this run")
    elif len(pluginEvents) > 0 and "mapped_to_table" in plugin:
        # Initialize an empty list to store SQL parameters.
        sqlParams = []

        # Get the database table name from the 'mapped_to_table' key in the 'plugin' dictionary.
        dbTable = plugin["mapped_to_table"]

        # Log a debug message indicating the mapping of objects to the database table.
        mylog("debug", f"[Plugins] Mapping objects to database table: {dbTable}")

        # {target column: [database_column_definitions entries feeding it]}
        definitionsByTarget = _group_definitions_by_target(plugin["database_column_definitions"])

        columnsStr = ", ".join(f'"{target}"' for target in definitionsByTarget)
        valuesStr = ", ".join("?" for _ in definitionsByTarget)

        # Destination CurrentScan columns that hold a MAC address.
        # scanMac is normally already lowercase by this point - plugin_object_class.__init__
        # (below) normalizes objectPrimaryId via primary_id_is_mac(), and every current
        # CurrentScan-mapped plugin declares "type": "device_mac"/"device_name_mac" on that
        # column - so this is defense-in-depth for a plugin that omits that type annotation.
        # scanParentMAC has no equivalent upstream normalization at all (primary_id_is_mac()
        # only ever checks objectPrimaryId), so this is the only place it gets normalized.
        _MAC_COLUMNS = ("scanMac", "scanParentMAC")

        # Targets already warned about during this call, so a conflicting
        # config logs once per run instead of once per row.
        conflict_warned_targets = set()

        # Build one tuple of SQL values per plugin event, in the same order as columnsStr.
        for plgEv in pluginEvents:
            tmpList = []

            for target, definitions in definitionsByTarget.items():
                values = _resolve_target_values(pluginPref, target, definitions, plgEv, conflict_warned_targets)

                if dbTable == "CurrentScan" and target in _MAC_COLUMNS:
                    values = [normalize_mac(value) if value and value != "null" else value for value in values]

                tmpList.extend(values)

            # Append the mapped values to the list 'sqlParams' as a tuple.
            sqlParams.append(tuple(tmpList))

        # Generate the SQL INSERT query using the collected information.
        q = f"INSERT OR IGNORE INTO {dbTable} ({columnsStr}) VALUES ({valuesStr})"

        # Log a debug message showing the generated SQL query for mapping.
        mylog("debug", f"[Plugins] SQL query for mapping: {q}")
        mylog("debug", f"[Plugins] SQL sqlParams for mapping: {sqlParams}")

        with write_transaction(conn):
            sql.executemany(q, sqlParams)

        # perform scan if mapped to CurrentScan table
        if dbTable == "CurrentScan":
            updateState(
                "Process scan: True", None, None, None, None, True
            )  # set processScan = True in the appState

    elif plugin.get("mapped_to_table") == "CurrentScan":
        # No pluginEvents this cycle (a legitimate empty result, not skipped by
        # IMPORT_ON above) - there are no rows to INSERT, but scan/presence
        # processing must still run so devices this plugin tracks can transition
        # to missing/offline instead of silently freezing at their last state.
        mylog("debug", f"[Plugins] No new CurrentScan rows for {pluginPref} this run - requesting scan processing anyway")
        updateState("Process scan: True", None, None, None, None, True)

    return


# Maps a database_column_definitions "column" name to the plugin_object_class
# attribute that holds its value. The eighteen scan* columns (scanName, ...)
# map to the ScanFields attribute that feeds them (name, ...).
_COLUMN_ATTR_MAP = {
    "index": "index",
    "plugin": "pluginPref",
    "objectPrimaryId": "primaryId",
    "objectSecondaryId": "secondaryId",
    "dateTimeCreated": "created",
    "dateTimeChanged": "changed",
    "watchedValue1": "watched1",
    "watchedValue2": "watched2",
    "watchedValue3": "watched3",
    "watchedValue4": "watched4",
    "userData": "userData",
    "extra": "extra",
    "status": "status",
    "syncHubNodeName": "syncHubNodeName",
    "helpVal1": "helpVal1",
    "helpVal2": "helpVal2",
    "helpVal3": "helpVal3",
    "helpVal4": "helpVal4",
    **{column: name for name, column in SCAN_FIELDS_TO_CURRENTSCAN_COLUMN.items()},
}


# CurrentScan defaults of the three import-behavior columns (see PLUGINS_IMPORT_BEHAVIOR.md).
_IMPORT_BEHAVIOR_DEFAULTS = {
    "scanPresence": 1,
    "scanCreatesDevice": 1,
    "scanNotificationMode": "normal",
}


# The four new-device flag columns are nullable with no default: NULL means "use
# the NEWDEV_* setting" (see PLUGINS_IMPORT_BEHAVIOR.md).
_NULLABLE_FLAG_COLUMNS = ("scanFavorite", "scanStaticIP", "scanIsNew", "scanIsArchived")


def _group_definitions_by_target(column_definitions):
    """Return {target column: [definitions feeding it]} for the entries that map to a table column.

    A definition's target is its explicit "mapped_to_column", or, for one of
    the eighteen scan* columns (scanName, ...), the CurrentScan column of the
    same name. Definitions with neither are not mapped and are skipped.
    """
    definitions_by_target = {}

    for definition in column_definitions:
        target = definition.get("mapped_to_column")

        if target is None and definition.get("column") in SCAN_FIELDS_DB_COLUMNS:
            target = definition["column"]

        if target is None:
            continue

        definitions_by_target.setdefault(target, []).append(definition)

    return definitions_by_target


def _resolve_column_value(definition, plgEv):
    """Return the value(s) one database_column_definitions entry contributes for one event.

    Normally that is the event attribute named by "column" (if it is a known
    column), followed by the static "mapped_to_column_data" value (if
    declared) - both, not either/or. This has always been able to return
    two values for one column (e.g. a legacy "helpVal1" entry that also
    carries mapped_to_column_data); no shipped plugin does that today, and
    changing that long-standing behavior is out of scope here.

    The one exception is a scan* column (e.g. "scanPresence"): before
    ScanFields, a "column" paired with a static value was always a
    placeholder like "Dummy" that no attribute lookup recognized, so only
    the static branch ever fired. Now that scan* column names resolve to a
    real attribute too, a dedicated-field definition combining one with a
    static value - a shape this PR's own docs show as valid - would
    otherwise return two values for the one SQL placeholder reserved for
    its target column, raising "Incorrect number of bindings" on every row.
    For a scan* column specifically, the static value is used alone.
    """
    is_scan_column = definition["column"] in SCAN_FIELDS_DB_COLUMNS
    mapped_data = definition.get("mapped_to_column_data")
    has_static_value = mapped_data is not None and "value" in mapped_data

    if is_scan_column and has_static_value:
        return [mapped_data["value"]]

    values = []
    attribute_name = _COLUMN_ATTR_MAP.get(definition["column"])
    if attribute_name is not None:
        values.append(getattr(plgEv, attribute_name))
    if has_static_value:
        values.append(mapped_data["value"])
    return values


def _resolve_target_values(plugin_pref, target, definitions, plgEv, warned_targets):
    """Return the value(s) one event contributes to one target column.

    An import-behavior column (scanPresence, scanCreatesDevice,
    scanNotificationMode) fed *only* by dedicated ScanFields field(s) that the
    row left genuinely unset ("null") gets its CurrentScan default, since a
    non-0/1 value would fail the column's CHECK and the "INSERT OR IGNORE"
    would then drop the whole row silently. A column with a legacy
    helpVal/watchedValue mapping present - whether or not a dedicated field
    is *also* declared for it - keeps its original semantics: its value
    reaches the INSERT unchanged. This must be "no legacy definition at
    all", not just "at least one dedicated definition" - otherwise simply
    adding a dedicated database_column_definitions entry alongside an
    existing legacy mapping (e.g. mid-migration, before a plugin's script
    is updated to actually populate the dedicated field) would silently
    change that still-legacy-only producer's own rows from "fails the CHECK,
    row dropped" to "defaulted to 1/'normal'" - a real behavior change for
    an existing plugin that never asked for one, from a config edit alone.

    Only the "null" sentinel defaults - not "". On the dedicated side, ""
    is a real, explicitly-supplied value, never "not supplied" (matching
    _resolve_dedicated_vs_legacy_value's own dedicated_is_supplied check,
    which is `!= "null"`, not `not in ("", "null")`). The real ScanFields
    API can never actually emit "" for presence/createsDevice (
    _serialize_scan_field only ever writes "1"/"0"/"null" for them), so an
    explicit "" reaching here is already a malformed/invalid value - it
    must fail the column's CHECK and drop that one row, the same safe
    failure mode an invalid legacy value already gets, not be silently
    rescued into the most-permissive default (presence=1/createsDevice=1).

    A new-device flag column (scanFavorite, scanStaticIP, scanIsNew,
    scanIsArchived) has no default to substitute: a value that is "null" or
    "" reaches the INSERT as SQL NULL, meaning "not supplied". Unlike the
    import-behavior columns "" counts as not supplied here too, since these
    columns have no earlier semantics to preserve.
    """
    values = _select_target_values(plugin_pref, target, definitions, plgEv, warned_targets)

    if target in _NULLABLE_FLAG_COLUMNS:
        return [None if value in ("null", "") else value for value in values]

    fed_only_by_dedicated_fields = all(d["column"] in SCAN_FIELDS_DB_COLUMNS for d in definitions)

    if target in _IMPORT_BEHAVIOR_DEFAULTS and fed_only_by_dedicated_fields:
        default = _IMPORT_BEHAVIOR_DEFAULTS[target]
        values = [default if value == "null" else value for value in values]

    return values


def _select_target_values(plugin_pref, target, definitions, plgEv, warned_targets):
    """Pick the value(s) for one target column from the definitions feeding it.

    A target is normally fed by one definition. If a config feeds it from
    both a dedicated ScanFields field and a legacy helpVal/watchedValue slot,
    the two are reconciled into one value. Any other multi-definition setup is
    a config mistake: the first definition wins so the INSERT keeps exactly
    one value per column.
    """
    if len(definitions) == 1:
        return _resolve_column_value(definitions[0], plgEv)

    dedicated = [d for d in definitions if d["column"] in SCAN_FIELDS_DB_COLUMNS]
    legacy = [d for d in definitions if d["column"] not in SCAN_FIELDS_DB_COLUMNS]

    if len(dedicated) == 1 and len(legacy) == 1:
        return [_resolve_dedicated_vs_legacy_value(plugin_pref, target, dedicated[0], legacy[0], plgEv, warned_targets)]

    return _resolve_column_value(definitions[0], plgEv)


def _resolve_dedicated_vs_legacy_value(plugin_pref, target, dedicated_definition, legacy_definition, plgEv, warned_targets):
    """Pick the value for a target fed by both a dedicated ScanFields field and a legacy slot.

    Decided per row: the dedicated value wins when this row supplied it,
    otherwise the legacy value is used. "Not supplied" is spelled differently
    on each side: the dedicated side uses "null" ("" is a real value there),
    the legacy side uses "" or "null". When both are supplied and differ, the
    dedicated value wins and a warning is logged once per plugin and target
    (tracked in warned_targets).
    """
    # Routed through _resolve_column_value (not a bare attribute read) so a
    # static mapped_to_column_data on the dedicated definition itself is
    # respected here too, consistent with every other call site.
    dedicated_values = _resolve_column_value(dedicated_definition, plgEv)
    dedicated_value = dedicated_values[0] if dedicated_values else "null"
    legacy_values = _resolve_column_value(legacy_definition, plgEv)
    legacy_value = legacy_values[0] if legacy_values else ""

    dedicated_is_supplied = dedicated_value != "null"
    legacy_is_supplied = legacy_value not in ("", "null")

    if not dedicated_is_supplied:
        return legacy_value

    values_conflict = legacy_is_supplied and str(legacy_value) != str(dedicated_value)
    warn_key = (plugin_pref, target)

    if values_conflict and warn_key not in warned_targets:
        warned_targets.add(warn_key)
        mylog(
            "none",
            f"[Plugins] {plugin_pref}: a dedicated ScanFields field and a legacy "
            f"helpVal/watchedValue slot both map to \"{target}\" and disagree "
            f"(dedicated={dedicated_value!r}, legacy={legacy_value!r}). "
            "The dedicated value is used - remove the legacy mapped_to_column entry.",
        )

    return dedicated_value


# Maps a database_column_definitions "column" name to the plugin_object_class
# attribute that gets sanitized by default (see plugin_object_class.__init__).
_SANITIZE_COLUMN_MAP = {
    "objectPrimaryId": "primaryId",
    "objectSecondaryId": "secondaryId",
    "watchedValue1": "watched1",
    "watchedValue2": "watched2",
    "watchedValue3": "watched3",
    "watchedValue4": "watched4",
    "extra": "extra",
    "helpVal1": "helpVal1",
    "helpVal2": "helpVal2",
    "helpVal3": "helpVal3",
    "helpVal4": "helpVal4",
}


# -------------------------------------------------------------------------------
class plugin_object_class:
    def __init__(self, plugin, objDbRow):
        """Wrap one Plugins_Objects row (base columns, helpVal1-4, then the ScanFields values) as attributes."""
        self.index = objDbRow[0]
        self.pluginPref = objDbRow[1]
        self.primaryId = objDbRow[2]
        if self.primaryId and primary_id_is_mac(plugin):
            self.primaryId = normalize_mac(self.primaryId)
        self.secondaryId = objDbRow[3]
        self.created = objDbRow[4]  # can be null
        self.changed = objDbRow[5]  # never null (data coming from plugin)
        self.watched1 = objDbRow[6]
        self.watched2 = objDbRow[7]
        self.watched3 = objDbRow[8]
        self.watched4 = objDbRow[9]
        self.status = objDbRow[10]
        self.extra = objDbRow[11]
        self.userData = objDbRow[12]
        self.foreignKey = objDbRow[13]
        self.syncHubNodeName = objDbRow[14]
        self.helpVal1 = objDbRow[15]
        self.helpVal2 = objDbRow[16]
        self.helpVal3 = objDbRow[17]
        self.helpVal4 = objDbRow[18]

        # ScanFields values sit at positions 19-36, in SCAN_FIELDS_NAMES order.
        # Each is "null" (not supplied), "0"/"1" (presence/createsDevice) or a
        # string. A row stored before the scan* columns existed holds SQL NULL,
        # which reads as "null" too.
        for offset, name in enumerate(SCAN_FIELDS_NAMES):
            value = objDbRow[19 + offset]
            setattr(self, name, "null" if value is None else value)

        # Sanitize plugin-sourced text fields by default (defense-in-depth
        # against a plugin persisting HTML-dangerous content) - skip a field
        # only if its config.json entry declares "allow_raw_text": true.
        for col in plugin.get("database_column_definitions", []):
            attr = _SANITIZE_COLUMN_MAP.get(col.get("column"))
            if attr is None or col.get("allow_raw_text"):
                continue
            raw_value = getattr(self, attr)
            sanitized = sanitize_plugin_text(raw_value)
            if sanitized != raw_value:
                mylog(
                    "none",
                    f"[Plugins] {plugin['unique_prefix']}.{col['column']} sanitized (HTML/control chars stripped): {raw_value!r} -> {sanitized!r}",
                )
            setattr(self, attr, sanitized)

        # foreignKey has no database_column_definitions entry of its own (no
        # config flag to attach an opt-out to), so it's sanitized unconditionally.
        if self.foreignKey:
            sanitized = sanitize_plugin_text(self.foreignKey)
            if sanitized != self.foreignKey:
                mylog(
                    "none",
                    f"[Plugins] {plugin['unique_prefix']}.foreignKey sanitized (HTML/control chars stripped): {self.foreignKey!r} -> {sanitized!r}",
                )
            self.foreignKey = sanitized

        # Always sanitize every ScanFields value, like foreignKey: the
        # config-driven loop above doesn't cover them and they offer no
        # "allow_raw_text" opt-out. presence/createsDevice are included here
        # too (not just SCAN_FIELDS_STRING_NAMES) - the "0"/"1"/"null"
        # constraint on their wire values only holds for output produced by
        # Plugin_Object.write()'s own _serialize_scan_field(); a hand-written
        # result file (or any other row reaching this constructor, e.g. a
        # malformed/malicious one) isn't bound by that, and these two values
        # can still be displayed raw in the Plugin View if a plugin's config
        # sets "show": true on a scanPresence/scanCreatesDevice column with
        # no CurrentScan mapping to constrain it via CHECK.
        for name in SCAN_FIELDS_NAMES:
            raw_value = getattr(self, name)
            sanitized = sanitize_plugin_text(raw_value)
            if sanitized != raw_value:
                mylog(
                    "none",
                    f"[Plugins] {plugin['unique_prefix']}.{name} sanitized (HTML/control chars stripped): {raw_value!r} -> {sanitized!r}",
                )
            setattr(self, name, sanitized)

        self.objectGUID = generate_deterministic_guid(
            self.pluginPref, self.primaryId, self.secondaryId
        )

        # Check if self.status is valid
        if self.status not in [
            "exists",
            "watched-changed",
            "watched-not-changed",
            "new",
            "not-processed",
            "missing-in-last-scan",
        ]:
            raise ValueError(
                f"Invalid status value for plugin object ({self.pluginPref}|{self.primaryId}|{self.watched1}) invalid status: {self.status} on objDbRow:",
                objDbRow,
            )

        # Hashing the pair, not their concatenation - str(primaryId) + str(secondaryId)
        # would make ("ab", "c") and ("a", "bc") produce the identical string "abc"
        # and therefore the identical hash, wrongly treating two distinct identities
        # as one (and, since resolve_duplicate_identities() groups events by this
        # same idsHash, wrongly treating them as a collision to resolve between).
        self.idsHash = str(hash((str(self.primaryId), str(self.secondaryId))))

        self.watchedClmns = []
        self.watchedIndxs = []

        setObj = get_plugin_setting_obj(plugin, "WATCH")

        # hash for comapring watched value changes
        indexNameColumnMapping = [
            (6, "watchedValue1"),
            (7, "watchedValue2"),
            (8, "watchedValue3"),
            (9, "watchedValue4"),
        ]
        indexAttrMapping = {
            6: "watched1",
            7: "watched2",
            8: "watched3",
            9: "watched4",
        }

        if setObj is not None:
            self.watchedClmns = setObj["value"]

            for clmName in self.watchedClmns:
                for mapping in indexNameColumnMapping:
                    if clmName == mapping[1]:
                        self.watchedIndxs.append(mapping[0])

        # Use the sanitized watched1-4 attributes, not the raw objDbRow values,
        # so two events exposing the same sanitized value hash identically.
        tmp = ""
        for indx in self.watchedIndxs:
            tmp += str(getattr(self, indexAttrMapping[indx]))

        self.watchedHash = str(hash(tmp))

    def __repr__(self):
        attrs = vars(self)
        return (
            "<PluginObject " + ", ".join(f"{k}={v!r}" for k, v in attrs.items()) + ">"
        )
