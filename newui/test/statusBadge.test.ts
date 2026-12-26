// One test per branch of ui_components.js's getStatusBadgeParts() (ported,
// not re-derived - see the PRD's "Cells").
import { describe, expect, it } from 'vitest';
import { getStatusBadgeParts, type StatusBadgeLabels } from '../src/shared/statusBadge';

const labels: StatusBadgeLabels = {
  online: 'Online',
  flapping: 'Flapping',
  sleeping: 'Sleeping',
  archived: 'Archived',
  down: 'Down',
  offline: 'Offline',
  newLabel: 'New',
};

const mac = 'aa:bb:cc:dd:ee:ff';

describe('getStatusBadgeParts', () => {
  it('online: present=1, flapping=0', () => {
    const b = getStatusBadgeParts(1, 0, 0, mac, 0, 0, 0, labels);
    expect(b.status).toBe('online');
    expect(b.cssClass).toBe('bg-green text-white statusOnline');
    expect(b.label).toBe('Online');
  });

  it('flapping: present=1, flapping=1', () => {
    const b = getStatusBadgeParts(1, 0, 1, mac, 0, 0, 0, labels);
    expect(b.status).toBe('flapping');
    expect(b.cssClass).toBe('bg-yellow text-white statusFlapping');
    expect(b.label).toBe('Flapping');
  });

  it('sleeping: present=0, isSleeping=1 wins over offline', () => {
    const b = getStatusBadgeParts(0, 0, 0, mac, 1, 0, 0, labels);
    expect(b.status).toBe('sleeping');
    expect(b.label).toBe('Sleeping');
  });

  it('archived: present=0, isArchived=1 wins over offline', () => {
    const b = getStatusBadgeParts(0, 0, 0, mac, 0, 1, 0, labels);
    expect(b.status).toBe('archived');
    expect(b.label).toBe('Archived');
  });

  it('down: present=0, alertDown=1 wins over offline', () => {
    const b = getStatusBadgeParts(0, 1, 0, mac, 0, 0, 0, labels);
    expect(b.status).toBe('down');
    expect(b.label).toBe('Down');
  });

  it('offline: present!=1, none of the other flags set', () => {
    const b = getStatusBadgeParts(0, 0, 0, mac, 0, 0, 0, labels);
    expect(b.status).toBe('offline');
    expect(b.label).toBe('Offline');
  });

  it('devIsNew overrides only the label, not the color/icon/status', () => {
    const b = getStatusBadgeParts(1, 0, 0, mac, 0, 0, 1, labels);
    expect(b.status).toBe('online');
    expect(b.cssClass).toBe('bg-green text-white statusOnline');
    expect(b.label).toBe('New');
  });

  it('url is the deviceDetails link, mac URI-encoded', () => {
    const b = getStatusBadgeParts(1, 0, 0, 'aa:bb cc', 0, 0, 0, labels);
    expect(b.url).toBe(`deviceDetails.php?mac=${encodeURIComponent('aa:bb cc')}`);
  });
});
