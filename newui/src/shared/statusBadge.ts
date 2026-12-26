// Ported from front/js/ui_components.js's getStatusBadgeParts() (line ~767)
// - see the PRD's "Cells": "The status badge logic is ported, not
// re-derived ... copied into one TS function with a unit test per branch."
// `label` and `offlineLabel` are passed in by the caller (resolved through
// useStrings()) instead of calling getString() directly, since this module
// has no knowledge of the query/locale layer.
//
// Every status's color+icon is sourced from statusVisuals.ts - the single
// source of truth for this pairing, also consumed by the dashboard status
// tiles (devices/Tiles.tsx) for the 4 statuses that have a tile equivalent
// (online/down/archived/offline). flapping/sleeping/unknown have no tile
// equivalent but still live in the same shared module for consistency,
// rather than half the statuses being centralized and half not.
import { STATUS_VISUALS, type DeviceStatus } from './statusVisuals';

export interface StatusBadgeLabels {
  online: string;
  flapping: string;
  sleeping: string;
  archived: string;
  down: string;
  offline: string;
  newLabel: string;
}

export interface StatusBadgeParts {
  cssClass: string;
  iconClass: string;
  status: string;
  label: string;
  url: string;
}

/**
 * Computes the status badge's CSS class, icon and label from a device's
 * presence/alert/sleep/archive/new flags, in the exact precedence order of
 * ui_components.js's getStatusBadgeParts(): online/flapping, then sleeping,
 * then archived, then down, then offline - with devIsNew overriding only the
 * label, not the color/icon.
 * @param devPresentLastScan - whether the device was present on the last scan.
 * @param devAlertDown - the device's down-alert flag.
 * @param devFlapping - whether the device is currently flapping.
 * @param devMac - used to build the deviceDetails.php link.
 * @param devIsSleeping - the device's sleeping flag.
 * @param devIsArchived - the device's archived flag.
 * @param devIsNew - the device's new flag; overrides only the label, not the color/icon.
 * @param labels - resolved display strings for each badge state.
 * @returns the badge's CSS class, icon class, status key, label and link URL.
 */
export function getStatusBadgeParts(
  devPresentLastScan: number | string | null | undefined,
  devAlertDown: number | string | null | undefined,
  devFlapping: number | string | null | undefined,
  devMac: string,
  devIsSleeping: number | string | null | undefined,
  devIsArchived: number | string | null | undefined,
  devIsNew: number | string | null | undefined,
  labels: StatusBadgeLabels,
): StatusBadgeParts {
  // eslint-disable-next-line eqeqeq
  const eq1 = (v: unknown) => v == 1; // ported loose-equality, matching legacy's `== 1` checks exactly

  let status: DeviceStatus = 'unknown';

  if (eq1(devPresentLastScan) && !eq1(devFlapping)) {
    status = 'online';
  } else if (eq1(devPresentLastScan) && eq1(devFlapping)) {
    status = 'flapping';
  } else if (eq1(devIsSleeping)) {
    status = 'sleeping';
  } else if (eq1(devIsArchived)) {
    status = 'archived';
  } else if (eq1(devAlertDown)) {
    status = 'down';
  } else if (!eq1(devPresentLastScan)) {
    status = 'offline';
  }

  // `label` is derived from `status` the same way cssClass/iconClass are
  // below, instead of each branch above repeating the status literal a
  // second time as a `labels.X` property access - StatusBadgeLabels' keys
  // match DeviceStatus's non-'unknown' values exactly. 'unknown' has no
  // field of its own (unreachable in practice, same reasoning as
  // STATUS_VISUALS.unknown's labelKey) and falls back to the offline label.
  let label = status === 'unknown' ? labels.offline : labels[status];

  if (eq1(devIsNew)) {
    label = labels.newLabel;
  }

  // cssClass/iconClass are derived from `status` itself (STATUS_VISUALS is
  // keyed by the exact same DeviceStatus strings) rather than each branch
  // above repeating both the status literal and its own visual lookup -
  // "statusOnline"/"statusDown"/etc. is always just "status" + status with
  // its first letter capitalized, no irregular naming to special-case.
  const visual = STATUS_VISUALS[status];
  const cssClass = `${visual.bgColor} text-white status${status.charAt(0).toUpperCase()}${status.slice(1)}`;

  return {
    cssClass,
    iconClass: visual.iconClass,
    status,
    label,
    url: `deviceDetails.php?mac=${encodeURIComponent(devMac)}`,
  };
}
