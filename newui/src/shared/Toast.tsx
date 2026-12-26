import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from 'react';
import './Toast.css';

interface ToastContextValue {
  showToast: (message: string, isError?: boolean) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

/**
 * Hook for dispatching a transient notification message. Must be called
 * inside a <ToastProvider>.
 * @returns the `showToast` dispatcher.
 */
export function useToast(): ToastContextValue {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    throw new Error('useToast must be used inside <ToastProvider>');
  }
  return ctx;
}

/**
 * Minimal replacement for legacy's showMessage() (modal.js:392-410): a
 * fixed-position, auto-dismissing (3s) message, green/red per `isError` -
 * not a pixel port of legacy's #notification_modal (that reuses shared
 * page-chrome DOM that doesn't exist in newui/'s minimal bundle), same
 * reasoning the PRD gives for why devCustomProps needed new infrastructure
 * rather than a literal port.
 */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [message, setMessage] = useState<{ text: string; isError: boolean } | null>(null);
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const showToast = useCallback((text: string, isError = false) => {
    if (timeoutRef.current) clearTimeout(timeoutRef.current);
    setMessage({ text, isError });
    timeoutRef.current = setTimeout(() => setMessage(null), 3000);
  }, []);

  const ctxValue = useMemo(() => ({ showToast }), [showToast]);

  return (
    <ToastContext.Provider value={ctxValue}>
      {children}
      {message && (
        <div className={`newui-toast ${message.isError ? 'newui-toast--error' : 'newui-toast--ok'}`} role="status">
          {message.text}
        </div>
      )}
    </ToastContext.Provider>
  );
}
