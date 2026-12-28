import { useEffect } from 'react';
import type { DeviceRow } from '../../hooks/useDevices';
import { API_BASE } from '../../shared/api';
import { authHeaders, isAuthFailureStatus } from '../../shared/auth';
import { isEmpty } from '../../shared/common';
import { isValidMac } from '../../shared/isValidMac';
import { localizeTimestamp } from '../../shared/localizeTimestamp';
import { getStatusBadgeParts, type StatusBadgeLabels } from '../../shared/statusBadge';
import { decodeIconHtml, safeDecodeIconPreview } from '../../shared/decodeIcon';
import { decodeCustomProps } from '../../shared/decodeCustomProps';
import { buildHoverData, useHoverCardTrigger } from '../../shared/HoverCard';
import { useToast } from '../../shared/Toast';
import { useConfirmDialog } from '../../shared/ConfirmDialog';

/**
 * Name/FQDN cell (ported from devices-table.js:377-391): links to
 * deviceDetails.php?mac=, empty value renders naLabel. Legacy HTML-escapes
 * this value before inserting it via jQuery .html() - rendering it as a
 * plain JSX child here needs no such step (and must not take one): React
 * already escapes text-node children for the DOM on its own, so running it
 * through an HTML-entity encoder first double-escapes special characters
 * (e.g. a device named "Tom & Jerry" would literally display as
 * "Tom &amp; Jerry" instead of "Tom & Jerry").
 *
 * `anonymizeDev` is an unstyled CSS hook (devices-table.js:389-410) -
 * ported even with no shipped styling for it, so a user's own custom
 * stylesheet keyed on this class keeps working. The hover card shows this
 * device's full info on hover, same as legacy's hover-node-info wiring.
 */
export function NameCell({
  value, mac, naLabel, row, tz, locale, labels,
}: {
  value: unknown;
  mac: string;
  naLabel: string;
  row: DeviceRow;
  tz: string;
  locale: string;
  labels: StatusBadgeLabels;
}) {
  const display = isEmpty(value) ? naLabel : String(value);
  const hover = useHoverCardTrigger();
  // Closes the card if this exact row is the one it's currently showing/
  // pending for and this row unmounts without a real pointer-leave event
  // (e.g. the device is deleted, or this row is paged/sorted/filtered away
  // while hovered) - see HoverCard.tsx's onHoverCancelIfTarget.
  useEffect(() => () => hover.onHoverCancelIfTarget(mac), [hover, mac]);
  return (
    <b className="anonymizeDev">
      <a
        href={`deviceDetails.php?mac=${mac}`}
        data-mac={mac}
        onMouseEnter={(e) => hover.onHoverEnter(mac, buildHoverData(row, tz, locale, labels, naLabel), e)}
        onMouseMove={hover.onHoverMove}
        onMouseLeave={hover.onHoverLeave}
      >
        {display}
      </a>
    </b>
  );
}

/** MAC cell: plain text (ported from devices-table.js:92-95/440-447). `anonymizeMac` is an unstyled CSS hook, ported for a user's own custom stylesheet. */
export function MacCell({ value }: { value: unknown }) {
  return <span className="anonymizeMac">{String(value ?? '')}</span>;
}

/**
 * Last IP cell (ported from devices-table.js:102-110/450-465): text, plus
 * http:// and https:// (lock-icon) links opening in a new tab. `anonymizeIp`
 * is an unstyled CSS hook, ported for a user's own custom stylesheet.
 */
export function LastIpCell({ value, httpsLabel }: { value: unknown; httpsLabel: string }) {
  if (isEmpty(value)) return null;
  const ip = String(value);
  return (
    <div className="anonymizeIp alignRight">
      <a href={`http://${ip}`} className="pointer" target="_blank" rel="noreferrer">{ip}</a>{' '}
      <a href={`https://${ip}`} className="pointer" target="_blank" rel="noreferrer" aria-label={httpsLabel}>
        <i className="fa fa-lock" aria-hidden="true" />
      </a>
    </div>
  );
}

/**
 * Orderable-IP cell (ported from devices-table.js:467-475): the raw
 * sortable integer, not the dotted-quad string - distinct markup from
 * LastIpCell's, kept as its own cell rather than one cell serving two
 * shapes (devIpLong vs. devLastIP).
 */
export function IpOrderableCell({ value }: { value: unknown }) {
  if (isEmpty(value)) return null;
  return <span className="anonymizeIp">{String(value)}</span>;
}

/**
 * Device icon cell (ported from devices-table.js:429-437): decodes the
 * base64 FontAwesome snippet via decodeIconHtml(), which already falls
 * back to a warning icon for malformed data.
 */
export function IconCell({ value, mac, invalidIconLabel }: { value: unknown; mac: string; invalidIconLabel: string }) {
  if (isEmpty(value)) return null;
  const html = decodeIconHtml(value, `${mac} devIcon`, invalidIconLabel);
  return <span dangerouslySetInnerHTML={{ __html: html }} />;
}

/**
 * Parent-MAC chip cell (ported from ui_components.js's renderDeviceLink(),
 * :989-1039, wired at devices-table.js:526-546): an invalid/missing MAC
 * renders plain text; a valid MAC not present in the current page's rows
 * (macToRow) also renders plain text, matching legacy's own cache-miss
 * fallback (ui_components.js:997) - not a gap this cell introduces. A
 * found device renders the chip with its badge/icon and the shared hover
 * card, same as NameCell.
 */
export function ParentMacCell({
  value, macToRow, tz, locale, labels, naLabel,
}: {
  value: unknown;
  macToRow: Map<string, DeviceRow>;
  tz: string;
  locale: string;
  labels: StatusBadgeLabels;
  naLabel: string;
}) {
  const mac = String(value ?? '');
  const hover = useHoverCardTrigger();
  // See NameCell's identical comment - closes the card if this exact chip
  // unmounts while it's the one pending/shown.
  useEffect(() => () => hover.onHoverCancelIfTarget(mac), [hover, mac]);
  if (!isValidMac(mac)) {
    return <span>{mac}</span>;
  }
  const target = macToRow.get(mac.toLowerCase());
  if (!target) {
    return <span>{mac}</span>;
  }
  const badge = getStatusBadgeParts(
    target.devPresentLastScan as number,
    target.devAlertDown as number,
    target.devFlapping as number,
    mac,
    target.devIsSleeping as number,
    target.devIsArchived as number,
    target.devIsNew as number,
    labels,
  );
  const iconHtml = safeDecodeIconPreview(target.devIcon);
  return (
    <span className={`custom-badge text-white ${badge.cssClass}`}>
      <a
        href={badge.url}
        target="_blank"
        rel="noreferrer"
        onMouseEnter={(e) => hover.onHoverEnter(mac, buildHoverData(target, tz, locale, labels, naLabel), e)}
        onMouseMove={hover.onHoverMove}
        onMouseLeave={hover.onHoverLeave}
      >
        <span className="custom-chip">
          <span className="iconPreview" dangerouslySetInnerHTML={{ __html: iconHtml }} />
          {' '}{mac}
        </span>
      </a>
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

/** Status badge cell - rules ported, not re-derived, from getStatusBadgeParts(). Icon + label, matching legacy's badge (ui_components.js:771-833). */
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
      <i className={badge.iconClass} aria-hidden="true" /> {badge.label}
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

/** Labels CustomPropsCell needs for its delete/info dialogs and action-result toasts, resolved through useStrings() by the caller. */
export interface CustomPropsLabels {
  cancel: string;
  delete: string;
  okay: string;
  deleteTitle: string;
  deleteAsk: string;
  /** Shown on a successful run_plugin call - "_NAME_" is replaced with the action's name/prefix. */
  runTriggered: string;
  /** Shown on a successful delete_dev call. */
  deviceDeleted: string;
  /** Fallback when the backend's response carries no specific error message. */
  unknownError: string;
  /** Prefix for a thrown/network error (e.g. "Error: <message>"). */
  errorPrefix: string;
}

/**
 * Device custom-property action icons (ported from
 * devices-custom-props.js's renderCustomProps()/delegated click handler,
 * :16-97): one clickable icon per visible CUSTPROP_show entry, dispatching
 * link/link_new_tab/run_plugin/delete_dev/show_notes exactly as legacy does,
 * via React onClick closures instead of a document-level jQuery delegate
 * reading data-* attributes (removes the "can't break out of inline JS"
 * concern legacy's own comment at :10-15 raises, since there's no
 * string-built handler at all). delete_dev gets the same confirm gate
 * legacy's askDeleteDeviceByMac() has (two-step: confirm, then call);
 * show_notes uses an info-only dialog instead of legacy's shared
 * #modal-ok chrome, which doesn't exist in this minimal bundle.
 */
export function CustomPropsCell({
  value, row, token, labels, invalidIconLabel, onDeviceDeleted, onAuthFailure, authGeneration,
}: {
  value: unknown;
  row: DeviceRow;
  token: string | undefined;
  /**
   * Called instead of showing a toast when any of this cell's own fetch
   * calls comes back with an auth-failure status - returns the page to the
   * sign-in form rather than surfacing a raw error. Receives the
   * authGeneration value captured at dispatch time, so the caller can
   * ignore a response that arrives after the credential it was sent under
   * has already been superseded by a newer login (a slow run_plugin/
   * delete_dev/execution-queue call finally resolving after the user
   * already re-authenticated must not bounce them back to sign-in).
   */
  onAuthFailure: (dispatchedGeneration: number) => void;
  /** Bumped by the page every time the active credential changes (e.g. a fresh cookie login) - passed through unchanged to onAuthFailure. */
  authGeneration: number;
  labels: CustomPropsLabels;
  invalidIconLabel: string;
  onDeviceDeleted: () => void;
}) {
  const { showToast } = useToast();
  const { confirm, alert } = useConfirmDialog();
  const actions = decodeCustomProps(value, row, invalidIconLabel);

  if (actions.length === 0) return null;

  const handleClick = async (propAction: ReturnType<typeof decodeCustomProps>[number]) => {
    switch (propAction.action) {
      case 'link':
        window.location.href = propAction.args;
        break;
      case 'link_new_tab':
        window.open(propAction.args, '_blank');
        break;
      case 'run_plugin': {
        try {
          const res = await fetch(`${API_BASE}/plugin/${encodeURIComponent(propAction.args)}/run`, {
            method: 'POST',
            headers: authHeaders(token),
          });
          if (isAuthFailureStatus(res.status)) {
            onAuthFailure(authGeneration);
            break;
          }
          const body = await res.json().catch(() => ({}));
          showToast(
            body.success
              // A replacer function substitutes its return value literally -
              // a string replacement arg would instead treat a name/args
              // value containing $&/$$/$`/$'/$n as a special pattern.
              ? labels.runTriggered.replace('_NAME_', () => propAction.name || propAction.args)
              : (body.error || labels.unknownError),
            !body.success,
          );
        } catch (e) {
          showToast(`${labels.errorPrefix} ${e instanceof Error ? e.message : String(e)}`, true);
        }
        break;
      }
      case 'delete_dev': {
        const ok = await confirm(labels.deleteTitle, labels.deleteAsk, labels.delete, labels.cancel);
        if (!ok) break;
        try {
          const res = await fetch(`${API_BASE}/device/${propAction.mac}/delete`, {
            method: 'DELETE',
            headers: authHeaders(token),
          });
          if (isAuthFailureStatus(res.status)) {
            onAuthFailure(authGeneration);
            break;
          }
          const body = await res.json().catch(() => ({}));
          showToast(body.success ? labels.deviceDeleted : (body.error || labels.unknownError), !body.success);
          if (body.success) {
            onDeviceDeleted();
            // Mirrors legacy's deleteDeviceByMac() success handler
            // (device.js:34) - the delete endpoint itself only removes the
            // DB row (device_instance.py's deleteDeviceByMAC()). This nudges
            // table_devices.json to regenerate sooner than the regular
            // periodic tick, matching legacy's own effect exactly -
            // verified against the real consumer (server/__main__.py:346-
            // 351): any queued "update_api|devices..." action only ever
            // force-regenerates the devices source specifically (the rest
            // of the comma-separated list, here and in legacy's own
            // identical call, is not parsed/honored by anything - other
            // snapshots like appevents/devices_tiles still only update on
            // the regular tick, same as before this action existed).
            fetch(`${API_BASE}/logs/add-to-execution-queue`, {
              method: 'POST',
              headers: authHeaders(token, { 'Content-Type': 'application/json' }),
              body: JSON.stringify({ action: 'update_api|devices,appevents' }),
            }).then((queueRes) => {
              if (isAuthFailureStatus(queueRes.status)) onAuthFailure(authGeneration);
            }).catch(() => {});
          }
        } catch (e) {
          showToast(`${labels.errorPrefix} ${e instanceof Error ? e.message : String(e)}`, true);
        }
        break;
      }
      case 'show_notes':
        await alert(propAction.name, propAction.notes, labels.okay);
        break;
      default:
        break;
    }
  };

  return (
    <>
      {actions.map((propAction) => (
        <div
          key={`${propAction.action}-${propAction.args}-${propAction.name}`}
          className="pointer devicePropAction"
          title={propAction.title}
          role="button"
          tabIndex={0}
          onClick={() => { void handleClick(propAction); }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              void handleClick(propAction);
            }
          }}
          dangerouslySetInnerHTML={{ __html: propAction.iconHtml }}
        />
      ))}
    </>
  );
}

/** Fallback cell for every column with no dedicated renderer: raw value as text. */
export function RawCell({ value }: { value: unknown }) {
  return <>{value === null || value === undefined ? '' : String(value)}</>;
}
