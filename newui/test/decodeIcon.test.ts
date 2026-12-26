// Ported icon-decoding logic (common.js's isBase64/decodeIconHtml,
// ui_components.js's safeAtob) - see decodeIcon.ts.
import { describe, expect, it, vi } from 'vitest';
import { decodeIconHtml, safeDecodeIconPreview } from '../src/shared/decodeIcon';

const ICON_HTML = '<i class="fa-solid fa-laptop"></i>';
const VALID_B64 = btoa(ICON_HTML);

describe('decodeIconHtml', () => {
  it('decodes valid base64', () => {
    expect(decodeIconHtml(VALID_B64, 'test', 'Invalid icon')).toBe(ICON_HTML);
  });

  it('decodes unpadded base64 (re-pads before validating)', () => {
    const unpadded = VALID_B64.replace(/=+$/, '');
    expect(decodeIconHtml(unpadded, 'test', 'Invalid icon')).toBe(ICON_HTML);
  });

  it('falls back to a warning icon for malformed base64', () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const result = decodeIconHtml('not-valid-base64!!!', 'aa:bb:cc', 'Invalid icon');
    expect(result).toContain('fa-triangle-exclamation');
    expect(result).toContain('Invalid icon');
    expect(warnSpy).toHaveBeenCalledTimes(1);
    warnSpy.mockRestore();
  });

  it('warns only once per distinct (context, value) pair', () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
    decodeIconHtml('bad-value', 'dedup-test-mac', 'Invalid icon');
    decodeIconHtml('bad-value', 'dedup-test-mac', 'Invalid icon');
    decodeIconHtml('bad-value', 'dedup-test-mac', 'Invalid icon');
    expect(warnSpy).toHaveBeenCalledTimes(1);
    warnSpy.mockRestore();
  });

  it('falls back for empty/undefined values', () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
    expect(decodeIconHtml(undefined, 'empty-test', 'Invalid icon')).toContain('fa-triangle-exclamation');
    warnSpy.mockRestore();
  });
});

describe('safeDecodeIconPreview', () => {
  it('decodes valid base64', () => {
    expect(safeDecodeIconPreview(VALID_B64)).toBe(ICON_HTML);
  });

  it('returns an empty string for malformed base64, silently (no warning)', () => {
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => {});
    expect(safeDecodeIconPreview('not-valid!!!')).toBe('');
    expect(warnSpy).not.toHaveBeenCalled();
    warnSpy.mockRestore();
  });

  it('returns an empty string for empty/undefined values', () => {
    expect(safeDecodeIconPreview('')).toBe('');
    expect(safeDecodeIconPreview(undefined)).toBe('');
  });
});
