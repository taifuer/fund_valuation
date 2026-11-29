import { mkdtemp, rename, rm, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import type { CompanyReportEvent } from '../../src/types';

export async function publishSecCalendar(path: string, year: number, previous: CompanyReportEvent[],
  events: CompanyReportEvent[], failures: string[], render: (entries: CompanyReportEvent[]) => string): Promise<void> {
  if (failures.length || !events.length) throw new Error('Incomplete SEC calendar; previous file unchanged.');
  const key = (event: CompanyReportEvent) => `${event.companyId}:${event.period}`;
  const found = new Set(events.map(key));
  const sameYear = (event: CompanyReportEvent) => event.publishedAt.startsWith(`${year}-`);
  if (previous.some(event => sameYear(event) && !found.has(key(event)))) {
    throw new Error('Previously verified filings are missing; previous file unchanged.');
  }
  const combined = [...previous.filter(event => !sameYear(event)), ...events].sort((a, b) =>
    a.publishedAt.localeCompare(b.publishedAt) || a.companyId.localeCompare(b.companyId) || a.period.localeCompare(b.period));
  const temp = await mkdtemp(join(dirname(path), '.sec-calendar-'));
  try {
    const staging = join(temp, 'calendar');
    await writeFile(staging, render(combined), 'utf8');
    await rename(staging, path);
  } finally {
    await rm(temp, { recursive: true, force: true });
  }
}
