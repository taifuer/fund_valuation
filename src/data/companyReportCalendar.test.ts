import { describe, expect, it } from 'vitest';
import { companyFundamentalsDataset } from './companyFundamentals';
import { companyReportEvents } from './companyReportCalendar';
import { resolveCompanyReportReference } from './companyReportSources';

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

  it('keeps the announcement date in the calendar and the subsequent filing as evidence', () => {
    for (const [id, period, date, filedAt] of [
      ['oracle', 'FY2027 Q2', '2026-12-14', '2026-12-15'],
      ['micron', 'FY2027 Q1', '2026-12-17', '2026-12-18'],
      ['alphabet', 'FY2026 Q3', '2026-10-28', '2026-10-29'],
      ['amazon', 'FY2026 Q3', '2026-10-29', '2026-10-30'],
      ['nvidia', 'FY2027 Q3', '2026-11-17', '2026-12-09'],
    ]) {
      const events = companyReportEvents.filter(item => item.companyId === id && item.period === period);
      expect(events).toMatchObject([{ publishedAt: date, status: 'reported' }]);
      const company = companyFundamentalsDataset.companies.find(item => item.id === id)!;
      const point = company.quarterly.find(point => point.period === period)!;
      expect(resolveCompanyReportReference(company, point)).toMatchObject({
        publishedAt: filedAt, exact: true, sourceLabel: expect.stringContaining('10-Q'),
      });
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
