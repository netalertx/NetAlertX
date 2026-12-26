import { describe, expect, it } from 'vitest';
import { buildOnlineHistoryChartConfig, type OnlineHistoryLabels } from '../src/pages/devices/onlineHistoryChartConfig';
import type { OnlineHistoryRow } from '../src/hooks/useDeviceOnlineHistory';

const ROWS: OnlineHistoryRow[] = [
  { scanDate: '2026-01-01T10:00:00Z', onlineDevices: 5, downDevices: 1, offlineDevices: 2, archivedDevices: 0 },
  { scanDate: '2026-01-01T11:00:00Z', onlineDevices: 6, downDevices: 0, offlineDevices: 1, archivedDevices: 1 },
];

const LABELS: OnlineHistoryLabels = {
  online: 'Online', down: 'Down', offline: 'Offline', archived: 'Archived',
};

describe('buildOnlineHistoryChartConfig', () => {
  it('builds one HH:MM label per row', () => {
    const config = buildOnlineHistoryChartConfig(ROWS, ['online'], 'UTC', 'en-GB', LABELS);
    expect(config.data.labels).toEqual(['10:00', '11:00']);
  });

  it('includes only datasets for enabled presence stats, in fixed online/down/offline/archived order regardless of setting order', () => {
    const config = buildOnlineHistoryChartConfig(ROWS, ['archived', 'online'], 'UTC', 'en-GB', LABELS);
    expect(config.data.datasets.map((d) => d.label)).toEqual(['Online', 'Archived']);
  });

  it('maps each dataset to its own count field', () => {
    const config = buildOnlineHistoryChartConfig(ROWS, ['online', 'down', 'offline', 'archived'], 'UTC', 'en-GB', LABELS);
    const byLabel = Object.fromEntries(config.data.datasets.map((d) => [d.label, d.data]));
    expect(byLabel.Online).toEqual([5, 6]);
    expect(byLabel.Down).toEqual([1, 0]);
    expect(byLabel.Offline).toEqual([2, 1]);
    expect(byLabel.Archived).toEqual([0, 1]);
  });

  it('returns no datasets when no presence stats are enabled', () => {
    const config = buildOnlineHistoryChartConfig(ROWS, [], 'UTC', 'en-GB', LABELS);
    expect(config.data.datasets).toEqual([]);
  });

  it('ignores an unrecognized presence stat token', () => {
    const config = buildOnlineHistoryChartConfig(ROWS, ['online', 'bogus'], 'UTC', 'en-GB', LABELS);
    expect(config.data.datasets.map((d) => d.label)).toEqual(['Online']);
  });

  it('uses the caller-supplied (translated) label per dataset, not a hardcoded English literal', () => {
    const translated: OnlineHistoryLabels = {
      online: 'En ligne', down: 'Down', offline: 'Offline', archived: 'Archived',
    };
    const config = buildOnlineHistoryChartConfig(ROWS, ['online'], 'UTC', 'en-GB', translated);
    expect(config.data.datasets[0].label).toBe('En ligne');
  });

  it('is a stacked bar chart, matching legacy', () => {
    const config = buildOnlineHistoryChartConfig(ROWS, ['online'], 'UTC', 'en-GB', LABELS);
    expect(config.type).toBe('bar');
    const options = config.options as { scales: { yAxes: [{ stacked: boolean }]; xAxes: [{ stacked: boolean }] } };
    expect(options.scales.yAxes[0].stacked).toBe(true);
    expect(options.scales.xAxes[0].stacked).toBe(true);
  });
});
