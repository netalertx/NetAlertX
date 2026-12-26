// Ported from front/js/common.js's isBase64() (common.js:333-363) and
// decodeIconHtml() (common.js:381-398), and from
// front/js/ui_components.js's safeAtob() (ui_components.js:1043-1050).

/**
 * Strict base64 validator (ported from common.js's isBase64()): rejects
 * anything whose length isn't a multiple of 4, anything with non-base64
 * characters, and anything that doesn't round-trip (decode then re-encode
 * back to the exact same string) - catches non-canonical input and the
 * atob() byte-dropping edge case this codebase has already hit once.
 * @param value - the candidate base64 string.
 * @returns whether `value` is valid, canonical base64.
 */
function isBase64(value: string): boolean {
  if (typeof value !== 'string' || value.trim() === '') return false;
  if (value.length % 4 !== 0) return false;
  if (!/^[A-Za-z0-9+/]+={0,2}$/.test(value)) return false;

  try {
    const decoded = atob(value);
    const reencoded = btoa(decoded);
    if (reencoded !== value) return false;
    for (let i = 0; i < decoded.length; i++) {
      if (decoded.charCodeAt(i) > 255) return false;
    }
    return true;
  } catch {
    return false;
  }
}

// Tracks (context, value) pairs already console.warn'd about, so repeated
// re-renders don't spam the console with the same bad value - matches
// common.js's own module-level warnedInvalidIconValues Set.
const warnedInvalidIconValues = new Set<string>();

/**
 * Decodes a base64-encoded icon HTML/SVG string for the devIcon column and
 * custom-property action icons - a device/property with corrupted or
 * non-base64 icon data falls back to a visible warning icon instead of
 * throwing. `invalidIconLabel` is passed in (resolved through useStrings())
 * rather than calling getString() directly, since this module has no
 * knowledge of the query/locale layer - same pattern as statusBadge.ts's
 * `labels` parameter.
 * @param value - the raw base64-encoded icon value, or absent.
 * @param context - identifies the caller for the dedup key and console warning (e.g. a device MAC).
 * @param invalidIconLabel - the resolved `Gen_InvalidIcon` string for the fallback icon's title.
 * @returns the decoded HTML string, or a warning-triangle fallback.
 */
export function decodeIconHtml(value: unknown, context: string, invalidIconLabel: string): string {
  if (typeof value === 'string' && value.length % 4 !== 1) {
    const padded = value + '='.repeat((4 - (value.length % 4)) % 4);
    if (isBase64(padded)) {
      return atob(padded);
    }
  }

  const warnKey = `${context}:${String(value)}`;
  if (!warnedInvalidIconValues.has(warnKey)) {
    warnedInvalidIconValues.add(warnKey);
    console.warn(`Invalid icon data (not valid base64) for ${context}:`, value);
  }
  return `<i class="fa-solid fa-triangle-exclamation text-yellow" title="${invalidIconLabel}"></i>`;
}

/**
 * Silent, best-effort base64 decode for a decorative icon preview (the
 * parent-MAC chip and hover-card icon) - ported from ui_components.js's
 * safeAtob(). Unlike decodeIconHtml(), failure is silent (empty string, no
 * warning): this is a secondary preview, not the primary cell content, so
 * legacy never surfaces an error for it either.
 * @param value - the raw base64-encoded icon value, or absent.
 * @returns the decoded HTML string, or an empty string on any failure.
 */
export function safeDecodeIconPreview(value: unknown): string {
  if (!value || typeof value !== 'string') return '';
  try {
    return atob(value);
  } catch {
    return '';
  }
}
