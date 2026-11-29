type AsyncTask = () => Promise<unknown> | unknown;

function pageIsVisible(): boolean {
  return typeof document === 'undefined' || document.visibilityState === 'visible';
}

export function startAdaptivePolling(task: AsyncTask, delay: () => number): () => void {
  let stopped = false;
  let running = false;
  let timer: number | null = null;
  let lastRun = -Infinity;

  function clearTimer() {
    if (timer !== null) window.clearTimeout(timer);
    timer = null;
  }

  function schedule(remaining = delay()) {
    clearTimer();
    if (stopped || !pageIsVisible()) return;
    timer = window.setTimeout(run, Math.max(remaining, 1_000));
  }

  async function run() {
    timer = null;
    if (stopped || !pageIsVisible() || running) return;
    running = true;
    lastRun = Date.now();
    try {
      await task();
    } catch {
      // A transient refresh failure must not cancel the next scheduled tick.
      console.warn('Scheduled data refresh failed');
    } finally {
      running = false;
      schedule();
    }
  }

  function handleVisibilityChange() {
    if (!pageIsVisible()) { clearTimer(); return; }
    if (running) return;
    const age = Date.now() - lastRun;
    if (age < 15_000) {
      if (timer === null) schedule(delay() - age);
      return;
    }
    clearTimer();
    void run();
  }

  document.addEventListener('visibilitychange', handleVisibilityChange);
  window.addEventListener('focus', handleVisibilityChange);
  schedule();

  return () => {
    stopped = true;
    clearTimer();
    document.removeEventListener('visibilitychange', handleVisibilityChange);
    window.removeEventListener('focus', handleVisibilityChange);
  };
}
