import { useState, type ReactNode } from 'react';
import { choiceFromSearch, replaceSearchParams } from '../routing';
import CompanyReportCalendar from './CompanyReportCalendar';
import PageHeading from './PageHeading';
import styles from './CompaniesPage.module.css';

export default function CompanySection({ children }: {children: ReactNode}) {
  const [pageMode, setMode] = useState(() =>
    choiceFromSearch(window.location.search, 'panel', ['trend', 'calendar'] as const, 'trend'));
  function setPageMode(mode: typeof pageMode) {
    setMode(mode);
    replaceSearchParams({panel: mode === 'calendar' ? mode : null});
  }
  return (
    <main className={styles.page}>
      <PageHeading title={pageMode === 'trend' ? '公司经营趋势' : '财报日历'}
        description={pageMode === 'trend'
            ? '聚焦营业收入、利润、研发投入与员工人数的长期变化'
            : '集中查看已披露报告与官方确认的财报日期'}>
        <nav className={styles.viewNav} aria-label="公司页面视图">
          <button
            type="button"
            aria-pressed={pageMode === 'trend'}
            onClick={() => setPageMode('trend')}
          >
            经营趋势
          </button>
          <button
            type="button"
            aria-pressed={pageMode === 'calendar'}
            onClick={() => setPageMode('calendar')}
          >
            财报日历
          </button>
        </nav>
      </PageHeading>
      {pageMode === 'calendar' ? <CompanyReportCalendar /> : children}
    </main>
  );
}
