// Sort-index-to-field translation (the "known legacy quirk, copied on
// purpose": the same raw stored index resolves to a different field once
// UI_device_columns changes, because the index is positional). Reuses story
// 01's DEFAULT_SELECTED_KEYS/REORDERED_SELECTED_KEYS fixtures so this test
// and the live spec 3 companions are provably checking the same scenario.
import { describe, expect, it } from 'vitest';
import { fieldAtPosition } from '../src/pages/devices/columns';
// eslint-disable-next-line @typescript-eslint/no-var-requires
const { DEFAULT_SELECTED_KEYS, REORDERED_SELECTED_KEYS } = require('../../test/e2e/devices-fixtures.js');

describe('fieldAtPosition (ported mapColumnIndexToFieldName)', () => {
  it('position 3 under the default selection resolves to devStatus', () => {
    expect(fieldAtPosition(3, DEFAULT_SELECTED_KEYS)).toBe('devStatus');
  });

  it('the same raw index (3) resolves to a different field under REORDERED_SELECTED_KEYS', () => {
    const defaultField = fieldAtPosition(3, DEFAULT_SELECTED_KEYS);
    const reorderedField = fieldAtPosition(3, REORDERED_SELECTED_KEYS);
    expect(reorderedField).not.toBe(defaultField);
  });

  it('position 0 under REORDERED_SELECTED_KEYS resolves to devStatus (the first visible column)', () => {
    expect(fieldAtPosition(0, REORDERED_SELECTED_KEYS)).toBe('devStatus');
  });

  it('an out-of-range position returns undefined', () => {
    expect(fieldAtPosition(10000, DEFAULT_SELECTED_KEYS)).toBeUndefined();
  });
});
