import { localizeTimestamp } from '../../shared/localizeTimestamp';
import type { OnlineHistoryRow } from '../../hooks/useDeviceOnlineHistory';

interface ChartDataset {
  label: string;
  data: number[];
  borderColor: string;
  fill: boolean;
  backgroundColor: string;
  pointStyle?: string;
  pointRadius?: number;
  pointHoverRadius?: number;
}

/** The Chart.js v2 constructor config built by buildOnlineHistoryChartConfig(). */
export interface OnlineHistoryChartConfig {
  type: string;
  scaleIntegersOnly: boolean;
  data: { labels: string[]; datasets: ChartDataset[] };
  options: Record<string, unknown>;
}

// Fixed check order (not presenceStats' own order) - ported from
// graph_online_history.js's presenceOverTime(), which pushes onlineData/
// downData/offlineData/archivedData in this literal sequence behind four
// independent `showStats.includes(x)` checks, not an iteration over the
// setting's array.
const STATUS_ORDER = ['online', 'down', 'offline', 'archived'] as const;

/** Translated legend label per status, supplied by the caller (statusVisuals.ts's own labelKey per status - see buildOnlineHistoryChartConfig). */
export type OnlineHistoryLabels = Record<(typeof STATUS_ORDER)[number], string>;

// Legend label itself is not here - legacy hardcodes an untranslated
// English literal per dataset ('Online'/'Down'/...), but that's also the
// exact same label STATUS_VISUALS already owns a translated key for (the
// per-device status badge/tile), so the caller supplies it via
// OnlineHistoryLabels instead of a second hardcoded copy here.
const STATUS_DATASETS: Record<(typeof STATUS_ORDER)[number], Omit<ChartDataset, 'data' | 'label'>> = {
  online: {
    borderColor: '#00000', fill: true, backgroundColor: 'rgba(0, 166, 89, .6)', pointStyle: 'circle', pointRadius: 3, pointHoverRadius: 3,
  },
  down: { borderColor: '#00000', fill: true, backgroundColor: '#dd4b39' },
  offline: { borderColor: '#00000', fill: true, backgroundColor: '#b2b6be' },
  archived: { borderColor: '#00000', fill: true, backgroundColor: 'rgba(220,220,220, .6)' },
};

const FIELD_BY_STATUS: Record<(typeof STATUS_ORDER)[number], keyof OnlineHistoryRow> = {
  online: 'onlineDevices',
  down: 'downDevices',
  offline: 'offlineDevices',
  archived: 'archivedDevices',
};

/**
 * Builds the Chart.js v2 constructor config for the device-presence-over-
 * time chart (ported from graph_online_history.js's presenceOverTime(),
 * :1-118): one HH:MM-labeled bar per row, one stacked dataset per
 * UI_PRESENCE-enabled status in STATUS_ORDER's fixed order. Pure/DOM-free so
 * it can be unit-tested without a canvas context - the actual `new
 * Chart(...)` call lives in OnlineHistoryChart.tsx.
 * @param rows - raw rows from useDeviceOnlineHistory.
 * @param presenceStats - UI_PRESENCE's enabled status tokens (any order/case-sensitive match).
 * @param tz - TIMEZONE setting value.
 * @param locale - UI_LOCALE setting value.
 * @param labels - translated legend label per status (statusVisuals.ts's own labelKey per status, run through str()).
 * @returns a Chart.js v2 `new Chart(ctx, config)` config object.
 */
export function buildOnlineHistoryChartConfig(
  rows: OnlineHistoryRow[],
  presenceStats: string[],
  tz: string,
  locale: string,
  labels: OnlineHistoryLabels,
): OnlineHistoryChartConfig {
  // Legacy slices a full-precision localizeTimestamp() string to chars
  // 11-17 to get "HH:MM" - that only works because its default
  // Intl options happen to put the time in that exact position for en-GB.
  // Passing hour/minute options directly produces the same HH:MM label
  // without depending on a fixed formatted-string layout.
  const timeLabels = rows.map((r) => localizeTimestamp(r.scanDate, tz, locale, { hour: '2-digit', minute: '2-digit', hour12: false }));

  const datasets = STATUS_ORDER
    .filter((status) => presenceStats.includes(status))
    .map((status) => ({
      ...STATUS_DATASETS[status],
      label: labels[status],
      data: rows.map((r) => Number(r[FIELD_BY_STATUS[status]]) || 0),
    }));

  return {
    type: 'bar',
    scaleIntegersOnly: true,
    data: { labels: timeLabels, datasets },
    options: {
      // Not part of legacy's own config object - without it, Chart.js v2's
      // default maintainAspectRatio:true computes the canvas's height from
      // its *width* (aspectRatio 2 by default), ignoring the 150px height
      // set on #OnlineChart in app.css entirely. false makes it respect that
      // CSS height instead of deriving one from the container's width.
      maintainAspectRatio: false,
      legend: {
        display: true,
        labels: { fontColor: '#A0A0A0' },
      },
      scales: {
        yAxes: [{
          ticks: { beginAtZero: true, fontColor: '#A0A0A0' },
          gridLines: { color: 'rgba(0, 0, 0, 0)' },
          stacked: true,
        }],
        xAxes: [{
          ticks: { fontColor: '#A0A0A0' },
          gridLines: { color: 'rgba(0, 0, 0, 0)' },
          stacked: true,
        }],
      },
      tooltips: { mode: 'index' },
    },
  };
}
