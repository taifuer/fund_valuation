import { describe, expect, it } from 'vitest';
import { companyFundamentalsDataset } from './companyFundamentals';
import { companyReportEvents } from './companyReportCalendar';

describe('company report calendar', () => {
  it('references known companies and official HTTPS sources', () => {
    const companies = new Map(companyFundamentalsDataset.companies.map((company) => [company.id, company]));

    companyReportEvents.forEach((event) => {
      expect(companies.has(event.companyId), event.companyId).toBe(true);
      expect(event.publishedAt).toMatch(/^\d{4}-\d{2}-\d{2}$/);
      expect(event.sourceUrl).toMatch(/^https:\/\//);
      expect(event.sourceLabel?.length ?? 0).toBeGreaterThan(3);
      if (event.status === 'reported') {
        const company = companies.get(event.companyId)!;
        expect(
          [...company.annual, ...company.halfYear, ...company.quarterly]
            .some((point) => point.period === event.period),
          `${event.companyId} ${event.period}`,
        ).toBe(true);
      }
    });
  });

  it('keeps future events limited to explicitly confirmed announcements', () => {
    const scheduled = companyReportEvents.filter((event) => event.status === 'scheduled');
    for (const [id, period, date, host] of [
      ['alibaba', 'FY2027 Q2', '2026-11-19', 'www.alibabagroup.com'],
      ['pdd', 'FY2026 Q3', '2026-11-19', 'investor.pddholdings.com'],
      ['walmart', 'FY2027 Q3', '2026-11-19', 'corporate.walmart.com'],
      ['xiaomi', 'FY2026 Q3', '2026-11-24', 'ir.mi.com'],
      ['meituan', 'FY2026 Q3', '2026-11-27', 'www1.hkexnews.hk'],
    ]) {
      const event = scheduled.find(item => item.companyId === id && item.period === period)!;
      expect(event.publishedAt).toBe(date);
      expect(new URL(event.sourceUrl).hostname).toBe(host);
      const company = companyFundamentalsDataset.companies.find(item => item.id === id)!;
      expect(company.quarterly.some(point => point.period === period)).toBe(false);
    }
  });

  it('keeps prior current-year disclosures and removes duplicate report periods', () => {
    const currentYearReports = companyReportEvents.filter(
      (event) => event.status === 'reported' && event.publishedAt.startsWith('2026-'),
    );
    const uniqueReports = new Set(
      currentYearReports.map((event) => `${event.companyId}:${event.period}`),
    );

    expect(currentYearReports.length).toBeGreaterThan(50);
    expect(uniqueReports.size).toBe(currentYearReports.length);
    expect(currentYearReports.some((event) => event.publishedAt.startsWith('2026-01'))).toBe(true);
    expect(currentYearReports.some((event) => event.publishedAt.startsWith('2026-08'))).toBe(true);
    expect(currentYearReports.some(
      (event) => event.companyId === 'netflix' && event.period === 'FY2026 Q1',
    )).toBe(true);
    expect(currentYearReports.some(
      (event) => event.companyId === 'schneider' && event.period === 'FY2025',
    )).toBe(true);
  });
});
