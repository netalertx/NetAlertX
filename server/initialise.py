import os
from pytz import timezone, all_timezones, UnknownTimeZoneError
from cron_converter import Cron
from pathlib import Path
import datetime
import json
import shutil
import re
import uuid

# Register NetAlertX libraries
import conf
from const import fullConfPath, fullConfFolder, default_tz, applicationPath
from db.db_upgrade import ensure_views
from helper import getBuildTimeStampAndVersion, collect_lang_strings, updateSubnets, generate_random_string
from utils.datetime_utils import timeNowUTC, ensure_future_datetime
from app_state import updateState
from logger import mylog
from api import update_api
from scheduler import schedule_class
from plugin import plugin_manager, print_plugin_info
from utils.plugin_utils import get_plugins_configs, get_set_value_for_init
from messaging.in_app import write_notification
from utils.plugin_utils import list_to_csv

# ===============================================================================
# Language helpers
# ===============================================================================

_LANGUAGES_JSON = os.path.join(
    applicationPath, "front", "php", "templates", "language", "language_definitions", "languages.json"
)


def _load_language_display_names():
    """Return a JSON-serialised list of display names from languages.json.

    Falls back to a hardcoded English-only list on any error so that
    the settings page is never broken by a missing/corrupt file.
    """
    try:
        with open(_LANGUAGES_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
        names = [entry["display"] for entry in data["languages"]]
        return json.dumps(names)
    except Exception as e:
        mylog("none", [f"[languages] Failed to load languages.json, using fallback: {e}"])
        return '["English (en_us)"]'


#: Permissive default kept deliberately for a documented migration window, so
#: nothing relying on today's undocumented behaviour breaks on upgrade. Note
#: that once this release writes it into an instance's own app.conf, that saved
#: value wins over any later change to this literal - tightening it for an
#: already-upgraded instance needs a real migration, not just a new default.
CORS_ORIGINS_DEFAULT = ["*"]

#: Settings-UI widget for CORS_ORIGINS: an editable list of origin strings.
CORS_ORIGINS_WIDGET = '{"dataType":"array","elements":[{"elementType":"input","elementOptions":[{"placeholder":"https://example.com"},{"suffix":"_in"},{"cssClasses":"col-sm-10"},{"prefillValue":"null"}],"transformers":[]},{"elementType":"button","elementOptions":[{"sourceSuffixes":["_in"]},{"separator":""},{"cssClasses":"col-xs-12"},{"onClick":"addList(this,false)"},{"getStringKey":"Gen_Add"}],"transformers":[]},{"elementType":"select","elementHasInputValue":1,"elementOptions":[{"multiple":"true"},{"readonly":"true"},{"editable":"true"}],"transformers":[]},{"elementType":"button","elementOptions":[{"sourceSuffixes":[]},{"separator":""},{"cssClasses":"col-xs-6"},{"onClick":"removeAllOptions(this)"},{"getStringKey":"Gen_Remove_All"}],"transformers":[]},{"elementType":"button","elementOptions":[{"sourceSuffixes":[]},{"separator":""},{"cssClasses":"col-xs-6"},{"onClick":"removeFromList(this)"},{"getStringKey":"Gen_Remove_Last"}],"transformers":[]}]}'   # noqa: E501 - inline JSON


# ===============================================================================
# Initialise user defined values
# ===============================================================================
# -------------------------------------------------------------------------------
# managing application settings, ensuring SQL safety for user input, and updating internal configuration lists
def ccd(
    key,
    default,
    config_dir,
    name,
    inputtype,
    options,
    group,
    events=None,
    desc="",
    setJsonMetadata=None,
    overrideTemplate=None,
    forceDefault=False,
    overriddenByEnv=0,
    all_plugins=[],
):
    """
    Create or update a configuration setting entry and synchronise it across
    in-memory config, plugin settings, and SQL-safe storage structures.

    This function is responsible for:
    - Resolving a setting value from defaults or existing config
    - Sanitising text inputs for SQL safety
    - Propagating updates into plugin configuration structures when
      overridden by environment variables
    - Maintaining both raw and SQL-safe representations of settings
    - Storing optional JSON metadata alongside settings entries

    Parameters:
        key (str): Unique identifier for the setting.
        default (any): Default value used if no existing config value exists.
        config_dir (dict): Dictionary holding current runtime configuration.
        name (str): Human-readable name of the setting.
        inputtype (str): Type of input (e.g. "text", "number", etc.).
        options (list|str): Allowed options or configuration constraints.
        group (str): Logical grouping/category of the setting.
        events (list, optional): Events triggered by changes to this setting.
        desc (str, optional): Human-readable description of the setting.
        setJsonMetadata (dict, optional): Additional metadata stored as JSON.
        overrideTemplate (dict, optional): Template overrides (currently unused).
        forceDefault (bool, optional): If True, ignores existing config value.
        overriddenByEnv (int, optional): Flag indicating environment override.
        all_plugins (list, optional): Plugin list for propagating updates.

    Returns:
        any: The resolved configuration value after processing.

    Side Effects:
        - Updates config_dir in-place
        - Updates conf.mySettings and conf.mySettingsSQLsafe
        - Updates plugin setting values if overridden by environment
        - Adds/updates metadata entries for non-metadata keys
    """
    if events is None:
        events = []
    if setJsonMetadata is None:
        setJsonMetadata = {}
    if overrideTemplate is None:
        overrideTemplate = {}

    # Use default initialization value
    result = default

    # Use existing value if already supplied, otherwise default value is used
    if forceDefault is False and key in config_dir:
        result = config_dir[key]

    # Single quotes might break SQL queries, replacing them
    if inputtype == "text":
        result = result.replace("'", "{s-quote}")

    # Add to config_dir and update plugin value if overridden by environment
    if overriddenByEnv == 1:
        config_dir[key] = result
        for plugin in all_plugins:
            pref = plugin["unique_prefix"]

            for set in plugin["settings"]:
                setFunction = set["function"]
                # Setting code name / key
                plugKey = pref + "_" + setFunction

                if plugKey == key:
                    set["value"] = result

    #  prepare SQL for DB update
    # Create the tuples
    sql_safe_tuple = (
        key,
        name,
        desc,
        str(inputtype),
        options,
        str(result),
        group,
        str(events),
        overriddenByEnv,
    )
    settings_tuple = (
        key,
        name,
        desc,
        inputtype,
        options,
        result,
        group,
        str(events),
        overriddenByEnv,
    )

    # Update or append the tuples in the lists
    conf.mySettingsSQLsafe = update_or_append(
        conf.mySettingsSQLsafe, sql_safe_tuple, key
    )
    conf.mySettings = update_or_append(conf.mySettings, settings_tuple, key)

    # Save metadata in dummy setting if not a metadata key
    if "__metadata" not in key:
        metadata_tuple = (
            f"{key}__metadata",
            "metadata name",
            "metadata desc",
            '{"dataType":"json", "elements": [{"elementType" : "textarea", "elementOptions" : [{"readonly": "true"}] ,"transformers": []}]}',
            "[]",
            json.dumps(setJsonMetadata),
            group,
            "[]",
            overriddenByEnv,
        )
        conf.mySettingsSQLsafe = update_or_append(
            conf.mySettingsSQLsafe, metadata_tuple, f"{key}__metadata"
        )
        conf.mySettings = update_or_append(
            conf.mySettings, metadata_tuple, f"{key}__metadata"
        )

    return result


# -------------------------------------------------------------------------------
# Function to find and update the existing key in the list
def update_or_append(settings_list, item_tuple, key):
    if settings_list is None:
        settings_list = []

    for index, item in enumerate(settings_list):
        if item[0] == key:
            mylog("trace", ["[Import Config] OLD TUPLE  : ", item])
            # Keep values marked as "_KEEP_" in existing entries
            updated_tuple = tuple(
                new_val if new_val != "_KEEP_" else old_val
                for old_val, new_val in zip(item, item_tuple)
            )
            mylog("trace", ["[Import Config] NEW TUPLE  : ", updated_tuple])
            settings_list[index] = updated_tuple
            mylog("trace", ["[Import Config] FOUND key : ", key])
            return settings_list

    # Append the item only if no values are "_KEEP_"
    if "_KEEP_" not in item_tuple:
        settings_list.append(item_tuple)
        mylog("trace", ["[Import Config] ADDED key : ", key])
    else:
        mylog("none", ["[Import Config] Skipped saving _KEEP_ for key : ", key])

    return settings_list


# -------------------------------------------------------------------------------


def _cors_origins_from_env():
    """Return the origins an operator set via the CORS_ORIGINS environment variable.

    Returns ``None`` when the variable is unset or contains no usable entry, so
    a saved Settings value keeps winning in that case.
    """
    raw = os.environ.get("CORS_ORIGINS", "")
    origins = [entry.strip().rstrip("/") for entry in raw.split(",") if entry.strip()]
    return origins or None


def register_cors_origins_setting(config_dir):
    """Register CORS_ORIGINS as a normal Settings-UI value, honouring the env var.

    The environment variable still wins outright when set, flowing in through
    ccd()'s existing overriddenByEnv path so an operator already using it keeps
    working unchanged.
    """
    env_origins = _cors_origins_from_env()
    overridden = env_origins is not None

    return ccd(
        "CORS_ORIGINS",
        env_origins if overridden else CORS_ORIGINS_DEFAULT,
        config_dir,
        "Allowed CORS origins",
        CORS_ORIGINS_WIDGET,
        "[]",
        "General",
        forceDefault=overridden,
        overriddenByEnv=1 if overridden else 0,
    )


def importConfigs(pm, db, all_plugins):
    sql = db.sql

    # get config file name
    config_file = Path(fullConfPath)

    # Only import file if the file was modified since last import.
    # this avoids time zone issues as we just compare the previous timestamp to the current time stamp

    # rename settings that have changed names due to code cleanup and migration to plugins
    # renameSettings(config_file)

    fileModifiedTime = os.path.getmtime(config_file)

    mylog("debug", ["[Import Config] checking config file "])
    mylog("debug", ["[Import Config] lastImportedConfFile     :", conf.lastImportedConfFile],)
    mylog("debug", ["[Import Config] fileModifiedTime         :", fileModifiedTime])

    if (fileModifiedTime == conf.lastImportedConfFile) and all_plugins is not None:
        mylog("debug", ["[Import Config] skipping config file import"])
        return pm, all_plugins, False

    # rename legacy column references only when the config file actually changed
    renameColumnReferences(config_file)

    # Header
    updateState("Import config", showSpinner=True)

    # remove all plugin language strings
    sql.execute("DELETE FROM Plugins_Language_Strings;")
    db.commitDB()

    mylog("debug", ["[Import Config] importing config file"])
    conf.mySettings = []  # reset settings
    conf.mySettingsSQLsafe = []  # same as above but safe to be passed into a SQL query

    # User values loaded from now
    c_d = read_config_file(config_file)

    # Import setting if found in the dictionary

    # General
    # ----------------------------------------
    # ccd(key, default, config_dir, name, inputtype, options, group, events=[], desc = "", regex = "", setJsonMetadata = {}, overrideTemplate = {})

    conf.LOADED_PLUGINS = ccd(
        "LOADED_PLUGINS",
        [],
        c_d,
        "Loaded plugins",
        '{"dataType":"array","elements":[{"elementType":"select","elementHasInputValue":1,"elementOptions":[{"multiple":"true","orderable":"true"}],"transformers":[]},{"elementType":"button","elementOptions":[{"sourceSuffixes":[]},{"separator":""},{"cssClasses":"col-xs-12"},{"onClick":"selectChange(this)"},{"getStringKey":"Gen_Change"}],"transformers":[]}]}',  # noqa: E501
        "[]",
        "General",
    )
    conf.DEEP_SLEEP = ccd(
        "DEEP_SLEEP",
        False,
        c_d,
        "Deep Sleep",
        """{"dataType": "boolean","elements": [{"elementType": "input","elementOptions": [{ "type": "checkbox" }],"transformers": []}]}""",
        "[]",
        "General",
    )
    conf.DISCOVER_PLUGINS = ccd(
        "DISCOVER_PLUGINS",
        True,
        c_d,
        "Discover plugins",
        """{"dataType": "boolean","elements": [{"elementType": "input","elementOptions": [{ "type": "checkbox" }],"transformers": []}]}""",
        "[]",
        "General",
    )
    conf.CHECK_VERSION = ccd(
        "CHECK_VERSION",
        True,
        c_d,
        "Check for new version",
        """{"dataType": "boolean","elements": [{"elementType": "input","elementOptions": [{ "type": "checkbox" }],"transformers": []}]}""",
        "[]",
        "General",
    )
    conf.SCAN_SUBNETS = ccd(
        "SCAN_SUBNETS",
        ["192.168.1.0/24 --interface=eth1", "192.168.1.0/24 --interface=eth0"],
        c_d,
        "Subnets to scan",
        """{"dataType": "array","elements": [{"elementType": "input","elementOptions": [{"placeholder": "192.168.1.0/24 --interface=eth1"},{"suffix": "_in"},{"cssClasses": "col-sm-10"},{"prefillValue": "null"}],"transformers": []},{"elementType": "button","elementOptions": [{"sourceSuffixes": ["_in"]},{"separator": ""},{"cssClasses": "col-xs-12"},{"onClick": "addList(this, false)"},{"getStringKey": "Gen_Add"}],"transformers": []},{"elementType": "select","elementHasInputValue": 1,"elementOptions": [{"multiple": "true"},{"readonly": "true"},{"editable": "true"}],"transformers": []},{"elementType": "button","elementOptions": [{"sourceSuffixes": []},{"separator": ""},{"cssClasses": "col-xs-6"},{"onClick": "removeAllOptions(this)"},{"getStringKey": "Gen_Remove_All"}],"transformers": []},{"elementType": "button","elementOptions": [{"sourceSuffixes": []},{"separator": ""},{"cssClasses": "col-xs-6"},{"onClick": "removeFromList(this)"},{"getStringKey": "Gen_Remove_Last"}],"transformers": []}]}""",   # noqa: E501 - inline JSON
        "[]",
        "General",
    )
    conf.LOG_LEVEL = ccd(
        "LOG_LEVEL",
        "verbose",
        c_d,
        "Log verboseness",
        '{"dataType":"string", "elements": [{"elementType" : "select", "elementOptions" : [] ,"transformers": []}]}',
        "['none', 'minimal', 'verbose', 'debug', 'trace']",
        "General",
    )
    conf.TIMEZONE = ccd(
        "TIMEZONE",
        default_tz,
        c_d,
        "Time zone",
        '{"dataType":"string", "elements": [{"elementType" : "input", "elementOptions" : [] ,"transformers": []}]}',
        "[]",
        "General",
    )
    conf.PLUGINS_KEEP_HIST = ccd(
        "PLUGINS_KEEP_HIST",
        250,
        c_d,
        "Keep history entries",
        '{"dataType":"integer", "elements": [{"elementType" : "input", "elementOptions" : [{"type": "number"}] ,"transformers": []}]}',
        "[]",
        "General",
    )
    conf.REPORT_DASHBOARD_URL = ccd(
        "REPORT_DASHBOARD_URL",
        "update_REPORT_DASHBOARD_URL_setting",
        c_d,
        "NetAlertX URL",
        '{"dataType":"string", "elements": [{"elementType" : "input", "elementOptions" : [] ,"transformers": []}]}',
        "[]",
        "General",
    )
    conf.BACKEND_API_URL = ccd(
        "BACKEND_API_URL",
        "/server",
        c_d,
        "API URL",
        '{"dataType":"string", "elements": [{"elementType" : "input", "elementOptions" : [] ,"transformers": []}]}',
        "[]",
        "General",
    )
    conf.DAYS_TO_KEEP_EVENTS = ccd(
        "DAYS_TO_KEEP_EVENTS",
        90,
        c_d,
        "Delete events days",
        '{"dataType":"integer", "elements": [{"elementType" : "input", "elementOptions" : [{"type": "number"}] ,"transformers": []}]}',
        "[]",
        "General",
    )
    conf.DEV_HIST_DAYS = ccd(
        "DEV_HIST_DAYS",
        1,
        c_d,
        "Device history retention (days)",
        '{"dataType":"integer", "elements": [{"elementType" : "input", "elementOptions" : [{"type": "number"}] ,"transformers": []}]}',
        "[]",
        "General",
        desc="Number of days to retain device change history. Set to 0 to completely disable the auditing engine.",
    )
    conf.DEV_HIST_TRACKED = ccd(
        "DEV_HIST_TRACKED",
        ['devMac', 'devName', 'devOwner', 'devType', 'devVendor', 'devFavorite', 'devGroup', 'devComments', 'devLastIP', 'devFQDN', 'devPrimaryIPv4', 'devPrimaryIPv6', 'devVlan', 'devForceStatus', 'devStaticIP', 'devScan', 'devAlertDown', 'devCanSleep', 'devSkipRepeated', 'devLocation', 'devIsArchived', 'devParentMAC', 'devParentPort', 'devParentRelType', 'devReqNicsOnline', 'devIcon', 'devSite', 'devSSID', 'devSyncHubNode'],  # noqa: E501
        c_d,
        "Device history tracked fields",
        '{"dataType":"array","elements":[{"elementType":"select","elementHasInputValue":1,"elementOptions":[{"multiple":"true","orderable":"true"}],"transformers":[]},{"elementType":"button","elementOptions":[{"sourceSuffixes":[]},{"separator":""},{"cssClasses":"col-xs-12"},{"onClick":"selectChange(this)"},{"getStringKey":"Gen_Change"}],"transformers":[]}]}',  # noqa: E501
        list_to_csv(['devMac', 'devName', 'devOwner', 'devType', 'devVendor', 'devFavorite', 'devGroup', 'devComments', 'devLastIP', 'devFQDN', 'devPrimaryIPv4', 'devPrimaryIPv6', 'devVlan', 'devForceStatus', 'devStaticIP', 'devScan', 'devAlertDown', 'devCanSleep', 'devSkipRepeated', 'devLocation', 'devIsArchived', 'devParentMAC', 'devParentPort', 'devParentRelType', 'devReqNicsOnline', 'devIcon', 'devSite', 'devSSID', 'devSyncHubNode', 'devSourcePlugin', 'devMacSource', 'devNameSource', 'devFQDNSource', 'devLastIPSource', 'devVendorSource', 'devSSIDSource', 'devParentMACSource', 'devParentPortSource', 'devParentRelTypeSource', 'devVlanSource', 'devCustomProps']),  # noqa: E501
        "General",
        desc="List of Devices column names to monitor for changes. Add or remove field names to control what gets audited.",
    )
    conf.HRS_TO_KEEP_NEWDEV = ccd(
        "HRS_TO_KEEP_NEWDEV",
        0,
        c_d,
        "Keep new devices for",
        '{"dataType":"integer", "elements": [{"elementType" : "input", "elementOptions" : [{"type": "number"}] ,"transformers": []}]}',
        "[]",
        "General",
    )
    conf.HRS_TO_KEEP_OFFDEV = ccd(
        "HRS_TO_KEEP_OFFDEV",
        0,
        c_d,
        "Keep offline devices for",
        '{"dataType":"integer", "elements": [{"elementType" : "input", "elementOptions" : [{"type": "number"}] ,"transformers": []}]}',
        "[]",
        "General",
    )
    conf.CLEAR_NEW_FLAG = ccd(
        "CLEAR_NEW_FLAG",
        0,
        c_d,
        "Clear new flag",
        '{"dataType":"integer", "elements": [{"elementType" : "input", "elementOptions" : [{"type": "number"}] ,"transformers": []}]}',
        "[]",
        "General",
    )
    conf.PRAGMA_JOURNAL_SIZE_LIMIT = ccd(
        "PRAGMA_JOURNAL_SIZE_LIMIT",
        50,
        c_d,
        "WAL size limit (MB)",
        '{"dataType":"integer", "elements": [{"elementType" : "input", "elementOptions" : [{"type": "number"}] ,"transformers": []}]}',
        "[]",
        "General",
    )
    conf.REFRESH_FQDN = ccd(
        "REFRESH_FQDN",
        False,
        c_d,
        "Refresh FQDN",
        """{"dataType": "boolean","elements": [{"elementType": "input","elementOptions": [{ "type": "checkbox" }],"transformers": []}]}""",
        "[]",
        "General",
    )
    conf.API_CUSTOM_SQL = ccd(
        "API_CUSTOM_SQL",
        "SELECT * FROM Devices WHERE devPresentLastScan = 0",
        c_d,
        "Custom endpoint",
        '{"dataType":"string", "elements": [{"elementType" : "input", "elementOptions" : [] ,"transformers": []}]}',
        "[]",
        "General",
    )
    conf.VERSION = ccd(
        "VERSION",
        "",
        c_d,
        "Version",
        '{"dataType":"string", "elements": [{"elementType" : "input", "elementOptions" : [{ "readonly": "true" }] ,"transformers": []}]}',
        "",
        "General",
    )
    conf.NETWORK_DEVICE_TYPES = ccd(
        "NETWORK_DEVICE_TYPES",
        [
            "AP",
            "Access Point",
            "Gateway",
            "Firewall",
            "Hypervisor",
            "Powerline",
            "Switch",
            "WLAN",
            "PLC",
            "Router",
            "USB LAN Adapter",
            "USB WIFI Adapter",
            "internet",
        ],
        c_d,
        "Network device types",
        '{"dataType":"array","elements":[{"elementType":"input","elementOptions":[{"placeholder":"Enter value"},{"suffix":"_in"},{"cssClasses":"col-sm-10"},{"prefillValue":"null"}],"transformers":[]},{"elementType":"button","elementOptions":[{"sourceSuffixes":["_in"]},{"separator":""},{"cssClasses":"col-xs-12"},{"onClick":"addList(this,false)"},{"getStringKey":"Gen_Add"}],"transformers":[]},{"elementType":"select",	"elementHasInputValue":1,"elementOptions":[{"multiple":"true"},{"readonly":"true"},{"editable":"true"}],"transformers":[]},{"elementType":"button","elementOptions":[{"sourceSuffixes":[]},{"separator":""},{"cssClasses":"col-xs-6"},{"onClick":"removeAllOptions(this)"},{"getStringKey":"Gen_Remove_All"}],"transformers":[]},{"elementType":"button","elementOptions":[{"sourceSuffixes":[]},{"separator":""},{"cssClasses":"col-xs-6"},{"onClick":"removeFromList(this)"},{"getStringKey":"Gen_Remove_Last"}],"transformers":[]}]}',   # noqa: E501 - inline JSON
        "[]",
        "General",
    )
    conf.GRAPHQL_PORT = ccd(
        "GRAPHQL_PORT",
        20212,
        c_d,
        "GraphQL port",
        '{"dataType":"integer", "elements": [{"elementType" : "input", "elementOptions" : [{"type": "number"}] ,"transformers": []}]}',
        "[]",
        "General",
    )
    conf.API_TOKEN = ccd(
        "API_TOKEN",
        "t_" + generate_random_string(20),
        c_d,
        "API token",
        '{"dataType": "string","elements": [{"elementType": "input","elementHasInputValue": 1,"elementOptions": [{ "cssClasses": "col-xs-12" }],"transformers": []},{"elementType": "button","elementOptions": [{ "getStringKey": "Gen_Generate" },{ "customParams": "API_TOKEN" },{ "onClick": "generateApiToken(this, 20)" },{ "cssClasses": "col-xs-12" }],"transformers": []}]}',   # noqa: E501 - inline JSON
        "[]",
        "General",
    )
    conf.CORS_ORIGINS = register_cors_origins_setting(c_d)
    conf.SYNC_node_name = ccd(
        "SYNC_node_name",
        "NAX-" + str(uuid.uuid4()).split('-')[0],
        c_d,
        "Sync node name",
        '{"dataType": "string","elements": [{"elementType": "input","elementHasInputValue": 1,"elementOptions": [{ "cssClasses": "col-xs-12" }],"transformers": []},{"elementType": "button","elementOptions": [{ "getStringKey": "Gen_Generate" },{ "customParams": "SYNC_node_name" },{ "onClick": "generateNaxNodeName(this)" },{ "cssClasses": "col-xs-12" }],"transformers": []}]}',   # noqa: E501 - inline JSON
        "[]",
        "General",
    )

    # UI
    conf.UI_LANG = ccd(
        "UI_LANG",
        "English (en_us)",
        c_d,
        "Language Interface",
        '{"dataType":"string", "elements": [{"elementType" : "select", "elementOptions" : [] ,"transformers": []}]}',
        _load_language_display_names(),  # derived from languages.json
        "UI",
    )

    #  Init timezone in case it changed and handle invalid values
    try:
        if conf.TIMEZONE not in all_timezones:
            raise UnknownTimeZoneError(f"Invalid timezone: {conf.TIMEZONE}")
        conf.tz = timezone(conf.TIMEZONE)
    except UnknownTimeZoneError:
        conf.tz = timezone(default_tz)  # Init Default
        conf.TIMEZONE = ccd(
            "TIMEZONE", conf.tz, c_d, "_KEEP_", "_KEEP_", "[]", "General"
        )
        mylog("none", [f"[Config] Invalid timezone '{conf.TIMEZONE}', defaulting to {default_tz}."],)

    # TODO cleanup later ----------------------------------------------------------------------------------
    # init all time values as we have timezone - all this shoudl be moved into plugin/plugin settings
    conf.time_started = timeNowUTC(as_string=False)
    conf.plugins_once_run = False

    # timestamps of last execution times
    conf.startTime = conf.time_started
    now_minus_24h = conf.time_started - datetime.timedelta(hours=24)

    # set these times to the past to force the first run
    conf.last_scan_run = now_minus_24h
    conf.last_version_check = now_minus_24h

    # TODO cleanup later ----------------------------------------------------------------------------------

    # reset schedules
    conf.mySchedules = []

    # Format and prepare the list of subnets
    conf.userSubnets = updateSubnets(conf.SCAN_SUBNETS)

    # Plugins START
    # -----------------

    # necessary_plugins = ['UI', 'CUSTPROP', 'HEARTBEAT' ,'DBCLNP', 'INTRNT','MAINT','NEWDEV', 'SETPWD', 'SYNC', 'VNDRPDT', 'WORKFLOWS']
    necessary_plugins = [
        "UI",
        "CUSTPROP",
        "DBCLNP",
        "INTRNT",
        "MAINT",
        "NEWDEV",
        "SETPWD",
        "SYNC",
        "VNDRPDT",
        "WORKFLOWS",
    ]
    # make sure necessary plugins are loaded
    conf.LOADED_PLUGINS += [
        plugin for plugin in necessary_plugins if plugin not in conf.LOADED_PLUGINS
    ]

    all_plugins = get_plugins_configs(conf.DISCOVER_PLUGINS)

    mylog("none", ["[Config] Plugins: Number of all plugins (including not loaded): ", len(all_plugins),],)

    plugin_indexes_to_remove = []
    all_plugins_prefixes = []  # to init the LOADED_PLUGINS setting with correct options
    loaded_plugins_prefixes = []  # to init the LOADED_PLUGINS setting with correct initially selected values

    #  handle plugins
    index = 0
    for plugin in all_plugins:
        # Header on the frontend and the app_state.json
        updateState(f"Check plugin ({index}/{len(all_plugins)})")

        index += 1

        pref = plugin["unique_prefix"]

        all_plugins_prefixes.append(pref)

        # The below lines are used to determine if the plugin should be loaded, or skipped based on user settings (conf.LOADED_PLUGINS)
        # ...or based on if is already enabled, or if the default configuration loads the plugin (RUN function != disabled )

        # get run value (computationally expensive)
        plugin_run = get_set_value_for_init(plugin, c_d, "RUN")

        # only include loaded plugins, and the ones that are enabled
        if (
            pref in conf.LOADED_PLUGINS or plugin_run != "disabled" or plugin_run is None
        ):
            print_plugin_info(plugin, ["display_name", "description"])

            stringSqlParams = []

            # collect plugin level language strings
            stringSqlParams = collect_lang_strings(plugin, pref, stringSqlParams)

            for set in plugin["settings"]:
                setFunction = set["function"]
                # Setting code name / key
                key = pref + "_" + setFunction

                # set.get() - returns None if not found, set["options"] raises error
                #  ccd(key, default, config_dir, name, inputtype, options, group, events=[], desc = "", setJsonMetadata = {}):
                v = ccd(
                    key,
                    set["default_value"],
                    c_d,
                    set["name"][0]["string"],
                    set["type"],
                    str(set.get("options", [])),
                    group=pref,
                    events=set.get("events"),
                    desc=set["description"][0]["string"],
                    setJsonMetadata=set,
                )

                # Save the user defined value into the object
                set["value"] = v

                # Now check for popupForm inside elements → elementOptions
                elements = set.get("type", {}).get("elements", [])
                for element in elements:
                    for option in element.get("elementOptions", []):
                        if "popupForm" in option:
                            for popup_entry in option["popupForm"]:
                                popup_pref = (
                                    key + "_popupform_" + popup_entry.get("function", "")
                                )
                                stringSqlParams = collect_lang_strings(
                                    popup_entry, popup_pref, stringSqlParams
                                )

                # Collect settings related language strings
                # Creates an entry with key, for example ARPSCAN_CMD_name
                stringSqlParams = collect_lang_strings(
                    set, pref + "_" + set["function"], stringSqlParams
                )

            # Collect column related language strings
            for clmn in plugin.get("database_column_definitions", []):
                # Creates an entry with key, for example ARPSCAN_Object_PrimaryID_name
                stringSqlParams = collect_lang_strings(
                    clmn, pref + "_" + clmn.get("column", ""), stringSqlParams
                )

            #  bulk-import language strings
            sql.executemany(
                """INSERT INTO Plugins_Language_Strings (languageCode, stringKey, stringValue, extra) VALUES (?, ?, ?, ?)""",
                stringSqlParams,
            )

        else:
            # log which plugins to remove
            index_to_remove = 0
            for plugin in all_plugins:
                if plugin["unique_prefix"] == pref:
                    break
                index_to_remove += 1

            plugin_indexes_to_remove.append(index_to_remove)

    # remove plugin at index_to_remove from list
    # Sort the list of indexes in descending order to avoid index shifting issues
    plugin_indexes_to_remove.sort(reverse=True)
    for indx in plugin_indexes_to_remove:
        pref = all_plugins[indx]["unique_prefix"]
        mylog("none", [f"[Config] ⛔ Unloading {pref}"])
        all_plugins.pop(indx)

    # all_plugins has now only initialized plugins, get all prefixes
    for plugin in all_plugins:
        pref = plugin["unique_prefix"]
        loaded_plugins_prefixes.append(pref)

    # save the newly discovered plugins as options and default values
    conf.LOADED_PLUGINS = ccd(
        "LOADED_PLUGINS",
        loaded_plugins_prefixes,
        c_d,
        "_KEEP_",
        "_KEEP_",
        str(sorted(all_plugins_prefixes)),
        "General",
    )

    mylog("none", ["[Config] Number of Plugins to load: ", len(loaded_plugins_prefixes)])
    mylog("none", ["[Config] Plugins to load: ", loaded_plugins_prefixes])

    conf.plugins_once_run = False

    # -----------------
    # HANDLE APP_CONF_OVERRIDE via app_conf_override.json

    app_conf_override_path = fullConfFolder + "/app_conf_override.json"

    if os.path.exists(app_conf_override_path):
        with open(app_conf_override_path, "r") as f:
            try:
                # Load settings_override from the JSON file
                settings_override = json.load(f)

                # Loop through settings_override dictionary
                for setting_name, value in settings_override.items():
                    # Ensure the value is treated as a string and passed directly
                    if isinstance(value, str) is False:
                        value = str(value)

                    # Log the value being passed
                    # ccd(key, default, config_dir, name, inputtype, options, group, events=None, desc="", setJsonMetadata=None, overrideTemplate=None, forceDefault=False)
                    mylog("verbose", [f"[Config] Setting override {setting_name} with value: {value}"],)
                    ccd(
                        setting_name,
                        value,
                        c_d,
                        "_KEEP_",
                        "_KEEP_",
                        "_KEEP_",
                        "_KEEP_",
                        None,
                        "_KEEP_",
                        None,
                        None,
                        True,
                        1,
                        all_plugins,
                    )

            except json.JSONDecodeError:
                mylog("none", [f"[Config] [ERROR] Setting override decoding JSON from {app_conf_override_path}"],)
    else:
        mylog("debug", [f"[Config] File {app_conf_override_path} does not exist."])

    # setup execution schedules AFTER OVERRIDE handling

    # mylog('verbose', [f"[Config] c_d {c_d}"])

    for plugin in all_plugins:
        # Setup schedules
        run_val = get_set_value_for_init(plugin, c_d, "RUN")
        run_sch = get_set_value_for_init(plugin, c_d, "RUN_SCHD")

        # mylog('verbose', [f"[Config] pref {plugin["unique_prefix"]} run_val {run_val} run_sch {run_sch} "])

        if run_val == "schedule":
            newSchedule = Cron(run_sch).schedule(
                start_date=timeNowUTC(as_string=False)
            )
            # Get initial next schedule time, ensuring it's in the future
            next_schedule_time = ensure_future_datetime(newSchedule, timeNowUTC(as_string=False))

            conf.mySchedules.append(
                schedule_class(
                    plugin["unique_prefix"], newSchedule, next_schedule_time, False
                )
            )

    # mylog('verbose', [f"[Config] conf.mySchedules {conf.mySchedules}"])

    # -----------------
    # HANDLE APP was upgraded message - clear cache

    # Check if app was upgraded

    buildTimestamp, new_version = getBuildTimeStampAndVersion()
    prev_version = conf.VERSION if conf.VERSION != '' else "unknown"

    mylog('debug', [f"[Config] buildTimestamp | prev_version | .VERSION file: '{buildTimestamp}|{prev_version}|{new_version}'"])

    if str(prev_version) != str(new_version):

        mylog('none', ['[Config] App upgraded 🚀'])

        # ccd(key, default, config_dir, name, inputtype, options, group, events=None, desc="", setJsonMetadata=None, overrideTemplate=None, forceDefault=False)
        ccd('VERSION', new_version , c_d, '_KEEP_', '_KEEP_', '_KEEP_', '_KEEP_', None, "_KEEP_", None, None, True)

        write_notification(
            f"""[Upgrade]: App upgraded from <code>{prev_version}</code> to \
            <code>{new_version}</code> <i class="fa-solid fa-rocket"></i> Please clear the cache: \
            <ol> <li>Click OK below</li>  \
            <li>Clear the browser cache (shift + browser refresh button)</li> \
            <li> Clear app cache with the <i class="fa-solid fa-rotate"></i> (reload) button in the header</li>\
            <li>Go to Settings and click Save</li> </ol>\
            Check out new features and what has changed in the \
            <a href="https://github.com/netalertx/NetAlertX/releases" target="_blank"><i class="fa-solid fa-file-pen"></i> release notes</a>.""",
            'interrupt',
            timeNowUTC()
        )

    # -----------------
    # Initialization finished, update DB and API endpoints

    # Insert settings into the DB
    sql.execute("DELETE FROM Settings")
    # mylog('debug', [f"[Config] conf.mySettingsSQLsafe  : '{conf.mySettingsSQLsafe}'"])
    sql.executemany(
        """INSERT INTO Settings ("setKey", "setName", "setDescription", "setType", "setOptions",
          "setValue", "setGroup", "setEvents", "setOverriddenByEnv" ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        conf.mySettingsSQLsafe,
    )

    db.commitDB()

    # Rebuild DevicesView now that settings (including NTFPRCS_sleep_time) are committed.
    # This is the single call site — initDB() deliberately skips it so the view
    # always gets the real user value, not an empty-Settings fallback.
    ensure_views(sql)
    db.commitDB()

    #  update only the settings datasource
    update_api(db, all_plugins, True, ["settings"])

    # run plugins that are modifying the config
    pm = plugin_manager(db, all_plugins)
    pm.clear_cache()
    pm.run_plugin_scripts("before_config_save")

    # Used to determine the next import
    conf.lastImportedConfFile = os.path.getmtime(config_file)

    # updateState(newState (text),
    #             settingsSaved = None (timestamp),
    #             settingsImported = None (timestamp),
    #             showSpinner = False (1/0),
    #             graphQLServerStarted = 1 (1/0))
    updateState("Config imported", conf.lastImportedConfFile, conf.lastImportedConfFile, False, 1, None, None, new_version, buildTimestamp)

    msg = '[Config] Imported new settings config'
    mylog('minimal', msg)

    # front end app log loggging
    write_notification(msg, 'info', timeNowUTC())

    return pm, all_plugins, True


# -------------------------------------------------------------------------------
def read_config_file(filename):
    """
    retuns dict on the config file key:value pairs
    """
    mylog("minimal", "[Config] reading config file")
    # load the variables from .conf file
    code = compile(filename.read_text(), filename.name, "exec")
    confDict = {}  # config dictionary
    exec(code, {"__builtins__": {}}, confDict)
    return confDict


# -------------------------------------------------------------------------------
# DEPRECATE soonest after 10/10/2024
# 🤔Idea/TODO: Check and compare versions/timestamps and only perform a replacement if config/version older than...
replacements = {
    r"\bREPORT_TO\b": "SMTP_REPORT_TO",
    r"\bSYNC_api_token\b": "API_TOKEN",
    r"\bAPI_TOKEN=\'\'": f"API_TOKEN='t_{generate_random_string(20)}'",
    r"\bSYNC_node_name=\'\'": f"SYNC_node_name='NAX-{str(uuid.uuid4()).split('-')[0]}'",
    # Detect SMTP_PASS='anything' BUT not starting with base64:
    r"SMTP_PASS='(?!base64:)([^']*)'": r"SMTP_PASS='base64:\1'",
    # Migrate plugin paths from /app/front/plugins to /app/server/plugins
    r"/app/front/plugins/": "/app/server/plugins/",
}


def renameSettings(config_file):
    # Check if the file contains any of the old setting code names
    contains_old_settings = False

    # Open the original config_file for reading
    with open(
        str(config_file), "r"
    ) as original_file:  # Convert config_file to a string
        for line in original_file:
            # Use regular expressions with word boundaries to check for the old setting code names
            if any(re.search(key, line) for key in replacements.keys()):
                mylog("debug", f"[Config] Old setting names found in line: ({line})")
                contains_old_settings = True
                break  # Exit the loop if any old setting is found

    # If the file contains old settings, proceed with renaming and backup
    if contains_old_settings:
        # Create a backup file with the suffix "_old_setting_names" and timestamp
        timestamp = timeNowUTC(as_string=False).strftime("%Y%m%d%H%M%S")
        backup_file = f"{config_file}_old_setting_names_{timestamp}.bak"

        mylog("debug", f"[Config] Old setting names will be replaced and a backup ({backup_file}) of the config created.",)

        shutil.copy(str(config_file), backup_file)  # Convert config_file to a string

        # Open the original config_file for reading and create a temporary file for writing
        with (
            open(str(config_file), "r") as original_file,
            open(str(config_file) + "_temp", "w") as temp_file,
        ):  # Convert config_file to a string
            for line in original_file:
                # Use regular expressions with word boundaries for replacements
                for key, value in replacements.items():
                    line = re.sub(key, value, line)

                # Write the modified line to the temporary file
                temp_file.write(line)

        # Close both files
        original_file.close()
        temp_file.close()

        # Replace the original config_file with the temporary file
        shutil.move(
            str(config_file) + "_temp", str(config_file)
        )  # Convert config_file to a string

    else:
        mylog("debug", "[Config] No old setting names found in the file. No changes made.")


# -------------------------------------------------------------------------------
# Rename legacy DB column names in user-persisted config values (templates, WATCH lists, etc.)
# Follows the same backup-and-replace pattern as renameSettings().
_column_replacements = {
    # Event columns
    r"\beve_MAC\b": "eveMac",
    r"\beve_IP\b": "eveIp",
    r"\beve_DateTime\b": "eveDateTime",
    r"\beve_EventType\b": "eveEventType",
    r"\beve_AdditionalInfo\b": "eveAdditionalInfo",
    r"\beve_PendingAlertEmail\b": "evePendingAlertEmail",
    r"\beve_PairEventRowid\b": "evePairEventRowid",
    r"\beve_PairEventRowID\b": "evePairEventRowid",
    # Session columns
    r"\bses_MAC\b": "sesMac",
    r"\bses_IP\b": "sesIp",
    r"\bses_DateTimeConnection\b": "sesDateTimeConnection",
    r"\bses_DateTimeDisconnection\b": "sesDateTimeDisconnection",
    r"\bses_EventTypeConnection\b": "sesEventTypeConnection",
    r"\bses_EventTypeDisconnection\b": "sesEventTypeDisconnection",
    r"\bses_StillConnected\b": "sesStillConnected",
    r"\bses_AdditionalInfo\b": "sesAdditionalInfo",
    # Plugin columns (templates + WATCH values)
    r"\bObject_PrimaryID\b": "objectPrimaryId",
    r"\bObject_PrimaryId\b": "objectPrimaryId",
    r"\bObjectPrimaryID\b": "objectPrimaryId",
    r"\bObject_SecondaryID\b": "objectSecondaryId",
    r"\bObject_SecondaryId\b": "objectSecondaryId",
    r"\bObjectSecondaryID\b": "objectSecondaryId",
    r"\bWatched_Value1\b": "watchedValue1",
    r"\bWatched_Value2\b": "watchedValue2",
    r"\bWatched_Value3\b": "watchedValue3",
    r"\bWatched_Value4\b": "watchedValue4",
    r"\bDateTimeChanged\b": "dateTimeChanged",
    r"\bDateTimeCreated\b": "dateTimeCreated",
    r"\bSyncHubNodeName\b": "syncHubNodeName",
    # Online_History (in case of API_CUSTOM_SQL)
    r"\bScan_Date\b": "scanDate",
    r"\bOnline_Devices\b": "onlineDevices",
    r"\bDown_Devices\b": "downDevices",
    r"\bAll_Devices\b": "allDevices",
    r"\bArchived_Devices\b": "archivedDevices",
    r"\bOffline_Devices\b": "offlineDevices",
    # Language strings (unlikely in user config but thorough)
    r"\bLanguage_Code\b": "languageCode",
    r"\bString_Key\b": "stringKey",
    r"\bString_Value\b": "stringValue",
}


def renameColumnReferences(config_file):
    """Rename legacy DB column references in the user's app.conf file."""
    contains_old_refs = False

    with open(str(config_file), "r") as f:
        for line in f:
            if any(re.search(key, line) for key in _column_replacements):
                mylog("debug", f"[Config] Old column reference found: ({line.strip()})")
                contains_old_refs = True
                break

    if not contains_old_refs:
        mylog("debug", "[Config] No old column references found in config. No changes made.")
        return

    timestamp = timeNowUTC(as_string=False).strftime("%Y%m%d%H%M%S")
    backup_file = f"{config_file}_old_column_names_{timestamp}.bak"
    mylog("none", f"[Config] Renaming legacy column references — backup: {backup_file}")
    shutil.copy(str(config_file), backup_file)

    with (
        open(str(config_file), "r") as original,
        open(str(config_file) + "_temp", "w") as temp,
    ):
        for line in original:
            for pattern, replacement in _column_replacements.items():
                line = re.sub(pattern, replacement, line)
            temp.write(line)

    shutil.move(str(config_file) + "_temp", str(config_file))
