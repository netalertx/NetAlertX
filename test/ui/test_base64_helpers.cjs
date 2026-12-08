const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.resolve(__dirname, '../../front/js/common.js'), 'utf8');

/** Extract a top-level `function name(...) { ... }` from common.js by brace matching. */
function extractFunction(name) {
  const start = source.indexOf(`function ${name}(`);
  assert.notEqual(start, -1, `${name} not found in common.js`);
  let depth = 0;
  for (let i = source.indexOf('{', start); i < source.length; i++) {
    if (source[i] === '{') depth++;
    if (source[i] === '}' && --depth === 0) return source.slice(start, i + 1);
  }
  throw new Error(`unterminated function ${name}`);
}

/** Load the real isBase64()/decodeIconHtml() into a VM context with stubbed globals. */
function createContext() {
  const context = {
    console: { warn() {} },
    atob: s => Buffer.from(s, 'base64').toString('binary'),
    btoa: s => Buffer.from(s, 'binary').toString('base64'),
    getString: key => key,
    warnedInvalidIconValues: new Set(),
  };
  vm.createContext(context);
  vm.runInContext(`${extractFunction('isBase64')}\n${extractFunction('decodeIconHtml')}`, context);
  return context;
}

const b64 = s => Buffer.from(s).toString('base64');
const ctx = createContext();

// isBase64 (settings predicate) stays strict: length must be a multiple of 4.
assert.equal(ctx.isBase64('abcde'), false, 'short plain text must not look encoded');
assert.equal(ctx.isBase64('abc'), false);
assert.equal(ctx.isBase64('abcdef'), false, 'plain text that atob() would accept unpadded');
assert.equal(ctx.isBase64(''), false);
assert.equal(ctx.isBase64(b64('<i>x</i>')), true);
assert.equal(ctx.isBase64(b64('<i>x</i>').replace(/=+$/, '')), false, 'unpadded stays rejected for settings');

// decodeIconHtml accepts unpadded Base64 icon data.
const icon = '<i>x</i>';
const padded = b64(icon);
const unpadded = padded.replace(/=+$/, '');
assert.notEqual(padded, unpadded, 'fixture must actually need padding');
assert.equal(ctx.decodeIconHtml(padded, 't'), icon);
assert.equal(ctx.decodeIconHtml(unpadded, 't'), icon);

// Invalid / empty icon data falls back to the warning icon.
for (const bad of ['abcde', 'a', '', '!!!!', null, undefined]) {
  assert.match(ctx.decodeIconHtml(bad, 't'), /fa-triangle-exclamation/, `bad value ${String(bad)}`);
}

console.log('base64 helpers regression: ok');
