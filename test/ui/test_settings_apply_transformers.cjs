const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// Regression guard: collectSetting()'s simpleValue/checkbox/textarea/array
// handlers all read a setting's current value via `$('#'+setCodeName).val()`
// before calling applyTransformers() on it. When that element isn't present
// in the DOM at the moment a save is triggered (confirmed live: SMTP_PASS's
// input briefly has zero matches during settings.php's own save flow -
// jQuery's `.val()` on an empty selection returns `undefined`, not `""`),
// two separate uncaught TypeErrors were reachable from that single root
// cause: applyTransformers()'s "prefix|base64" case called
// `val.startsWith(...)` directly, and collectSetting()'s own `textarea`
// handler called `JSON.stringify(value).slice(1, -1)` - `JSON.stringify()`
// on `undefined` returns `undefined` itself, not a string, so `.slice()`
// throws too. Either exception propagated out of the forEach loop
// collecting every other setting, so the whole save silently never reached
// the actual util.php POST - no reload, no toast, no write, for *any*
// setting, not just the missing one.
const source = fs.readFileSync(path.resolve(__dirname, '../../front/js/settings_utils.js'), 'utf8');

function createContext() {
  const context = {
    console,
    btoa: s => Buffer.from(s, 'binary').toString('base64'),
    isBase64: s => {
      try { return Buffer.from(s, 'base64').toString('base64') === s; } catch { return false; }
    },
    // Only needed for settings_utils.js's own top-level (non-function-scoped)
    // setup code to load without throwing - never actually invoked by the
    // applyTransformers() calls this test exercises.
    $: () => ({ on: () => {}, val: () => '', is: () => false, attr: () => undefined, each: () => {} }),
    setTimeout: () => {},
  };
  vm.createContext(context);
  vm.runInContext(source, context, { filename: 'settings_utils.js' });
  return context;
}

const ctx = createContext();

// The actual crashing case: no value to transform at all.
assert.equal(ctx.applyTransformers(undefined, ['prefix|base64']), undefined);
assert.equal(ctx.applyTransformers(null, ['prefix|base64']), null);

// Every other transformer must tolerate the same missing-value shape -
// none of them has a documented "undefined is fine" contract either.
assert.equal(ctx.applyTransformers(undefined, ['sha256']), undefined);
assert.equal(ctx.applyTransformers(undefined, ['base64']), undefined);
assert.equal(ctx.applyTransformers(undefined, []), undefined);

// A real, present value must still be transformed exactly as before -
// guarding against undefined/null must not change behavior for the
// ordinary case.
assert.equal(ctx.applyTransformers('password', ['prefix|base64']), 'base64:' + Buffer.from('password', 'binary').toString('base64'));
assert.equal(ctx.applyTransformers('base64:already', ['prefix|base64']), 'base64:already');

// collectSetting()'s own textarea handler has the same real DOM-missing
// element reachable through a second path: JSON.stringify(undefined) is
// itself undefined, not a string, so the pre-existing `.slice(1, -1)` call
// on it throws too. A fresh context with $() stubbed to simulate the
// missing element (.val() => undefined) for every selector.
function createMissingElementContext() {
  const context = {
    console,
    JSON,
    btoa: s => Buffer.from(s, 'binary').toString('base64'),
    isBase64: s => {
      try { return Buffer.from(s, 'base64').toString('base64') === s; } catch { return false; }
    },
    $: () => ({ on: () => {}, val: () => undefined, is: () => false, attr: () => undefined, each: () => {} }),
    setTimeout: () => {},
    processQuotes: s => s,
  };
  vm.createContext(context);
  vm.runInContext(source, context, { filename: 'settings_utils.js' });
  return context;
}

// A fresh context simulating a *present* element with a real value, to
// confirm the missing-element guard below doesn't change behavior for the
// ordinary, element-actually-there case.
function createPresentElementContext(storedValue) {
  const context = {
    console,
    JSON,
    btoa: s => Buffer.from(s, 'binary').toString('base64'),
    isBase64: s => {
      try { return Buffer.from(s, 'base64').toString('base64') === s; } catch { return false; }
    },
    $: () => ({ length: 1, on: () => {}, val: () => storedValue, is: () => false, attr: () => undefined, each: () => {} }),
    setTimeout: () => {},
    processQuotes: s => s,
  };
  vm.createContext(context);
  vm.runInContext(source, context, { filename: 'settings_utils.js' });
  return context;
}

const stringSetType = JSON.stringify({
  dataType: 'string',
  elements: [{ elementType: 'input', elementOptions: [{ type: 'password' }], transformers: [] }],
});
const textareaSetType = JSON.stringify({
  dataType: 'string',
  elements: [{ elementType: 'textarea', elementOptions: [], transformers: [] }],
});

// The actual data-loss case this guards: collectSetting() must not push an
// undefined value for a setting whose own input element wasn't found - that
// would otherwise serialize to JSON null, and util.php's saveSettings()
// writes a null settingValue as an empty string, silently clearing whatever
// was previously stored (a password, in the real SMTP_PASS case). Reusing
// the existing dataIsValid:false signal routes this through
// settingsCollectedCorrectly()'s already-tested missing-setting check
// instead, which aborts the whole save with a visible error rather than
// writing a blank value over real data.
for (const [label, setType] of [['simpleValue/password', stringSetType], ['textarea', textareaSetType]]) {
  const missingCtx = createMissingElementContext();
  const result = missingCtx.collectSetting('GROUP', 'MISSING_SETTING', setType, []);
  assert.equal(result.dataIsValid, false, `${label}: a missing element must fail validation, not collect undefined`);
  assert.equal(result.failedSettingKey, 'MISSING_SETTING', label);
  assert.equal(result.settingsArray.length, 0, `${label}: nothing should be pushed for a missing element`);
}

// Ordinary case: the element is actually present with a real stored value -
// must still collect normally (dataIsValid:true, the real value pushed).
for (const [label, setType, stored] of [['simpleValue/password', stringSetType, 'base64:password'], ['textarea', textareaSetType, 'hello world']]) {
  const presentCtx = createPresentElementContext(stored);
  const result = presentCtx.collectSetting('GROUP', 'PRESENT_SETTING', setType, []);
  assert.equal(result.dataIsValid, true, label);
  assert.equal(result.settingsArray.length, 1, label);
  assert.equal(result.settingsArray[0][3], stored, label);
}

console.log('settings_utils.js applyTransformers/collectSetting undefined-value regression: ok');
