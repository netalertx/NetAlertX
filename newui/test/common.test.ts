// Hash parsing (ported from common.js's getUrlAnchor()) - see the PRD's
// "Preferences: Status".
import { describe, expect, it } from 'vitest';
import { parseUrlAnchor, getPageSizeMenuValues } from '../src/shared/common';

describe('parseUrlAnchor (ported getUrlAnchor)', () => {
  it('#down resolves to "down"', () => {
    expect(parseUrlAnchor('#down', 'my_devices')).toBe('down');
  });

  it('no hash resolves to the default', () => {
    expect(parseUrlAnchor('', 'my_devices')).toBe('my_devices');
  });

  it('#down?x=1 resolves to "down" (text up to the "?")', () => {
    expect(parseUrlAnchor('#down?x=1', 'my_devices')).toBe('down');
  });

  it('bare "#" resolves to the default', () => {
    expect(parseUrlAnchor('#', 'my_devices')).toBe('my_devices');
  });
});

describe('getPageSizeMenuValues (ported getLengthMenu, values only)', () => {
  it('a base value (20) changes nothing', () => {
    expect(getPageSizeMenuValues(20)).toEqual([10, 20, 25, 50, 100, 500, 100000]);
  });

  it('30 (not a base value) is inserted in sorted order, matching the documented getLengthMenu(30) example', () => {
    expect(getPageSizeMenuValues(30)).toEqual([10, 20, 25, 30, 50, 100, 500, 100000]);
  });

  it('a value larger than every base value is appended at the end', () => {
    expect(getPageSizeMenuValues(200000)).toEqual([10, 20, 25, 50, 100, 500, 100000, 200000]);
  });

  it('a non-finite newEntry (NaN) is ignored, returning the base menu unchanged', () => {
    expect(getPageSizeMenuValues(NaN)).toEqual([10, 20, 25, 50, 100, 500, 100000]);
  });
});
