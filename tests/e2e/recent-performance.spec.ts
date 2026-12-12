import { expect, test } from '@playwright/test';
import { chooseRecentRange, expectRecentRange } from './controls';
import { readFileSync } from 'node:fs';

const universe = JSON.parse(readFileSync(new URL('../../config/universe.json', import.meta.url), 'utf8')) as {
  funds: Array<{ code: string; name: string }>;
};

test.beforeEach(async ({ page }) => {
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url());
    const range = {
      key: '1m', label: '近1月', returnPercent: 123.45, startDate: '2026-08-15', endDate: '2026-09-15',
      startClose: 55249.85, endClose: 123456.78, maxDrawdownPercent: -12.34, winRatePercent: 65,
    };
    if (url.pathname === '/api/marketreturns') return route.fulfill({ json: Object.fromEntries(
      (url.searchParams.get('items') ?? '').split(',').map(key => {
        const [source, symbol] = key.split(':');
        return [key, { ...range, source, symbol, latest: { ...range, key: 'latest' }, ranges: { '1m': range } }];
      }),
    ) });
    if (url.pathname === '/api/fundnav') return route.fulfill({ json: Object.fromEntries(universe.funds.map(fund => [fund.code, {
      fundcode: fund.code, name: fund.name, jzrq: '2026-09-15', dwjz: '12.3456', gsz: '99', gszzl: '99',
    }])) });
    if (url.pathname === '/api/fundhistory') return route.fulfill({ json: Object.fromEntries(universe.funds.map(fund => [fund.code, [
      { FSRQ: '2026-09-15', DWJZ: '12.3456', JZZZL: '-12.34' },
    ]])) });
    if (url.pathname === '/api/fundreturns') return route.fulfill({ json: Object.fromEntries(universe.funds.map(fund => [fund.code, {
      code: fund.code, asOf: '2026-09-15', ranges: { '1m': { ...range, startNav: 10, endNav: 12.3456 } },
    }])) });
    if (url.pathname === '/api/meta') return route.fulfill({ json: { apiSchemaVersion: 1, dashboardSchemaVersion: 1, fundManagementMode: 'disabled' } });
    if (url.pathname === '/api/dashboard') return route.fulfill({ json: {
      schemaVersion: 1, generatedAt: Date.now(), quotes: {
        sh000001: { symbol: 'sh000001', name: '上证指数', price: 3000, changePercent: 1, time: '2026-09-15 15:00:00', fetchedAt: Date.now() },
      }, marketStates: {}, fxText: '', quotesText: '',
    } });
    return route.fulfill({ json: {} });
  });
});

test('SOX latest requests and displays spot quotes while historical ranges keep confirmed closes', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-09-21T23:17:00+08:00'));
  const requestedSymbols: string[] = [];
  await page.route('**/api/dashboard*', route => {
    requestedSymbols.push(...(new URL(route.request().url()).searchParams.get('symbols') ?? '').split(','));
    return route.fulfill({ json: {
      schemaVersion: 1, generatedAt: Date.now(), quotesText: '', fxText: '',
      quotes: { gb_sox: { symbol: 'gb_sox', name: '费城半导体', price: 12328.23, previousClose: 11921.69,
        change: 406.54, changePercent: 3.41, time: '2026-09-21 23:16:17', fetchedAt: Date.now() } },
      marketStates: { gb_sox: { symbol: 'gb_sox', market: 'us', state: 'live', source: 'calendar' } },
    } });
  });
  await page.route('**/api/marketreturns*', route => {
    const latest = { key: 'latest', label: '最新', returnPercent: 2.78, startDate: '2026-09-17',
      endDate: '2026-09-18', startClose: 11599.49, endClose: 11921.69 };
    return route.fulfill({ json: { 'yahoo-index:SOX': { source: 'yahoo-index', symbol: 'SOX', latest,
      freshness: { latestDate: '2026-09-18', expectedDate: '2026-09-18', stale: false },
      ranges: { '1m': { ...latest, key: '1m', label: '近1月', returnPercent: 1.56 } },
    } } });
  });
  await page.goto('/returns');
  const row = page.getByRole('row').filter({ has: page.getByRole('button', { name: '费城半导体走势', exact: true }) });
  await expect(row).toContainText('+3.41%');
  await expect(row).toContainText('12,328.23');
  await expect(row).toContainText('开盘中');
  await expect(row.getByLabel('实时行情')).toBeVisible();
  await expect(row).toContainText('2026-09-21');
  expect(requestedSymbols).toContain('gb_sox');
  expect(requestedSymbols).not.toContain('gb_rut');
  expect(requestedSymbols).not.toContain('gb_oex');
  await chooseRecentRange(page, '1m', '近1月');
  await expect(row).toContainText('+1.56%');
  await expect(row).toContainText('11,921.69');
  await expect(row).toContainText('收盘价');
  await expect(row.getByLabel('实时行情')).toHaveCount(0);
  await expect(row).toContainText('2026-09-18');
});

test('mobile recent header stays aligned while panning and sorting below the returning menu', async ({ page, isMobile }) => {
  test.skip(!isMobile, 'Mobile sticky header');
  await page.setViewportSize({ width: 375, height: 700 });
  await page.goto('/returns?category=etf&range=1m');
  const table = page.getByRole('table', { name: '近期表现' });
  const region = page.getByRole('region', { name: '近期表现表格' });
  const header = table.locator('thead');
  await expect(table.locator('tbody')).toHaveAttribute('aria-busy', 'false');
  const top = () => header.evaluate(e => Math.round(e.getBoundingClientRect().top));
  await page.evaluate(() => scrollTo(0, 580));
  await expect.poll(top).toBe(0);
  await region.evaluate(el => { el.scrollLeft = 150; });
  await page.evaluate(() => scrollTo(0, 490));
  await expect.poll(top).toBe(48);
  for (const index of [1, 2, 5]) {
    const left = await header.locator('th').nth(index - 1).evaluate(e => e.getBoundingClientRect().x);
    expect(await table.locator('tbody tr').first().locator('td').nth(index - 1)
      .evaluate(e => e.getBoundingClientRect().x)).toBeCloseTo(left, 0);
  }
  const risk = table.getByRole('columnheader', { name: /回撤/ }).first();
  await risk.getByRole('button').click();
  await expect(risk).toHaveAttribute('aria-sort', 'descending');
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('live badges fit names and codes without widening recent table columns', async ({ page, isMobile }, testInfo) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  const now = new Date('2026-10-13T10:02:00+08:00');
  await page.clock.setFixedTime(now);
  await page.route('**/api/dashboard*', route => route.fulfill({ json: {
    schemaVersion: 1, generatedAt: now.getTime(), quotesText: '', fxText: '',
    quotes: Object.fromEntries(['sh000001', 'sz159558'].map(symbol => [symbol, {
      symbol, price: 101, previousClose: 100, change: 1, changePercent: 1,
      time: '2026-10-13 10:01:00', fetchedAt: now.getTime(), dateReliable: true,
    }])),
    marketStates: Object.fromEntries(['sh000001', 'sz159558'].map(symbol => [symbol, {
      symbol, market: 'cn', state: 'live', source: 'calendar',
    }])),
  } }));
  for (const category of ['index', 'etf']) {
    await page.goto(`/returns?category=${category}`);
    const row = page.getByRole('row').filter({ has: page.getByRole('button', {
      name: category === 'index' ? '上证指数走势' : '半导体设备ETF走势', exact: true,
    }) });
    const badge = row.getByLabel('实时行情');
    await expect(badge).toBeVisible();
    await expect(row).toContainText('开盘中');
    await expect(badge).toHaveCSS('animation-name', 'none');
    for (const width of isMobile ? [320, 360, 390, 430, 720] : [1280, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      const geometry = await row.evaluate(element => {
        const cell = element.querySelectorAll('td')[1];
        const name = cell.querySelector('strong')!.getBoundingClientRect();
        const badge = cell.querySelector('[aria-label="实时行情"]')!.getBoundingClientRect();
        const symbol = cell.querySelector('[class*="_symbol_"]')!.getBoundingClientRect();
        const table = element.closest('table')!;
        const cells = [...table.querySelectorAll('th, td')];
        return { name: name.toJSON(), badge: badge.toJSON(), symbol: symbol.toJSON(),
          cell: cell.getBoundingClientRect().toJSON(),
          overflow: document.documentElement.scrollWidth - innerWidth,
          clipped: cells.filter(item => item.scrollWidth > item.clientWidth + 1).map(item => item.textContent),
          fourthRight: element.querySelectorAll('td')[3].getBoundingClientRect().right,
          scrollerRight: table.parentElement!.getBoundingClientRect().right,
        };
      });
      expect(geometry.overflow).toBeLessThanOrEqual(1);
      expect(geometry.clipped).toEqual([]);
      expect(geometry.badge.left).toBeGreaterThanOrEqual(geometry.cell.left);
      expect(geometry.badge.right).toBeLessThanOrEqual(geometry.cell.right);
      expect(geometry.badge.bottom).toBeLessThanOrEqual(geometry.cell.bottom);
      if (isMobile) {
        expect(geometry.badge.top).toBeGreaterThanOrEqual(geometry.name.bottom);
        expect(geometry.badge.left >= geometry.symbol.right || geometry.badge.top >= geometry.symbol.bottom).toBe(true);
        expect(geometry.fourthRight).toBeLessThanOrEqual(geometry.scrollerRight + 1);
      } else {
        expect(geometry.badge.left).toBeGreaterThan(geometry.name.right);
        expect(Math.abs(geometry.badge.top - geometry.name.top)).toBeLessThan(5);
      }
      if ([390, 1440].includes(width)) {
        await row.scrollIntoViewIfNeeded();
        await page.screenshot({ path: testInfo.outputPath(`recent-live-${category}-${width}.png`) });
      }
    }
    await chooseRecentRange(page, '1m', '近1月');
    await expect(badge).toHaveCount(0);
    await expect(row).toContainText('收盘价');
  }
  expect(errors).toEqual([]);
});

test('populated recent tables fit four mobile columns and keep the rest scrollable', async ({ page }, testInfo) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  const widths = testInfo.project.name === 'mobile-chromium' ? [320, 360, 375, 390, 430] : [1280];
  for (const width of widths) {
    await page.setViewportSize({ width, height: 900 });
    for (const category of ['asset', 'fund']) {
      await page.goto(`/returns?category=${category}&range=1m`);
      const table = page.getByRole('table', { name: '近期表现' });
      await expect(table.locator('tbody tr').first()).toContainText('+123.45%');
      await expect(table.locator('tbody tr').first()).toContainText(category === 'asset' ? '123,456.78' : '12.35');
      const geometry = await table.evaluate(element => {
        const scroller = element.parentElement!;
        const ths = [...element.querySelectorAll('thead th')];
        return {
          overflow: document.documentElement.scrollWidth - innerWidth,
          overflowingCells: [...element.querySelectorAll('th, td')].filter(cell => cell.scrollWidth > cell.clientWidth + 1).map(cell => cell.textContent),
          fourthRight: ths[3].getBoundingClientRect().right,
          lastRight: ths.at(-1)!.getBoundingClientRect().right,
          fifthLeft: ths[4].getBoundingClientRect().left,
          scrollerRight: scroller.getBoundingClientRect().right,
          nameLeft: ths[1].getBoundingClientRect().left,
        };
      });
      expect(geometry.overflow).toBeLessThanOrEqual(1);
      expect(geometry.overflowingCells).toEqual([]);
      if (width > 720) expect(geometry.lastRight).toBeLessThanOrEqual(geometry.scrollerRight + 1);
      await page.screenshot({ path: testInfo.outputPath(`recent-${category}-${width}.png`), fullPage: true });
      if (width <= 720) {
        expect(geometry.fourthRight).toBeLessThanOrEqual(geometry.scrollerRight + 1);
        expect(geometry.fifthLeft).toBeGreaterThanOrEqual(geometry.scrollerRight - 1);
        const scroller = page.getByRole('region', { name: '近期表现表格' });
        await scroller.evaluate(element => { element.scrollLeft = element.scrollWidth; });
        expect(await scroller.evaluate(element => element.scrollLeft)).toBeGreaterThan(0);
        const finalCell = await table.getByRole('columnheader', { name: '截至', exact: true }).boundingBox();
        expect(finalCell!.x + finalCell!.width).toBeLessThanOrEqual(geometry.scrollerRight + 1);
        const stickyName = await table.getByRole('columnheader', { name: '名称', exact: true }).boundingBox();
        expect(stickyName!.x).toBeCloseTo(geometry.nameLeft, 0);
        await page.screenshot({ path: testInfo.outputPath(`recent-${category}-${width}-scrolled.png`), fullPage: true });
      }
    }
  }
  expect(errors).toEqual([]);
});

test('switching recent ranges shares history data and never loads fund estimates', async ({ page }) => {
  const apiRequests: string[] = [];
  page.on('request', request => {
    if (request.url().includes('/api/')) apiRequests.push(new URL(request.url()).pathname);
  });
  await page.goto('/returns?category=asset&range=1m');
  const table = page.getByRole('table', { name: '近期表现' });
  await expect(table).toContainText('123,456.78');
  await expect(table.getByRole('columnheader')).toHaveCount(10);
  await table.getByRole('button', { name: '胜率', exact: true }).click();
  await chooseRecentRange(page, 'today', '最新');
  await expect(table.getByRole('columnheader')).toHaveCount(7);
  await expect(table.getByRole('columnheader', { name: '涨跌幅 ↓' })).toHaveAttribute('aria-sort', 'descending');
  await chooseRecentRange(page, '1m', '近1月');
  await expect(table.getByRole('columnheader')).toHaveCount(10);
  expect(apiRequests.filter(path => path === '/api/marketreturns')).toHaveLength(1);
  expect(apiRequests.some(path => /^\/api\/fund/.test(path))).toBe(false);
});

test('archive-only indices never appear or request summaries in recent categories', async ({ page }) => {
  const items: string[] = [];
  page.on('request', request => {
    const url = new URL(request.url());
    if (url.pathname === '/api/marketreturns') items.push(...(url.searchParams.get('items') ?? '').split(','));
  });
  for (const category of ['index', 'all']) {
    await page.goto(`/returns?category=${category}&range=1m`);
    await expect(page.getByRole('table', { name: '近期表现' })).toContainText('+123.45%');
    await expect(page.getByRole('button', { name: '罗素2000走势', exact: true })).toHaveCount(0);
    await expect(page.getByRole('button', { name: '标普100走势', exact: true })).toHaveCount(0);
    await expect(page.getByRole('button', { name: '费城半导体走势', exact: true })).toHaveCount(1);
  }
  expect(items).toContain('yahoo-index:SOX');
  expect(items).not.toContain('yahoo-index:RUT');
  expect(items).not.toContain('yahoo-index:OEX');
});

test('stale histories keep status and dates with one footnote instead of row markers', async ({ page, isMobile }, testInfo) => {
  const errors: string[] = [];
  const historyRequests: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => {
    if (request.url().includes('/api/markethistory')) historyRequests.push(request.url());
  });
  await page.route('**/api/marketreturns*', async route => {
    const items = new URL(route.request().url()).searchParams.get('items')!.split(',');
    const range = { key: '1m', label: '近1月', returnPercent: 123.45,
      startDate: '2026-08-15', endDate: '2026-09-15', startClose: 100, endClose: 223.45,
      maxDrawdownPercent: -12.34, winRatePercent: 65 };
    await route.fulfill({ json: Object.fromEntries(items.map(key => {
      const [source, symbol] = key.split(':');
      const stale = ['.NDX', '.INX'].includes(symbol);
      const endDate = stale ? '2026-09-15' : '2026-09-18';
      return [key, { ...range, source, symbol, endDate,
        freshness: { latestDate: endDate, expectedDate: '2026-09-18', stale },
        latest: { ...range, endDate, key: 'latest' }, ranges: { '1m': { ...range, endDate } },
      }];
    })) });
  });
  for (const width of isMobile ? [320, 390] : [1280]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/returns?range=1m');
    const table = page.getByRole('table', { name: '近期表现' });
    for (const name of ['纳指100', '标普500']) {
      const row = table.getByRole('row').filter({ has: page.getByRole('button', { name: `${name}走势`, exact: true }) });
      await expect(row.getByRole('cell').first()).toHaveText('--');
      await expect(row).toContainText('+123.45%');
      await expect(row).toContainText('2026-09-15');
      await expect(row).toContainText('待更新');
      const titleGeometry = await row.evaluate(element => {
        const title = element.querySelector('strong')!;
        const name = title.closest('button')!;
        const symbol = name.parentElement!.nextElementSibling!;
        return {
          symbolTop: symbol.getBoundingClientRect().top,
          titleBottom: title.getBoundingClientRect().bottom,
          titleHeight: title.clientHeight,
          fullTitleHeight: title.scrollHeight,
        };
      });
      expect(titleGeometry.symbolTop).toBeGreaterThanOrEqual(titleGeometry.titleBottom);
      expect(titleGeometry.fullTitleHeight).toBeLessThanOrEqual(titleGeometry.titleHeight);
      await expect(row.getByRole('button')).toHaveCount(1);
    }
    await expect(table).not.toContainText('*');
    const note = page.getByRole('note');
    await expect(note).toHaveCount(1);
    await expect(note).toContainText('待更新数据保留实际数值和日期，不参与排名');
    expect(await note.evaluate(element => element.closest('table') === null)).toBe(true);
    await expect(page.getByRole('dialog')).toHaveCount(0);
    expect(historyRequests).toEqual([]);
    const geometry = await note.evaluate(element => ({
      noteLeft: element.getBoundingClientRect().left,
      noteRight: element.getBoundingClientRect().right,
      viewport: innerWidth,
      overflow: document.documentElement.scrollWidth - innerWidth,
    }));
    expect(geometry.noteLeft).toBeGreaterThanOrEqual(0);
    expect(geometry.noteRight).toBeLessThanOrEqual(geometry.viewport);
    expect(geometry.overflow).toBeLessThanOrEqual(1);
    await page.screenshot({ path: testInfo.outputPath(`pending-history-${width}.png`), fullPage: true });
    await table.getByRole('button', { name: '涨跌幅 ↓' }).click();
    await expect(table.locator('tbody tr').first()).not.toContainText('待更新');
  }
  expect(errors).toEqual([]);
});

test('slow recent loading stays in the content area without requesting global FX', async ({ page }) => {
  let release = () => {};
  const gate = new Promise<void>(resolve => { release = resolve; });
  const dashboardRequests: string[] = [];
  page.on('request', request => {
    if (request.url().includes('/api/dashboard')) dashboardRequests.push(request.url());
  });
  await page.route('**/api/marketreturns*', async route => { await gate; await route.fallback(); });
  try {
    await page.goto('/returns?category=index&range=1m');
    await expect(page.getByRole('heading', { name: '资产走势' })).toBeVisible();
    await expect(page.getByRole('status').filter({ hasText: '近期表现加载中...' })).toBeVisible();
    await expect(page.getByText('按各市场交易日统计，历史指标截至最近可用数据。')).toBeVisible();
    await expect(page.locator('header [role="status"]')).toHaveCount(0);
    await expect(page.getByRole('table').locator('tbody')).toHaveAttribute('aria-busy', 'true');
    await expect(page.locator('[class*="_fxRow_"], [class*="_datetime_"]')).toHaveCount(0);
    release();
    await expect(page.getByRole('table', { name: '近期表现' })).toContainText('+123.45%');
    await expect(page.getByRole('status').filter({ hasText: '近期表现加载中...' })).toHaveCount(0);
    expect(dashboardRequests.every(url => new URL(url).searchParams.get('currencies') === '')).toBe(true);
  } finally { release(); }
});

test('recent subcategories share a row with the right-aligned mobile range', async ({ page, isMobile }, testInfo) => {
  await page.goto('/returns?range=5y&category=etf');
  for (const width of isMobile ? [320, 390, 720] : [1280]) {
    await page.setViewportSize({ width, height: 900 });
    for (const [label, subLabel] of [['ETF', 'ETF类型筛选'], ['基金', '基金类型筛选'], ['指数', ''], ['资产', ''], ['市场', '']]) {
      await page.getByLabel('分类筛选', { exact: true }).getByRole('button', { name: label, exact: true }).click();
      await expectRecentRange(page, '5y', '近5年');
      const geometry = await page.evaluate(subLabel => {
        const category = document.querySelector('[aria-label="分类筛选"]')!;
        const toolbar = category.closest('section')!.getBoundingClientRect();
        const primary = category.firstElementChild!.getBoundingClientRect();
        const subElement = subLabel ? document.querySelector(`[aria-label="${subLabel}"]`)!.firstElementChild! : null;
        const sub = subElement?.getBoundingClientRect();
        const selectElement = document.querySelector('[aria-label="近期时间区间"]')!;
        const select = selectElement.getBoundingClientRect();
        const style = (element: Element) => {
          const css = getComputedStyle(element);
          return { fontSize: css.fontSize, fontWeight: css.fontWeight };
        };
        const range = document.querySelector('[aria-label="表现区间"]')!.getBoundingClientRect();
        return { toolbarRight: toolbar.right, primary: primary.toJSON(), sub: sub?.toJSON(),
          subRadius: subElement && getComputedStyle(subElement).borderRadius,
          selectRadius: getComputedStyle(selectElement).borderRadius,
          subText: subElement && style(subElement.querySelector('button')!), selectText: style(selectElement),
          select: select.toJSON(), range: range.toJSON(), overflow: document.documentElement.scrollWidth - innerWidth };
      }, subLabel);
      expect(geometry.overflow).toBeLessThanOrEqual(1);
      if (isMobile) {
        if (geometry.sub) expect(geometry.select.top).toBeGreaterThanOrEqual(geometry.primary.bottom + 8);
        else {
          expect(geometry.select.top).toBeCloseTo(geometry.primary.top, 0);
          expect(geometry.select.left - geometry.primary.right).toBeGreaterThanOrEqual(8);
        }
        expect(geometry.select.right).toBeCloseTo(geometry.toolbarRight, 0);
        if (geometry.sub) {
          expect(geometry.sub.top).toBeGreaterThanOrEqual(geometry.primary.bottom + 8);
          expect(geometry.sub.top).toBeCloseTo(geometry.select.top, 0);
          expect(geometry.sub.height).toBeCloseTo(geometry.select.height, 0);
          expect(geometry.subRadius).toBe(geometry.selectRadius);
          expect(geometry.subText).toEqual(geometry.selectText);
          expect(geometry.sub.left).toBeCloseTo(geometry.primary.left, 0);
          expect(geometry.select.left - geometry.sub.right).toBeGreaterThanOrEqual(8);
        }
        if (width === 390 && subLabel) await page.screenshot({ path: testInfo.outputPath(`filters-${subLabel}.png`) });
      } else {
        expect(geometry.range.top).toBeCloseTo(geometry.primary.top, 0);
        if (geometry.sub) expect(geometry.sub.top).toBeGreaterThan(geometry.range.bottom);
      }
    }
  }
});

test('lazy company and history styles cannot change the heading gap after navigation', async ({ page, isMobile }) => {
  await page.setViewportSize({ width: isMobile ? 390 : 1280, height: 900 });
  await page.goto('/returns');
  async function geometry(label: string) {
    await expect(page.getByLabel(label, { exact: true })).toBeVisible();
    return page.evaluate(label => {
      const nav = document.querySelector('[aria-label="走势分析视图"]')!;
      const header = nav.closest('header')!;
      const filter = document.querySelector(`[aria-label="${label}"]`)!;
      return {
        gap: filter.getBoundingClientRect().top - header.getBoundingClientRect().bottom,
        padding: getComputedStyle(header.parentElement!).paddingBottom,
        navWidth: nav.getBoundingClientRect().width,
        navHeight: nav.getBoundingClientRect().height,
        border: getComputedStyle(nav).borderBottomWidth,
      };
    }, label);
  }
  const initial = await geometry('分类筛选');
  await expect(page.getByRole('searchbox')).toHaveCount(0);
  expect(initial.padding).toBe('0px');
  expect(initial.border).toBe('0px');
  for (const target of ['公司', '关于']) {
    await page.getByRole('navigation', { name: '页面切换' }).getByRole('link', { name: target, exact: true }).click();
    await expect(page.getByRole('heading', { name: target === '公司' ? '公司经营趋势' : '关于本站' })).toBeVisible();
    if (target === '公司') await expect(page.getByRole('searchbox', { name: '搜索公司' })).toBeVisible();
    await page.getByRole('navigation', { name: '页面切换' }).getByRole('link', { name: '走势', exact: true }).click();
    expect(await geometry('分类筛选')).toEqual(initial);
  }
  await page.getByRole('navigation', { name: '走势分析视图' }).getByRole('button', { name: '长期', exact: true }).click();
  const historical = await geometry('历史资产类别');
  await expect(page.getByRole('searchbox')).toHaveCount(0);
  expect(historical.padding).toBe('0px');
  expect(historical.border).toBe('0px');
  await page.getByRole('navigation', { name: '走势分析视图' }).getByRole('button', { name: '近期', exact: true }).click();
  expect(await geometry('分类筛选')).toEqual(initial);
  await page.reload();
  expect(await geometry('分类筛选')).toEqual(initial);
});

test('enlarged mobile filter text wraps the range without squeezing or clipping labels', async ({ page, isMobile }) => {
  test.skip(!isMobile, 'Mobile filter wrapping');
  await page.setViewportSize({ width: 320, height: 900 });
  await page.goto('/returns?range=5y&category=etf');
  await page.getByRole('combobox', { name: '近期时间区间' }).waitFor();
  await page.addStyleTag({ content: '[aria-label="ETF类型筛选"] button { font-size: 18px; }' });
  const geometry = await page.evaluate(() => {
    const sub = document.querySelector('[aria-label="ETF类型筛选"]')!;
    const select = document.querySelector('[aria-label="近期时间区间"]')!.getBoundingClientRect();
    return { bottom: sub.getBoundingClientRect().bottom, top: select.top, right: select.right,
      toolbarRight: sub.parentElement!.getBoundingClientRect().right,
      clipped: [...sub.querySelectorAll('button')].some(button => button.scrollWidth > button.clientWidth + 1),
      overflow: document.documentElement.scrollWidth - innerWidth };
  });
  expect(geometry.top).toBeGreaterThanOrEqual(geometry.bottom + 8);
  expect(geometry.right).toBeCloseTo(geometry.toolbarRight, 0);
  expect(geometry.clipped).toBe(false);
  expect(geometry.overflow).toBeLessThanOrEqual(1);
});

test('five-year controls persist and the selected header shares the long-term style', async ({ page, isMobile }) => {
  await page.goto('/returns?range=5y');
  await expectRecentRange(page, '5y', '近5年');
  await chooseRecentRange(page, '1m', '近1月');
  await expect(page.getByRole('table', { name: '近期表现' })).toContainText('+123.45%');
  const sort = page.getByRole('button', { name: '涨跌幅 ↓', exact: true });
  await expect(sort).toHaveCSS('background-color', 'rgb(241, 245, 249)');
  await expect(sort).toHaveCSS('border-color', 'rgb(226, 232, 240)');
  await chooseRecentRange(page, '5y', '近5年');
  await page.reload();
  await expectRecentRange(page, '5y', '近5年');
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
  if (isMobile) {
    await expect(page.getByLabel('表现区间').getByRole('button', { name: '近5年', exact: true })).toHaveCount(0);
    const select = page.getByRole('combobox', { name: '近期时间区间' });
    await expect(select).toHaveCSS('font-size', '12px');
    await expect(select).toHaveCSS('height', '40px');
    await select.tap();
    await expect(select).toHaveCSS('outline-style', 'none');
    await page.keyboard.press('Escape');
  }
  await page.getByRole('navigation', { name: '走势分析视图' }).getByRole('button', { name: '长期' }).click();
  await expect(page).toHaveURL(/\/history$/);
});

test('recent rows open lazy charts and preserve sorting, focus and scrolling', async ({ page }, testInfo) => {
  const requests: string[] = [];
  const errors: string[] = [];
  page.on('request', request => { if (request.url().includes('/api/')) requests.push(request.url()); });
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/api/markethistory?**', route => route.fulfill({ json: [
    { date: '2025-12-31', close: 51000 }, { date: '2026-08-14', close: 55249.85 },
    { date: '2026-08-15', close: 55249.85 }, { date: '2026-08-31', close: 54000 },
    { date: '2026-09-10', close: 65000 }, { date: '2026-09-15', close: 123456.78 },
    { date: '2026-09-16', close: 999999 },
  ] }));
  await page.goto('/returns?category=etf&range=1m&sort=drawdown');
  const row = page.getByRole('table').locator('tbody tr').first();
  await expect(row).toContainText('+123.45%');
  expect(requests.some(url => url.includes('/api/markethistory?'))).toBe(false);
  const url = page.url();
  const button = row.getByRole('button');
  const name = await button.getAttribute('aria-label');
  await row.locator('td').nth(2).click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('img')).toBeVisible();
  await expect(dialog.getByRole('button', { name: '1月', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(dialog).toContainText('2026-08-15 至 2026-09-15');
  await expect(dialog).not.toContainText('999,999');
  expect(await dialog.getByRole('img').locator('path').first().getAttribute('d')).toMatch(/^M.+L/);
  expect(await dialog.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true);
  await expect(dialog.getByRole('button', { name: '关闭' })).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(dialog.getByRole('img')).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(dialog.getByRole('button', { name: '关闭' })).toBeFocused();
  await page.screenshot({ path: testInfo.outputPath('recent-history-dialog.png'), fullPage: true });
  const bodyY = await page.evaluate(() => scrollY);
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  await expect(button).toBeFocused();
  expect(page.url()).toBe(url);
  expect(await page.evaluate(() => scrollY)).toBe(bodyY);
  await expect(page.getByRole('columnheader', { name: '回撤 ↓' })).toHaveAttribute('aria-sort', 'descending');

  const scroller = page.getByRole('region', { name: '近期表现表格' });
  await scroller.evaluate(element => { element.scrollLeft = element.scrollWidth; });
  const scrollLeft = await scroller.evaluate(element => element.scrollLeft);
  await button.focus();
  await button.press('Enter');
  await expect(dialog.getByRole('img')).toBeVisible();
  await dialog.getByRole('button', { name: '关闭' }).click();
  expect(await scroller.evaluate(element => element.scrollLeft)).toBe(scrollLeft);
  expect(requests.filter(url => url.includes('/api/markethistory?'))).toHaveLength(1);
  await expect(button).toHaveAttribute('aria-label', name!);
  expect(requests.some(url => /\/api\/fund/.test(url))).toBe(false);
  expect(errors).toEqual([]);
});

test('latest defaults to one month and fund charts request only the selected official NAV series', async ({ page }, testInfo) => {
  const requests: URL[] = [];
  page.on('request', request => { if (request.url().includes('/api/')) requests.push(new URL(request.url())); });
  await page.route('**/api/fundhistory?**', route => {
    const code = new URL(route.request().url()).searchParams.get('codes')!;
    return route.fulfill({ json: { [code]: [
      { FSRQ: '2026-09-15', DWJZ: '12.3456', JZZZL: '1' },
      { FSRQ: '2026-09-14', DWJZ: '12.2234', JZZZL: '1' },
      { FSRQ: '2026-08-15', DWJZ: '10', JZZZL: '1' },
    ] } });
  });
  await page.goto('/returns?category=fund&strategy=index');
  const button = page.getByRole('button', { name: '广发纳指100ETF联接A走势' });
  await expect(button).toBeVisible();
  const before = requests.filter(url => url.pathname === '/api/fundhistory').length;
  await button.click();
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByRole('img')).toBeVisible();
  await expect(dialog).toContainText('官方单位净值');
  await expect(dialog.getByRole('button', { name: '1月', exact: true })).toHaveAttribute('aria-pressed', 'true');
  const history = requests.filter(url => url.pathname === '/api/fundhistory').slice(before);
  expect(history).toHaveLength(1);
  expect(history[0].searchParams.get('codes')).toBe('270042');
  expect(history[0].searchParams.get('performance')).toBe('1');
  expect(requests.some(url => ['/api/fundestimates', '/api/fundholdings', '/api/fundpurchase'].includes(url.pathname))).toBe(false);
  await page.screenshot({ path: testInfo.outputPath('recent-fund-history-dialog.png'), fullPage: true });
  await page.keyboard.press('Escape');
  await expect(button).toBeFocused();
});

test('a mobile horizontal swipe never opens a history dialog', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== 'mobile-chromium', 'Native touch gesture');
  await page.goto('/returns?category=asset&range=1m');
  const scroller = page.getByRole('region', { name: '近期表现表格' });
  const row = scroller.locator('tbody tr').first();
  await expect(row).toContainText('+123.45%');
  const box = (await row.locator('td').nth(3).boundingBox())!;
  const x = box.x + box.width - 10;
  const y = box.y + box.height / 2;
  const session = await page.context().newCDPSession(page);
  await session.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] });
  for (let step = 1; step <= 6; step++) {
    await session.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: x - step * 20, y }] });
  }
  await session.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  await expect.poll(() => scroller.evaluate(element => element.scrollLeft)).toBeGreaterThan(0);
  await expect(page.getByRole('dialog')).toHaveCount(0);
  // Chrome consumes a touch that stops kinetic scrolling instead of sending a click.
  await scroller.evaluate(element => new Promise<void>(resolve => {
    let previous = element.scrollLeft;
    let stableFrames = 0;
    const settle = () => {
      stableFrames = element.scrollLeft === previous ? stableFrames + 1 : 0;
      previous = element.scrollLeft;
      if (stableFrames >= 12) resolve();
      else requestAnimationFrame(settle);
    };
    requestAnimationFrame(settle);
  }));
  await row.getByRole('button').tap();
  await expect(page.getByRole('dialog')).toBeVisible();
});
