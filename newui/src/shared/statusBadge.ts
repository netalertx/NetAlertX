// Ported from front/js/ui_components.js's getStatusBadgeParts() (line ~767)
// - see the PRD's "Cells": "The status badge logic is ported, not
// re-derived ... copied into one TS function with a unit test per branch."
// `label` and `offlineLabel` are passed in by the caller (resolved through
// useStrings()) instead of calling getString() directly, since this module
// has no knowledge of the query/locale layer.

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

  let cssClass = 'bg-gray text-white statusUnknown';
  let iconClass = 'fa-solid fa-question';
  let status = 'unknown';
  let label = labels.offline;

  if (eq1(devPresentLastScan) && !eq1(devFlapping)) {
    cssClass = 'bg-green text-white statusOnline';
    iconClass = 'fa-solid fa-plug';
    status = 'online';
    label = labels.online;
  } else if (eq1(devPresentLastScan) && eq1(devFlapping)) {
    cssClass = 'bg-yellow text-white statusFlapping';
    iconClass = 'fa-solid fa-plug-circle-exclamation';
    status = 'flapping';
    label = labels.flapping;
  } else if (eq1(devIsSleeping)) {
    cssClass = 'bg-aqua text-white statusSleeping';
    iconClass = 'fa-solid fa-moon';
    status = 'sleeping';
    label = labels.sleeping;
  } else if (eq1(devIsArchived)) {
    cssClass = 'bg-gray text-white statusArchived';
    iconClass = 'fa-solid fa-box-archive';
    status = 'archived';
    label = labels.archived;
  } else if (eq1(devAlertDown)) {
    cssClass = 'bg-red text-white statusDown';
    iconClass = 'fa-solid fa-triangle-exclamation';
    status = 'down';
    label = labels.down;
  } else if (!eq1(devPresentLastScan)) {
    cssClass = 'bg-gray text-white statusOffline';
    iconClass = 'fa-solid fa-xmark';
    status = 'offline';
    label = labels.offline;
  }

  if (eq1(devIsNew)) {
    label = labels.newLabel;
  }

  return {
    cssClass,
    iconClass,
    status,
    label,
    url: `deviceDetails.php?mac=${encodeURIComponent(devMac)}`,
  };
}
