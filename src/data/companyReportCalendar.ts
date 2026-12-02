import type { CompanyReportEvent } from '../types';
import { companies } from './companies';
import { secCompanyReportEvents } from './companyReportCalendar.sec';

const confirmedScheduledReports: CompanyReportEvent[] = [
  { companyId: 'crm', period: 'FY2027 Q3', publishedAt: '2026-12-02', status: 'scheduled',
    sourceLabel: 'Salesforce 第三季度业绩发布日期公告', sourceUrl: 'https://investor.salesforce.com/news/news-details/2026/Salesforce-Announces-Date-of-Third-Quarter-Fiscal-2027-Earnings-Release-and-Webcast/default.aspx' },
  { companyId: 'broadcom', period: 'FY2026 Q4', publishedAt: '2026-12-09', status: 'scheduled',
    sourceLabel: '博通第四季度及全年业绩发布日期公告', sourceUrl: 'https://investors.broadcom.com/news-releases/news-release-details/broadcom-inc-announce-fourth-quarter-and-fiscal-year-2026' },
  { companyId: 'oracle', period: 'FY2027 Q2', publishedAt: '2026-12-14', status: 'scheduled',
    sourceLabel: 'Oracle 第二季度业绩发布日期公告', sourceUrl: 'https://investor.oracle.com/faq/default.aspx?print=1' },
  { companyId: 'micron', period: 'FY2027 Q1', publishedAt: '2026-12-17', status: 'scheduled',
    sourceLabel: '美光第一季度业绩发布日期公告', sourceUrl: 'https://investors.micron.com/news/press-release/2026/Micron-Technology-to-Report-Fiscal-First-Quarter-Results-on-December-17-2026/default.aspx' },
];

function reportKey(event: CompanyReportEvent): string {
  return `${event.companyId}:${event.period}`;
}

const reportsByKey = new Map<string, CompanyReportEvent>();
const calendarYears = new Set(
  secCompanyReportEvents.map((event) => event.publishedAt.slice(0, 4)),
);

secCompanyReportEvents.forEach((event) => reportsByKey.set(reportKey(event), event));
companies.forEach((company) => {
  company.reportReferences
    ?.filter((reference) => calendarYears.has(reference.publishedAt.slice(0, 4)))
    .forEach((reference) => {
      const event: CompanyReportEvent = {
        companyId: company.id,
        ...reference,
        status: 'reported',
      };
      reportsByKey.set(reportKey(event), event);
    });
  if (!company.latestReport) return;
  const event: CompanyReportEvent = {
    companyId: company.id,
    ...company.latestReport,
    status: 'reported',
  };
  reportsByKey.set(reportKey(event), event);
});
confirmedScheduledReports.forEach((event) => {
  if (!reportsByKey.has(reportKey(event))) reportsByKey.set(reportKey(event), event);
});

export const companyReportEvents: CompanyReportEvent[] = [...reportsByKey.values()].sort((left, right) => (
  left.publishedAt.localeCompare(right.publishedAt)
    || left.companyId.localeCompare(right.companyId)
));
