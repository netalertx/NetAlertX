const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const sourcePath = path.resolve(__dirname, '../../front/js/sse_manager.js');
const source = fs.readFileSync(sourcePath, 'utf8');

/** Minimal fake SSE response: resolves as "connected", then an immediately-done
 * reader so trySSE()'s read loop exits without needing real stream content. */
function fakeSSEResponse() {
  return {
    ok: true,
    body: {
      getReader() {
        return { read: () => Promise.resolve({ done: true, value: undefined }) };
      },
    },
  };
}

/** Create a VM context with every global sse_manager.js depends on stubbed,
 * plus a controllable fake app_state.json for $.get() to return. */
function createContext({ appState = {} } = {}) {
  const domState = { settingsPendingReloadHidden: null, navPendingDotHidden: null };
  const calls = { ajaxGets: [], clearCacheCalls: 0 };
  // Capture scheduled setTimeout callbacks instead of auto-invoking them - the
  // real code also schedules trySSE()'s own retry via setTimeout once the fake
  // stream ends, and auto-invoking that would recurse forever against a fake
  // stream that always reports done immediately.
  const scheduledTimeouts = [];
  const selector = target => ({
    addClass(cls) { if (target === '#settingsPendingReload' && cls === 'myhidden') domState.settingsPendingReloadHidden = true; return this; },
    removeClass(cls) { if (target === '#settingsPendingReload' && cls === 'myhidden') domState.settingsPendingReloadHidden = false; return this; },
    html() { return this; },
    attr() { return this; },
  });
  function $(...args) { return selector(...args); }
  $.get = (url, params, successCallback) => {
    calls.ajaxGets.push({ url, params });
    successCallback(appState);
    return { fail() { return this; } };
  };

  const cookies = {};
  const context = {
    console,
    document: { dispatchEvent() {} },
    $,
    TextDecoder,
    fetch: async () => fakeSSEResponse(),
    getSetting: key => key === 'API_TOKEN' ? 'test-token' : '',
    getApiBase: () => 'http://localhost/api',
    getCache: key => key === 'INIT_TIMESTAMP' ? '1000' : '',
    CACHE_KEYS: { INIT_TIMESTAMP: 'INIT_TIMESTAMP' },
    setCookie: (name, value) => { cookies[name] = value; },
    updateNavPendingDot: () => { domState.navPendingDotHidden = true; },
    clearCache: () => { calls.clearCacheCalls += 1; },
    handleUnreadNotifications: () => {},
    localizeTimestamp: ts => String(ts),
    setTimeout: (callback) => { scheduledTimeouts.push(callback); return scheduledTimeouts.length; },
  };
  vm.createContext(context);
  vm.runInContext(source, context, { filename: sourcePath });
  // The source declares `class NetAlertXStateManager` and `let netAlertXStateManager`
  // at top level - vm only copies var/function declarations onto the context
  // object automatically, not let/const/class, so pull them out explicitly via
  // a second script sharing the same lexical environment as the first.
  vm.runInContext('globalThis.NetAlertXStateManager = NetAlertXStateManager;', context, { filename: sourcePath });
  return { context, domState, calls, cookies, scheduledTimeouts };
}

(async () => {
  // A settings save bumped settingsImported to 2000 (newer than this page's
  // INIT_TIMESTAMP of 1000) while this client's SSE connection happened to be
  // down - reconnecting must still catch up and clear the pending indicator,
  // not just resume listening for the *next* live push.
  const { context, domState, calls, cookies, scheduledTimeouts } = createContext({
    appState: { settingsImported: 2 }, // seconds; handleStateUpdate() multiplies by 1000
  });

  const manager = new context.NetAlertXStateManager();
  await manager.trySSE();

  assert.equal(calls.ajaxGets.length, 1, 'reconnecting must fetch current app_state.json once to reconcile');
  assert.equal(calls.ajaxGets[0].params.file, 'app_state.json');
  assert.equal(domState.settingsPendingReloadHidden, true, 'stale pending-settings indicator must be cleared on reconnect, not left stuck');
  assert.equal(cookies.settingsPendingReload, '', 'the cookie backing the indicator must be cleared too');

  // handleStateUpdate() schedules clearCache() via setTimeout (step 4) before
  // trySSE()'s own read loop ends and schedules its retry - invoke only the
  // first captured callback, the clearCache one, not the retry.
  assert.ok(scheduledTimeouts.length >= 1, 'clearCache must be scheduled');
  scheduledTimeouts[0]();
  assert.equal(calls.clearCacheCalls, 1, 'a genuinely newer settingsImported must still trigger the existing clearCache() path');

  // Regression guard: reconciling on a connect where nothing actually changed
  // (settingsImported not newer than this page's own INIT_TIMESTAMP) must not
  // spuriously clear anything or trigger a reload.
  const unchanged = createContext({ appState: { settingsImported: 0.5 } }); // 500ms < INIT_TIMESTAMP(1000)
  const unchangedManager = new unchanged.context.NetAlertXStateManager();
  await unchangedManager.trySSE();

  assert.equal(unchanged.calls.ajaxGets.length, 1, 'reconciliation fetch still happens on every connect');
  assert.equal(unchanged.domState.settingsPendingReloadHidden, null, 'nothing to clear - the indicator must not be touched');
  assert.equal(unchanged.calls.clearCacheCalls, 0, 'no genuine change means clearCache must not be scheduled at all');

  console.log('sse_manager reconnect reconciliation: catches up on a change missed while disconnected PASS');
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
