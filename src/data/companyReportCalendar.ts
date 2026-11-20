import type { CompanyReportEvent } from '../types';
import { companies } from './companies';
import { secCompanyReportEvents } from './companyReportCalendar.sec';

const confirmedScheduledReports: CompanyReportEvent[] = [
  { companyId: 'xiaomi', period: 'FY2026 Q3', publishedAt: '2026-11-24', status: 'scheduled',
    sourceLabel: '小米第三季度业绩发布安排', sourceUrl: 'https://ir.mi.com/events/event-details/xiaomi-corporation-2026-third-quarter-results-announcement' },
  { companyId: 'meituan', period: 'FY2026 Q3', publishedAt: '2026-11-27', status: 'scheduled',
    sourceLabel: '美团审议第三季度业绩的董事会日期公告', sourceUrl: 'https://www1.hkexnews.hk/listedco/listconews/sehk/2026/1117/2026111700394.pdf' },
  { companyId: 'crm', period: 'FY2027 Q3', publishedAt: '2026-12-02', status: 'scheduled',
    sourceLabel: 'Salesforce 第三季度业绩发布日期公告', sourceUrl: 'https://investor.salesforce.com/news/news-details/2026/Salesforce-Announces-Date-of-Third-Quarter-Fiscal-2027-Earnings-Release-and-Webcast/default.aspx' },
  { companyId: 'broadcom', period: 'FY2026 Q4', publishedAt: '2026-12-09', status: 'scheduled',
    sourceLabel: '博通第四季度及全年业绩发布日期公告', sourceUrl: 'https://investors.broadcom.com/news-releases/news-release-details/broadcom-inc-announce-fourth-quarter-and-fiscal-year-2026' },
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
