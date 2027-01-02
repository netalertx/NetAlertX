"""config related functions for NetAlertX"""

# TODO: Create and manage this as part of an app_state class object
# ===============================================================================

# These are global variables, not config items and should not exist !
mySettings = []
mySettingsSQLsafe = []

# The main loop's own WorkflowManager instance, set once in __main__.py right
# after construction - the only way the Flask API thread (running in the
# same process, server/api.py's start_server()) can reach it to apply an
# import's already-validated workflow list directly, since WorkflowManager
# itself is otherwise a plain local variable in main()'s own stack frame.
# Read fresh via this module attribute at call time, never captured by a
# `from conf import workflow_manager_instance` at import time - that would
# freeze it at None forever, the same staleness trap documented for settings
# lookups elsewhere in this codebase.
workflow_manager_instance = None

cycle = 1
userSubnets = []
mySchedules = []  # bad solution for global - TO-DO
tz = ""

# modified time of the most recently imported config file
# set to a small value to force import at first run
lastImportedConfFile = 1.1

plugins_once_run = False
newVersionAvailable = False
time_started = ""
startTime = ""
last_scan_run = ""
last_version_check = ""
arpscan_devices = []
down_alert_cutoff = ""

# ACTUAL CONFIGRATION ITEMS set to defaults

# -------------------------------------------
# General
# -------------------------------------------
SCAN_SUBNETS = ["192.168.1.0/24 --interface=eth1", "192.168.1.0/24 --interface=eth0"]
LOG_LEVEL = "verbose"
TIMEZONE = "Europe/Berlin"
UI_LANG = "English (en_us)"
UI_PRESENCE = ["online", "offline", "archived"]
UI_MY_DEVICES = ["online", "offline", "archived", "new", "down"]
UI_NOT_RANDOM_MAC = []
DAYS_TO_KEEP_EVENTS = 90
REPORT_DASHBOARD_URL = "http://netalertx/"

# -------------------------------------------
# Misc
# -------------------------------------------

# API
API_CUSTOM_SQL = "SELECT * FROM Devices WHERE devPresentLastScan = 0"
