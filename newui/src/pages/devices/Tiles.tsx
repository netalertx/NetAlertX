import { navigateToStatus } from '../../shared/common';
import { STATUS_VISUALS, type DeviceStatus } from '../../shared/statusVisuals';
import type { DeviceTotals } from '../../hooks/useDeviceTiles';

interface TileDef {
  status: string;
  color: string;
  /** Full icon class, including its own base class ('fa fa-x' or 'fa-solid fa-x') - not concatenated with a hardcoded prefix at render time, since the two icon syntaxes aren't interchangeable. */
  icon: string;
  labelKey: string;
}

/**
 * Shorthand for a tile entry whose color/icon are shared with the
 * per-device status badge, so the array below doesn't repeat
 * `STATUS_VISUALS.x.bgColor`/`.iconClass` as two separate properties per
 * aligned entry. Not a second data source - `STATUS_VISUALS` (statusVisuals.ts)
 * is still the only place these values are defined; this just destructures it.
 * @param status - the canonical device status to pull color/icon from.
 * @returns the `color`/`icon` fields for a TileDef.
 */
function fromStatusVisual(status: DeviceStatus): Pick<TileDef, 'color' | 'icon'> {
  const visual = STATUS_VISUALS[status];
  return { color: visual.bgColor, icon: visual.iconClass };
}

// Ported from devices-totals.js's processDeviceTotals() `filters` array
// (:71-82) - same 10 status entries, in the same render order (legacy's
// own order, not grouped by "aligned vs. bespoke" - reordering would lose
// parity with how the dashboard has always laid these out). 4 of them
// (connected/down/archived/offline) share their color+icon with the
// per-device status badge (statusBadge.ts) via fromStatusVisual() above -
// a deliberate design decision to align the two (badges are the newer,
// authoritative source), not a parity-preserving port: the archived tile's
// icon in particular changes from legacy's fa-eye-slash to the badge's
// fa-box-archive. `connected` additionally shares its label text with the
// badge's (STATUS_VISUALS.online.labelKey, 'Gen_Online') - checked against
// every locale first (statusVisuals.ts's own comment): unlike down/archived
// (same English text, but separately-translated units that genuinely
// diverge in es_es), online/connected had no coincidental overlap at all
// ("Online" vs. "Connected") until this was deliberately decided, so
// there's no existing translation to protect by keeping them separate. The
// other 6 entries are view filters or orthogonal flags with no badge
// equivalent (my_devices/all/favorites/new/all_devices/network_devices),
// each used exactly once here - a second shared object for them would
// relocate a literal, not deduplicate one, so they stay as plain inline
// values rather than being forced into the same status vocabulary.
export const TILE_DEFS: TileDef[] = [
  { status: 'my_devices', color: 'bg-aqua', icon: 'fa fa-laptop', labelKey: 'Device_Shortcut_AllDevices' },
  { status: 'all', color: 'bg-aqua', icon: 'fa fa-laptop', labelKey: 'Gen_All_Devices' },
  { status: 'connected', ...fromStatusVisual('online'), labelKey: STATUS_VISUALS.online.labelKey },
  { status: 'favorites', color: 'bg-yellow', icon: 'fa fa-star', labelKey: 'Device_Shortcut_Favorites' },
  { status: 'new', color: 'bg-yellow', icon: 'fa fa-plus', labelKey: 'Device_Shortcut_NewDevices' },
  { status: 'down', ...fromStatusVisual('down'), labelKey: 'Device_Shortcut_DownOnly' },
  { status: 'archived', ...fromStatusVisual('archived'), labelKey: 'Device_Shortcut_Archived' },
  { status: 'offline', ...fromStatusVisual('offline'), labelKey: 'Gen_Offline' },
  { status: 'all_devices', color: 'bg-gray', icon: 'fa fa-laptop', labelKey: 'Gen_All_Devices' },
  { status: 'network_devices', color: 'bg-aqua', icon: 'fa fa-sitemap fa-rotate-270', labelKey: 'Network_Devices' },
];

/**
 * Status-count tile cards above the Devices table (ported from
 * devices-totals.js's processDeviceTotals()/:69-109 and tile_cards.php's
 * renderInfobox()/:7-28, as JSX instead of a PHP round trip - see the PRD's
 * "Rejected: calling tile_cards.php for HTML"). Gated by hideEmptyTiles
 * (skip a zero-count tile) and shownCards (legacy's raw substring
 * `.includes(status)` check, ported as a real array membership check now
 * that UI_shown_cards is parsed via parsePyList). Each tile's click
 * reproduces legacy's forceLoadUrl() exactly (navigateToStatus): a real
 * hash change + reload, not a client-side re-render. 4 of the 10 tiles
 * (connected/down/archived/offline) source their color/icon from
 * statusVisuals.ts, shared with the per-device status badge - see
 * TILE_DEFS' own comment for which entries and why.
 */
export function Tiles({
  totals, hideEmptyTiles, shownCards, str,
}: {
  totals: DeviceTotals;
  hideEmptyTiles: boolean;
  shownCards: string[];
  str: (key: string) => string;
}) {
  const visible = TILE_DEFS.filter((def) => {
    const count = totals[def.status] || 0;
    if (hideEmptyTiles && count <= 0) return false;
    // A genuinely empty shownCards (UI_shown_cards parsed successfully to
    // "[]", not absent/malformed - useSettings.ts only defaults on the
    // latter) means "show nothing", matching legacy's own raw substring
    // check against an empty value - not a signal to show every tile.
    return shownCards.includes(def.status);
  });

  if (visible.length === 0) return null;

  return (
    <div className="row" id="TileCards">
      {visible.map((def) => (
        <div key={def.status} className="tile col-lg-2 col-sm-4 col-xs-6">
          <a href="#" onClick={(e) => { e.preventDefault(); navigateToStatus(def.status); }}>
            <div className={`small-box ${def.color}`}>
              <div className="inner">
                <h3>{totals[def.status] || 0}</h3>
                <p className="infobox_label">{str(def.labelKey)}</p>
              </div>
              <div className="icon">
                <i className={`${def.icon} text-aqua-40`} aria-hidden="true" />
              </div>
            </div>
          </a>
        </div>
      ))}
    </div>
  );
}
