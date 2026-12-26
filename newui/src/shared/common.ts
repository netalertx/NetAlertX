// Small helpers ported from front/js/common.js, kept to exactly what the
// Devices table spike needs (see the PRD's "Cells" and "Preferences"
// sections). Not a general port of common.js.

// Mirrors front/js/common.js's module-level emptyArr.
const EMPTY_VALUES: ReadonlyArray<unknown> = ['undefined', '', undefined, null, 'null'];

/**
 * True when `value` is one of the legacy "empty" sentinels (ported from common.js's isEmpty()/emptyArr).
 * @param value - the value to test.
 * @returns whether `value` matches one of the legacy empty sentinels.
 */
export function isEmpty(value: unknown): boolean {
  return EMPTY_VALUES.includes(value as never);
}

/**
 * HTML-escapes a string for safe insertion as text (ported from common.js's encodeSpecialChars()).
 * @param str - the raw value to escape; null/undefined render as an empty string.
 * @returns the escaped string.
 */
export function encodeSpecialChars(str: unknown): string {
  if (str === null || str === undefined) {
    return '';
  }
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/**
 * Parses the URL hash the way common.js's getUrlAnchor() does: the text
 * after '#', up to a '?' if present; returns defaultValue if there is no
 * hash at all.
 * @param hash - e.g. "#down?x=1" (window.location.hash).
 * @param defaultValue - returned when hash is empty/absent.
 * @returns the parsed status token, or `defaultValue`.
 */
export function parseUrlAnchor(hash: string, defaultValue: string): string {
  if (!hash || !hash.includes('#')) {
    return defaultValue;
  }
  let target = hash.substring(hash.indexOf('#') + 1);
  if (target.includes('?')) {
    target = target.split('?')[0];
  }
  return target || defaultValue;
}

// Base page-size menu values, ported from ui_components.js's
// getLengthMenu()'s `values` array.
const BASE_PAGE_SIZE_OPTIONS: readonly number[] = [10, 20, 25, 50, 100, 500, 100000];

/**
 * The page-size menu, with `newEntry` (UI_DEFAULT_PAGE_SIZE) inserted in
 * sorted order if it isn't already one of the base values - ported from
 * ui_components.js's getLengthMenu(newEntry), whose own `values` array this
 * mirrors. UI_DEFAULT_PAGE_SIZE is a freeform integer setting (`config.json`
 * dataType "integer", no enum), so legacy's dynamic insert is real behavior
 * admins rely on, not UI sugar - a value outside the base 7 (e.g. 15, 30,
 * 75) must still be selectable, matching legacy exactly (correction: an
 * earlier version of this file treated the insert as skippable legacy
 * sugar, which silently dropped a configured default from the menu).
 * @param newEntry - UI_DEFAULT_PAGE_SIZE's current value.
 * @returns the sorted, deduplicated menu values.
 */
export function getPageSizeMenuValues(newEntry: number): number[] {
  const values = [...BASE_PAGE_SIZE_OPTIONS];
  if (!Number.isFinite(newEntry) || values.includes(newEntry)) {
    return values;
  }
  const idx = values.findIndex((v) => v > newEntry);
  if (idx === -1) {
    values.push(newEntry);
  } else {
    values.splice(idx, 0, newEntry);
  }
  return values;
}

/**
 * Navigates to a tile's status view the same way legacy's forceLoadUrl()
 * does (common.js:769-774): a real hash change plus a full page reload, not
 * a client-side re-render - matches legacy's tile onclick exactly (the
 * epic's decision 3, parity-only; SPA-native status switching without a
 * reload is tracked as a separate, deferred open issue).
 * @param status - the status token to navigate to (e.g. 'down', 'my_devices').
 */
export function navigateToStatus(status: string): void {
  window.location.hash = status;
  window.location.reload();
}
