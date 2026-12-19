const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// Regression guard for issue #1878 (ntfy/notification templates showing
// literal "\n" instead of real line breaks) and the PR #1933 review finding
// that fixing it naively also corrupts an *existing* device's own comment
// text (e.g. "C:\new_folder") by misreading its literal backslash as an
// escape sequence - settings_utils.js's generateFormHtml() is shared between
// the Settings page (always JSON-escaped on save, must decode) and
// deviceDetailsEdit.php (an existing device's raw stored value, must not).
const source = fs.readFileSync(path.resolve(__dirname, '../../front/js/settings_utils.js'), 'utf8');

function createContext() {
  const context = {
    console,
    JSON,
    $: () => ({ val: () => '', is: () => false, attr: () => undefined, each: () => {} }),
    setTimeout: () => {},
    getString: key => key,
    encodeSpecialChars: s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'),
    processQuotes: s => s,
    btoa: s => Buffer.from(s, 'binary').toString('base64'),
    createArray: input => (Array.isArray(input) ? input : input ? [input] : []),
  };
  vm.createContext(context);
  vm.runInContext(source, context, { filename: 'settings_utils.js' });
  return context;
}

const ctx = createContext();

/** Render a string-typed textarea setting and return what a real browser's
 * .val() would read back (one leading "\n" right after <textarea> is
 * silently eaten by HTML parsing - a plain regex match isn't, so it's
 * stripped here to match real rendering). */
function renderTextarea(setValue, decodeEscapedText) {
  const setType = JSON.stringify({
    dataType: 'string',
    elements: [{ elementType: 'textarea', elementOptions: [], transformers: [] }],
  });
  const args = [{}, { setKey: 'X', setType, setValue }, undefined, null, 'X', true];
  if (decodeEscapedText !== undefined) args.push(decodeEscapedText);
  const html = ctx.generateFormHtml(...args);
  const match = html.match(/<textarea[^>]*>([\s\S]*?)<\/textarea>/);
  assert(match, 'expected a <textarea> tag in the rendered HTML');
  return match[1].replace(/^\n/, '');
}

// decodeTextareaEscapes() is the standalone decode helper settings_utils.js
// pairs with collectSetting()'s save-time JSON.stringify(...).slice(1, -1).
assert.equal(ctx.decodeTextareaEscapes('a\\nb'), 'a\nb');
assert.equal(ctx.decodeTextareaEscapes(''), '');
assert.equal(ctx.decodeTextareaEscapes(null), null);
assert.equal(ctx.decodeTextareaEscapes('trailing\\'), 'trailing\\', 'invalid escape falls back to raw, does not throw');

// Settings-page path (default decodeEscapedText=true): an escaped template
// renders with real line breaks.
assert.equal(renderTextarea('heading\\nbody', undefined), 'heading\nbody');
assert.equal(renderTextarea('heading\\nbody', true), 'heading\nbody');

// deviceDetailsEdit.php path for an *existing* device (decodeEscapedText=false):
// a raw Windows-path-shaped comment must render byte-for-byte unchanged.
assert.equal(renderTextarea('C:\\new_folder', false), 'C:\\new_folder');

// Leading-newline HTML gotcha: content starting with a real newline after
// decoding must not lose that leading blank line to the browser's own
// one-newline-eating rule for <textarea>.
assert.equal(renderTextarea('\\nheading', true), '\nheading');

console.log('settings textarea decode regression: ok');
