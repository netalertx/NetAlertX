// Typed module for the three shared legacy localStorage keys the Devices
// table reads/writes - see the PRD's "Preferences (no parallel store)" and
// epic decision 5/10. Same-origin as legacy, same key names and formats, so
// a user switching between the old and new UI sees the same page size/sort.
// This module never persists anything query-related (epic decision 2's
// boundary) and is the *only* place these three keys are read or written
// from the new UI (structural test, test/dry.test.ts).

import { getPageSizeMenuValues } from './common';

export const PAGE_SIZE_KEY = 'nax_parTableRows';
export const SORT_ORDER_KEY = 'nax_parTableOrder';
export const VISIBLE_MACS_KEY = 'ntx_visible_macs';

export const DEFAULT_SORT: [number, 'asc' | 'desc'][] = [[3, 'desc'], [0, 'asc']];

/**
 * Reads the stored page size (nax_parTableRows), falling back to
 * `defaultSize` when absent or not one of the page-size menu's options
 * (ported behavior: "accept only a value present in the page-size menu;
 * anything else falls back to the default and is not written back"). The
 * menu is `defaultSize`'s own dynamic menu (getPageSizeMenuValues), not the
 * fixed base list, matching legacy's getLengthMenu(newEntry) and the PRD's
 * literal wording. Note this makes no observable difference to this
 * function's return value by itself (the dynamic menu only ever adds
 * `defaultSize`, and an invalid value already falls back to `defaultSize`
 * either way) - the actual user-visible fix is DevicesPage.tsx's
 * `pageSizeOptions` now being this same dynamic menu, so a custom
 * UI_DEFAULT_PAGE_SIZE off the base 7 values is a real, selectable <option>
 * instead of silently missing from the dropdown.
 * @param storage - a Storage-like object (window.localStorage in prod).
 * @param defaultSize - UI_DEFAULT_PAGE_SIZE, used as the fallback and to build the valid menu.
 * @returns the stored page size, or `defaultSize`.
 */
export function getPageSize(storage: Pick<Storage, 'getItem'>, defaultSize: number): number {
  const raw = storage.getItem(PAGE_SIZE_KEY);
  if (raw === null || raw === '') {
    return defaultSize;
  }
  const parsed = parseInt(raw, 10);
  if (!Number.isFinite(parsed) || !getPageSizeMenuValues(defaultSize).includes(parsed)) {
    return defaultSize;
  }
  return parsed;
}

/**
 * Writes the page size immediately, as a plain integer string (ported:
 * legacy's setCache stringifies the number on the length-change event).
 * @param storage - a Storage-like object (window.localStorage in prod).
 * @param size - the new page size to persist.
 */
export function setPageSize(storage: Pick<Storage, 'setItem'>, size: number): void {
  storage.setItem(PAGE_SIZE_KEY, String(size));
}

/**
 * Reads the stored sort order (nax_parTableOrder, legacy format
 * `[[columnIndex, 'asc'|'desc']]`), falling back to DEFAULT_SORT when
 * absent, malformed, or the stored index is out of range for
 * `fullColumnCount` (ported: "If the stored index is out of range, fall
 * back to the default"). Only the first pair is ever used (ported: "legacy
 * does", devices-table.js:292).
 * @param storage - a Storage-like object.
 * @param fullColumnCount - length of the full (hidden-included) column order, for range-checking the stored index.
 * @returns the `[index, direction]` pair to apply.
 */
export function getSortOrder(
  storage: Pick<Storage, 'getItem'>,
  fullColumnCount: number,
): [number, 'asc' | 'desc'] {
  const raw = storage.getItem(SORT_ORDER_KEY);
  if (!raw) {
    return DEFAULT_SORT[0];
  }
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed) || !Array.isArray(parsed[0])) {
      return DEFAULT_SORT[0];
    }
    const [index, dir] = parsed[0];
    if (
      typeof index !== 'number'
      || !Number.isInteger(index)
      || index < 0
      || index >= fullColumnCount
      || (dir !== 'asc' && dir !== 'desc')
    ) {
      return DEFAULT_SORT[0];
    }
    return [index, dir];
  } catch {
    return DEFAULT_SORT[0];
  }
}

/**
 * Writes the sort order on every change (ported: legacy's order.dt handler), in legacy's JSON array-of-pairs format.
 * @param storage - a Storage-like object (window.localStorage in prod).
 * @param index - position in the full (hidden-included) column order, not the visible-only index.
 * @param dir - sort direction to persist alongside `index`.
 */
export function setSortOrder(storage: Pick<Storage, 'setItem'>, index: number, dir: 'asc' | 'desc'): void {
  storage.setItem(SORT_ORDER_KEY, JSON.stringify([[index, dir]]));
}

/**
 * Writes ntx_visible_macs as a comma-joined string of MACs in display
 * order, with no spaces and no brackets (ported: CACHE_KEYS.VISIBLE_MACS;
 * legacy passes an array to setItem, which stringifies it the same way).
 * The device-details page reads this with .split(',') - a JSON array or a
 * different separator would silently break its prev/next navigation.
 * @param storage - a Storage-like object (window.localStorage in prod).
 * @param macs - MACs of the currently shown rows, in display order.
 */
export function setVisibleMacs(storage: Pick<Storage, 'setItem'>, macs: string[]): void {
  storage.setItem(VISIBLE_MACS_KEY, macs.join(','));
}
