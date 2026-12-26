import type { DeviceRow } from '../hooks/useDevices';
import { decodeIconHtml } from './decodeIcon';

/** One visible custom-property action, ready to render as a clickable icon. */
export interface CustomPropAction {
  action: string;
  args: string;
  name: string;
  notes: string;
  mac: string;
  iconHtml: string;
  title: string;
}

// Generic base64 round-trip check (ported from common.js's isBase64()) - a
// reduced copy of decodeIcon.ts's own private one (that copy has an extra
// decoded-byte-range loop this one omits; in practice unreachable dead code
// either way, since atob()'s output can never contain a code point above
// 255, but the two aren't byte-identical). Kept as its own copy here rather
// than importing decodeIcon.ts's: that one validates an FA HTML snippet's
// trust boundary specifically, this one validates a JSON-array payload, and
// a 6-line generic base64 check duplicated across two single-purpose decode
// modules is reasonable (decision 10's citation on decodeIconHtml was about
// icon-decode logic, not this).
function isBase64(value: string): boolean {
  if (typeof value !== 'string' || value.trim() === '') return false;
  if (value.length % 4 !== 0) return false;
  if (!/^[A-Za-z0-9+/]+={0,2}$/.test(value)) return false;
  try {
    const decoded = atob(value);
    if (btoa(decoded) !== value) return false;
    return true;
  } catch {
    return false;
  }
}

/**
 * Resolves `{{fieldName}}` wildcards in a string against a device row
 * (ported from common.js's resolveDeviceWildcards(), :1459-1476): an
 * unknown field name is left as the literal placeholder, matching legacy.
 * @param str - the raw string, possibly containing `{{fieldName}}` tokens.
 * @param device - the device row to resolve fields against.
 * @param escapeFn - applied to each substituted value (e.g. encodeURIComponent for URL args).
 * @returns the resolved string.
 */
export function resolveDeviceWildcards(
  str: string | undefined,
  device: DeviceRow,
  escapeFn: (v: string) => string = (v) => v,
): string {
  // typeof guard matches legacy exactly (common.js:1460) - propMap's values
  // come straight from JSON.parse(atob(devCustomProps)) with no runtime
  // shape validation, so a non-string CUSTPROP_name/CUSTPROP_args (a number,
  // boolean, or object - a malformed or hand-edited custom property) is a
  // real, reachable input here, not just a type-system formality. Without
  // this check a truthy non-string throws on the .indexOf() call below.
  if (!str || typeof str !== 'string' || str.indexOf('{{') === -1) return str ?? '';
  const lowerCaseFields = new Map<string, unknown>();
  Object.entries(device).forEach(([key, value]) => lowerCaseFields.set(key.toLowerCase(), value));
  return str.replace(/\{\{\s*(\w+)\s*\}\}/g, (match, fieldName: string) => {
    const lower = fieldName.toLowerCase();
    if (!lowerCaseFields.has(lower)) return match;
    const value = lowerCaseFields.get(lower);
    return escapeFn(value === null || value === undefined ? '' : String(value));
  });
}

/**
 * Flattens one prop group (an array of single-key `{CUSTPROP_X: value}`
 * objects - the data contract's own shape, not a choice made by this port)
 * into a single plain object. A prop entry with zero own keys is skipped; an
 * entry with more than one own key keeps only the first, matching legacy's
 * identical `Object.entries(prop)[0]` pick (devices-custom-props.js:29-31).
 * @param propGroup - one device's array of single-key CUSTPROP_* objects.
 * @returns the flattened `{CUSTPROP_X: value, ...}` object.
 */
function flattenPropGroup(propGroup: unknown[]): Record<string, unknown> {
  const propMap: Record<string, unknown> = {};
  propGroup.forEach((prop) => {
    // A malformed payload (hand-edited or corrupted devCustomProps) can
    // contain a null, primitive, or array entry where a single-key object
    // is expected - Object.entries(null) throws, and the other two shapes
    // produce meaningless keys rather than a real CUSTPROP_* one. Skip
    // anything that isn't a plain object instead of crashing the row.
    if (typeof prop !== 'object' || prop === null || Array.isArray(prop)) return;
    const [key, value] = Object.entries(prop)[0] ?? [];
    if (key !== undefined) propMap[key] = value;
  });
  return propMap;
}

/**
 * Decodes a device's devCustomProps column into its visible action list
 * (ported from devices-custom-props.js's renderCustomProps(), :16-65):
 * decodes the base64 JSON array, filters to CUSTPROP_show===true entries,
 * resolves {{field}} wildcards (URL-encoding substituted values only for
 * link/link_new_tab types, matching legacy's argsForAction). A malformed
 * payload returns [] after logging to the console (matching legacy's own
 * console.error at this point, :19-23) rather than failing silently - a
 * corrupted devCustomProps value is otherwise indistinguishable from a
 * device that simply has none.
 * @param custProps - the raw devCustomProps value.
 * @param device - the owning device row (for {{field}} resolution).
 * @param invalidIconLabel - resolved `Gen_InvalidIcon` string for a broken action icon's fallback (see decodeIconHtml).
 * @returns the visible action list, or [] if custProps is missing/invalid.
 */
export function decodeCustomProps(custProps: unknown, device: DeviceRow, invalidIconLabel: string): CustomPropAction[] {
  const mac = String(device.devMac ?? '');

  if (typeof custProps !== 'string' || !isBase64(custProps)) {
    console.error(`Unable to decode CustomProps for ${mac}`, custProps);
    return [];
  }

  let props: Array<Array<Record<string, unknown>>>;
  try {
    props = JSON.parse(atob(custProps));
  } catch (e) {
    console.error(`Unable to decode CustomProps for ${mac}`, custProps, e);
    return [];
  }
  if (!Array.isArray(props)) return [];

  const actions: CustomPropAction[] = [];

  props.forEach((propGroup) => {
    if (!Array.isArray(propGroup)) return;
    const propMap = flattenPropGroup(propGroup);

    if (propMap.CUSTPROP_show !== true) return;

    const type = String(propMap.CUSTPROP_type ?? '');
    const isUrlType = type === 'link' || type === 'link_new_tab';

    const rawArgs = propMap.CUSTPROP_args as string | undefined;
    const namePlain = resolveDeviceWildcards(propMap.CUSTPROP_name as string | undefined, device);
    const argsPlain = resolveDeviceWildcards(rawArgs, device);
    const argsForAction = isUrlType ? resolveDeviceWildcards(rawArgs, device, encodeURIComponent) : argsPlain;
    const notesPlain = String(propMap.CUSTPROP_notes ?? '');

    actions.push({
      action: type,
      args: argsForAction,
      name: namePlain,
      notes: notesPlain,
      mac,
      iconHtml: decodeIconHtml(propMap.CUSTPROP_icon, `${mac} custom prop icon`, invalidIconLabel),
      title: `${namePlain} ${argsPlain}`,
    });
  });

  return actions;
}
