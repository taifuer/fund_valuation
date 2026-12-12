import { useMemo, useState } from 'react';
import { companies } from '../data/companies';
import { companyReportEvents } from '../data/companyReportCalendar';
import styles from './CompanyReportCalendar.module.css';

const WEEKDAYS = ['一', '二', '三', '四', '五', '六', '日'];

function beijingToday() {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(new Date());
  const value = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return `${value.year}-${value.month}-${value.day}`;
}

function monthKey(year: number, monthIndex: number) {
  return `${year}-${String(monthIndex + 1).padStart(2, '0')}`;
}

function moveMonth(value: string, offset: number) {
  const [year, month] = value.split('-').map(Number);
  const next = new Date(Date.UTC(year, month - 1 + offset, 1));
  return monthKey(next.getUTCFullYear(), next.getUTCMonth());
}

function calendarDates(month: string) {
  const [year, monthNumber] = month.split('-').map(Number);
  const monthIndex = monthNumber - 1;
  const firstWeekday = (new Date(Date.UTC(year, monthIndex, 1)).getUTCDay() + 6) % 7;
  const daysInMonth = new Date(Date.UTC(year, monthIndex + 1, 0)).getUTCDate();
  const cells = Math.ceil((firstWeekday + daysInMonth) / 7) * 7;
  return Array.from({ length: cells }, (_, index) => {
    const day = index - firstWeekday + 1;
    if (day < 1 || day > daysInMonth) return undefined;
    return `${month}-${String(day).padStart(2, '0')}`;
  });
}

function displayDate(value: string) {
  const [, month, day] = value.split('-');
  return `${Number(month)} 月 ${Number(day)} 日`;
}

export default function CompanyReportCalendar() {
  const today = beijingToday();
  const statusText = (event: typeof companyReportEvents[number]) => {
    if (event.status === 'reported') return '已披露';
    return event.publishedAt < today ? '待核实' : '已确认';
  };
  const initialMonth = today.slice(0, 7);
  const [selectedMonth, setSelectedMonth] = useState(initialMonth);
  const companyById = useMemo(
    () => new Map(companies.map((company) => [company.id, company])),
    [],
  );
  const eventsByDate = useMemo(() => {
    const grouped = new Map<string, typeof companyReportEvents>();
    companyReportEvents.forEach((event) => {
      grouped.set(event.publishedAt, [...(grouped.get(event.publishedAt) ?? []), event]);
    });
    return grouped;
  }, []);
  const monthEvents = companyReportEvents.filter(
    (event) => event.publishedAt.startsWith(selectedMonth),
  );
  const selectableMonths = useMemo(() => {
    const months = new Set(companyReportEvents.map((event) => event.publishedAt.slice(0, 7)));
    months.add(selectedMonth);
    return [...months].sort();
  }, [selectedMonth]);
  const [year, month] = selectedMonth.split('-').map(Number);

  return (
    <section className={styles.calendarSection} aria-label="财报日历">
      <header className={styles.calendarToolbar}>
        <div>
          <strong>{year} 年 {month} 月</strong>
          <span>{monthEvents.length} 项官方披露或确认日程</span>
        </div>
        <div className={styles.calendarActions}>
          <div className={styles.monthSelectWrap}>
            <select
              className={styles.monthSelect}
              aria-label="选择财报月份"
              value={selectedMonth}
              onPointerDown={event => { event.currentTarget.dataset.pointerFocus = 'true'; }}
              onKeyDown={event => { if (event.key !== 'Escape') delete event.currentTarget.dataset.pointerFocus; }}
              onBlur={event => { delete event.currentTarget.dataset.pointerFocus; }}
              onChange={(event) => setSelectedMonth(event.target.value)}
            >
              {selectableMonths.map((value) => {
                const [optionYear, optionMonth] = value.split('-').map(Number);
                const count = companyReportEvents.filter(
                  (event) => event.publishedAt.startsWith(value),
                ).length;
                return (
                  <option key={value} value={value}>
                    {optionYear} 年 {optionMonth} 月{count > 0 ? ` · ${count}` : ''}
                  </option>
                );
              })}
            </select>
          </div>
          <div className={styles.monthControls} role="group" aria-label="月份切换">
            <button
              type="button"
              className={styles.monthButton}
              aria-label="上个月"
              title="上个月"
              onClick={() => setSelectedMonth((current) => moveMonth(current, -1))}
            >
              ‹
            </button>
            <button
              type="button"
              className={`${styles.monthButton} ${selectedMonth === initialMonth ? styles.currentMonthActive : ''}`}
              aria-pressed={selectedMonth === initialMonth}
              onClick={() => setSelectedMonth(initialMonth)}
            >
              本月
            </button>
            <button
              type="button"
              aria-label="下个月"
              className={styles.monthButton}
              title="下个月"
              onClick={() => setSelectedMonth((current) => moveMonth(current, 1))}
            >
              ›
            </button>
          </div>
        </div>
      </header>

      <div className={styles.calendarGrid} role="grid" aria-label={`${year} 年 ${month} 月财报日历`}>
        {WEEKDAYS.map((weekday) => (
          <div key={weekday} className={styles.weekday} role="columnheader">{weekday}</div>
        ))}
        {calendarDates(selectedMonth).map((date, index) => {
          const events = date ? eventsByDate.get(date) ?? [] : [];
          return (
            <div
              key={date ?? `empty-${index}`}
              className={`${styles.dayCell} ${date === today ? styles.today : ''} ${!date ? styles.emptyDay : ''}`}
              role="gridcell"
              aria-label={date ? `${displayDate(date)}，${events.length} 项` : undefined}
            >
              {date && <span className={styles.dayNumber}>{Number(date.slice(-2))}</span>}
              <div className={styles.dayEvents}>
                {events.map((event) => {
                  const company = companyById.get(event.companyId);
                  const name = company?.name ?? event.companyId;
                  const shortTicker = company && name.length > 5 && /^[A-Z]{1,5}$/.test(company.ticker)
                    ? company.ticker : undefined;
                  return (
                    <a
                      key={`${event.companyId}-${event.period}-${event.status}`}
                      className={event.status === 'scheduled' ? styles.scheduledEvent : styles.reportedEvent}
                      href={event.sourceUrl}
                      target="_blank"
                      rel="noreferrer"
                      aria-label={name}
                      title={`${name} · ${event.period} · ${statusText(event)}`}
                    >
                      {shortTicker ? (
                        <>
                          <span className={styles.fullName}>{name}</span>
                          <span className={styles.ticker}>{shortTicker}</span>
                        </>
                      ) : name}
                    </a>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>

      <div className={styles.agenda}>
        <header>
          <strong>当月事项</strong>
          <span>日期均为正式披露或公告确认日期</span>
        </header>
        {monthEvents.length > 0 ? monthEvents.map((event) => {
          const company = companyById.get(event.companyId);
          return (
            <a
              key={`${event.companyId}-${event.period}-${event.status}`}
              className={styles.agendaItem}
              href={event.sourceUrl}
              target="_blank"
              rel="noreferrer"
            >
              <time dateTime={event.publishedAt}>{displayDate(event.publishedAt)}</time>
              <strong>{company?.name ?? event.companyId}</strong>
              <span>{event.period}</span>
              <em className={event.status === 'scheduled' ? styles.scheduledStatus : styles.reportedStatus}>
                {statusText(event)}
              </em>
              <small>{event.sourceLabel ?? '官方公告'}</small>
            </a>
          );
        }) : (
          <p className={styles.emptyAgenda}>本月暂无已录入的官方事项</p>
        )}
      </div>

      <p className={styles.calendarNote}>
        * 日历累计收录当年已核验的正式披露和官方确认日程，不使用第三方预测日期，也不代表全部公司披露清单。
      </p>
    </section>
  );
}
