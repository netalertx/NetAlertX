// Test 16 / Test 2 (drift check): columns.ts must not silently diverge from
// front/js/device-columns.js, since devices-table.js indexes
// DEVICE_COLUMN_FIELDS positionally and a drift would show the wrong data
// under the wrong header. Also checks the per-column invariants the PRD
// calls out explicitly ("list equality is not enough").
import { describe, expect, it } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import {
  AVAILABLE_COLUMN_KEYS,
  COLUMNS,
  DEVICE_COLUMN_FIELDS,
  computeTableColumnOrder,
  computeVisibleColumnOrder,
  fieldAtPosition,
} from '../src/pages/devices/columns';

const REPO_ROOT = path.join(__dirname, '..', '..');

/** Extracts the quoted strings, in source order, from device-columns.js's DEVICE_COLUMN_FIELDS array literal. */
function parseLegacyFields(): string[] {
  const src = fs.readFileSync(path.join(REPO_ROOT, 'front/js/device-columns.js'), 'utf8');
  const block = src.match(/const DEVICE_COLUMN_FIELDS = \[([\s\S]*?)\];/);
  if (!block) throw new Error('DEVICE_COLUMN_FIELDS not found in device-columns.js');
  return Array.from(block[1].matchAll(/"(\w+)"/g)).map((m) => m[1]);
}

/** Extracts the Device_TableHead_* -> fieldName pairs from device-columns.js's COLUMN_NAME_MAP literal. */
function parseLegacyColumnNameMap(): Record<string, string> {
  const src = fs.readFileSync(path.join(REPO_ROOT, 'front/js/device-columns.js'), 'utf8');
  const block = src.match(/const COLUMN_NAME_MAP = \{([\s\S]*?)\};/);
  if (!block) throw new Error('COLUMN_NAME_MAP not found in device-columns.js');
  const map: Record<string, string> = {};
  for (const m of block[1].matchAll(/"([\w]+)":\s*"([\w]+)"/g)) {
    map[m[1]] = m[2];
  }
  return map;
}

function loadEnUsStrings(): Record<string, string> {
  return JSON.parse(fs.readFileSync(path.join(REPO_ROOT, 'front/php/templates/language/en_us.json'), 'utf8'));
}

describe('columns.ts vs device-columns.js drift check', () => {
  it('DEVICE_COLUMN_FIELDS matches device-columns.js position-for-position', () => {
    const legacy = parseLegacyFields();
    expect(DEVICE_COLUMN_FIELDS).toEqual(legacy);
  });

  it('every field maps to the same label key as COLUMN_NAME_MAP (for keys present there)', () => {
    const legacyMap = parseLegacyColumnNameMap();
    for (const { field, labelKey } of COLUMNS) {
      // Device_TableHead_MAC intentionally differs from position 9's field
      // (devIsRandomMac) - the map's own comment calls this out explicitly
      // as a deliberate non-collapse. Skip that one key by design.
      if (labelKey === 'Device_TableHead_MAC') continue;
      if (legacyMap[labelKey] !== undefined) {
        expect(legacyMap[labelKey]).toBe(field);
      }
    }
  });
});

describe('column identity invariants (Test 16)', () => {
  it('every field name exists in DEVICE_COLUMN_FIELDS', () => {
    for (const { field } of COLUMNS) {
      expect(DEVICE_COLUMN_FIELDS).toContain(field);
    }
  });

  it('every label key exists in en_us.json', () => {
    const strings = loadEnUsStrings();
    for (const { labelKey } of COLUMNS) {
      expect(strings[labelKey]).toBeDefined();
    }
  });

  it('a synthetic UI_device_columns fixture with a hidden column ahead of a visible one gives the expected visible order', () => {
    // Mirrors test/e2e/devices-fixtures.js's REORDERED_SELECTED_KEYS design
    // note: selecting Status/Favorite/Name (positions 10, 4, 0) leaves Owner
    // (position 1) hidden but ahead of them in the available order.
    const selected = ['Device_TableHead_Status', 'Device_TableHead_Favorite', 'Device_TableHead_Name'];
    const visible = computeVisibleColumnOrder(selected, AVAILABLE_COLUMN_KEYS);
    expect(visible.map((i) => DEVICE_COLUMN_FIELDS[i])).toEqual(['devStatus', 'devFavorite', 'devName']);
  });

  it('the sort position resolves to the expected field with hidden columns counted', () => {
    const selected = ['Device_TableHead_Status', 'Device_TableHead_Favorite', 'Device_TableHead_Name'];
    // Position 0 in the full order is the first visible column (devStatus);
    // full column count is still AVAILABLE_COLUMN_KEYS.length including hidden ones.
    expect(fieldAtPosition(0, selected)).toBe('devStatus');
    const order = computeTableColumnOrder(selected);
    expect(order.length).toBe(AVAILABLE_COLUMN_KEYS.length);
  });
});
