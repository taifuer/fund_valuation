import { useEffect, useReducer } from 'react';

/** Repaint a cached quote at its deadline without fetching new data. */
export function useQuoteExpiry(deadline?: number) {
  const [, repaint] = useReducer(value => value + 1, 0);
  useEffect(() => {
    if (!deadline) return;
    const timer = window.setTimeout(repaint, Math.max(0, deadline - Date.now()));
    return () => window.clearTimeout(timer);
  }, [deadline]);
}
