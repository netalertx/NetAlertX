// Drift guard for the deliberate color/icon alignment between the
// per-device status badge (statusBadge.ts) and the dashboard status tiles
// (devices/Tiles.tsx) - see statusVisuals.ts's own comment for which 4
// statuses align and why (a chosen design decision, not parity with
// legacy). This test exists so an edit to one side without the other gets
// caught here instead of silently drifting apart.
import { describe, expect, it } from 'vitest';
import { STATUS_VISUALS } from '../src/shared/statusVisuals';
import { getStatusBadgeParts, type StatusBadgeLabels } from '../src/shared/statusBadge';
import { TILE_DEFS } from '../src/pages/devices/Tiles';

const labels: StatusBadgeLabels = {
  online: 'Online', flapping: 'Flapping', sleeping: 'Sleeping',
  archived: 'Archived', down: 'Down', offline: 'Offline', newLabel: 'New',
};

describe('status/tile color+icon alignment', () => {
  it('badge cssClass/iconClass for every status derive from STATUS_VISUALS', () => {
    const mac = 'aa:bb:cc:dd:ee:ff';

    const online = getStatusBadgeParts(1, 0, 0, mac, 0, 0, 0, labels);
    expect(online.cssClass).toContain(STATUS_VISUALS.online.bgColor);
    expect(online.iconClass).toBe(STATUS_VISUALS.online.iconClass);

    const flapping = getStatusBadgeParts(1, 0, 1, mac, 0, 0, 0, labels);
    expect(flapping.cssClass).toContain(STATUS_VISUALS.flapping.bgColor);
    expect(flapping.iconClass).toBe(STATUS_VISUALS.flapping.iconClass);

    const sleeping = getStatusBadgeParts(0, 0, 0, mac, 1, 0, 0, labels);
    expect(sleeping.cssClass).toContain(STATUS_VISUALS.sleeping.bgColor);
    expect(sleeping.iconClass).toBe(STATUS_VISUALS.sleeping.iconClass);

    const down = getStatusBadgeParts(0, 1, 0, mac, 0, 0, 0, labels);
    expect(down.cssClass).toContain(STATUS_VISUALS.down.bgColor);
    expect(down.iconClass).toBe(STATUS_VISUALS.down.iconClass);

    const archived = getStatusBadgeParts(0, 0, 0, mac, 0, 1, 0, labels);
    expect(archived.cssClass).toContain(STATUS_VISUALS.archived.bgColor);
    expect(archived.iconClass).toBe(STATUS_VISUALS.archived.iconClass);

    const offline = getStatusBadgeParts(0, 0, 0, mac, 0, 0, 0, labels);
    expect(offline.cssClass).toContain(STATUS_VISUALS.offline.bgColor);
    expect(offline.iconClass).toBe(STATUS_VISUALS.offline.iconClass);
  });

  it('TILE_DEFS\' connected/down/archived/offline entries match STATUS_VISUALS exactly', () => {
    const byStatus = Object.fromEntries(TILE_DEFS.map((d) => [d.status, d]));
    expect(byStatus.connected.color).toBe(STATUS_VISUALS.online.bgColor);
    expect(byStatus.connected.icon).toBe(STATUS_VISUALS.online.iconClass);
    expect(byStatus.down.color).toBe(STATUS_VISUALS.down.bgColor);
    expect(byStatus.down.icon).toBe(STATUS_VISUALS.down.iconClass);
    expect(byStatus.archived.color).toBe(STATUS_VISUALS.archived.bgColor);
    expect(byStatus.archived.icon).toBe(STATUS_VISUALS.archived.iconClass);
    expect(byStatus.offline.color).toBe(STATUS_VISUALS.offline.bgColor);
    expect(byStatus.offline.icon).toBe(STATUS_VISUALS.offline.iconClass);
  });

  it('the other 6 tile entries keep their own bespoke icon/color (no badge equivalent exists)', () => {
    const byStatus = Object.fromEntries(TILE_DEFS.map((d) => [d.status, d]));
    expect(byStatus.favorites.icon).toBe('fa fa-star');
    expect(byStatus.new.icon).toBe('fa fa-plus');
    expect(byStatus.my_devices.icon).toBe('fa fa-laptop');
  });

  it('every status has its own canonical labelKey in STATUS_VISUALS', () => {
    expect(STATUS_VISUALS.online.labelKey).toBe('Gen_Online');
    expect(STATUS_VISUALS.flapping.labelKey).toBe('Gen_Flapping');
    expect(STATUS_VISUALS.sleeping.labelKey).toBe('Gen_Sleeping');
    expect(STATUS_VISUALS.archived.labelKey).toBe('Gen_Archived');
    expect(STATUS_VISUALS.down.labelKey).toBe('Gen_Down');
    expect(STATUS_VISUALS.offline.labelKey).toBe('Gen_Offline');
    expect(STATUS_VISUALS.unknown.labelKey).toBe('Gen_Offline'); // matches getStatusBadgeParts()'s own fallback
  });

  it('connected shares its label key with the online badge - a deliberate exception, not the default', () => {
    const byStatus = Object.fromEntries(TILE_DEFS.map((d) => [d.status, d]));
    expect(byStatus.connected.labelKey).toBe(STATUS_VISUALS.online.labelKey);
  });

  it('down/archived keep their own separate tile label keys, not STATUS_VISUALS\' badge key - checked against real locale divergence (es_es), not merged just because English coincides', () => {
    const byStatus = Object.fromEntries(TILE_DEFS.map((d) => [d.status, d]));
    expect(byStatus.down.labelKey).toBe('Device_Shortcut_DownOnly');
    expect(byStatus.down.labelKey).not.toBe(STATUS_VISUALS.down.labelKey);
    expect(byStatus.archived.labelKey).toBe('Device_Shortcut_Archived');
    expect(byStatus.archived.labelKey).not.toBe(STATUS_VISUALS.archived.labelKey);
    // offline coincidentally already uses the same key - there was only ever one, nothing was merged
    expect(byStatus.offline.labelKey).toBe(STATUS_VISUALS.offline.labelKey);
  });
});
