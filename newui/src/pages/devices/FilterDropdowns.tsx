import { useMemo, useState } from 'react';
import { COLUMNS } from './columns';
import type { DeviceFilterRow } from '../../hooks/useDeviceFilters';

export interface ColumnFilter {
  filterColumn: string;
  filterValue: string;
}

interface FilterOption {
  value: string;
  label: string;
}

interface FilterSpec {
  field: string;
  labelKey: string;
  options: FilterOption[];
}

// The label-key -> field lookup this component needs, reused from the
// existing columns registry (decision 10) rather than porting
// device-columns.js's COLUMN_NAME_MAP wholesale: that map has a
// devMac/devIsRandomMac quirk (Device_TableHead_MAC resolves to devMac,
// not the display column sitting at that label) irrelevant here - checked
// server/db/device_filter_columns.py's DEVICE_FILTER_COLUMNS registry (the
// real single source of truth for which columns are filterable) and
// confirmed every one of its 12 fields already has a matching field/labelKey
// pair in COLUMNS with no divergence.
const LABEL_KEY_TO_FIELD: Record<string, string> = Object.fromEntries(
  COLUMNS.map((c) => [c.labelKey, c.field]),
);

/**
 * Shapes the raw per-column filter-value rows (useDeviceFilters.ts) into one
 * filter spec per configured column (ported from devices-filters.js's
 * initFilters(), :17-121): filtered to columnsFilters, deduped by value,
 * sorted alphabetically by label - in columnsFilters' own order.
 * @param rows - the raw filter-value rows.
 * @param columnsFilters - UI_columns_filters' selected label keys, in order.
 * @returns one FilterSpec per resolvable, non-empty column filter.
 */
function buildFilterSpecs(rows: DeviceFilterRow[], columnsFilters: string[]): FilterSpec[] {
  const specs: FilterSpec[] = [];
  columnsFilters.forEach((labelKey) => {
    const field = LABEL_KEY_TO_FIELD[labelKey];
    if (!field) {
      console.warn(`Invalid column header string key: ${labelKey}`);
      return;
    }
    const entries = rows.filter((r) => r.columnName === field);
    if (entries.length === 0) return;

    const optionsMap = new Map<string, FilterOption>();
    entries.forEach((entry) => {
      // A NUMERIC-affinity column (e.g. devGroup, declared STRING(10) in
      // schema/app.sql - SQLite assigns NUMERIC affinity to any declared
      // type that isn't recognizably CHAR/TEXT/INT/BLOB/REAL) stores and
      // returns a purely-numeric value as a real number, not a string -
      // row_to_json/json.dumps then serialize it as a bare JSON number.
      // Normalizing to a string here, and using that same string as the
      // dedup key, keeps a.label.localeCompare() below from throwing and
      // keeps dedup consistent regardless of the value's wire type.
      const value = String(entry.columnValue);
      const label = String(entry.columnLabel || entry.columnValue);
      if (!optionsMap.has(value)) {
        optionsMap.set(value, { value, label });
      }
    });
    const options = Array.from(optionsMap.values()).sort((a, b) => a.label.localeCompare(b.label));
    specs.push({ field, labelKey, options });
  });
  return specs;
}

/**
 * Column filter dropdowns above the Devices table (ported from
 * devices-filters.js's initFilters()/renderFilters() and
 * devices_filters.php's renderFilterDropdown() as native JSX, replacing the
 * PHP round trip - same reasoning as Tiles' "Rejected: calling
 * tile_cards.php for HTML"). Selection state is local; `onFilterChange` is
 * called with the same {filterColumn, filterValue} shape collectFilters()
 * already produces (devices-filters.js:174-195), on every change.
 */
export function FilterDropdowns({
  rows, columnsFilters, str, onFilterChange,
}: {
  rows: DeviceFilterRow[];
  columnsFilters: string[];
  str: (key: string) => string;
  onFilterChange: (filters: ColumnFilter[]) => void;
}) {
  const specs = useMemo(() => buildFilterSpecs(rows, columnsFilters), [rows, columnsFilters]);
  const [selected, setSelected] = useState<Record<string, string>>({});

  if (specs.length === 0) return null;

  const handleChange = (field: string, value: string) => {
    const next = { ...selected, [field]: value };
    setSelected(next);
    const filters: ColumnFilter[] = Object.entries(next)
      .filter(([, v]) => v !== '')
      .map(([filterColumn, filterValue]) => ({ filterColumn, filterValue }));
    onFilterChange(filters);
  };

  return (
    // AdminLTE "box" structure (box/box-header/box-title/box-body) - ported
    // from devices.php:80-90, not just the bare #columnFiltersWrap/
    // #columnFilters ids. Without it, .filter-group's float: left (app.css)
    // has no containing block-level box to lay out inside, so the filters
    // render floated at the top of the document's natural flow instead of
    // as a titled panel above the table.
    <div className="box box-aqua" id="columnFiltersWrap">
      <div className="box-header">
        <h3 className="box-title">{str('Devices_Filters')}</h3>
      </div>
      <div className="box-body" id="columnFilters">
        {specs.map((spec) => (
          <div className="filter-group input-group" key={spec.field}>
            <label htmlFor={`filter_${spec.field}`}>{str(spec.labelKey)}: </label>
            <select
              id={`filter_${spec.field}`}
              className="filter-dropdown"
              data-column={spec.field}
              value={selected[spec.field] ?? ''}
              onChange={(e) => handleChange(spec.field, e.target.value)}
            >
              <option value="">{str('Device_Tablelenght_all')}</option>
              {spec.options.map((opt) => (
                <option value={opt.value} key={opt.value}>{opt.label}</option>
              ))}
            </select>
          </div>
        ))}
      </div>
    </div>
  );
}
