import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from 'react';
import type { DeviceRow } from '../hooks/useDevices';
import { getStatusBadgeParts, type StatusBadgeLabels } from './statusBadge';
import { safeDecodeIconPreview } from './decodeIcon';
import { localizeTimestamp } from './localizeTimestamp';
import './HoverCard.css';

/** The fields the hover card renders, already resolved to display strings. */
export interface HoverData {
  iconHtml: string;
  name: string;
  ip: string;
  mac: string;
  vendor: string;
  type: string;
  firstseen: string;
  lastseen: string;
  relationship: string;
  badgeCssClass: string;
  badgeIconClass: string;
  badgeLabel: string;
}

interface HoverCardContextValue {
  onHoverEnter: (mac: string, data: HoverData, e: { clientX: number; clientY: number }) => void;
  onHoverMove: (e: { clientX: number; clientY: number }) => void;
  onHoverLeave: () => void;
  /** Called from a hover-triggering cell's own unmount cleanup - closes the card only if it currently belongs to that exact row. A different row unmounting elsewhere (e.g. during paging, while this one is still hovered) must not close an unrelated, legitimately-open card. */
  onHoverCancelIfTarget: (mac: string) => void;
}

/** Translated headings for the hover card's field list, resolved through useStrings() by the caller. */
export interface HoverCardFieldLabels {
  status: string;
  ip: string;
  mac: string;
  vendor: string;
  type: string;
  firstSeen: string;
  lastSeen: string;
  relationship: string;
}

const HoverCardContext = createContext<HoverCardContextValue | null>(null);

/**
 * Builds the HoverData a row's name/parent-MAC chip shows on hover - the
 * one place that decides which fields/fallbacks to use, shared by NameCell
 * and ParentMacCell (the two legacy call sites, devices-table.js:389-410
 * and :526-546) instead of each re-deriving it (decision 10's
 * second-occurrence trigger, inside this one story).
 * @param row - the device row to build hover data for.
 * @param tz - IANA timezone for first/last-seen formatting.
 * @param locale - locale for first/last-seen formatting.
 * @param labels - resolved status-badge labels (see statusBadge.ts).
 * @param naLabel - resolved fallback for an absent field (reuses Gen_NA, same as NameCell's empty-name fallback).
 * @returns the resolved HoverData for this row.
 */
export function buildHoverData(
  row: DeviceRow,
  tz: string,
  locale: string,
  labels: StatusBadgeLabels,
  naLabel: string,
): HoverData {
  const badge = getStatusBadgeParts(
    row.devPresentLastScan as number,
    row.devAlertDown as number,
    row.devFlapping as number,
    String(row.devMac ?? ''),
    row.devIsSleeping as number,
    row.devIsArchived as number,
    row.devIsNew as number,
    labels,
  );
  return {
    iconHtml: safeDecodeIconPreview(row.devIcon),
    name: String(row.devName ?? '') || naLabel,
    ip: String(row.devLastIP ?? '') || naLabel,
    mac: String(row.devMac ?? '') || naLabel,
    vendor: String(row.devVendor ?? '') || naLabel,
    type: String(row.devType ?? '') || naLabel,
    firstseen: row.devFirstConnection ? localizeTimestamp(row.devFirstConnection, tz, locale) : naLabel,
    lastseen: row.devLastConnection ? localizeTimestamp(row.devLastConnection, tz, locale) : naLabel,
    relationship: String(row.devParentRelType ?? '') || naLabel,
    badgeCssClass: badge.cssClass,
    badgeIconClass: badge.iconClass,
    badgeLabel: badge.label,
  };
}

// Ported from ui_components.js's getRelationshipConf() (ui_components.js:858-896)
// - used only here, so kept as a private helper rather than its own shared
// module (first occurrence; decision 10 only requires extraction on the
// second occurrence).
function relationshipCssClass(relType: string): string {
  switch (relType) {
    case 'child': return 'text-yellow';
    case 'nic': return 'text-red';
    case 'virtual': return 'text-blue';
    case 'logical': return 'text-green';
    default: return 'text-light-grey';
  }
}

/**
 * Hook for a cell (NameCell, ParentMacCell) to wire up hover-card triggers.
 * Must be called inside a <HoverCard> provider.
 * @returns the three event handlers to spread onto the hoverable element.
 */
export function useHoverCardTrigger() {
  const ctx = useContext(HoverCardContext);
  if (!ctx) {
    throw new Error('useHoverCardTrigger must be used inside <HoverCard>');
  }
  return ctx;
}

/**
 * Provides the hover-card context to its children and renders the single
 * shared floating card - ported from ui_components.js's
 * initHoverNodeInfo() (ui_components.js:1054-1172): one shared overlay
 * reused for every hover target, a 300ms show-delay (debounced against a
 * fast hover-and-leave, so a mouse passing over a target while navigating
 * elsewhere never flashes the card), cursor-relative positioning with
 * edge-avoidance, and the same field set (icon, name, status, IP, MAC,
 * vendor, type, first/last seen, relationship).
 *
 * Deliberately not a document-level delegated listener the way legacy's
 * jQuery version is: native (and React synthetic) `mouseenter`/`mouseleave`
 * do not bubble, so a single document-level listener using those event
 * names - the literal translation of legacy's approach - would only ever
 * fire for the document itself, never for a nested target. React's own
 * onMouseEnter/onMouseLeave/onMouseMove props on each hoverable element
 * already implement correct enter/leave semantics (via mouseover/mouseout
 * with relatedTarget checks internally), so each cell wires those directly
 * (via useHoverCardTrigger()) instead - still one shared overlay and one
 * shared timing/positioning implementation, just triggered per-element
 * rather than via a single document-level listener.
 */
export function HoverCard({ children, labels }: { children: ReactNode; labels: HoverCardFieldLabels }) {
  const [data, setData] = useState<HoverData | null>(null);
  const [visible, setVisible] = useState(false);
  const [pos, setPos] = useState({ top: 0, left: 0 });
  const showTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const hoverTokenRef = useRef(0);
  // The row currently pending/shown, so a cell's own unmount cleanup can
  // tell whether the hover card it triggered is the one actually still
  // open (not an unrelated row's) - see onHoverCancelIfTarget below.
  const activeMacRef = useRef<string | null>(null);

  const computePosition = useCallback((clientX: number, clientY: number) => {
    const padding = 15;
    const winWidth = window.innerWidth;
    const winHeight = window.innerHeight;
    // Matches legacy exactly: estimate the box at its max-width/a
    // reasonable height before it's rendered, then correct once mounted
    // would require a second pass - legacy has the same one-shot estimate
    // via outerWidth()/outerHeight() on an already-visible box, so this is
    // close enough on the first frame and settled by the time the user's
    // cursor itself re-triggers another mousemove update.
    const boxWidth = 300;
    const boxHeight = 220;
    let left = clientX + window.scrollX + padding;
    let top = clientY + window.scrollY + padding;
    if (clientX + boxWidth + padding > winWidth) {
      left = clientX + window.scrollX - boxWidth - padding;
    }
    if (clientY + boxHeight + padding > winHeight) {
      top = clientY + window.scrollY - boxHeight - padding;
    }
    // The flip above only checks the edge it flips toward - a hover near a
    // corner (or a narrow viewport) can still push the flipped position past
    // the *opposite* edge, off-screen. Clamp to keep the card fully within
    // the viewport either way.
    left = Math.max(window.scrollX, Math.min(left, window.scrollX + winWidth - boxWidth));
    top = Math.max(window.scrollY, Math.min(top, window.scrollY + winHeight - boxHeight));
    return { top, left };
  }, []);

  const onHoverEnter = useCallback((mac: string, hoverData: HoverData, e: { clientX: number; clientY: number }) => {
    if (showTimeoutRef.current) clearTimeout(showTimeoutRef.current);
    const token = ++hoverTokenRef.current;
    activeMacRef.current = mac;
    setPos(computePosition(e.clientX, e.clientY));
    // 300ms show-delay: if the user leaves before this fires (onHoverLeave
    // bumps hoverTokenRef, invalidating `token`), the card never shows -
    // matches legacy's lastTarget check inside the delayed callback.
    showTimeoutRef.current = setTimeout(() => {
      if (hoverTokenRef.current !== token) return;
      setData(hoverData);
      setVisible(true);
    }, 300);
  }, [computePosition]);

  const onHoverMove = useCallback((e: { clientX: number; clientY: number }) => {
    setPos(computePosition(e.clientX, e.clientY));
  }, [computePosition]);

  const onHoverLeave = useCallback(() => {
    if (showTimeoutRef.current) clearTimeout(showTimeoutRef.current);
    hoverTokenRef.current += 1;
    activeMacRef.current = null;
    setVisible(false);
  }, []);

  // React never dispatches onMouseLeave for an element that's removed from
  // the DOM outright (vs. a real pointer leave) - a row deleted, or simply
  // paged/sorted/filtered away, while its hover card is pending or already
  // visible would otherwise leave a stale card showing a now-gone device
  // with nothing left to ever close it. Each hover-triggering cell calls
  // this from its own unmount cleanup; the mac check ensures it only acts
  // if the card currently open/pending actually belongs to that row.
  const onHoverCancelIfTarget = useCallback((mac: string) => {
    if (activeMacRef.current !== mac) return;
    if (showTimeoutRef.current) clearTimeout(showTimeoutRef.current);
    hoverTokenRef.current += 1;
    activeMacRef.current = null;
    setVisible(false);
  }, []);

  const ctxValue = useMemo(
    () => ({ onHoverEnter, onHoverMove, onHoverLeave, onHoverCancelIfTarget }),
    [onHoverEnter, onHoverMove, onHoverLeave, onHoverCancelIfTarget],
  );

  return (
    <HoverCardContext.Provider value={ctxValue}>
      {children}
      <div
        className={`hover-card${visible ? ' hover-card--visible' : ''}`}
        style={{ top: `${pos.top}px`, left: `${pos.left}px` }}
      >
        {data && (
          <>
            <div>
              <span className="hover-card-icon-preview" dangerouslySetInnerHTML={{ __html: data.iconHtml }} />
              <b> {data.name}</b>
            </div>
            <hr />
            <div className="hover-card-line"><b>{labels.status}:</b> <span className={`dt-badge ${data.badgeCssClass}`}><i className={data.badgeIconClass} aria-hidden="true" /> {data.badgeLabel}</span></div>
            <div className="hover-card-line"><b>{labels.ip}:</b> {data.ip}</div>
            <div className="hover-card-line"><b>{labels.mac}:</b> {data.mac}</div>
            <div className="hover-card-line"><b>{labels.vendor}:</b> {data.vendor}</div>
            <div className="hover-card-line"><b>{labels.type}:</b> {data.type}</div>
            <div className="hover-card-line"><b>{labels.firstSeen}:</b> {data.firstseen}</div>
            <div className="hover-card-line"><b>{labels.lastSeen}:</b> {data.lastseen}</div>
            <div className="hover-card-line"><b>{labels.relationship}:</b> <span className={relationshipCssClass(data.relationship)}>{data.relationship}</span></div>
          </>
        )}
      </div>
    </HoverCardContext.Provider>
  );
}
