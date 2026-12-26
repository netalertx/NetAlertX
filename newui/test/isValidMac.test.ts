// MAC validation (ported from common.js's checkMacOrInternet/isValidMac,
// with the mixed-separator bug fixed - see CLAUDE.md's "regex literals for
// a commonly-validated shape" convention: legacy's
// /^([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})$/ validates each byte-pair's
// separator independently, so it wrongly accepts "aa:bb-cc:dd-ee:ff").
import { describe, expect, it } from 'vitest';
import { isValidMac } from '../src/shared/isValidMac';

describe('isValidMac', () => {
  it('accepts a colon-separated MAC', () => {
    expect(isValidMac('aa:bb:cc:dd:ee:ff')).toBe(true);
  });

  it('accepts a hyphen-separated MAC', () => {
    expect(isValidMac('aa-bb-cc-dd-ee-ff')).toBe(true);
  });

  it('accepts uppercase hex digits', () => {
    const lower = 'aa:bb:cc:dd:ee:ff';
    expect(isValidMac(lower.toUpperCase())).toBe(true);
  });

  it('accepts the "internet" pseudo-MAC sentinel, case-insensitively', () => {
    expect(isValidMac('Internet')).toBe(true);
    expect(isValidMac('INTERNET')).toBe(true);
  });

  it('rejects a mixed-separator MAC - the bug legacy\'s own regex has', () => {
    expect(isValidMac('aa:bb-cc:dd-ee:ff')).toBe(false);
  });

  it('rejects a too-short value', () => {
    expect(isValidMac('aa:bb:cc:dd:ee')).toBe(false);
  });

  it('rejects non-hex characters', () => {
    expect(isValidMac('zz:bb:cc:dd:ee:ff')).toBe(false);
  });

  it('rejects empty/undefined/null', () => {
    expect(isValidMac('')).toBe(false);
    expect(isValidMac(undefined)).toBe(false);
    expect(isValidMac(null)).toBe(false);
  });
});
