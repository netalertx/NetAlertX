const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// Regression guard: saveSettings() (front/settings.php) must never POST to
// util.php when any setting's own collectSetting() call failed - not rely on
// settingsCollectedCorrectly()'s count-based comparison as the only gate.
// That comparison only checks LENGTHS (settings expected-but-missing vs.
// collected-but-unexpected) - two unrelated discrepancies with matching
// counts can cancel out, letting the save through with the actually-missing
// setting silently written as an empty string. This test reproduces exactly
// that coincidence (one real setting's input missing, one unrelated extra
// key on the fetched page not present in the older settingsJSON_DB,
// otherwise happens to be the same count) and asserts the POST never fires
// either way - the explicit failure flag saveSettings() now tracks, not the
// count check, is what has to block it.
const settingsUtilsSource = fs.readFileSync(path.resolve(__dirname, '../../front/js/settings_utils.js'), 'utf8');
const settingsPhpSource = fs.readFileSync(path.resolve(__dirname, '../../front/settings.php'), 'utf8');

const fnStart = settingsPhpSource.indexOf('function saveSettings() {');
assert(fnStart >= 0, 'saveSettings() not found in settings.php - has it moved or been renamed?');
// saveSettings() is the last top-level function in the inline <script> block,
// immediately followed by the closing </script> tag - slicing up to that is
// a reliable end boundary without needing to balance braces by hand.
const fnEnd = settingsPhpSource.indexOf('</script>', fnStart);
assert(fnEnd > fnStart, 'could not find the end of the inline <script> block after saveSettings()');
let saveSettingsSource = settingsPhpSource.slice(fnStart, fnEnd);
// The one PHP interpolation inside this function - replaced with a fixed
// literal so the extracted source is plain, valid JS.
saveSettingsSource = saveSettingsSource.replace(
  '<?= json_encode(getCsrfToken()) ?>',
  JSON.stringify('test-csrf-token'),
);
assert(!saveSettingsSource.includes('<?'), 'unexpected PHP interpolation left in the extracted saveSettings() source');

/**
 * Build a VM context with the real collectSetting()/settingsCollectedCorrectly()
 * from settings_utils.js, saveSettings() itself, and everything both depend
 * on stubbed - collectSetting is then overridden by the caller for
 * controllability (which setting, if any, fails to collect).
 * @param {object} opts
 * @param {(prefix: string, setCodeName: string) => {dataIsValid: boolean, failedSettingKey: string, value?: unknown}} opts.collectSettingImpl
 * @param {object[]} opts.pageSettings - [{setGroup, setType, setKey}] returned by the fetch.
 * @param {object[]} opts.dbSettings - settingsJSON_DB's own entries ([{setKey}]), the older/possibly-divergent list.
 */
function createContext({ collectSettingImpl, pageSettings, dbSettings }) {
  const ajaxCalls = [];
  const messages = [];
  const context = {
    console,
    JSON,
    window: {},
    getString: (key) => key,
    showModalOk: () => {},
    showMessage: (msg) => messages.push(msg),
    write_notification: () => {},
    setCookie: () => {},
    clearCache: () => {},
    updateNavPendingDot: () => {},
    isEmpty: (v) => v === null || v === undefined || v === '',
    setTimeout: () => {},
    $: Object.assign(
      () => ({ on: () => {}, removeClass: () => {}, val: () => '', is: () => false, attr: () => undefined, each: () => {} }),
      {
        get: (_url, _data, callback) => callback({ data: pageSettings }),
        ajax: (opts) => { ajaxCalls.push(opts); },
        each: (arr, fn) => { (arr || []).forEach((v, i) => fn(i, v)); },
      },
    ),
  };
  vm.createContext(context);
  vm.runInContext(settingsUtilsSource, context, { filename: 'settings_utils.js' });
  context.collectSetting = collectSettingImpl;
  vm.runInContext(saveSettingsSource, context, { filename: 'saveSettings.php-inline.js' });
  context.settingsNumberJSON = pageSettings.length;
  context.settingsNumberDB = pageSettings.length;
  context.settingsJSON_DB = dbSettings;
  return { context, ajaxCalls, messages };
}

// The exact coincidence the review found: KEY_A's own element is missing
// (collectSetting fails it) but the page also carries an extra KEY_D not
// present in settingsJSON_DB - same length on both sides of
// settingsCollectedCorrectly()'s count comparison, which would have let the
// save through under the old (count-only) gate.
const pageSettings = [
  { setGroup: 'GROUP', setType: '{}', setKey: 'KEY_A' },
  { setGroup: 'GROUP', setType: '{}', setKey: 'KEY_B' },
  { setGroup: 'GROUP', setType: '{}', setKey: 'KEY_D' },
];
const dbSettings = [
  { setKey: 'KEY_A' },
  { setKey: 'KEY_B' },
];

function collectSettingImpl(prefix, setCodeName, _setType, settingsArray) {
  if (setCodeName === 'KEY_A') {
    // The real race this guards: the element wasn't found, collectSetting()
    // itself already refuses to push it.
    return { settingsArray, dataIsValid: false, failedSettingKey: setCodeName };
  }
  settingsArray.push([prefix, setCodeName, 'string', `value-of-${setCodeName}`]);
  return { settingsArray, dataIsValid: true, failedSettingKey: '' };
}

const { context, ajaxCalls } = createContext({ collectSettingImpl, pageSettings, dbSettings });

// Sanity-check the coincidence actually holds with the real
// settingsCollectedCorrectly() before trusting the rest of the assertion -
// if this ever stops being true (e.g. that function's own logic changes),
// this test should fail loudly here rather than silently stop testing what
// it claims to.
const collectedWithoutA = [['GROUP', 'KEY_B', 'string', 'value-of-KEY_B'], ['GROUP', 'KEY_D', 'string', 'value-of-KEY_D']];
assert.equal(
  context.settingsCollectedCorrectly(collectedWithoutA, dbSettings),
  true,
  'test setup error: the chosen KEY_A/KEY_D scenario no longer reproduces the count-coincidence this test exists to guard against',
);

context.saveSettings();

assert.equal(ajaxCalls.length, 0, 'saveSettings() must not POST to util.php when any setting failed to collect, even when the count-based check would have let it through');

// Ordinary case: nothing fails to collect - the save must still go through
// exactly as before, confirming the new guard doesn't block a genuinely
// valid save.
const { context: okContext, ajaxCalls: okAjaxCalls } = createContext({
  collectSettingImpl: (prefix, setCodeName, _setType, settingsArray) => {
    settingsArray.push([prefix, setCodeName, 'string', `value-of-${setCodeName}`]);
    return { settingsArray, dataIsValid: true, failedSettingKey: '' };
  },
  pageSettings: [
    { setGroup: 'GROUP', setType: '{}', setKey: 'KEY_A' },
    { setGroup: 'GROUP', setType: '{}', setKey: 'KEY_B' },
  ],
  dbSettings: [{ setKey: 'KEY_A' }, { setKey: 'KEY_B' }],
});
okContext.saveSettings();
assert.equal(okAjaxCalls.length, 1, 'a save where every setting collects successfully must still POST exactly once');

console.log('settings.php saveSettings() collection-failure regression: ok');
