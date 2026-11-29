// @vitest-environment node
import { mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { expect, it } from 'vitest';
import { publishSecCalendar } from '../../scripts/lib/sec-calendar-output';
import type { CompanyReportEvent } from '../../src/types';

it('publishes complete SEC calendars atomically and retains other years', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'fund-calendar-test-'));
  try {
    const file = join(dir, 'calendar');
    await writeFile(file, 'original');
    const event = (companyId: string, publishedAt: string) => ({companyId, publishedAt, period: 'FY2026 Q1',
      status: 'reported', sourceLabel: 'SEC', sourceUrl: 'https://www.sec.gov/'} as CompanyReportEvent);
    const old = [event('a', '2025-04-01'), event('b', '2026-04-01')];
    for (const [rows, failures] of [[old.slice(1), ['timeout']], [[], []], [[event('c', '2026-04-01')], []]] as const) {
      await expect(publishSecCalendar(file, 2026, old, [...rows], [...failures], JSON.stringify)).rejects.toThrow();
      expect(await readFile(file, 'utf8')).toBe('original');
    }
    await publishSecCalendar(file, 2026, old, old.slice(1), [], JSON.stringify);
    expect(JSON.parse(await readFile(file, 'utf8'))).toEqual(old);
    expect(await readdir(dir)).toEqual(['calendar']);
  } finally { await rm(dir, {recursive: true, force: true}); }
});
