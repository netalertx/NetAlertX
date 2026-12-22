import type { DeviceRow } from '../../hooks/useDevices';
import { isEmpty } from '../../shared/common';
import { localizeTimestamp } from '../../shared/localizeTimestamp';
import { getStatusBadgeParts, type StatusBadgeLabels } from '../../shared/statusBadge';

/**
 * Name/FQDN cell (ported from devices-table.js:377-391): links to
 * deviceDetails.php?mac=, empty value renders naLabel. Legacy HTML-escapes
 * this value before inserting it via jQuery .html() - rendering it as a
 * plain JSX child here needs no such step (and must not take one): React
 * already escapes text-node children for the DOM on its own, so running it
 * through an HTML-entity encoder first double-escapes special characters
 * (e.g. a device named "Tom & Jerry" would literally display as
 * "Tom &amp; Jerry" instead of "Tom & Jerry").
 */
export function NameCell({ value, mac, naLabel }: { value: unknown; mac: string; naLabel: string }) {
  const display = isEmpty(value) ? naLabel : String(value);
  return (
    <a href={`deviceDetails.php?mac=${mac}`} data-mac={mac}>
      {display}
    </a>
  );
}

/** MAC cell: plain text (ported from devices-table.js:92-95/440-447). */
export function MacCell({ value }: { value: unknown }) {
  return <>{String(value ?? '')}</>;
}

/**
 * Last IP cell (ported from devices-table.js:102-110/450-465): text, plus
 * http:// and https:// links opening in a new tab.
 */
export function LastIpCell({ value }: { value: unknown }) {
  if (isEmpty(value)) return null;
  const ip = String(value);
  return (
    <span>
      <a href={`http://${ip}`} target="_blank" rel="noreferrer">{ip}</a>{' '}
      <a href={`https://${ip}`} target="_blank" rel="noreferrer">(https)</a>
    </span>
  );
}

/**
 * First/last connection cell (ported from devices-table.js:504-512): empty
 * stays empty, otherwise localizeTimestamp() in TIMEZONE/UI_LOCALE, run
 * through the same space -> U+00A0 substitution legacy's
 * translateHTMLcodes() applies to this cell only (common.js:680-690) - a
 * deliberate byte-for-byte parity match, not a new requirement.
 */
export function TimestampCell({ value, tz, locale }: { value: unknown; tz: string; locale: string }) {
  if (isEmpty(value)) return null;
  return <>{localizeTimestamp(value, tz, locale).replace(/ /g, ' ')}</>;
}

/** Status badge cell - rules ported, not re-derived, from getStatusBadgeParts(). */
export function StatusCell({ row, labels }: { row: DeviceRow; labels: StatusBadgeLabels }) {
  const badge = getStatusBadgeParts(
    row.devPresentLastScan as number,
    row.devAlertDown as number,
    row.devFlapping as number,
    String(row.devMac ?? ''),
    row.devIsSleeping as number,
    row.devIsArchived as number,
    row.devIsNew as number,
    labels,
  );
  return (
    <a href={badge.url} className={`dt-badge ${badge.cssClass}`}>
      {badge.label}
    </a>
  );
}

/** Favorite cell: a star marker when set (ported from devices-table.js:489-496). */
export function FavoriteCell({ value, label }: { value: unknown; label: string }) {
  // eslint-disable-next-line eqeqeq
  return value == 1 ? <span aria-label={label}>★</span> : null;
}

/** Random-MAC cell: a marker when set (ported from devices-table.js:515-523). */
export function RandomMacCell({ value, label }: { value: unknown; label: string }) {
  // eslint-disable-next-line eqeqeq
  return value == 1 ? <span title={label}>(random)</span> : null;
}

/**
 * Children-count cell (ported from devices-table.js:414-426): links to
 * network.php?mac= when devType is a configured network-device type, else a
 * "not a network device" marker.
 */
export function ChildrenCountCell({
  value,
  devType,
  mac,
  networkDeviceTypesRaw,
  notNetworkDeviceLabel,
}: {
  value: unknown;
  devType: unknown;
  mac: string;
  networkDeviceTypesRaw: string;
  notNetworkDeviceLabel: string;
}) {
  const isNetworkDevice = networkDeviceTypesRaw.includes(`'${String(devType ?? '')}'`);
  if (isNetworkDevice) {
    return <a href={`./network.php?mac=${mac}`}>{String(value ?? 0)}</a>;
  }
  return <span title={notNetworkDeviceLabel}>✕</span>;
}

/** Fallback cell for every column with no dedicated renderer: raw value as text. */
export function RawCell({ value }: { value: unknown }) {
  return <>{value === null || value === undefined ? '' : String(value)}</>;
}
