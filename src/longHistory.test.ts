import { describe, expect, it } from 'vitest';
import { normalizedHistory, type LongHistorySeries, formatHistoryNumber, formatMonthlyDrawdown, monthlyDrawdownValue, monthlyDrawdownTitle, longHistoryChart, nearestHistoryPoint, type LongHistoryPoint } from './longHistory';

const point = (period: string, close: number): LongHistoryPoint => ({ period, date: period, close, source: 'test', sourceUrl: '' });

describe('long-term history chart', () => {
  it('uses exact common endpoints and does not interpolate or shift a missing fixed baseline', () => {
    const series = [
      { points: [point('2020-01', 80), point('2021-01', 100), point('2021-02', 110), point('2026-01', 125)] },
      { points: [point('2021-01', 40), point('2021-02', 0), point('2026-01', 30), point('2026-02', 25)] },
    ] as LongHistorySeries[];
    const data = normalizedHistory(series, '5')!;
    expect(data.periods).toEqual(['2021-01', '2026-01']);
    expect(data.gaps).toBe(59);
    expect(data.lines.map(line => line.map(p => p.close))).toEqual([[100, 125], [100, 75]]);
    expect(normalizedHistory(series, '10')).toBeNull();
    expect(normalizedHistory(series, 'all')).toEqual(data);
  });
  it('formats monthly risk neutrally without invented zero or signed rounded zero', () => {
    expect(formatMonthlyDrawdown({ monthlyDrawdown: -25 })).toBe('-25.00%');
    expect(formatMonthlyDrawdown({ monthlyDrawdown: 0 })).toBe('0.00%');
    expect(formatMonthlyDrawdown({ monthlyDrawdown: -.0001 })).toBe('0.00%');
    for (const row of [undefined, {}, { monthlyDrawdown: NaN }, { monthlyDrawdown: Infinity }, { monthlyDrawdown: 10 },
      { monthlyDrawdown: -20, monthlyDrawdownReason: '区间缺月，不计算回撤' }]) {
      expect(formatMonthlyDrawdown(row)).toBe('--');
      expect(monthlyDrawdownValue(row)).toBeNull();
      expect(monthlyDrawdownTitle(row)).toBeTruthy();
    }
    expect(monthlyDrawdownTitle({ monthlyDrawdown: 0 })).toContain('不包含月内波动');
  });
  it('prints full axis numbers and reserves space for wide positive and negative labels', () => {
    expect(formatHistoryNumber(123456.7, true)).toBe('123,457');
    expect(formatHistoryNumber(0.0523, true)).toBe('0.0523');
    for (const values of [[10, 1234567], [-1234567, 100]]) {
      const chart = longHistoryChart(values.map((value, i) => point(`2025-0${i + 1}`, value)), 288, false);
      expect(chart.left).toBeGreaterThan(62);
      expect(chart.right - chart.left).toBeGreaterThan(150);
      expect(chart.ticks.every(tick => !/[kmb]/i.test(formatHistoryNumber(tick.value, true)))).toBe(true);
    }
  });
  it('uses elapsed months rather than evenly spacing missing observations', () => {
    const chart = longHistoryChart([point('2024-01', 100), point('2024-02', 110), point('2024-12', 120)], 640, false);
    expect(chart.positions[1].x - chart.positions[0].x).toBeCloseTo((chart.right - chart.left) / 11);
    expect(chart.path.match(/M/g)).toHaveLength(2);
  });
  it('shows equal proportional moves at equal log distances', () => {
    const chart = longHistoryChart([point('2024-01', 1), point('2024-02', 10), point('2024-03', 100)], 320, true);
    expect(chart.positions[0].y - chart.positions[1].y).toBeCloseTo(chart.positions[1].y - chart.positions[2].y);
  });
  it('handles empty and constant series without invalid geometry', () => {
    expect(longHistoryChart([], 320, false).path).toBe('');
    expect(longHistoryChart([point('2024-01', 100)], 320, true).path).not.toMatch(/NaN|Infinity/);
    expect(nearestHistoryPoint(100, [])).toBeNull();
  });
  it('selects the nearest displayed point at both edges and across gaps', () => {
    const positions = [{ x: 62 }, { x: 82 }, { x: 302 }];
    expect(nearestHistoryPoint(-10, positions)).toBe(0);
    expect(nearestHistoryPoint(90, positions)).toBe(1);
    expect(nearestHistoryPoint(400, positions)).toBe(2);
  });
});
