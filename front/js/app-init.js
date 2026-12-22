/* -----------------------------------------------------------------------------
 *  NetAlertX
 *  Open Source Network Guard / WIFI & LAN intrusion detector
 *
 *  app-init.js - Front module. Application lifecycle: initialization,
 *                cache orchestration, and startup sequencing.
 *                Loaded AFTER common.js — depends on showSpinner(), isEmpty(),
 *                mergeUniqueArrays(), getSetting(), getString(), getCache(),
 *                setCache(), and all cache* functions from cache.js.
 *-------------------------------------------------------------------------------
 #  support@netalertx.com                GNU GPLv3
 ----------------------------------------------------------------------------- */

// -----------------------------------------------------------------------------
// initialize
// -----------------------------------------------------------------------------

var completedCalls = []
var completedCalls_final = ['cacheApiConfig', 'cacheSettings', 'cacheStrings_v2', 'cachePluginStrings_v1', 'cacheDevices'];
var lang_completedCalls = 0;


// -----------------------------------------------------------------------------
// Clearing all the caches
function clearCache() {
  showSpinner();
  sessionStorage.clear();
  localStorage.clear();
  // Wait for spinner to show and cache to clear, then reload
  setTimeout(() => {
    console.warn("clearCache called");
    window.location.reload();
  }, 100);
}

// ===================================================================
// DEPRECATED: checkSettingChanges() - Replaced by SSE-based manager
// Settings changes are now handled via SSE events
// Kept for backward compatibility, will be removed in future version
// ===================================================================
function checkSettingChanges() {
  // SSE manager handles settings_changed events now
  if (typeof netAlertXStateManager !== 'undefined' && netAlertXStateManager.initialized) {
    return; // SSE handles this now
  }

  // Fallback for backward compatibility
  $.get('php/server/query_json.php', { file: 'app_state.json', nocache: Date.now() }, function(appState) {
    const importedMilliseconds = parseInt(appState["settingsImported"] * 1000);
    const lastReloaded = parseInt(getCache(CACHE_KEYS.INIT_TIMESTAMP));

    if (importedMilliseconds > lastReloaded) {
      console.log("Cache needs to be refreshed because of setting changes");
      setTimeout(() => {
        clearCache();
      }, 500);
    }
  });
}

// ===================================================================
// Display spinner and reload page if not yet initialized
async function handleFirstLoad(callback) {
  if (!isAppInitialized()) {
    await new Promise(resolve => setTimeout(resolve, 1000));
    callback();
  }
}

// ===================================================================
// Execute callback once the app is initialized and GraphQL server is running
async function callAfterAppInitialized(callback) {
  if (!isAppInitialized() || !(await isGraphQLServerRunning())) {
    setTimeout(() => {
      callAfterAppInitialized(callback);
    }, 500);
  } else {
    callback();
  }
}

// ===================================================================
// Polling function to repeatedly check if the server is running
async function waitForGraphQLServer() {
  const pollInterval = 2000; // 2 seconds between each check
  let serverRunning = false;

  while (!serverRunning) {
    serverRunning = await isGraphQLServerRunning();
    if (!serverRunning) {
      console.log("GraphQL server not running, retrying in 2 seconds...");
      await new Promise(resolve => setTimeout(resolve, pollInterval));
    }
  }

  console.log("GraphQL server is now running.");
}

// -----------------------------------------------------------------------------
// Returns 1 if running, 0 otherwise
async function isGraphQLServerRunning() {
  try {
    const response = await $.get('php/server/query_json.php', { file: 'app_state.json', nocache: Date.now()});
    console.log("graphQLServerStarted: " + response["graphQLServerStarted"]);
    setCache(CACHE_KEYS.GRAPHQL_STARTED, response["graphQLServerStarted"]);
    return response["graphQLServerStarted"];
  } catch (error) {
    console.error("Failed to check GraphQL server status:", error);
    return false;
  }
}

// Throttle isAppInitialized logging so the console isn't spammed on every poll.
let _isAppInit_lastLogTime = 0;
function _isAppInitLog(msg) {
  const now = Date.now();
  if (now - _isAppInit_lastLogTime > 5000) { // log at most once per 5s
    console.log(msg);
    _isAppInit_lastLogTime = now;
  }
}

/** Return whether all shared app initialization steps are complete. */
function isAppInitialized() {

  lang_shouldBeCompletedCalls = getLangCode() == 'en_us' ? 1 : 2;

  // check if each ajax call completed successfully
  for (const call_name of completedCalls_final) {
    if (getCache(CACHE_KEYS.initFlag(call_name)) != "true") {
      let apiConfigFallbackReady = false;
      if (call_name === 'cacheApiConfig' && typeof getSetting === 'function' && typeof getApiBase === 'function') {
        const apiToken = getSetting('API_TOKEN');
        const apiBase = getApiBase();
        apiConfigFallbackReady = typeof apiToken === 'string' && apiToken.trim() !== ''
          && typeof apiBase === 'string' && apiBase.trim() !== '';
      }
      if (!apiConfigFallbackReady) {
        _isAppInitLog(`[isAppInitialized] waiting on ${call_name} (value: ${getCache(CACHE_KEYS.initFlag(call_name))})`);
        return false;
      }
    }
  }

  // check if all required languages chached
  if(parseInt(getCache(CACHE_KEYS.STRINGS_COUNT)) != lang_shouldBeCompletedCalls)
  {
    _isAppInitLog(`[isAppInitialized] waiting on cacheStrings: ${getCache(CACHE_KEYS.STRINGS_COUNT)} of ${lang_shouldBeCompletedCalls}`);
    return false;
  }

  return true;
}

// Retry a single async init step up to maxAttempts times with a delay.
async function retryStep(name, fn, maxAttempts = 3, delayMs = 1500) {
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    try {
      await fn();
      return; // success
    } catch (err) {
      console.warn(`[executeOnce] ${name} failed (attempt ${attempt}/${maxAttempts}):`, err);
      if (attempt < maxAttempts) {
        await new Promise(r => setTimeout(r, delayMs));
      } else {
        console.error(`[executeOnce] ${name} permanently failed after ${maxAttempts} attempts.`);
      }
    }
  }
}

let _ensureAppCacheInitializedPromise = null;
/** Initialize application caches once and resolve only when the required UI state is ready. */
function ensureAppCacheInitialized() {
  if (isAppInitialized() && typeof areAllStringsInitialized === 'function' && areAllStringsInitialized()) return Promise.resolve();
  if (_ensureAppCacheInitializedPromise) return _ensureAppCacheInitializedPromise;

  _ensureAppCacheInitializedPromise = (async function() {
    await retryStep('cacheApiConfig', cacheApiConfig);
    await retryStep('cacheDevices', cacheDevices);
    await retryStep('cacheSettings', cacheSettings);
    await retryStep('cacheStrings', cacheStrings);
    await retryStep('cachePluginStrings', cachePluginStrings);
    if (!isAppInitialized()) {
      throw new Error('Application cache initialization incomplete after bounded retries');
    }
    if (typeof areAllStringsInitialized !== 'function' || !areAllStringsInitialized()) {
      throw new Error('Application strings are incomplete after cache initialization');
    }
    onAllCallsComplete();
  })().finally(function() {
    _ensureAppCacheInitializedPromise = null;
  });
  return _ensureAppCacheInitializedPromise;
}

// Main execution logic
let _executeOnceRunning = false;
async function executeOnce() {
  if (_executeOnceRunning) {
    console.log('[executeOnce] Already running — skipping duplicate call.');
    return;
  }
  _executeOnceRunning = true;
  showSpinner();

  // Auto-bust stale cache if code version has changed since last init.
  // Clears localStorage in-place so the subsequent init runs fresh without
  // requiring a page reload.
  if (getCache(CACHE_KEYS.CACHE_VERSION) !== NAX_CACHE_VERSION) {
    console.log(`[executeOnce] Cache version mismatch (stored: "${getCache(CACHE_KEYS.CACHE_VERSION)}", expected: "${NAX_CACHE_VERSION}"). Clearing cache.`);
    localStorage.clear();
    sessionStorage.clear();
  }

  if (!isAppInitialized() || getCache(CACHE_KEYS.initFlag('cacheApiConfig')) != "true") {
    try {
      await waitForGraphQLServer(); // Wait for the server to start

      await ensureAppCacheInitialized();
      console.log("All AJAX callbacks have completed");
    } catch (error) {
      console.error('[executeOnce] Application initialization failed:', error);
    } finally {
      _executeOnceRunning = false;
    }
  } else {
    // Warm cache (e.g. a second page navigation this session): settings
    // are already cached, but onAllCallsComplete() - the only other call
    // site for revealNewUiNavIfEnabled() - doesn't run on this branch, and
    // header.php renders every page's sidebar link hidden by default.
    revealNewUiNavIfEnabled();
    _executeOnceRunning = false;
  }
}


// -----------------------------------------------------------------------------
// Function to handle successful completion of an AJAX call
const handleSuccess = (callName) => {
  console.log(`AJAX call successful: ${callName}`);

  if(callName.includes("cacheStrings"))
  {
    completed_tmp = getCache(CACHE_KEYS.STRINGS_COUNT);
    completed_tmp == "" ? completed_tmp = 0 : completed_tmp = completed_tmp;
    completed_tmp++;
    setCache(CACHE_KEYS.STRINGS_COUNT, completed_tmp);
  }

  setCache(CACHE_KEYS.initFlag(callName), true)
};

// -----------------------------------------------------------------------------
// Function to handle failure of an AJAX call
const handleFailure = (callName, callback) => {
  msg = `AJAX call ${callName} failed`
  console.error(msg);
  if (typeof callback === 'function') {
    callback(new Error(msg));
  }
};

// -----------------------------------------------------------------------------
// Function to execute when all AJAX calls have completed
const onAllCallsComplete = () => {
  completedCalls = mergeUniqueArrays(getCache(CACHE_KEYS.COMPLETED_CALLS).split(','), completedCalls);
  setCache(CACHE_KEYS.COMPLETED_CALLS, completedCalls);

  // Check if all necessary strings are initialized
  if (areAllStringsInitialized()) {
    const millisecondsNow = Date.now();
    setCache(CACHE_KEYS.INIT_TIMESTAMP, millisecondsNow);
    setCache(CACHE_KEYS.CACHE_VERSION, NAX_CACHE_VERSION);

    console.log('✔ Cache initialized');

  } else {
    // If not all strings are initialized, retry initialization
    console.log('❌ Not all strings are initialized. Retrying...');
    executeOnce();
    return;
  }

  // Call any other initialization functions here if needed

  revealNewUiNavIfEnabled();
};

/**
 * Story 03 (rollout toggle): the "New UI" sidebar link exists on every page
 * (hidden by default via header.php's own .hidden class, freshly rendered
 * server-side on every navigation since this isn't an SPA) - show it only
 * once settings are known and UI_ENABLE_NEWUI is on. Called from
 * onAllCallsComplete() (the cold-cache path, settings freshly fetched) and
 * from executeOnce()'s warm-cache branch (settings already cached from an
 * earlier page load this session) - onAllCallsComplete() only runs on the
 * former, so without the second call site this link stayed hidden on every
 * page after the first one in a session, even with the setting on. Waits
 * for DOMContentLoaded if the document is still parsing, since the
 * warm-cache call site can run earlier relative to header.php's markup
 * than the cold-cache path's several awaited round-trips ever could.
 */
function revealNewUiNavIfEnabled() {
  const reveal = () => {
    if (getSetting('UI_ENABLE_NEWUI') === 'True') {
      document.getElementById('navNewUi')?.classList.remove('hidden');
    }
  };
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', reveal, { once: true });
  } else {
    reveal();
  }
}

// Function to check if all necessary strings are initialized
const areAllStringsInitialized = () => {
  // Core string check — comes from en_us.json
  if (getString('UI_LANG_name') === '') return false;
  // Plugin string check — NEWDEV is a necessary plugin (always loaded) and always
  // generates the 'NEWDEV_display_name' key. If plugins are loaded but this key
  // is missing, plugin strings have not been registered yet.
  if (Array.isArray(pluginsData) && pluginsData.length > 0 && getString('NEWDEV_display_name') === '') return false;
  return true;
};

// Start the regular application bootstrap and consume its rejection.
executeOnce().catch(error => console.error('[executeOnce] Startup bootstrap failed:', error));

// Set timer for regular UI refresh if enabled
setTimeout(() => {

  // page refresh if configured
  const refreshTime = getSetting("UI_REFRESH");
  if (refreshTime && refreshTime !== "0" && refreshTime !== "") {
    console.log("Refreshing page because UI_REFRESH setting enabled.");
    newTimerRefreshData(clearCache, parseInt(refreshTime)*1000);
  }

  // Check if page needs to refresh due to setting changes
  checkSettingChanges()

}, 10000);


console.log("init app-init.js");
