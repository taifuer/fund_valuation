import assert from 'node:assert/strict';
import { mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import ts from 'typescript';

const outDir = await mkdtemp(join(tmpdir(), 'fund-valuation-frontend-tests-'));
process.once('exit', () => rmSync(outDir, { recursive: true, force: true }));

async function compileTsModule(relativePath, name, replacements = {}) {
  const sourcePath = new URL(relativePath, import.meta.url);
  const source = await readFile(sourcePath, 'utf8');
  const compiled = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.ES2022,
      target: ts.ScriptTarget.ES2022,
      strict: true,
    },
  });
  let outputText = compiled.outputText;
  for (const [from, to] of Object.entries(replacements)) {
    outputText = outputText.replaceAll(from, to);
  }
  const outFile = join(outDir, `${name}.${Date.now()}.mjs`);
  await writeFile(outFile, outputText, 'utf8');
  return pathToFileURL(outFile).href;
}

async function importTsModule(...args) { return import(await compileTsModule(...args)); }

const { futuresPriceComparable, shouldUseFuturesQuote } = await importTsModule(
  '../src/components/IndexCards.logic.ts',
  'IndexCards.logic',
);
const { globalFutureReferencePrice } = await importTsModule('../src/quoteMath.ts', 'quoteMath');
const quoteMathPath = join(outDir, `quoteMath-dep.${Date.now()}.mjs`);
const quoteMathSource = await readFile(new URL('../src/quoteMath.ts', import.meta.url), 'utf8');
const quoteMathCompiled = ts.transpileModule(quoteMathSource, {
  compilerOptions: {
    module: ts.ModuleKind.ES2022,
    target: ts.ScriptTarget.ES2022,
    strict: true,
  },
});
await writeFile(quoteMathPath, quoteMathCompiled.outputText, 'utf8');
const quoteCapabilitiesPath = join(outDir, `quoteCapabilities-dep.${Date.now()}.mjs`);
const quoteCapabilitiesSource = await readFile(new URL('../src/quoteCapabilities.ts', import.meta.url), 'utf8');
const quoteCapabilitiesCompiled = ts.transpileModule(quoteCapabilitiesSource, {
  compilerOptions: {
    module: ts.ModuleKind.ES2022,
    target: ts.ScriptTarget.ES2022,
    strict: true,
  },
});
await writeFile(quoteCapabilitiesPath, quoteCapabilitiesCompiled.outputText, 'utf8');
const fundManagementAuthPath = join(outDir, `fundManagementAuth-dep.${Date.now()}.mjs`);
const fundManagementAuthSource = await readFile(new URL('../src/fundManagementAuth.ts', import.meta.url), 'utf8');
const fundManagementAuthCompiled = ts.transpileModule(fundManagementAuthSource, {
  compilerOptions: {
    module: ts.ModuleKind.ES2022,
    target: ts.ScriptTarget.ES2022,
    strict: true,
  },
});
await writeFile(fundManagementAuthPath, fundManagementAuthCompiled.outputText, 'utf8');
const httpPath = join(outDir, `http-dep.${Date.now()}.mjs`);
const httpSource = await readFile(new URL('../src/http.ts', import.meta.url), 'utf8');
await writeFile(httpPath, ts.transpileModule(httpSource, {
  compilerOptions: { module: ts.ModuleKind.ES2022, target: ts.ScriptTarget.ES2022 },
}).outputText, 'utf8');
const universePath = join(outDir, 'universe.mjs');
await writeFile(universePath, `export default ${await readFile(new URL('../config/universe.json', import.meta.url), 'utf8')};`);
const constantsUrl = await compileTsModule('../src/constants.ts', 'constants', {
  "from '../config/universe.json';": `from '${pathToFileURL(universePath).href}';`,
});
const { parseSinaVar } = await importTsModule('../src/api.ts', 'api', {
  "from './constants';": `from '${constantsUrl}';`,
  "from './http';": `from '${pathToFileURL(httpPath).href}';`,
  "from './quoteMath';": `from '${pathToFileURL(quoteMathPath).href}';`,
  "from './quoteCapabilities';": `from '${pathToFileURL(quoteCapabilitiesPath).href}';`,
  "from './fundManagementAuth';": `from '${pathToFileURL(fundManagementAuthPath).href}';`,
});
const holidaysPath = join(outDir, `holidays-dep.${Date.now()}.mjs`);
const holidaysJson = await readFile(new URL('../config/holidays.json', import.meta.url), 'utf8');
await writeFile(holidaysPath, `export default ${holidaysJson};`, 'utf8');
const {
  POLL_INTERVAL_CLOSED_MS,
  POLL_INTERVAL_FUTURES_MS,
  POLL_INTERVAL_LIVE_MS,
  pickPollInterval,
  getMarketState,
  quoteIsAfterNavClose,
} = await importTsModule('../src/marketHours.ts', 'marketHours', {
  "from '../config/holidays.json';": `from '${pathToFileURL(holidaysPath).href}';`,
});
const {
  expandedFundCodeFromPathname,
  fundExpansionPath,
  pageFromPathname,
} = await importTsModule('../src/routing.ts', 'routing');
const { startAdaptivePolling } = await importTsModule('../src/polling.ts', 'polling');
const now = Date.parse('2026-06-25T19:00:00+08:00');

assert.equal(POLL_INTERVAL_CLOSED_MS, 15 * 60_000);
assert.equal(POLL_INTERVAL_FUTURES_MS, 2 * 60_000);
assert.equal(getMarketState('b_TWSE', new Date('2026-12-25T10:00:00+08:00')), 'holiday');
assert.equal(getMarketState('hkHSI', new Date('2027-02-05T13:00:00+08:00')), 'closed');
assert.equal(quoteIsAfterNavClose('gb_aapl', '2026-12-25 02:00:00', '2026-12-24'), false);
assert.equal(quoteIsAfterNavClose('gb_aapl', '2026-12-25 02:01:00', '2026-12-24'), true);
assert.equal(quoteIsAfterNavClose('hk00700', '2026-12-31 12:11:00', '2026-12-31'), true);
assert.equal(getMarketState('b_TWSE', new Date('2027-02-03T10:00:00+08:00')), 'holiday');
assert.equal(getMarketState('b_KOSPI', new Date('2027-01-01T10:00:00+08:00')), 'holiday');
assert.equal(getMarketState('sh000001', new Date('2027-02-12T10:00:00+08:00')), 'holiday');
assert.equal(getMarketState('sh000001', new Date('2027-02-14T10:00:00+08:00')), 'weekend');
assert.equal(getMarketState('sh000001', new Date('2027-02-15T10:00:00+08:00')), 'live');
assert.equal(getMarketState('b_KOSPI', new Date('2027-07-19T10:00:00+08:00')), 'holiday');
assert.equal(getMarketState('b_KOSPI', new Date('2027-12-31T10:00:00+08:00')), 'holiday');
assert.equal(getMarketState('hf_NK', new Date('2027-01-01T23:30:00+08:00')), 'holiday');
for (const [symbol, stamp, expected] of [
  ['hf_HSI', '2026-12-31T02:59', 'live'], ['hf_HSI', '2026-12-31T12:29', 'live'],
  ['hf_HSI', '2026-12-31T12:30', 'closed'], ['hf_HSI', '2026-12-31T21:00', 'closed'],
  ['hf_HSI', '2027-01-01T01:00', 'holiday'], ['hf_HSI', '2027-02-05T14:00', 'closed'],
  ['b_KOSPI', '2027-01-04T08:59', 'closed'], ['kr005930', '2027-01-04T09:00', 'live'],
  ['b_KOSPI', '2027-01-05T08:00', 'live'], ['hf_YM', '2026-12-25T02:30', 'closed'],
  ['hf_GC', '2026-12-25T02:30', 'live'], ['hf_CL', '2026-12-25T02:45', 'closed'],
  ['hf_ES', '2027-01-01T05:59', 'live'], ['hf_ES', '2027-01-01T07:00', 'closed'],
  ['hf_NQ', '2027-01-01T15:00', 'holiday'], ['hf_SI', '2027-01-01T15:00', 'holiday'],
  ['hf_NQ', '2027-01-04T06:59', 'closed'], ['hf_NQ', '2027-01-04T07:00', 'live'],
  ['fx_sbtcusd', '2027-01-01T15:00', 'live'],
]) assert.equal(getMarketState(symbol, new Date(stamp + ':00+08:00')), expected, symbol + ' ' + stamp);

{
  const documentListeners = new Map();
  const windowListeners = new Map();
  const timers = new Map();
  let nextTimer = 1;
  let calls = 0;
  globalThis.document = {
    visibilityState: 'visible',
    addEventListener: (name, handler) => documentListeners.set(name, handler),
    removeEventListener: (name) => documentListeners.delete(name),
  };
  globalThis.window = {
    setTimeout: (handler, delay) => {
      const id = nextTimer++;
      timers.set(id, { handler, delay });
      return id;
    },
    clearTimeout: (id) => timers.delete(id),
    addEventListener: (name, handler) => windowListeners.set(name, handler),
    removeEventListener: (name) => windowListeners.delete(name),
  };
  const stop = startAdaptivePolling(() => { calls += 1; }, () => 15 * 60_000);
  assert.equal([...timers.values()][0]?.delay, 15 * 60_000);
  globalThis.document.visibilityState = 'hidden';
  documentListeners.get('visibilitychange')();
  assert.equal(timers.size, 0);
  globalThis.document.visibilityState = 'visible';
  documentListeners.get('visibilitychange')();
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(calls, 1);
  assert.equal(timers.size, 1);
  windowListeners.get('focus')();
  assert.equal(calls, 1);
  assert.equal(timers.size, 1);
  stop();
  assert.equal(timers.size, 0);
  delete globalThis.document;
  delete globalThis.window;
}

assert.equal(
  pickPollInterval(['fx_sbtcusd', 'hf_NQ'], new Map([
    ['fx_sbtcusd', { state: 'live' }],
    ['hf_NQ', { state: 'live' }],
  ]), new Date(now)),
  POLL_INTERVAL_FUTURES_MS,
);
assert.equal(
  pickPollInterval(['fx_sbtcusd', 's_sh000001'], new Map([
    ['fx_sbtcusd', { state: 'live' }],
    ['s_sh000001', { state: 'live' }],
  ]), new Date(now)),
  POLL_INTERVAL_LIVE_MS,
);
assert.equal(
  pickPollInterval(['s_sh000001'], new Map([['s_sh000001', { state: 'closed' }]]), new Date(now)),
  POLL_INTERVAL_CLOSED_MS,
);

assert.equal(pageFromPathname('/funds/016664'), 'funds');
assert.equal(expandedFundCodeFromPathname('/funds/016664'), '016664');
assert.equal(expandedFundCodeFromPathname('/funds/not-a-code'), null);
assert.equal(fundExpansionPath('016664', true), '/funds/016664');
assert.equal(fundExpansionPath('016664', false), '/funds');

assert.equal(
  futuresPriceComparable({ price: 30406, fetchedAt: now }, { price: 30723, fetchedAt: now }),
  true,
);
assert.equal(
  futuresPriceComparable({ price: 44946, fetchedAt: now }, { price: 73302, fetchedAt: now }),
  false,
);
assert.equal(
  shouldUseFuturesQuote({
    spot: { price: 44946, fetchedAt: now, dateReliable: false },
    futures: { price: 73302, fetchedAt: now },
    spotState: 'live',
    futuresState: 'live',
    now,
  }),
  false,
);
assert.equal(
  shouldUseFuturesQuote({
    futures: { price: 70020, fetchedAt: now, time: '2026-06-25 19:00:00' },
    spotState: 'live',
    futuresState: 'live',
    now,
  }),
  true,
);
assert.equal(
  shouldUseFuturesQuote({
    spot: { price: 69404, fetchedAt: now, dateReliable: true, time: '2026-06-24 14:30:00' },
    futures: { price: 70020, fetchedAt: now, time: '2026-06-25 19:00:00' },
    spotState: 'live',
    futuresState: 'live',
    now,
  }),
  true,
);
assert.equal(
  shouldUseFuturesQuote({
    spot: { price: 69404, fetchedAt: now, dateReliable: true },
    futures: { price: 69420, fetchedAt: now },
    spotState: 'closed',
    futuresState: 'live',
    now,
  }),
  true,
);
assert.equal(
  shouldUseFuturesQuote({
    spot: { price: 44946, fetchedAt: now, dateReliable: true },
    futures: { price: 73302, fetchedAt: now },
    spotState: 'closed',
    futuresState: 'live',
    now,
  }),
  false,
);
assert.equal(
  shouldUseFuturesQuote({
    spot: { price: 30406, fetchedAt: now, dateReliable: true },
    futures: { price: 30723, fetchedAt: now - 120_000 },
    spotState: 'closed',
    futuresState: 'live',
    now,
  }),
  true,
);
assert.equal(
  shouldUseFuturesQuote({
    spot: { price: 30406, fetchedAt: now, dateReliable: true },
    futures: { price: 30723, fetchedAt: now - 180_000 },
    spotState: 'closed',
    futuresState: 'live',
    now,
  }),
  true,
);
assert.equal(
  shouldUseFuturesQuote({
    spot: { price: 30406, fetchedAt: now, dateReliable: true },
    futures: { price: 30723, fetchedAt: now - 360_000 },
    spotState: 'closed',
    futuresState: 'live',
    wasUsingFutures: true,
    now,
  }),
  true,
);
assert.equal(globalFutureReferencePrice('30719.750', '0.000', 30762.807), 30719.75);
assert.equal(globalFutureReferencePrice('23776.000', '23761.000', 23813.95), 23776);
assert.equal(globalFutureReferencePrice('75.850', '78.000', 75.111), 75.85);
{
  const parsed = parseSinaVar('var hq_str_hf_NQ="30209.010,,30203.500,30205.000,30263.750,29924.500,20:42:59,29514.250,30089.750,0,2,2,2026-06-25,纳斯达克指数期货,0";', now);
  assert.equal(parsed?.data.previousClose, 29514.25);
  assert.equal(parsed?.data.changePercent, 2.35);
}
{
  const parsed = parseSinaVar('var hq_str_hf_HSI="23090.000,,23089.000,23091.000,23090.000,22985.000,20:45:43,23026.000,23028.000,55321,1,2,2026-06-25,恒生指数期货,1729";', now);
  assert.equal(parsed?.data.previousClose, 23026);
  assert.equal(parsed?.data.changePercent, 0.28);
}
{
  const parsed = parseSinaVar('var hq_str_hf_NK="72589.900,,72575.000,72590.000,72670.000,72305.000,20:46:19,72400.000,72555.000,44245,3,4,2026-06-25,日经225指数期货,1943";', now);
  assert.equal(parsed?.data.previousClose, 72400);
  assert.equal(parsed?.data.changePercent, 0.26);
}
assert.equal(
  parseSinaVar('var hq_str_int_nikkei="日经指数,44946.64,-408.35,-0.90";', now),
  null,
);
assert.equal(
  parseSinaVar('var hq_str_int_nikkei="日经225,69404.50,87.00,0.13,2026-06-24,10:30:00";', now)?.data.price,
  69404.5,
);
assert.equal(
  parseSinaVar('var hq_str_s_sz399006="创业板指,4371.99,120.56,2.84,0,0,2026-06-25";', now)?.data.time,
  '2026-06-25',
);
{
  const parsed = parseSinaVar('var hq_str_sz399006="创业板指,4319.409,4371.989,4194.209,4328.700,4175.377,0.000,0.000,24093147333,932482905911.660,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,2026-06-25,15:00:03,00";', now);
  assert.equal(parsed?.data.price, 4194.21);
  assert.equal(parsed?.data.previousClose, 4371.99);
  assert.equal(parsed?.data.changePercent, -4.07);
  assert.equal(parsed?.data.time, '2026-06-25 15:00:03');
}
{
  const parsed = parseSinaVar('var hq_str_sz159326="电网设备,0.000,2.189,0.000,0.000,0.000,0.000,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,0,0.000,2026-06-25,09:10:00,00";', now);
  assert.equal(parsed?.data.price, 2.19);
  assert.equal(parsed?.data.changePercent, 0);
}
assert.equal(
  parseSinaVar('var hq_str_s_sz399006="创业板指,0.00,0.00,0.00,0,0";', now),
  null,
);
assert.equal(
  parseSinaVar('var hq_str_hf_NQ="30209.010,,30203.500,30205.000,30263.750,29924.500,20:42:59,1.000,30089.750,0,2,2,2026-06-25,纳斯达克指数期货,0";', now),
  null,
);

console.log('frontend logic tests passed');
