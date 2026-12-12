import { axisLabelWidth, valueAxis } from './chartLayout';
export { nearestChartPoint as nearestHistoryPoint } from './chartLayout';

export interface MonthlyDrawdown {
  monthlyDrawdown?: number | null;
  monthlyDrawdownReason?: string;
}

export interface AnnualReturn extends MonthlyDrawdown {
  year: number;
  return: number | null;
  startDate: string | null;
  startClose: number | null;
  endDate: string | null;
  endClose: number | null;
  reason: string;
  yearToDate: boolean;
  partialYear?: boolean;
  sourceUrl: string | null;
}

export type LongHistoryRange = '5' | '10' | '20' | '30' | 'all';
export type LongHistoryGroup = 'all' | 'china' | 'usa' | 'asia' | 'assets';

export interface PeriodPerformance extends MonthlyDrawdown {
  startPeriod: string | null;
  endPeriod: string | null;
  startClose?: number | null;
  endClose?: number | null;
  months: number;
  change: number | null;
  cagr: number | null;
  reason: string;
  cagrReason: string;
}

export interface HistoryComparison {
  independentPeriods?: boolean;
  startPeriod: string | null;
  endPeriod: string | null;
  rows: Array<PeriodPerformance & { id: string }>;
}

export interface LongHistoryAsset {
  id: string;
  name: string;
  group: 'china' | 'usa' | 'asia' | 'assets';
  basis: 'price' | 'futures';
  unit: string;
  firstDate: string | null;
  lastDate: string | null;
  count: number;
  completedThrough?: string;
  missingMonths?: string[];
  sources: string[];
  note: string;
  refreshFailed: boolean;
  annual?: AnnualReturn[];
  performance?: Record<LongHistoryRange, PeriodPerformance>;
}

export interface LongHistoryPoint {
  period: string;
  date: string;
  close: number;
  source: string;
  sourceUrl: string;
}

export interface LongHistoryCatalog {
  schemaVersion: 1;
  generatedAt: number;
  year: number;
  assets: LongHistoryAsset[];
  comparisons?: Record<LongHistoryGroup, Record<LongHistoryRange, HistoryComparison>>;
}

export interface LongHistorySeries {
  schemaVersion: 1;
  generatedAt: number;
  asset: LongHistoryAsset;
  points: LongHistoryPoint[];
}

export function formatHistoryNumber(value: number | null, axis = false) {
  return value == null ? '--' : value.toLocaleString('en-US', {
    maximumFractionDigits: Math.abs(value) < 1 ? 4 : axis && Math.abs(value) >= 100 ? 0 : 2,
  });
}

export const MONTHLY_DRAWDOWN_NOTE = '按月末收盘计算区间峰值至后续低点的最大跌幅，不包含月内波动。';

export function monthlyDrawdownValue(row?: MonthlyDrawdown | null): number | null {
  const value = row?.monthlyDrawdown;
  return value != null && Number.isFinite(value) && value <= 0 && !row?.monthlyDrawdownReason ? value : null;
}

export function formatMonthlyDrawdown(row?: MonthlyDrawdown | null) {
  const value = monthlyDrawdownValue(row);
  return value == null ? '--' : `${(Math.abs(value) < .005 ? 0 : value).toFixed(2)}%`;
}

export function monthlyDrawdownTitle(row?: MonthlyDrawdown | null) {
  return row?.monthlyDrawdownReason || (monthlyDrawdownValue(row) == null ? '暂无完整月末回撤数据' : MONTHLY_DRAWDOWN_NOTE);
}

// Keep exact common month ends, leaving a visible gap rather than inventing prices.
export function normalizedHistory(series: LongHistorySeries[], range: LongHistoryRange) {
  if (series.length < 2) return null;
  const maps = series.map(item => new Map(item.points
    .filter(p => p.close > 0 && Number.isFinite(p.close)).map(p => [p.period, p])));
  const months = [...maps[0].keys()].filter(key => maps.every(map => map.has(key))).sort();
  if (months.length < 2) return null;
  const end = months[months.length - 1];
  const start = range === 'all' ? months[0] : `${Number(end.slice(0, 4)) - Number(range)}${end.slice(4)}`;
  const index = months.indexOf(start);
  if (index === -1) return null;
  const periods = months.slice(index);
  const lines = maps.map(map => {
    const base = map.get(start)!.close;
    return periods.map(period => {
      const point = map.get(period)!;
      return { ...point, close: point.close / base * 100 };
    });
  });
  const elapsed = (Number(end.slice(0, 4)) - Number(start.slice(0, 4))) * 12
    + Number(end.slice(5)) - Number(start.slice(5));
  return { periods, lines, start, end, gaps: elapsed + 1 - periods.length };
}

export function longHistoryChart(points: LongHistoryPoint[], width: number, logarithmic: boolean, domain?: number[]) {
  const axis = valueAxis(domain ?? points.map(point => point.close), logarithmic);
  const left = axisLabelWidth(axis.ticks.map(value => formatHistoryNumber(value, true)));
  const right = Math.max(left + 1, width - 18);
  const top = 18;
  const bottom = 254;
  if (!points.length) return { positions: [], ticks: [], path: '', left, right, top, bottom };
  const serial = (period: string) => Number(period.slice(0, 4)) * 12 + Number(period.slice(5, 7));
  const first = serial(points[0].period);
  const last = serial(points[points.length - 1].period);
  const positions = points.map((p, i) => ({
    x: left + (last === first ? 0.5 : (serial(p.period) - first) / (last - first)) * (right - left),
    y: top + axis.ratio(p.close) * (bottom - top),
  }));
  const path = positions.map((p, i) => `${i === 0 || serial(points[i].period) - serial(points[i - 1].period) > 1 ? 'M' : 'L'}${p.x.toFixed(2)},${p.y.toFixed(2)}`).join(' ');
  const ticks = axis.ticks.map(value => ({ y: top + axis.ratio(value) * (bottom - top), value }));
  return { positions, ticks, path, left, right, top, bottom };
}
