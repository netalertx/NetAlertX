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
  onHoverEnter: (data: HoverData, e: { clientX: number; clientY: number }) => void;
  onHoverMove: (e: { clientX: number; clientY: number }) => void;
  onHoverLeave: () => void;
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
 * @returns the resolved HoverData for this row.
 */
export function buildHoverData(row: DeviceRow, tz: string, locale: string, labels: StatusBadgeLabels): HoverData {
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
    name: String(row.devName ?? '') || 'Unknown',
    ip: String(row.devLastIP ?? '') || 'N/A',
    mac: String(row.devMac ?? '') || 'N/A',
    vendor: String(row.devVendor ?? '') || 'Unknown',
    type: String(row.devType ?? '') || 'Unknown',
    firstseen: row.devFirstConnection ? localizeTimestamp(row.devFirstConnection, tz, locale) : 'Unknown',
    lastseen: row.devLastConnection ? localizeTimestamp(row.devLastConnection, tz, locale) : 'Unknown',
    relationship: String(row.devParentRelType ?? '') || 'Unknown',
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
export function HoverCard({ children }: { children: ReactNode }) {
  const [data, setData] = useState<HoverData | null>(null);
  const [visible, setVisible] = useState(false);
  const [pos, setPos] = useState({ top: 0, left: 0 });
  const showTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const hoverTokenRef = useRef(0);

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
    return { top, left };
  }, []);

  const onHoverEnter = useCallback((hoverData: HoverData, e: { clientX: number; clientY: number }) => {
    if (showTimeoutRef.current) clearTimeout(showTimeoutRef.current);
    const token = ++hoverTokenRef.current;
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
    setVisible(false);
  }, []);

  const ctxValue = useMemo(() => ({ onHoverEnter, onHoverMove, onHoverLeave }), [onHoverEnter, onHoverMove, onHoverLeave]);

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
            <div className="hover-card-line"><b>Status:</b> <span className={`dt-badge ${data.badgeCssClass}`}><i className={data.badgeIconClass} aria-hidden="true" /> {data.badgeLabel}</span></div>
            <div className="hover-card-line"><b>IP:</b> {data.ip}</div>
            <div className="hover-card-line"><b>MAC:</b> {data.mac}</div>
            <div className="hover-card-line"><b>Vendor:</b> {data.vendor}</div>
            <div className="hover-card-line"><b>Type:</b> {data.type}</div>
            <div className="hover-card-line"><b>First seen:</b> {data.firstseen}</div>
            <div className="hover-card-line"><b>Last seen:</b> {data.lastseen}</div>
            <div className="hover-card-line"><b>Relationship:</b> <span className={relationshipCssClass(data.relationship)}>{data.relationship}</span></div>
          </>
        )}
      </div>
    </HoverCardContext.Provider>
  );
}
