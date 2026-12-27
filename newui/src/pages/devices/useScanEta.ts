import { useEffect, useRef, useState } from 'react';
import { API_BASE, QUERY_JSON_PHP_URL } from '../../shared/api';
import { authHeaders, isAuthFailureStatus, type AuthContext } from '../../shared/auth';

interface AppStateLike {
  last_scan_run?: string;
  next_scan_time?: string;
  currentState?: string;
}

export interface ScanEtaLabels {
  imminent: string;
  nextScanIn: string;
  scanning: string;
}

const MAX_SSE_ATTEMPTS = 3;
const SSE_RETRY_DELAY_MS = 5000;
const POLL_MIN_MS = 1000;
const POLL_MAX_MS = 30000;

/**
 * True when the backend is actively scanning, not idle (ported from
 * devices-table.js's isScanningState(), :108-110).
 * @param state - the current backend state string (app_state.json's `currentState`), or null if unknown.
 * @returns whether the backend is currently scanning.
 */
function isScanningState(state: string | null): boolean {
  return !!state && state !== 'Process: Idle';
}

/**
 * Live countdown label from an ISO next_scan_time string (ported from
 * devices-table.js's computeNextScanLabel(), :82-94).
 * @param nextScanTime - the next scheduled scan's ISO timestamp, or null if unknown.
 * @param labels - resolved Device_NextScan_Imminent/In strings.
 * @returns the countdown label (e.g. "Next scan in 2m 5s"), or the imminent label.
 */
function computeNextScanLabel(nextScanTime: string | null, labels: ScanEtaLabels): string {
  if (!nextScanTime) return labels.imminent;
  const isoStr = /Z$|[+-]\d{2}:?\d{2}$/.test(nextScanTime.trim()) ? nextScanTime : `${nextScanTime}Z`;
  const secsLeft = Math.round((new Date(isoStr).getTime() - Date.now()) / 1000);
  if (secsLeft <= 0) return labels.imminent;
  if (secsLeft >= 60) {
    const m = Math.floor(secsLeft / 60);
    const s = secsLeft % 60;
    return `${labels.nextScanIn}${m}m ${s}s`;
  }
  return `${labels.nextScanIn}${secsLeft}s`;
}

/**
 * Page-scoped SSE hook for the Devices page's scan-ETA subtitle (ported from
 * sse_manager.js's trySSE()/processSSEEvent()/handleSSEError()/
 * reconcileState() and devices-table.js's updateScanEtaDisplay() - this
 * duplicates only the connect/parse/backoff plumbing this one page needs,
 * not legacy's header/notifications/pause-button mechanisms, which have no
 * home in newui/ yet. `onScanFinished` is called once per scanning->idle
 * transition - the caller (DevicesPage) decides whether to act on it (e.g.
 * only refetch when the table is currently empty), since only the caller
 * knows the current row count.
 * @param auth - the available credential; `ready: false` disables the connection.
 * @param hasEnabledDeviceScanners - whether to show an ETA at all (ported
 *   from devices-table.js's hasEnabledDeviceScanners(), :117-120) - computed
 *   by useSettings.ts (which already has the settings rows this needs; see
 *   its own docstring for why this moved there instead of a second fetch
 *   here).
 * @param labels - resolved Device_NextScan_Imminent/In/Scanning strings.
 * @param onScanFinished - called once per scanning->idle transition.
 * @param onAuthFailure - called instead of retrying when the SSE connection
 *   itself comes back with an auth-failure status - the credential isn't
 *   going to become valid again moments later, so this returns the page to
 *   the sign-in form rather than exhausting retries and falling into the
 *   polling fallback for no benefit.
 * @returns the current scan-ETA label (empty string when no device_scanner plugin is enabled).
 */
export function useScanEta(
  auth: AuthContext,
  hasEnabledDeviceScanners: boolean,
  labels: ScanEtaLabels,
  onScanFinished: () => void,
  onAuthFailure: () => void,
): { etaLabel: string } {
  const hasScannersRef = useRef(hasEnabledDeviceScanners);
  hasScannersRef.current = hasEnabledDeviceScanners;

  const [etaLabel, setEtaLabel] = useState('');
  const nextScanTimeRef = useRef<string | null>(null);
  const currentStateRef = useRef<string | null>(null);
  const wasImminentRef = useRef(false);
  const imminentForTimeRef = useRef<string | null>(null);

  const recompute = () => {
    if (!hasScannersRef.current) {
      setEtaLabel('');
      return;
    }
    if (isScanningState(currentStateRef.current) && wasImminentRef.current) {
      setEtaLabel(labels.scanning);
      return;
    }
    const label = computeNextScanLabel(nextScanTimeRef.current, labels);
    if (label === labels.imminent && nextScanTimeRef.current !== imminentForTimeRef.current) {
      wasImminentRef.current = true;
      imminentForTimeRef.current = nextScanTimeRef.current;
    }
    setEtaLabel(label);
  };

  // `recompute` closes over `labels`, which can legitimately still be the
  // untranslated-key fallback on the render where this effect last ran
  // (useStrings() resolves strictly after useSettings(), so
  // `hasEnabledDeviceScanners` - the ticker effect below's only re-run
  // trigger - can flip false->true on a render where str() is still
  // identity). Routing every call through a ref that's reassigned on
  // *every* render, not just the ones that happen to change an effect's own
  // dependency list, keeps it current - same pattern this file already uses
  // for onScanFinishedRef/hasScannersRef, just applied to recompute itself.
  const recomputeRef = useRef(recompute);
  recomputeRef.current = recompute;

  const onScanFinishedRef = useRef(onScanFinished);
  onScanFinishedRef.current = onScanFinished;

  const onAuthFailureRef = useRef(onAuthFailure);
  onAuthFailureRef.current = onAuthFailure;

  // Bumped on every applyState() call (from either reconcile() or an SSE
  // event) - lets reconcile() detect that a fresher update already landed
  // while its own fetch was in flight (it's fired without being awaited, so
  // it genuinely races the SSE read loop) and skip applying its now-stale
  // response, which would otherwise overwrite newer SSE-derived state and
  // could retrigger onScanFinished for a transition already handled.
  const stateVersionRef = useRef(0);

  const applyState = (appState: AppStateLike) => {
    // Ported gate from sse_manager.js's handleStateUpdate()/:196 - only
    // process an update that actually carries scan-timing info.
    if (appState.last_scan_run === undefined && appState.next_scan_time === undefined) return;
    stateVersionRef.current += 1;
    const currentState = appState.currentState ?? null;
    const justFinishedScanning = currentState === 'Process: Idle' && isScanningState(currentStateRef.current);
    if (appState.next_scan_time !== undefined) nextScanTimeRef.current = appState.next_scan_time ?? nextScanTimeRef.current;
    if (currentState !== null) currentStateRef.current = currentState;
    if (currentState === 'Process: Idle') wasImminentRef.current = false;
    recomputeRef.current();
    if (justFinishedScanning) onScanFinishedRef.current();
  };

  // Ticker: recomputes the label every second so the countdown stays live
  // between SSE events (ported from devices-table.js's
  // tickTitleBar()/_scanEtaTickerId, :138-187). Mounted once - calls through
  // recomputeRef (always the latest closure) rather than re-running this
  // effect on every render just to keep `recompute` fresh.
  useEffect(() => {
    const id = setInterval(() => recomputeRef.current(), 1000);
    return () => clearInterval(id);
  }, []);

  const { ready: authReady, token } = auth;

  useEffect(() => {
    if (!authReady) return undefined;

    let cancelled = false;
    let attempts = 0;
    let pollTimeoutId: ReturnType<typeof setTimeout> | null = null;
    let pollBackoffMs = POLL_MIN_MS;
    const controller = new AbortController();
    const clientId = `client-${Math.random().toString(36).slice(2, 11)}`;

    const reconcile = async () => {
      const versionBefore = stateVersionRef.current;
      try {
        const res = await fetch(`${QUERY_JSON_PHP_URL}?file=app_state.json&nocache=${Date.now()}`, {
          credentials: 'same-origin',
          signal: controller.signal,
        });
        const body = await res.json();
        // reconcile() is fired without being awaited (see trySSE below), so
        // it genuinely races the SSE read loop - if a fresher state_update
        // already landed while this fetch was in flight, applying this now-
        // stale response would overwrite it and could retrigger
        // onScanFinished for a transition already handled.
        if (stateVersionRef.current !== versionBefore) return;
        applyState(body);
      } catch {
        // matches legacy's reconcileState() .fail() handler: log-and-continue, no retry of its own
      }
    };

    const processEvent = (eventText: string) => {
      if (!eventText.trim()) return;
      let eventType: string | null = null;
      let eventData: string | null = null;
      eventText.split('\n').forEach((line) => {
        if (line.startsWith('event:')) eventType = line.substring(6).trim();
        else if (line.startsWith('data:')) eventData = line.substring(5).trim();
      });
      if (!eventType || !eventData || eventType !== 'state_update') return;
      try {
        applyState(JSON.parse(eventData));
      } catch {
        // matches legacy's processSSEEvent() catch: log-and-continue on a malformed event
      }
    };

    const poll = () => {
      if (cancelled) return;
      fetch(`${QUERY_JSON_PHP_URL}?file=app_state.json&nocache=${Date.now()}`, {
        credentials: 'same-origin',
        signal: controller.signal,
      })
        .then((res) => res.json())
        .then((body) => {
          applyState(body);
          pollBackoffMs = POLL_MIN_MS;
        })
        .catch(() => {
          pollBackoffMs = Math.min(pollBackoffMs * 1.5, POLL_MAX_MS);
        })
        .finally(() => {
          if (!cancelled) pollTimeoutId = setTimeout(poll, pollBackoffMs);
        });
    };

    const trySSE = async () => {
      if (cancelled) return;
      if (attempts >= MAX_SSE_ATTEMPTS) {
        poll();
        return;
      }
      try {
        const res = await fetch(`${API_BASE}/sse/state?client=${encodeURIComponent(clientId)}`, {
          headers: authHeaders(token),
          signal: controller.signal,
        });
        // An auth failure here is not a transport blip worth retrying - the
        // credential isn't going to become valid again a few seconds later,
        // and falling through to the polling fallback (a different,
        // PHP-gated endpoint with no clean 401/403 shape of its own) would
        // just mask the same problem instead of surfacing it. Return to the
        // sign-in form immediately, same as every other /server/* caller.
        if (isAuthFailureStatus(res.status)) {
          onAuthFailureRef.current();
          return;
        }
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        reconcile();
        const reader = res.body?.getReader();
        if (!reader) throw new Error('SSE response has no body reader');
        const decoder = new TextDecoder();
        let buffer = '';
        // Clearing `attempts` on the response headers alone would let a
        // backend that returns 200 OK and then immediately closes the
        // stream keep attempts pinned near 0 forever (each such connection
        // resets it right before failing) - it would never reach
        // MAX_SSE_ATTEMPTS, making the polling fallback unreachable. Only
        // clear it once the connection has stayed open for a sustained
        // period (reusing SSE_RETRY_DELAY_MS as that threshold).
        const stableTimeoutId = setTimeout(() => { attempts = 0; }, SSE_RETRY_DELAY_MS);
        try {
          while (!cancelled) {
            const { done, value } = await reader.read();
            if (done) throw new Error('SSE stream closed');
            buffer += decoder.decode(value, { stream: true });
            const events = buffer.split('\n\n');
            buffer = events[events.length - 1];
            events.slice(0, -1).forEach(processEvent);
          }
        } finally {
          clearTimeout(stableTimeoutId);
        }
      } catch {
        if (cancelled) return;
        attempts += 1;
        if (attempts < MAX_SSE_ATTEMPTS) {
          setTimeout(trySSE, SSE_RETRY_DELAY_MS);
        } else {
          trySSE();
        }
      }
    };

    trySSE();

    return () => {
      cancelled = true;
      controller.abort();
      if (pollTimeoutId) clearTimeout(pollTimeoutId);
    };
  }, [authReady, token]);

  return { etaLabel };
}
