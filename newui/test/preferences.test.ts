// Round-trip and invalid-value-fallback tests for the shared preferences
// module - see the PRD's Test 7 ("Shared-key round trip ... set an invalid
// value in each key ... confirm the new UI falls back to defaults without
// throwing and without overwriting the bad value").
import { describe, expect, it } from 'vitest';
import {
  DEFAULT_SORT,
  PAGE_SIZE_KEY,
  SORT_ORDER_KEY,
  VISIBLE_MACS_KEY,
  getPageSize,
  getSortOrder,
  setPageSize,
  setSortOrder,
  setVisibleMacs,
} from '../src/shared/preferences';

/** Minimal Storage-like in-memory stand-in, so these tests don't need jsdom. */
function makeStorage(initial: Record<string, string> = {}) {
  const store = new Map(Object.entries(initial));
  return {
    getItem: (k: string) => (store.has(k) ? store.get(k)! : null),
    setItem: (k: string, v: string) => store.set(k, v),
    _store: store,
  };
}

describe('page size (nax_parTableRows)', () => {
  it('falls back to the default when absent', () => {
    const storage = makeStorage();
    expect(getPageSize(storage, 10)).toBe(10);
  });

  it('the stored value wins over the default', () => {
    const storage = makeStorage({ [PAGE_SIZE_KEY]: '25' });
    expect(getPageSize(storage, 10)).toBe(25);
  });

  it('an invalid value falls back to the default without throwing and without being overwritten', () => {
    const storage = makeStorage({ [PAGE_SIZE_KEY]: 'abc' });
    expect(() => getPageSize(storage, 10)).not.toThrow();
    expect(getPageSize(storage, 10)).toBe(10);
    expect(storage.getItem(PAGE_SIZE_KEY)).toBe('abc'); // not written back
  });

  it('a value not in the page-size menu falls back to the default', () => {
    const storage = makeStorage({ [PAGE_SIZE_KEY]: '7' });
    expect(getPageSize(storage, 10)).toBe(10);
  });

  it('setPageSize writes a plain integer string immediately', () => {
    const storage = makeStorage();
    setPageSize(storage, 25);
    expect(storage.getItem(PAGE_SIZE_KEY)).toBe('25');
  });
});

describe('sort order (nax_parTableOrder)', () => {
  it('falls back to the default [[3,"desc"]] when absent', () => {
    const storage = makeStorage();
    expect(getSortOrder(storage, 38)).toEqual(DEFAULT_SORT[0]);
  });

  it('the stored value wins and only the first pair is used', () => {
    const storage = makeStorage({ [SORT_ORDER_KEY]: JSON.stringify([[0, 'asc'], [5, 'desc']]) });
    expect(getSortOrder(storage, 38)).toEqual([0, 'asc']);
  });

  it('an out-of-range index falls back to the default without throwing and without being overwritten', () => {
    const storage = makeStorage({ [SORT_ORDER_KEY]: '[[99,"asc"]]' });
    expect(() => getSortOrder(storage, 38)).not.toThrow();
    expect(getSortOrder(storage, 38)).toEqual(DEFAULT_SORT[0]);
    expect(storage.getItem(SORT_ORDER_KEY)).toBe('[[99,"asc"]]'); // not written back
  });

  it('malformed JSON falls back to the default without throwing', () => {
    const storage = makeStorage({ [SORT_ORDER_KEY]: 'not-json' });
    expect(() => getSortOrder(storage, 38)).not.toThrow();
    expect(getSortOrder(storage, 38)).toEqual(DEFAULT_SORT[0]);
  });

  it('setSortOrder writes the legacy [[index, direction]] format', () => {
    const storage = makeStorage();
    setSortOrder(storage, 2, 'asc');
    expect(storage.getItem(SORT_ORDER_KEY)).toBe(JSON.stringify([[2, 'asc']]));
  });
});

describe('ntx_visible_macs', () => {
  it('writes a comma-joined string with no spaces or brackets', () => {
    const storage = makeStorage();
    setVisibleMacs(storage, ['aa:bb:cc:dd:ee:01', 'aa:bb:cc:dd:ee:02']);
    expect(storage.getItem(VISIBLE_MACS_KEY)).toBe('aa:bb:cc:dd:ee:01,aa:bb:cc:dd:ee:02');
  });

  it('an empty row set writes an empty string', () => {
    const storage = makeStorage();
    setVisibleMacs(storage, []);
    expect(storage.getItem(VISIBLE_MACS_KEY)).toBe('');
  });
});
