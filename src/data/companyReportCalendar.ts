import type { CompanyReportEvent } from '../types';
import { companies } from './companies';
import { secCompanyReportEvents } from './companyReportCalendar.sec';

const confirmedScheduledReports: CompanyReportEvent[] = [
  { companyId: 'alibaba', period: 'FY2027 Q2', publishedAt: '2026-11-19', status: 'scheduled',
    sourceLabel: '阿里巴巴季度业绩发布日期公告', sourceUrl: 'https://www.alibabagroup.com/en-US/document-2054756418245885952' },
  { companyId: 'pdd', period: 'FY2026 Q3', publishedAt: '2026-11-19', status: 'scheduled',
    sourceLabel: '拼多多季度业绩发布日期公告', sourceUrl: 'https://investor.pddholdings.com/news-releases/news-release-details/pdd-holdings-report-third-quarter-2026-unaudited-financial' },
  { companyId: 'walmart', period: 'FY2027 Q3', publishedAt: '2026-11-19', status: 'scheduled',
    sourceLabel: '沃尔玛季度业绩发布日期公告', sourceUrl: 'https://corporate.walmart.com/news/2026/11/Walmart-To-Host-Q3-Earnings-Call-Nov-19-2026' },
  { companyId: 'xiaomi', period: 'FY2026 Q3', publishedAt: '2026-11-24', status: 'scheduled',
    sourceLabel: '小米第三季度业绩发布安排', sourceUrl: 'https://ir.mi.com/events/event-details/xiaomi-corporation-2026-third-quarter-results-announcement' },
  { companyId: 'meituan', period: 'FY2026 Q3', publishedAt: '2026-11-27', status: 'scheduled',
    sourceLabel: '美团审议第三季度业绩的董事会日期公告', sourceUrl: 'https://www1.hkexnews.hk/listedco/listconews/sehk/2026/1117/2026111700394.pdf' },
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
