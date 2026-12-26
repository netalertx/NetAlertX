// Single source of truth for every per-device status's color/icon pair -
// used by statusBadge.ts (all 7 statuses) and by the dashboard status tiles
// (devices/Tiles.tsx, only the 4 that have a tile equivalent at all:
// online/down/archived/offline - see Tiles.tsx's own comment for why the
// other 3 statuses here have no tile). `archived`'s icon in particular is a
// deliberate visual change from what the tile rendered before this module
// existed (fa-box-archive, not legacy's fa-eye-slash) - badges are the
// newer, authoritative source for this pairing, not legacy's tile markup.
export type DeviceStatus = 'online' | 'flapping' | 'sleeping' | 'archived' | 'down' | 'offline' | 'unknown';

export interface StatusVisual {
  /** AdminLTE background-color class only (e.g. 'bg-green') - callers compose their own full class string around it. */
  bgColor: string;
  /** Full FontAwesome icon class (e.g. 'fa-solid fa-plug'). */
  iconClass: string;
  /**
   * This status's own canonical en_us.json label key - the single place
   * that maps a status to its badge translation key, instead of each
   * caller re-deriving/hardcoding the same "Gen_X" string (DevicesPage.tsx
   * builds the `labels` object getStatusBadgeParts() takes by resolving
   * each of these through str()). `unknown` points at the same key as
   * `offline` - matching getStatusBadgeParts()'s own runtime fallback for
   * that branch (unreachable in practice, since the if/else-if chain there
   * is already exhaustive, but there's no separate "Gen_Unknown" string to
   * invent for it).
   *
   * This is the badge's own key - whether a *tile* also reuses it is a
   * separate, per-entry decision made in Tiles.tsx, not implied by this
   * field. Only `online` is reused there (as `connected`'s label) - a
   * deliberate content decision, not a found duplication, since "Online"
   * and "Connected" were different English words with no overlap until
   * that was chosen. `down`/`archived` keep their own distinct tile keys
   * (Device_Shortcut_DownOnly/Device_Shortcut_Archived) even though English
   * happens to match this field's value - es_es's Device_Shortcut_Archived
   * ("Archivado(s)", pluralized for a dashboard count) genuinely diverges
   * from Gen_Archived ("Archivado", singular, for this field) - checked
   * against real locale files before concluding they're safe to keep apart.
   */
  labelKey: string;
}

export const STATUS_VISUALS: Record<DeviceStatus, StatusVisual> = {
  online: { bgColor: 'bg-green', iconClass: 'fa-solid fa-plug', labelKey: 'Gen_Online' },
  flapping: { bgColor: 'bg-yellow', iconClass: 'fa-solid fa-plug-circle-exclamation', labelKey: 'Gen_Flapping' },
  sleeping: { bgColor: 'bg-aqua', iconClass: 'fa-solid fa-moon', labelKey: 'Gen_Sleeping' },
  archived: { bgColor: 'bg-gray', iconClass: 'fa-solid fa-box-archive', labelKey: 'Gen_Archived' },
  down: { bgColor: 'bg-red', iconClass: 'fa-solid fa-triangle-exclamation', labelKey: 'Gen_Down' },
  offline: { bgColor: 'bg-gray', iconClass: 'fa-solid fa-xmark', labelKey: 'Gen_Offline' },
  unknown: { bgColor: 'bg-gray', iconClass: 'fa-solid fa-question', labelKey: 'Gen_Offline' },
};
