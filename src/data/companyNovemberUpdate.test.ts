import { describe, expect, it } from 'vitest';
import { companyFundamentalsDataset, companySeries } from './companyFundamentals';
import { resolveCompanyReportReference } from './companyReportSources';
import { companyReportEvents } from './companyReportCalendar';

const company = (id: string) => companyFundamentalsDataset.companies.find(item => item.id === id)!;
const last = <T,>(points: T[]) => points[points.length - 1];

describe('November 2026 reviewed disclosures', () => {
  it.each([
    ['beone', 'FY2026 Q3', '2026-09-30', 1889.815, 418.675, 660.784],
    ['microsoft', 'FY2027 Q1', '2026-09-30', 92279, 45915, 9047],
    ['amd', 'FY2026 Q3', '2026-09-26', 13377, 2832, 2803],
    ['intel', 'FY2026 Q3', '2026-09-26', 16513, 2522, 3490],
    ['qualcomm', 'FY2026 Q4', '2026-09-27', 10322, 1356, 2684],
    ['apple', 'FY2026 Q4', '2026-09-26', 114477, 35631, 11730],
    ['lilly', 'FY2026 Q3', '2026-09-30', 24397, 8608, 4247],
    ['merck', 'FY2026 Q3', '2026-09-30', 18085, 5586, 4537],
    ['pfizer', 'FY2026 Q3', '2026-09-27', 16583, 3673, 3016],
    ['palantir', 'FY2026 Q3', '2026-09-30', 2313.411, 1084.845, 219.72],
    ['visa', 'FY2026 Q4', '2026-09-30', 12139, 7262, null],
    ['arm', 'FY2027 Q2', '2026-09-30', 1443, 201, 857],
    ['mediatek', 'FY2026 Q3', '2026-09-30', 168058, 27102, 42237],
    ['novoNordisk', 'FY2026 Q3', '2026-09-30', 79195, 23011, 19903],
    ['byd', 'FY2026 Q3', '2026-09-30', 221488.251, 12268.165, 12969.986],
    ['hengrui', 'FY2026 Q3', '2026-09-30', 8953.179, 2906.151, 1930.058],
  ] as const)('keeps %s exact fiscal period and reported money values', (id, period, end, revenue, profit, research) => {
    const record = company(id);
    const point = record.quarterly.find(item => item.period === period)!;
    expect(point.periodEnd).toBe(end);
    expect(point.revenue).toBeCloseTo(revenue * 1e6, 0);
    expect(point.operatingProfit).toBeCloseTo(profit * 1e6, 0);
    if (research == null) expect(point.researchAndDevelopment).toBeNull();
    else expect(point.researchAndDevelopment).toBeCloseTo(research * 1e6, 0);
    const reference = resolveCompanyReportReference(record, point);
    expect(reference.exact).toBe(true);
    expect(reference.publishedAt <= '2026-11-05').toBe(true);
    expect(companyReportEvents).toEqual(expect.arrayContaining([
      expect.objectContaining({ companyId: id, period, status: 'reported', sourceUrl: reference.sourceUrl }),
    ]));
  });

  it('keeps KRW and JPY billion scales, without misusing adjusted or cumulative values', () => {
    expect(last(company('samsung').quarterly)).toMatchObject({ revenue: 195300e9, operatingProfit: 107400e9, researchAndDevelopment: 14400e9 });
    expect(last(company('sk-hynix').quarterly)).toMatchObject({ revenue: 104615.5e9, operatingProfit: 83333.8e9, researchAndDevelopment: null });
    expect(last(company('toyota').quarterly)).toMatchObject({ revenue: 13437e9, operatingProfit: 1127.6e9, researchAndDevelopment: 412.9e9, employees: 367173 });
  });

  it.each([
    ['tencent', 'FY2026 Q3', '2026-09-30', '2026-11-18', 207336, 59147, 32362, 119398],
    ['jd', 'FY2026 Q3', '2026-09-30', '2026-11-17', 309593, 5154, 7730, null],
    ['baidu', 'FY2026 Q3', '2026-09-30', '2026-11-16', 30807, 626, 4829, null],
    ['appliedMaterials', 'FY2026 Q4', '2026-10-25', '2026-11-12', 10409, 3658, 1129, null],
    ['siemens', 'FY2026 Q4', '2026-09-30', '2026-11-12', 23683, 3895, 1915, 319000],
    ['smic', 'FY2026 Q3', '2026-09-30', '2026-11-12', 3190.038, 710.063, 258.378, null],
    ['foxconn', 'FY2026 Q3', '2026-09-30', '2026-11-12', 3015633.915, 115350.449, 31256.134, null],
    ['alibaba', 'FY2027 Q2', '2026-09-30', '2026-11-19', 271519, 29116, 22632, 133073],
    ['pdd', 'FY2026 Q3', '2026-09-30', '2026-11-19', 108341, 31164, 5059, null],
    ['xiaomi', 'FY2026 Q3', '2026-09-30', '2026-11-24', 107239.525, 6571.95, 9242.571, 52509],
    ['meituan', 'FY2026 Q3', '2026-09-30', '2026-11-27', 115555.935, 2740.622, 7721.795, null],
  ] as const)('links the reviewed %s quarter to its results, not a call or cumulative figures', (id, period, end, date, sales, profit, rd, employees) => {
    const record = company(id);
    const point = record.quarterly.find(item => item.period === period)!;
    expect(point).toMatchObject({ periodEnd: end, employees });
    expect(point.revenue).toBeCloseTo(sales * 1e6, 0);
    expect(point.operatingProfit).toBeCloseTo(profit * 1e6, 0);
    if (rd == null) expect(point.researchAndDevelopment).toBeNull();
    else expect(point.researchAndDevelopment).toBeCloseTo(rd * 1e6, 0);
    expect(resolveCompanyReportReference(record, point)).toMatchObject({ exact: true, publishedAt: date });
    expect(companyReportEvents.find(event => event.companyId === id && event.period === period))
      .toMatchObject({ status: 'reported', publishedAt: date });
  });

  it.each([
    ['alphabet', 'FY2026 Q3', '2026-09-30', 127577, 40576, 20640, '2026-10-28', '2026-10-29', 'goog-20260930.htm', 204757],
    ['amazon', 'FY2026 Q3', '2026-09-30', 201944, 28076, null, '2026-10-29', '2026-10-30', 'amzn-20260930.htm', 1638000],
    ['nvidia', 'FY2027 Q3', '2026-10-25', 115844, 77520, 7454, '2026-11-17', '2026-12-09', 'nvda-20261025.htm', null],
    ['walmart', 'FY2027 Q3', '2026-10-31', 188835, 7770, null, '2026-11-19', '2026-11-30', 'wmt-20261031.htm', null],
    ['cisco', 'FY2027 Q1', '2026-10-24', 18517, 5598, 2423, '2026-11-12', '2026-11-17', 'csco-20261024.htm', null],
  ] as const)('links %s figures to the filed 10-Q without re-dating the announcement', (id, period, end, sales, profit, rd, first, filed, document, employees) => {
    const record = company(id);
    const rows = record.quarterly.filter(point => point.period === period);
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ periodEnd: end, revenue: sales * 1e6, operatingProfit: profit * 1e6,
      researchAndDevelopment: rd === null ? null : rd * 1e6, employees });
    const ref = resolveCompanyReportReference(record, rows[0]);
    expect(ref).toMatchObject({ exact: true, publishedAt: filed });
    expect(new URL(ref.sourceUrl).pathname.split('/').pop()).toBe(document);
    expect(companyReportEvents.filter(event => event.companyId === id && event.period === period))
      .toEqual([expect.objectContaining({ status: 'reported', publishedAt: first })]);
  });

  it('uses the HKD closing market caps from the same fiscal end for Xiaomi and Meituan', () => {
    for (const [id, value] of [['xiaomi', 649621782169], ['meituan', 442521011315]] as const) {
      expect(last(companySeries(company(id), 'quarterly')).marketCap)
        .toMatchObject({ periodEnd: '2026-09-30', value, currency: 'HKD' });
    }
  });

  it('reconciles Xiaomi single-quarter flows to its nine-month statement and keeps headcounts point-in-time', () => {
    const quarters = company('xiaomi').quarterly.filter(row => row.period.startsWith('FY2026 '));
    expect(quarters.map(row => row.employees)).toEqual([55994, 52876, 52509]);
    for (const [field, nineMonths] of [
      ['revenue', 315302.752], ['operatingProfit', 22754.763], ['researchAndDevelopment', 27428.236],
    ] as const) {
      expect(quarters.reduce((sum, p) => sum + p[field]!, 0)).toBeCloseTo(nineMonths * 1e6, 0);
    }
  });

  it('matches the new period-end market caps to the quarter and keeps their original USD currency', () => {
    for (const [id, end, value] of [
      ['alibaba', '2026-09-30', 267303963450],
      ['pdd', '2026-09-30', 110939520248],
      ['walmart', '2026-10-31', 979896998226],
    ] as const) {
      expect(companySeries(company(id), 'quarterly').find(point => point.periodEnd === end))
        .toMatchObject({ marketCap: { periodEnd: end, value, currency: 'USD' } });
    }
  });

  it('prefers the directly reported Alibaba H1, reconciles its flows and uses the closing headcount', () => {
    const record = company('alibaba');
    const half = companySeries(record, 'half').find(point => point.period === 'FY2027 H1')!;
    const quarters = record.quarterly.filter(point => /^FY2027 Q[12]$/.test(point.period));
    expect(half.derived).not.toBe(true);
    expect(half).toMatchObject({ revenue: 540472e6, operatingProfit: 44277e6, researchAndDevelopment: 45161e6, employees: 133073 });
    for (const key of ['revenue', 'operatingProfit', 'researchAndDevelopment'] as const) {
      expect(quarters.reduce((total, row) => total + row[key]!, 0)).toBe(half[key]);
    }
    expect(resolveCompanyReportReference(record, half))
      .toMatchObject({ exact: true, sourceUrl: record.latestReport!.sourceUrl, publishedAt: '2026-11-19' });
  });

  it('reconciles derived Q3 profit and research to cumulative disclosures', () => {
    for (const [id, profit, research] of [['byd', 27011.743, 36277.138], ['hengrui', 7993.8937494, 5422.96935997]] as const) {
      const record = company(id);
      const h1 = companySeries(record, 'half').find(point => point.period === 'FY2026 H1')!;
      const q3 = record.quarterly.find(point => point.period === 'FY2026 Q3')!;
      expect(Math.abs(h1.operatingProfit! + q3.operatingProfit! - profit * 1e6)).toBeLessThan(1000);
      expect(Math.abs(h1.researchAndDevelopment! + q3.researchAndDevelopment! - research * 1e6)).toBeLessThan(1000);
    }
  });

  it('reconciles full fiscal years, allowing reported million-unit rounding', () => {
    for (const id of ['apple', 'qualcomm', 'visa', 'siemens', 'appliedMaterials']) {
      const record = company(id);
      const annual = record.annual.find(point => point.period === 'FY2026')!;
      const quarters = record.quarterly.filter(point => point.period.startsWith('FY2026 '));
      expect(quarters).toHaveLength(4);
      expect(Math.abs(quarters.reduce((sum, point) => sum + point.revenue, 0) - annual.revenue)).toBeLessThanOrEqual(1e6);
      expect(Math.abs(quarters.reduce((sum, point) => sum + point.operatingProfit!, 0) - annual.operatingProfit!)).toBeLessThanOrEqual(1e6);
    }
  });

  it('reconciles Tencent and Hon Hai quarterly R&D to reported nine-month totals', () => {
    for (const [id, expected] of [['tencent', 82182], ['foxconn', 88322.090]] as const) {
      const quarters = company(id).quarterly.filter(point => /^FY2026 Q[1-3]$/.test(point.period));
      expect(quarters).toHaveLength(3);
      expect(quarters.reduce((sum, point) => sum + point.researchAndDevelopment!, 0))
        .toBeCloseTo(expected * 1e6, 0);
    }
  });

  it('does not copy annual headcounts or promotional approximate counts into quarter-end values', () => {
    expect(last(company('apple').annual).employees).toBe(167000);
    expect(last(company('qualcomm').annual).employees).toBe(57000);
    expect(last(company('visa').annual).employees).toBe(34800);
    expect(last(company('appliedMaterials').annual).employees).toBe(41500);
    for (const id of ['apple', 'qualcomm', 'beone', 'novoNordisk', 'visa']) expect(last(company(id).quarterly).employees).toBeNull();
    expect(last(company('alphabet').quarterly).employees).toBe(204757);
    expect(last(company('amazon').quarterly).employees).toBe(1638000);
    for (const id of ['lilly', 'novoNordisk']) expect(company(id).metricMarkers).toEqual(expect.arrayContaining([
      expect.objectContaining({ period: 'FY2026 Q3', metric: 'operatingProfit' }),
    ]));
  });
});
