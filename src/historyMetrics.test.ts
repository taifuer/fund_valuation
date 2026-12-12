import { describe, expect, it } from 'vitest';
import { formatReturn, returnTone, selectYearToDate, intervalMetrics, historyCutoff, dailyHistoryCovered } from './historyMetrics';

describe('history performance metrics', () => {
  it('uses a neutral, unsigned zero at display precision without treating missing data as zero', () => {
    for (const value of [0, -0, 0.004, -0.004]) {
      expect(formatReturn(value)).toBe('0.00%');
      expect(returnTone(value, 'up', 'down')).toBe('');
    }
    expect(returnTone(-0.005, 'up', 'down')).toBe('down');
    expect(returnTone(0.005, 'up', 'down')).toBe('up');
    expect(formatReturn(null)).toBe('--');
    expect(returnTone(null, 'up', 'down')).toBe('');
  });
  it('includes January 1 when traded and falls back to inception', () => {
    for (const first of ['2026-01-01', '2026-01-05']) {
      const rows = ['2025-12-30', '2025-12-31', first, '2026-12-11'].map(date => ({date}));
      expect(selectYearToDate(rows)).toEqual(rows.slice(1));
      expect(selectYearToDate(rows.slice(2))).toEqual(rows.slice(2));
    }
  });
  it('uses five calendar years, including leap days, consistently with the summaries', () => {
    expect(historyCutoff('2026-09-18', 365 * 5)).toBe('2021-09-18');
    expect(historyCutoff('2024-02-29', 365 * 5)).toBe('2019-02-28');
    expect(historyCutoff('2026-09-18', 30)).toBe('2026-08-19');
  });
  it('rejects missing baselines and long daily gaps without rejecting weekends', () => {
    const points = [{ date: '2021-09-17' }, { date: '2021-09-20' }];
    expect(dailyHistoryCovered(points, '2021-09-18')).toBe(true);
    expect(dailyHistoryCovered(points, '2021-09-16')).toBe(false);
    expect(dailyHistoryCovered([...points, { date: '2021-10-29' }], '2021-09-18')).toBe(false);
  });
  it('uses the supplied total-return value rather than unit NAV', () => {
    const points = [{ nav: 2, returnValue: 1, returnSegment: 0 }, { nav: 1, returnValue: 1.01, returnSegment: 0 }];
    expect(intervalMetrics(points, point => point.returnValue).returnPct).toBeCloseTo(1);
  });
  it('does not calculate across unverified corporate actions', () => {
    expect(intervalMetrics([{ close: 3, returnSegment: 0 }, { close: 1, returnSegment: 1 }], p => p.close))
      .toEqual({ returnPct: null, drawdown: null });
  });
  it('can calculate a verified segment after an older discontinuity', () => {
    expect(intervalMetrics([{ close: 1, returnSegment: 1 }, { close: 0.9, returnSegment: 1 }], p => p.close).drawdown)
      .toBeCloseTo(-10);
  });
});
