import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import './ConfirmDialog.css';

interface DialogState {
  title: string;
  message: string;
  okLabel: string;
  cancelLabel: string | null;
}

interface ConfirmDialogContextValue {
  /** Two-button confirm (OK/Cancel), resolving true on OK, false on Cancel - replaces showModalWarning() (modal.js:63-88). */
  confirm: (title: string, message: string, okLabel: string, cancelLabel: string) => Promise<boolean>;
  /** One-button info dialog, resolving once dismissed - replaces showModalOk() (modal.js:9-22). */
  alert: (title: string, message: string, okLabel: string) => Promise<void>;
}

const ConfirmDialogContext = createContext<ConfirmDialogContextValue | null>(null);

/**
 * Hook for triggering a confirm/info dialog. Must be called inside a
 * <ConfirmDialogProvider>.
 * @returns the `confirm`/`alert` dispatchers.
 */
export function useConfirmDialog(): ConfirmDialogContextValue {
  const ctx = useContext(ConfirmDialogContext);
  if (!ctx) {
    throw new Error('useConfirmDialog must be used inside <ConfirmDialogProvider>');
  }
  return ctx;
}

/**
 * Minimal replacement for legacy's showModalOk()/showModalWarning()
 * (modal.js:6-21,63-88) - a small centered overlay (title, message,
 * OK[+Cancel] buttons), not a pixel port of legacy's Bootstrap modal (that
 * reuses shared page-chrome DOM IDs (modal-ok-* and modal-warning-*) that
 * don't exist in newui/'s minimal bundle, which is exactly why devCustomProps
 * was deferred out of Phase 1). Functionally equivalent: a destructive
 * action (delete_dev) gets the same two-step confirm gate it has in legacy,
 * an informational action (show_notes) gets the same single-button display.
 *
 * Keyboard lifecycle (not implemented by `aria-modal="true"` alone, which
 * only affects assistive-tech announcement, not actual keyboard behavior):
 * opening moves focus into the dialog and remembers the previously focused
 * element; Tab/Shift+Tab is trapped to the dialog's own buttons instead of
 * continuing into the page behind it; Escape dismisses the same as Cancel
 * (or OK, for the single-button info case); closing restores focus to
 * whatever triggered the dialog.
 */
export function ConfirmDialogProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<DialogState | null>(null);
  const resolveRef = useRef<((value: boolean) => void) | null>(null);
  const dialogRef = useRef<HTMLDivElement | null>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  // A request superseding a still-unsettled one must settle that prior
  // resolver first (as if cancelled) rather than just overwriting the ref -
  // otherwise its caller's await never resolves, left suspended forever.
  const settlePending = useCallback(() => {
    resolveRef.current?.(false);
    resolveRef.current = null;
  }, []);

  const confirm = useCallback((title: string, message: string, okLabel: string, cancelLabel: string) => (
    new Promise<boolean>((resolve) => {
      settlePending();
      resolveRef.current = resolve;
      setState({ title, message, okLabel, cancelLabel });
    })
  ), [settlePending]);

  const alert = useCallback((title: string, message: string, okLabel: string) => (
    new Promise<void>((resolve) => {
      settlePending();
      resolveRef.current = () => resolve();
      setState({ title, message, okLabel, cancelLabel: null });
    })
  ), [settlePending]);

  const close = useCallback((result: boolean) => {
    resolveRef.current?.(result);
    resolveRef.current = null;
    setState(null);
  }, []);

  // Open: remember what had focus, then move focus into the dialog.
  // Close: restore it. Runs whenever `state`'s presence flips, not on every
  // state change (a confirm immediately followed by another confirm keeps
  // the original pre-dialog focus target, not the first dialog's own button).
  useEffect(() => {
    if (state) {
      previousFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      dialogRef.current?.querySelector<HTMLButtonElement>('button')?.focus();
    } else {
      previousFocusRef.current?.focus();
      previousFocusRef.current = null;
    }
  }, [state]);

  const handleKeyDown = useCallback((e: React.KeyboardEvent<HTMLDivElement>) => {
    if (!state) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      close(state.cancelLabel !== null ? false : true);
      return;
    }
    if (e.key === 'Tab') {
      const focusable = dialogRef.current?.querySelectorAll<HTMLButtonElement>('button') ?? [];
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    }
  }, [state, close]);

  const ctxValue = useMemo(() => ({ confirm, alert }), [confirm, alert]);

  return (
    <ConfirmDialogContext.Provider value={ctxValue}>
      {children}
      {state && (
        <div className="newui-dialog-backdrop">
          <div
            ref={dialogRef}
            className="newui-dialog"
            role="dialog"
            aria-modal="true"
            aria-label={state.title}
            onKeyDown={handleKeyDown}
          >
            <h3>{state.title}</h3>
            <p>{state.message}</p>
            <div className="newui-dialog-actions">
              {state.cancelLabel !== null && (
                <button type="button" onClick={() => close(false)}>{state.cancelLabel}</button>
              )}
              <button type="button" onClick={() => close(true)}>{state.okLabel}</button>
            </div>
          </div>
        </div>
      )}
    </ConfirmDialogContext.Provider>
  );
}
