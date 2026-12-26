import { useEffect, useRef } from 'react';
import { buildOnlineHistoryChartConfig } from './onlineHistoryChartConfig';
import { STATUS_VISUALS } from '../../shared/statusVisuals';
import type { OnlineHistoryRow } from '../../hooks/useDeviceOnlineHistory';

interface ChartInstance {
  destroy: () => void;
}

declare global {
  interface Window {
    /** The vendored Chart.js v2 UMD global (lib/chart.js/Chart.js, loaded as a plain <script> in index.html). */
    Chart?: new (ctx: HTMLCanvasElement, config: unknown) => ChartInstance;
  }
}

/**
 * Device-presence-over-time chart above the Devices table (ported from
 * devices.php:52-77's #DevicePresence box and graph_online_history.php/
 * graph_online_history.js's presenceOverTime()). Renders through the
 * vendored Chart.js v2 UMD global (window.Chart, loaded as a plain <script>
 * in index.html - same precedent as Bootstrap/AdminLTE/FontAwesome: reuse
 * the vendored copy rather than add an npm dependency for a library legacy
 * already ships) instead of an npm charting package. Re-creates the chart
 * instance on every data change rather than calling Chart.js's own
 * .update(), since the dataset *count* can itself change between renders
 * (UI_PRESENCE toggling a status on/off) - .update() doesn't handle that on
 * its own, and recreating is the simplest correct option here.
 */
export function OnlineHistoryChart({
  rows, presenceStats, tz, locale, str,
}: {
  rows: OnlineHistoryRow[];
  presenceStats: string[];
  tz: string;
  locale: string;
  str: (key: string) => string;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const chartRef = useRef<ChartInstance | null>(null);

  useEffect(() => {
    if (!canvasRef.current || !window.Chart) return undefined;
    // Resolved through STATUS_VISUALS' own labelKey per status, the same
    // pattern DevicesPage.tsx's columns useMemo already uses for the status
    // badge - not a second hardcoded English copy of "Online"/"Down"/....
    const labels = {
      online: str(STATUS_VISUALS.online.labelKey),
      down: str(STATUS_VISUALS.down.labelKey),
      offline: str(STATUS_VISUALS.offline.labelKey),
      archived: str(STATUS_VISUALS.archived.labelKey),
    };
    const config = buildOnlineHistoryChartConfig(rows, presenceStats, tz, locale, labels);
    chartRef.current = new window.Chart(canvasRef.current, config);
    return () => {
      chartRef.current?.destroy();
      chartRef.current = null;
    };
  }, [rows, presenceStats, tz, locale, str]);

  return (
    <div className="row" id="DevicePresence">
      <div className="col-md-12">
        <div className="box" id="clients">
          <div className="box-header">
            <h3 className="box-title">{str('Device_Shortcut_OnlineChart')}</h3>
          </div>
          <div className="box-body">
            <div className="chart">
              <canvas id="OnlineChart" ref={canvasRef} />
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
