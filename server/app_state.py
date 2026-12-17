import os
import json

from const import applicationPath, apiPath
from logger import mylog
from helper import checkNewVersion, get_setting_value
from utils.datetime_utils import timeNowUTC, is_datetime_future, normalizeTimeStamp
from api_server.sse_broadcast import broadcast_state_update

# Register NetAlertX directories using runtime configuration
INSTALL_PATH = applicationPath


# -------------------------------------------------------------------------------
# App state
# -------------------------------------------------------------------------------
# A class to manage the application state and to provide a frontend accessible API point
# To keep an existing value pass None
class app_state_class:
    """
    Represents the current state of the application for frontend communication.

    Attributes:
        lastUpdated (str): Timestamp of the last update.
        settingsSaved (int): Flag indicating if settings were saved.
        settingsImported (int): Flag indicating if settings were imported.
        showSpinner (bool): Whether the UI spinner should be shown.
        processScan (bool): Whether a scan process is active.
        graphQLServerStarted (int): Timestamp of GraphQL server start.
        currentState (str): Current state string.
        pluginsStates (dict): Per-plugin state information.
        isNewVersion (bool): Flag indicating if a new version is available.
        isNewVersionChecked (int): Timestamp of last version check.
        checkVersionEnabled (bool): Whether automatic version checks are enabled (CHECK_VERSION setting).
    """

    def __init__(
        self,
        currentState=None,
        settingsSaved=None,
        settingsImported=None,
        showSpinner=None,
        graphQLServerStarted=0,
        processScan=False,
        pluginsStates=None,
        appVersion=None,
        buildTimestamp=None,
        last_scan_run=None,
        next_scan_time=None,
        pause_until=None
    ):
        """
        Initialize the application state, optionally overwriting previous values.

        Loads previous state from 'app_state.json' if available, otherwise initializes defaults.
        New values provided via parameters overwrite previous state.

        Args:
            currentState (str, optional): Initial current state.
            settingsSaved (int, optional): Initial settingsSaved flag.
            settingsImported (int, optional): Initial settingsImported flag.
            showSpinner (bool, optional): Initial showSpinner flag.
            graphQLServerStarted (int, optional): Initial GraphQL server timestamp.
            processScan (bool, optional): Initial processScan flag.
            pluginsStates (dict, optional): Initial plugin states to merge with previous state.
            appVersion (str, optional): Application version.
            buildTimestamp (str, optional): ABuild timestamp.
        """
        # json file containing the state to communicate with the frontend
        stateFile = apiPath + "app_state.json"
        previousState = ""

        # Update self
        self.lastUpdated = str(timeNowUTC())

        # Resolve CHECK_VERSION once, shared by both branches below.
        # default=None (not the setting's own True default) distinguishes
        # "found somewhere, trustworthy" from "found nowhere yet" - true
        # on the very first construction of the process (before
        # __main__.py's first importConfigs() call has populated
        # conf.mySettings), and - if NETALERTX_API has been pointed at a
        # persistent location instead of its default ephemeral tmpfs, so
        # a restored app_state.json can survive a restart - also possible
        # on a restore, if table_settings.json genuinely hasn't been
        # (re)written yet for this process either. Deferring instead of
        # silently acting on the Python-level fallback avoids overriding
        # a value the user already wrote into app.conf for this one
        # check, in either branch, not just the first-time one.
        # version_check_deferred additionally guards the unconditional
        # hourly-recheck block at the end of this method from immediately
        # re-firing checkNewVersion() in this same call via its own
        # isNewVersionChecked+3600<now check, which isNewVersionChecked=0
        # would otherwise always satisfy trivially, defeating the deferral.
        resolved_check_version = get_setting_value("CHECK_VERSION", default=None, use_cache=False)
        version_check_deferred = resolved_check_version is None
        self.checkVersionEnabled = True if version_check_deferred else resolved_check_version

        if os.path.exists(stateFile):
            try:
                with open(stateFile, "r") as json_file:
                    previousState = json.load(json_file)
            except json.decoder.JSONDecodeError as e:
                mylog("none", [f"[app_state_class] Failed to handle app_state.json: {e}"])

        # Check if the file exists and recover previous values
        if previousState != "":
            self.settingsSaved          = previousState.get("settingsSaved", 0)
            self.settingsImported       = previousState.get("settingsImported", 0)
            self.processScan            = previousState.get("processScan", False)
            self.showSpinner            = previousState.get("showSpinner", False)
            # Unresolved (version_check_deferred) overrides whatever the
            # persisted state says - a previously-recorded isNewVersion/
            # isNewVersionChecked from before CHECK_VERSION's real value
            # is knowable again must not be trusted, and keeping the
            # timestamp at 0 makes the very next call (once settings are
            # actually available) retry immediately rather than wait out
            # the normal hourly gate.
            if version_check_deferred:
                self.isNewVersion = False
                self.isNewVersionChecked = 0
            else:
                self.isNewVersion           = previousState.get("isNewVersion", False)
                self.isNewVersionChecked    = previousState.get("isNewVersionChecked", 0)
            self.graphQLServerStarted   = previousState.get("graphQLServerStarted", 0)
            self.currentState           = previousState.get("currentState", "Init")
            self.pluginsStates          = previousState.get("pluginsStates", {})
            self.appVersion             = previousState.get("appVersion", "")
            self.buildTimestamp         = previousState.get("buildTimestamp", "")
            self.last_scan_run          = previousState.get("last_scan_run", "")
            self.next_scan_time         = previousState.get("next_scan_time", "")
            self.pause_until            = previousState.get("pause_until", "")
        else:  # init first time values
            self.settingsSaved          = 0
            self.settingsImported       = 0
            self.showSpinner            = False
            self.processScan            = False
            # checkVersionEnabled/version_check_deferred already resolved
            # above, shared with the restore branch. Only what to do about
            # isNewVersion/isNewVersionChecked differs here: there's no
            # previousState to fall back on, so a resolved value means
            # running the real first check now instead of deferring to
            # the end-of-method hourly-recheck block (which the restore
            # branch's own previousState-derived timestamp already feeds
            # correctly without needing an eager call here).
            if version_check_deferred:
                self.isNewVersion = False
                self.isNewVersionChecked = 0
            else:
                self.isNewVersion = checkNewVersion() if self.checkVersionEnabled else False
                self.isNewVersionChecked = int(timeNowUTC(as_string=False).timestamp())
            self.graphQLServerStarted   = 0
            self.currentState           = "Init"
            self.pluginsStates          = {}
            self.appVersion             = ""
            self.buildTimestamp         = ""
            self.last_scan_run          = ""
            self.next_scan_time         = ""
            self.pause_until            = ""

        # Overwrite with provided parameters if supplied
        if settingsSaved is not None:
            self.settingsSaved = settingsSaved
        if settingsImported is not None:
            self.settingsImported = settingsImported
        if showSpinner is not None:
            self.showSpinner = showSpinner
        if graphQLServerStarted is not None:
            self.graphQLServerStarted = graphQLServerStarted
        if processScan is not None:
            self.processScan = processScan
        if currentState is not None:
            self.currentState = currentState
        # Merge plugin states instead of overwriting
        if pluginsStates is not None:
            for plugin, state in pluginsStates.items():
                if plugin in self.pluginsStates:
                    # Only update existing keys if both are dicts
                    if isinstance(self.pluginsStates[plugin], dict) and isinstance(state, dict):
                        self.pluginsStates[plugin].update(state)
                    else:
                        # Replace if types don't match
                        self.pluginsStates[plugin] = state
                else:
                    # Optionally ignore or add new plugin entries
                    # To ignore new plugins, comment out the next line
                    self.pluginsStates[plugin] = state
        if appVersion is not None:
            self.appVersion = appVersion
        if buildTimestamp is not None:
            self.buildTimestamp = buildTimestamp
        if last_scan_run is not None:
            self.last_scan_run = last_scan_run
        if next_scan_time is not None:
            # Guard against stale/past timestamps — only store if genuinely in the future.
            # This enforces correctness regardless of which caller sets next_scan_time.
            if next_scan_time == "" or is_datetime_future(normalizeTimeStamp(next_scan_time)):
                self.next_scan_time = next_scan_time
            else:
                self.next_scan_time = ""
        # "" explicitly clears the pause (resume); a truthy value sets/extends it
        if pause_until is not None:
            self.pause_until = pause_until
        # check for new version every hour and if currently not running new version
        version_check_due = self.isNewVersionChecked + 3600 < int(timeNowUTC(as_string=False).timestamp())
        if not version_check_deferred and self.checkVersionEnabled and self.isNewVersion is False and version_check_due:
            self.isNewVersion = checkNewVersion()
            self.isNewVersionChecked = int(timeNowUTC(as_string=False).timestamp())

        # Update .json file
        # with open(stateFile, 'w') as json_file:
        #     json.dump(self, json_file, cls=AppStateEncoder, indent=4)

        # Remove lastUpdated from the dictionary for comparison
        currentStateDict = self.__dict__.copy()
        currentStateDict.pop("lastUpdated", None)

        # Compare current state with previous state before updating
        if previousState != currentStateDict:
            # Sanity check before saving the .json file
            try:
                json_data = json.dumps(self, cls=AppStateEncoder, indent=4)
                with open(stateFile, "w") as json_file:
                    json_file.write(json_data)
            except (TypeError, ValueError) as e:
                mylog("none", [f"[app_state_class] Failed to serialize object to JSON: {e}"],)

            # Broadcast state change via SSE if available
            try:
                broadcast_state_update(
                    self.currentState,
                    self.settingsImported,
                    timestamp=self.lastUpdated,
                    appVersion=self.appVersion,
                    buildTimestamp=self.buildTimestamp,
                    last_scan_run=self.last_scan_run,
                    next_scan_time=self.next_scan_time,
                    pause_until=self.pause_until,
                    pluginsStates=self.pluginsStates
                )
            except Exception as e:
                mylog("none", [f"[app_state] SSE broadcast: {e}"])

        return


# -------------------------------------------------------------------------------
# method to update the state
def updateState(newState = None,
                settingsSaved = None,
                settingsImported = None,
                showSpinner = None,
                graphQLServerStarted = None,
                processScan = None,
                pluginsStates=None,
                appVersion=None,
                buildTimestamp=None,
                last_scan_run=None,
                next_scan_time = None,
                pause_until = None):
    """
    Convenience method to create or update the app state.

    Args:
        newState (str, optional): Current state to set.
        settingsSaved (int, optional): Flag for settings saved.
        settingsImported (int, optional): Flag for settings imported.
        showSpinner (bool, optional): Flag to control UI spinner.
        graphQLServerStarted (int, optional): Timestamp of GraphQL server start.
        processScan (bool, optional): Flag indicating if a scan is active.
        pluginsStates (dict, optional): Plugin state updates.
        appVersion (str, optional): Application version.
        buildTimestamp (str, optional): Build timestamp.
        last_scan_run (str, optional): ISO timestamp of last backend scan run.
        next_scan_time (str, optional): ISO timestamp of next scheduled device_scanner run.
        pause_until (str, optional): ISO timestamp scans are paused until; "" clears the pause.

    Returns:
        app_state_class: Updated state object.
    """
    return app_state_class(
        newState,
        settingsSaved,
        settingsImported,
        showSpinner,
        graphQLServerStarted,
        processScan,
        pluginsStates,
        appVersion,
        buildTimestamp,
        last_scan_run,
        next_scan_time,
        pause_until
    )


# -------------------------------------------------------------------------------
# Checks if the object has a __dict__ attribute. If it does, it assumes that it's an instance of a class and serializes its attributes dynamically.
class AppStateEncoder(json.JSONEncoder):
    """
    JSON encoder for application state objects.

    Automatically serializes objects with a __dict__ attribute.
    """

    def default(self, obj):
        if hasattr(obj, "__dict__"):
            # If the object has a '__dict__', assume it's an instance of a class
            return obj.__dict__
        return super().default(obj)
