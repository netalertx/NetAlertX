// Ported from front/js/device-columns.js's DEVICE_COLUMN_FIELDS and
// COLUMN_NAME_MAP, and from UI_device_columns' setOptions (the
// AVAILABLE_COLUMN_KEYS order) - see the PRD's "Column definitions in the
// spike". Position in this list is load-bearing: devices-table.js indexes
// DEVICE_COLUMN_FIELDS positionally, and nax_parTableOrder stores a
// position, not a field name. test/columns.test.ts fails if this list and
// device-columns.js disagree, and checks every column's field/label/position
// invariants individually (list equality is not enough - see the PRD).

/** One ordered entry: the GraphQL/DB field name and its en_us.json label key, at a fixed position matching DEVICE_COLUMN_FIELDS. */
export interface ColumnDef {
  field: string;
  labelKey: string;
}

// Keep in the exact order of front/js/device-columns.js's DEVICE_COLUMN_FIELDS.
export const COLUMNS: ColumnDef[] = [
  { field: 'devName', labelKey: 'Device_TableHead_Name' },
  { field: 'devOwner', labelKey: 'Device_TableHead_Owner' },
  { field: 'devType', labelKey: 'Device_TableHead_Type' },
  { field: 'devIcon', labelKey: 'Device_TableHead_Icon' },
  { field: 'devFavorite', labelKey: 'Device_TableHead_Favorite' },
  { field: 'devGroup', labelKey: 'Device_TableHead_Group' },
  { field: 'devFirstConnection', labelKey: 'Device_TableHead_FirstSession' },
  { field: 'devLastConnection', labelKey: 'Device_TableHead_LastSession' },
  { field: 'devLastIP', labelKey: 'Device_TableHead_LastIP' },
  { field: 'devIsRandomMac', labelKey: 'Device_TableHead_MAC' },
  { field: 'devStatus', labelKey: 'Device_TableHead_Status' },
  { field: 'devMac', labelKey: 'Device_TableHead_MAC_full' },
  { field: 'devIpLong', labelKey: 'Device_TableHead_LastIPOrder' },
  { field: 'rowid', labelKey: 'Device_TableHead_Rowid' },
  { field: 'devParentMAC', labelKey: 'Device_TableHead_Parent_MAC' },
  { field: 'devParentChildrenCount', labelKey: 'Device_TableHead_Connected_Devices' },
  { field: 'devLocation', labelKey: 'Device_TableHead_Location' },
  { field: 'devVendor', labelKey: 'Device_TableHead_Vendor' },
  { field: 'devParentPort', labelKey: 'Device_TableHead_Port' },
  { field: 'devGUID', labelKey: 'Device_TableHead_GUID' },
  { field: 'devSyncHubNode', labelKey: 'Device_TableHead_SyncHubNodeName' },
  { field: 'devSite', labelKey: 'Device_TableHead_NetworkSite' },
  { field: 'devSSID', labelKey: 'Device_TableHead_SSID' },
  { field: 'devSourcePlugin', labelKey: 'Device_TableHead_SourcePlugin' },
  { field: 'devPresentLastScan', labelKey: 'Device_TableHead_PresentLastScan' },
  { field: 'devAlertDown', labelKey: 'Device_TableHead_AlertDown' },
  { field: 'devCustomProps', labelKey: 'Device_TableHead_CustomProps' },
  { field: 'devFQDN', labelKey: 'Device_TableHead_FQDN' },
  { field: 'devParentRelType', labelKey: 'Device_TableHead_ParentRelType' },
  { field: 'devReqNicsOnline', labelKey: 'Device_TableHead_ReqNicsOnline' },
  { field: 'devVlan', labelKey: 'Device_TableHead_Vlan' },
  { field: 'devPrimaryIPv4', labelKey: 'Device_TableHead_IPv4' },
  { field: 'devPrimaryIPv6', labelKey: 'Device_TableHead_IPv6' },
  { field: 'devFlapping', labelKey: 'Device_TableHead_Flapping' },
  { field: 'devComments', labelKey: 'Device_TableHead_Comments' },
  { field: 'devAlertEvents', labelKey: 'Device_TableHead_AlertEvents' },
  { field: 'devCanSleep', labelKey: 'Device_TableHead_CanSleep' },
  { field: 'devStaticIP', labelKey: 'Device_TableHead_StaticIP' },
];

export const DEVICE_COLUMN_FIELDS: string[] = COLUMNS.map((c) => c.field);
export const AVAILABLE_COLUMN_KEYS: string[] = COLUMNS.map((c) => c.labelKey);

// Fields whose GraphQL response value should default to 0 instead of "" -
// ported from device-columns.js's NUMERIC_DEFAULTS.
export const NUMERIC_DEFAULTS: ReadonlySet<string> = new Set([
  'devParentChildrenCount',
  'devReqNicsOnline',
  'devFlapping',
]);

// Extra (non-display) fields fetched for logic only - ported from
// device-columns.js's GRAPHQL_EXTRA_FIELDS. The spike's status badge and
// row data need these even though they are never rendered as a column.
export const GRAPHQL_EXTRA_FIELDS: string[] = [
  'devComments',
  'devIsNew',
  'devIsArchived',
  'devIsSleeping',
];

/** The full, deduplicated field list the Devices page's useDevices() call requests - the Devices-specific input to that otherwise-generic hook. */
export const DEVICES_GRAPHQL_FIELDS: string[] = Array.from(new Set([...DEVICE_COLUMN_FIELDS, ...GRAPHQL_EXTRA_FIELDS]));

/**
 * Mirrors devices-init.js's main() column-order computation: selected
 * columns first in their chosen order, then every unselected available
 * column appended in its original position order. `selectedKeys` is the
 * parsed `UI_device_columns` setting value (label keys, not field names).
 * @param selectedKeys - UI_device_columns selection/order (label keys).
 * @param availableKeys - UI_device_columns' setOptions (defaults to AVAILABLE_COLUMN_KEYS).
 * @returns Indices into DEVICE_COLUMN_FIELDS/availableKeys - the full column order, visible first.
 */
export function computeTableColumnOrder(
  selectedKeys: string[],
  availableKeys: string[] = AVAILABLE_COLUMN_KEYS,
): number[] {
  const visible = selectedKeys
    .map((k) => availableKeys.indexOf(k))
    .filter((i) => i !== -1);
  const remaining = availableKeys
    .map((_, i) => i)
    .filter((i) => !visible.includes(i));
  return visible.concat(remaining);
}

/**
 * Returns just the visible (selected) portion of the full column order, in
 * display order - i.e. the columns actually rendered as table headers.
 * @param selectedKeys - UI_device_columns selection/order (label keys).
 * @param availableKeys - UI_device_columns' setOptions (defaults to AVAILABLE_COLUMN_KEYS).
 * @returns Indices into DEVICE_COLUMN_FIELDS/availableKeys for visible columns only.
 */
export function computeVisibleColumnOrder(
  selectedKeys: string[],
  availableKeys: string[] = AVAILABLE_COLUMN_KEYS,
): number[] {
  return selectedKeys
    .map((k) => availableKeys.indexOf(k))
    .filter((i) => i !== -1);
}

/**
 * The DEVICE_COLUMN_FIELDS field name shown at a given 0-based display
 * position, counting hidden columns (ported from devices-table.js's
 * mapColumnIndexToFieldName/tableColumnOrder - "the index is a position in
 * the full ordered column list, hidden columns included").
 * @param position - 0-based position in the full (hidden-included) column order.
 * @param selectedKeys - UI_device_columns selection/order (label keys).
 * @param availableKeys - UI_device_columns' setOptions (defaults to AVAILABLE_COLUMN_KEYS).
 * @returns The field name at that position, or undefined if out of range.
 */
export function fieldAtPosition(
  position: number,
  selectedKeys: string[],
  availableKeys: string[] = AVAILABLE_COLUMN_KEYS,
): string | undefined {
  const order = computeTableColumnOrder(selectedKeys, availableKeys);
  const fieldIndex = order[position];
  return fieldIndex === undefined ? undefined : DEVICE_COLUMN_FIELDS[fieldIndex];
}
