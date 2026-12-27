import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fetchFundHistorySeries, fetchMarketHistory, fetchMarketReturnSummaries } from '../api';
import type { MarketRangeReturn, MarketReturnSummary, MarketStateData, QuoteData } from '../types';
import { startAdaptivePolling } from '../polling';
import { useFundReturnData, useRankingMarketData } from '../hooks/usePageData';
import type { FundEstimate } from '../hooks/useQuotes';
import { FUNDS } from '../constants';
import Ranking from './RankingPage';

function RankingPage({ funds, quotes, marketStates = new Map(), marketLoading, error = null }: {
  funds: typeof FUNDS; quotes: Map<string, QuoteData>; marketStates?: Map<string, MarketStateData>;
  marketLoading: boolean; error?: string | null;
}) {
  vi.mocked(useRankingMarketData).mockReturnValue({ quotes, marketStates, loading: marketLoading, error });
  return <Ranking funds={funds} />;
}

vi.mock('../api', () => ({ fetchMarketReturnSummaries: vi.fn(), fetchMarketHistory: vi.fn(), fetchFundHistorySeries: vi.fn() }));
vi.mock('../hooks/usePageData', () => ({ useFundReturnData: vi.fn(), useRankingMarketData: vi.fn() }));
vi.mock('../polling', () => ({ startAdaptivePolling: vi.fn(() => () => undefined) }));

beforeEach(() => {
  vi.mocked(startAdaptivePolling).mockClear();
  window.history.replaceState({}, '', '/returns');
  vi.mocked(fetchMarketReturnSummaries).mockReset();
  vi.mocked(fetchMarketHistory).mockReset().mockResolvedValue([
    { date: '2025-12-31', close: 100 }, { date: '2026-08-15', close: 105 },
    { date: '2026-09-15', close: 112 }, { date: '2026-09-16', close: 120 },
  ]);
  vi.mocked(fetchFundHistorySeries).mockReset().mockResolvedValue([
    { date: '2025-12-31', nav: 1, changePercent: 0 },
    { date: '2026-08-15', nav: 1, changePercent: 0 },
    { date: '2026-09-15', nav: 1.1, changePercent: 10 },
  ]);
  vi.mocked(useFundReturnData).mockReturnValue({ fundEstimates: [], loading: false, error: null });
});

describe('recent row history dialogs', () => {
  beforeEach(() => vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(new Map([
    ['sina-cn:sh000001', marketSummary('sh000001')],
  ])));

  it('restores five-year selection and opens the same range without loading every history', async () => {
    window.history.replaceState({}, '', '/returns?range=5y');
    const summary = marketSummary('sh000016');
    summary.ranges = { '5y': { key: '5y', label: '近5年', returnPercent: 80, startDate: '2021-09-15',
      endDate: '2026-09-15', startClose: 100, endClose: 180, maxDrawdownPercent: -20, winRatePercent: 55 } };
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(new Map([['sina-cn:sh000016', summary]]));
    render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    await screen.findByText('+80.00%');
    expect(screen.getByRole('button', { name: '近5年' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByLabelText('近期时间区间')).toHaveValue('5y');
    expect(fetchMarketHistory).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '上证50走势' }));
    const dialog = await screen.findByRole('dialog');
    await within(dialog).findByRole('img');
    expect(within(dialog).getByRole('button', { name: '5年' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(within(dialog).getByRole('button', { name: '关闭' }));
    fireEvent.change(screen.getByLabelText('近期时间区间'), { target: { value: '3y' } });
    expect(screen.getByRole('button', { name: '近3年' })).toHaveAttribute('aria-pressed', 'true');
    const row = screen.getByRole('button', { name: '上证50走势' }).closest('tr')!;
    expect(within(row).getAllByRole('cell')[2]).toHaveTextContent('--');
  });

  it('loads only the clicked history, defaults latest to one month, and reuses the cache', async () => {
    render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    const button = await screen.findByRole('button', { name: '上证指数走势' });
    expect(fetchMarketHistory).not.toHaveBeenCalled();
    expect(fetchFundHistorySeries).not.toHaveBeenCalled();
    fireEvent.click(button);
    const dialog = await screen.findByRole('dialog', { name: '上证指数历史走势' });
    await within(dialog).findByRole('img');
    expect(within(dialog).getByRole('button', { name: '1月' })).toHaveAttribute('aria-pressed', 'true');
    expect(fetchMarketHistory).toHaveBeenCalledExactlyOnceWith({ source: 'sina-cn', symbol: 'sh000001' });
    expect(fetchFundHistorySeries).not.toHaveBeenCalled();
    expect(document.body.style.overflow).toBe('hidden');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(button).toHaveFocus();
    expect(document.body.style.overflow).not.toBe('hidden');
    const row = button.closest('tr')!;
    fireEvent.click(within(row).getByText('+2.00%'));
    await within(screen.getByRole('dialog')).findByRole('img');
    expect(fetchMarketHistory).toHaveBeenCalledTimes(1);
  });

  it('keeps filters and sort, matches the selected range and excludes observations after its cutoff', async () => {
    vi.setSystemTime(new Date('2026-09-16T10:00:00+08:00'));
    window.history.replaceState({}, '', '/returns?range=ytd&sort=drawdown&order=asc');
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(new Map([
      ['sina-cn:sz399001', { ...marketSummary('sz399001'), ranges: {
        ytd: { key: 'ytd', label: '今年', returnPercent: 12, startClose: 100, endClose: 112,
          startDate: '2025-12-31', endDate: '2026-09-15', maxDrawdownPercent: 0, winRatePercent: 100 },
      } }],
    ]));
    render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    fireEvent.click(await screen.findByRole('button', { name: '深证成指走势' }));
    const dialog = await screen.findByRole('dialog');
    await within(dialog).findByRole('img');
    expect(within(dialog).getByRole('button', { name: '今年' })).toHaveAttribute('aria-pressed', 'true');
    expect(within(dialog).getByText('+12.00%')).toBeInTheDocument();
    expect(dialog).toHaveTextContent('2025-12-31 至 2026-09-15');
    expect(dialog).not.toHaveTextContent('2026-09-16');
    fireEvent.click(within(dialog).getByRole('button', { name: '关闭' }));
    expect(window.location.search).toBe('?range=ytd&sort=drawdown&order=asc');
    expect(screen.getByRole('columnheader', { name: '回撤 ↑' })).toHaveAttribute('aria-sort', 'ascending');
  });

  it('opens fund official NAV history without holdings or estimation data', async () => {
    const fund = FUNDS.find(item => item.code === '017091')!;
    vi.mocked(useFundReturnData).mockReturnValue({ loading: false, error: null, fundEstimates: [{
      fund, officialNAV: { nav: 1.1, officialChange: 10, navDate: '2026-09-15' },
      rangeReturns: { ranges: { '1m': { endDate: '2026-09-15', returnPercent: 10 } } },
    } as FundEstimate] });
    window.history.replaceState({}, '', '/returns?category=fund&strategy=index&range=1m');
    render(<RankingPage funds={[fund]} quotes={new Map()} marketLoading={false} />);
    expect(fetchFundHistorySeries).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: `${fund.name}走势` }));
    const dialog = await screen.findByRole('dialog');
    await within(dialog).findByRole('img');
    expect(fetchFundHistorySeries).toHaveBeenCalledExactlyOnceWith(fund.code, 3000);
    expect(within(dialog).getByRole('button', { name: '1月' })).toHaveAttribute('aria-pressed', 'true');
    expect(within(dialog).getByText('+10.00%')).toBeInTheDocument();
    expect(dialog).toHaveTextContent('官方单位净值');
    expect(fetchMarketHistory).not.toHaveBeenCalled();
    expect(fetchMarketReturnSummaries).not.toHaveBeenCalled();
  });

  it('does not open a row after a cancelled gesture or horizontal scrolling', async () => {
    render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    const button = await screen.findByRole('button', { name: '沪深300走势' });
    const table = screen.getByRole('region', { name: '近期表现表格' });
    fireEvent.pointerDown(button);
    fireEvent.pointerCancel(button);
    fireEvent.click(button, { detail: 1 });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    fireEvent.pointerDown(button);
    table.scrollLeft = 100;
    fireEvent.click(button, { detail: 1 });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    fireEvent.pointerDown(button);
    fireEvent.click(button, { detail: 1 });
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await within(screen.getByRole('dialog')).findByRole('img');
  });

  it('shows loading and empty states and allows another attempt after reopening', async () => {
    let resolve!: (points: []) => void;
    vi.mocked(fetchMarketHistory).mockReturnValueOnce(new Promise(done => { resolve = done; }));
    render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    const button = await screen.findByRole('button', { name: '科创50走势' });
    fireEvent.click(button);
    await screen.findByText('历史行情加载中...');
    resolve([]);
    await screen.findByText('暂无历史行情');
    fireEvent.click(screen.getByRole('button', { name: '关闭' }));
    fireEvent.click(button);
    await within(screen.getByRole('dialog')).findByRole('img');
    expect(fetchMarketHistory).toHaveBeenCalledTimes(2);
  });

  it('uses Nikkei cash history rather than the futures archive', async () => {
    render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    fireEvent.click(await screen.findByRole('button', { name: '日经225走势' }));
    await waitFor(() => expect(fetchMarketHistory).toHaveBeenCalledWith({ source: 'nikkei-index', symbol: 'N225' }));
    await within(screen.getByRole('dialog')).findByRole('img');
  });

  it('uses the same prior year-end close as the summary for continuously traded assets', async () => {
    window.history.replaceState({}, '', '/returns?category=asset&range=ytd');
    vi.mocked(fetchMarketHistory).mockResolvedValue([
      { date: '2025-12-31', close: 80 }, { date: '2026-01-01', close: 100 }, { date: '2026-09-15', close: 112 },
    ]);
    render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    fireEvent.click(await screen.findByRole('button', { name: '比特币走势' }));
    const dialog = screen.getByRole('dialog');
    await within(dialog).findByRole('img');
    expect(within(dialog).getByText('+40.00%')).toBeInTheDocument();
    expect(dialog).toHaveTextContent('2025-12-31 至 2026-09-15');
  });

  it('shows a failed request or insufficient history without a blank dialog', async () => {
    vi.mocked(fetchMarketHistory).mockRejectedValueOnce(new Error('offline'));
    render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    const button = await screen.findByRole('button', { name: '费城半导体走势' });
    fireEvent.click(button);
    await screen.findByRole('alert');
    expect(screen.getByRole('alert')).toHaveTextContent('历史行情加载失败');
    fireEvent.click(screen.getByRole('button', { name: '关闭' }));
    vi.mocked(fetchMarketHistory).mockResolvedValueOnce([{ date: '2026-09-15', close: 100 }]);
    fireEvent.click(button);
    await screen.findByText('历史行情不足，至少需要两个交易日');
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
  });
});

function marketSummary(symbol: string, metrics: Partial<MarketRangeReturn> = {}): MarketReturnSummary {
  const range: MarketRangeReturn = {
    key: '1m', label: '近1月', returnPercent: 12, maxDrawdownPercent: -4, winRatePercent: 60,
    startDate: '2026-08-15', endDate: '2026-09-15', startClose: 100, endClose: 112, ...metrics,
  };
  return {
    ...range, source: 'sina-cn', symbol, ranges: { '1m': range },
    latest: { ...range, key: 'latest', returnPercent: 2, startDate: '2026-09-14' },
  };
}

describe('combined recent returns and risk', () => {
  beforeEach(() => {
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(new Map([
      ['sina-cn:sh000001', marketSummary('sh000001')],
      ['sina-cn:sh000300', marketSummary('sh000300', { returnPercent: -6, maxDrawdownPercent: -12, winRatePercent: 40 })],
      ['sina-cn:sz399006', marketSummary('sz399006', { returnPercent: 8, maxDrawdownPercent: 0, winRatePercent: 100 })],
    ]));
  });

  it('adds historical risk metrics from the same summary without extra requests', async () => {
    render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    const row = (await screen.findByText('上证指数')).closest('tr')!;
    expect(screen.getAllByRole('columnheader')).toHaveLength(7);
    expect(within(row).getByText('+2.00%')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '近1月' }));
    expect(screen.getAllByRole('columnheader')).toHaveLength(10);
    expect(within(row).getByText('+12.00%')).toBeInTheDocument();
    expect(within(row).getByText('-4.00%')).toBeInTheDocument();
    expect(within(row).getByText('3.00')).toBeInTheDocument();
    expect(within(row).getByText('60.00%')).toBeInTheDocument();
    expect(within(row).getByText('2026-09-15')).toBeInTheDocument();
    expect(fetchMarketReturnSummaries).toHaveBeenCalledTimes(1);
    expect(useFundReturnData).toHaveBeenLastCalledWith([], false, expect.any(Boolean));
  });

  it('sorts all risk metrics, keeps missing values last, and resets risk sorting for latest', async () => {
    window.history.replaceState({}, '', '/returns?range=1m');
    render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    await screen.findByText('上证指数');
    const rows = () => screen.getAllByRole('row').slice(1);
    expect(rows()[0]).toHaveTextContent('上证指数');
    fireEvent.click(screen.getByRole('button', { name: '回撤' }));
    expect(rows()[0]).toHaveTextContent('沪深300');
    fireEvent.click(screen.getByRole('button', { name: '回撤 ↓' }));
    expect(rows()[0]).toHaveTextContent('创业板指');
    const missingRow = screen.getByText('科创50').closest('tr')!;
    expect(within(missingRow).getAllByText('--')).toHaveLength(7);

    fireEvent.click(screen.getByRole('button', { name: '收益回撤比' }));
    expect(rows()[0]).toHaveTextContent('上证指数');
    expect(within(screen.getByText('创业板指').closest('tr')!).getAllByRole('cell')[5]).toHaveTextContent('--');
    fireEvent.click(screen.getByRole('button', { name: '收益回撤比 ↓' }));
    expect(rows()[0]).toHaveTextContent('沪深300');
    expect(within(rows()[0]).getByText('-0.50')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '胜率' }));
    expect(rows()[0]).toHaveTextContent('创业板指');
    fireEvent.click(screen.getByRole('button', { name: '胜率 ↓' }));
    expect(rows()[0]).toHaveTextContent('沪深300');
    fireEvent.click(screen.getByRole('button', { name: '最新' }));
    expect(screen.getAllByRole('columnheader')).toHaveLength(7);
    expect(screen.getByRole('columnheader', { name: '涨跌幅 ↓' })).toHaveAttribute('aria-sort', 'descending');
    expect(window.location.search).toBe('');
  });

  it('does not honor a hidden risk sort from a latest-range URL', async () => {
    window.history.replaceState({}, '', '/returns?sort=winRate&order=asc');
    render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    await screen.findByText('上证指数');
    expect(screen.getByRole('columnheader', { name: '涨跌幅 ↓' })).toHaveAttribute('aria-sort', 'descending');
    expect(window.location.search).toBe('');
  });

  it('uses confirmed fund returns, NAVs, and risk data, not estimates', async () => {
    const fund = FUNDS[0];
    const estimate = {
      fund, computedChange: 99, estimatedNAV: 99,
      officialNAV: { nav: 1.8, officialChange: -1, navDate: '2026-09-16' },
      rangeReturns: { code: fund.code, asOf: '2026-09-15', ranges: {
        '1m': { key: '1m', returnPercent: 10, maxDrawdownPercent: -5, winRatePercent: 55,
          startDate: '2026-08-15', endDate: '2026-09-15', startNav: 1, endNav: 1.1 },
      } },
    } as FundEstimate;
    vi.mocked(useFundReturnData).mockReturnValue({ fundEstimates: [estimate], loading: false, error: null });
    window.history.replaceState({}, '', '/returns?category=fund&range=1m');
    render(<RankingPage funds={[fund]} quotes={new Map()} marketLoading={false} />);
    const row = screen.getByText(fund.name).closest('tr')!;
    expect(within(row).getByText('+10.00%')).toBeInTheDocument();
    expect(within(row).getByText('1.1000')).toBeInTheDocument();
    expect(within(row).getByText('2.00')).toBeInTheDocument();
    expect(within(row).getByText('55.00%')).toBeInTheDocument();
    expect(within(row).getByText('2026-09-15')).toBeInTheDocument();
    expect(useFundReturnData).toHaveBeenLastCalledWith([fund], true, expect.any(Boolean));
    expect(fetchMarketReturnSummaries).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '最新' }));
    expect(within(row).getByText('-1.00%')).toBeInTheDocument();
    expect(within(row).getByText('1.8000')).toBeInTheDocument();
    expect(row).not.toHaveTextContent('99.00');
  });

  it('shows no risk when the requested range is unavailable or its metrics are invalid', async () => {
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(new Map([
      ['sina-cn:sh000001', marketSummary('sh000001', { maxDrawdownPercent: NaN, winRatePercent: Infinity })],
    ]));
    window.history.replaceState({}, '', '/returns?range=1m');
    render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    const row = (await screen.findByText('上证指数')).closest('tr')!;
    expect(within(row).getAllByRole('cell').slice(4, 7).map(cell => cell.textContent)).toEqual(['--', '--', '--']);
    fireEvent.click(screen.getByRole('button', { name: '近3年' }));
    expect(within(row).getAllByRole('cell')[2]).toHaveTextContent('--');
    expect(within(row).getAllByRole('cell').slice(4, 7).map(cell => cell.textContent)).toEqual(['--', '--', '--']);
  });

  it('filters fund strategies for both latest NAVs and historical risk metrics', async () => {
    const estimates = ['017436', '017091', '270042'].map(code => ({
      fund: FUNDS.find(fund => fund.code === code)!,
      officialNAV: { nav: 2, officialChange: 1, navDate: '2026-09-16' },
      rangeReturns: { code, asOf: '2026-09-15', ranges: {
        '1m': { returnPercent: 10, maxDrawdownPercent: -5, winRatePercent: 55, endNav: 1.1, endDate: '2026-09-15' },
      } },
    } as FundEstimate));
    vi.mocked(useFundReturnData).mockReturnValue({ fundEstimates: estimates, loading: false, error: null });
    window.history.replaceState({}, '', '/returns?category=fund&strategy=index');
    render(<RankingPage funds={FUNDS} quotes={new Map()} marketLoading={false} />);
    const filters = screen.getByRole('group', { name: '基金类型筛选' });
    expect(within(filters).getByRole('button', { name: '指数' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getAllByRole('row')).toHaveLength(3);
    expect(screen.queryByText('华宝纳斯达克精选A')).not.toBeInTheDocument();
    expect(screen.getAllByText('指数基金')).toHaveLength(2);
    fireEvent.click(screen.getByRole('button', { name: '近1月' }));
    expect(screen.getAllByText('-5.00%')).toHaveLength(2);
    fireEvent.click(within(filters).getByRole('button', { name: '主动' }));
    expect(screen.getAllByRole('row')).toHaveLength(2);
    expect(screen.getByText('华宝纳斯达克精选A')).toBeInTheDocument();
    expect(screen.queryByText('270042')).not.toBeInTheDocument();
    expect(window.location.search).toContain('strategy=active');
    fireEvent.click(within(filters).getByRole('button', { name: '全部' }));
    expect(screen.getAllByRole('row')).toHaveLength(4);
    expect(window.location.search).not.toContain('strategy');
    expect(fetchMarketReturnSummaries).not.toHaveBeenCalled();
  });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('cash-index ranking rows', () => {
  it('falls back to confirmed closes when SOX quotes are missing, excluding archive-only indices and requests', async () => {
    const summaries = new Map<string, MarketReturnSummary>();
    for (const symbol of ['RUT', 'SOX', 'OEX']) {
      const base = { label: '今年', returnPercent: 5, startDate: '2025-12-31', endDate: '2026-09-15', startClose: 100, endClose: 105 };
      summaries.set(`yahoo-index:${symbol}`, { ...base, source: 'yahoo-index', symbol,
        latest: { ...base, key: 'latest', label: '最新', returnPercent: 2, startDate: '2026-09-14', startClose: 100, endClose: 102 } });
    }
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(summaries);
    render(<RankingPage funds={[]} marketLoading={false} quotes={new Map()}
      marketStates={new Map([['gb_sox', { symbol: 'gb_sox', market: 'us', state: 'live', source: 'calendar' }]])} />);
    const row = (await screen.findByText('费城半导体')).closest('tr')!;
    await within(row).findByText('+2.00%');
    expect(row).toHaveTextContent('102.00');
    expect(row).toHaveTextContent('收盘价');
    expect(row).toHaveTextContent('2026-09-15');
    expect(screen.queryByText('罗素2000')).not.toBeInTheDocument();
    expect(screen.queryByText('标普100')).not.toBeInTheDocument();
    const requests = vi.mocked(fetchMarketReturnSummaries).mock.calls.flatMap(call => call[0]);
    expect(requests).not.toContainEqual({ source: 'yahoo-index', symbol: 'RUT' });
    expect(requests).not.toContainEqual({ source: 'yahoo-index', symbol: 'OEX' });
    expect(requests).toContainEqual({ source: 'yahoo-index', symbol: 'SOX' });
  });

  it('uses SOX spot prices for latest during trading without changing historical returns', async () => {
    vi.setSystemTime(new Date('2026-09-21T23:17:00+08:00'));
    const latest: NonNullable<MarketReturnSummary['latest']> = { key: 'latest', label: '最新', returnPercent: 2.78, startDate: '2026-09-17',
      endDate: '2026-09-18', startClose: 11599.49, endClose: 11921.69 };
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(new Map([['yahoo-index:SOX', {
      ...marketSummary('SOX'), source: 'yahoo-index', latest,
      freshness: { latestDate: '2026-09-18', expectedDate: '2026-09-18', stale: false },
      ranges: { '1m': { ...latest, key: '1m', label: '近1月', returnPercent: 1.56 } },
    }]]));
    const quote: QuoteData = { symbol: 'gb_sox', name: '费城半导体', price: 12328.23, previousClose: 11921.69,
      change: 406.54, changePercent: 3.41, time: '2026-09-21 23:16:17', fetchedAt: Date.now(), dateReliable: true };
    render(<RankingPage funds={[]} marketLoading={false} quotes={new Map([['gb_sox', quote]])}
      marketStates={new Map([['gb_sox', { symbol: 'gb_sox', market: 'us', state: 'live', source: 'calendar' }]])} />);
    const row = (await screen.findByText('费城半导体')).closest('tr')!;
    await within(row).findByText('+3.41%');
    expect(row).toHaveTextContent('12,328.23');
    expect(row).toHaveTextContent('2026-09-21');
    expect(row).toHaveTextContent('开盘中');
    expect(within(row).getByLabelText('实时行情')).toHaveTextContent('LIVE');
    expect(row).not.toHaveTextContent('收盘价');
    fireEvent.click(screen.getByRole('button', { name: '近1月' }));
    await within(row).findByText('+1.56%');
    expect(row).toHaveTextContent('11,921.69');
    expect(row).toHaveTextContent('2026-09-18');
    expect(row).toHaveTextContent('收盘价');
    expect(within(row).queryByLabelText('实时行情')).not.toBeInTheDocument();
  });

  it('keeps unavailable histories blank instead of using a stale quote or zero', async () => {
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(new Map());
    render(<RankingPage funds={[]} marketLoading={false} quotes={new Map()} />);
    const row = (await screen.findByText('费城半导体')).closest('tr')!;
    expect(row).not.toHaveTextContent('0.00%');
    expect(within(row).getAllByText('--')).toHaveLength(5);
  });
});

describe('latest live indicators', () => {
  const now = new Date('2026-10-13T10:02:00+08:00');
  const quote: QuoteData = {
    symbol: 'sh000001', name: '上证指数', price: 3030, previousClose: 3000, change: 30, changePercent: 1,
    time: '2026-10-13 10:01:00', fetchedAt: now.getTime(), dateReliable: true,
  };
  const marketState = (state: MarketStateData['state']): Map<string, MarketStateData> => new Map([
    [quote.symbol, { symbol: quote.symbol, market: 'cn', state, source: 'calendar' }],
  ]);

  beforeEach(() => {
    vi.setSystemTime(now);
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(new Map());
  });

  it.each<[{ quote?: Partial<QuoteData>; state?: MarketStateData['state'] }, string]>([
    [{}, '开盘中'],
    [{ quote: { time: '2026-10-13 10:00:00', fetchedAt: now.getTime() - 120_000 } }, '开盘中'],
    [{ quote: { time: '2026-10-13 09:55:00' } }, '延迟'],
    [{ quote: { fetchedAt: now.getTime() - 240_000 } }, '延迟'],
    [{ quote: { time: '2026-10-12 15:00:00' } }, '延迟'],
    [{ quote: { dateReliable: false } }, '待更新'],
    [{ quote: { time: '2026-10-13' } }, '待更新'],
    [{ quote: { time: '' } }, '待更新'],
    [{ quote: { fetchedAt: NaN } }, '待更新'],
    [{ quote: { price: 0 } }, '待更新'],
    [{ quote: { changePercent: NaN } }, '待更新'],
    [{ quote: { session: 'pre' } }, '盘前'],
    [{ quote: { session: 'post' } }, '盘后'],
    [{ state: 'break' }, '午间休市'],
    [{ state: 'closed' }, '收盘价'],
    [{ state: 'holiday' }, '收盘价'],
    [{ state: 'weekend' }, '收盘价'],
  ])('keeps badge and status consistent for %j', async (input, label) => {
    render(<RankingPage funds={[]} marketLoading={false}
      quotes={new Map([[quote.symbol, { ...quote, ...input.quote }]])}
      marketStates={marketState(input.state ?? 'live')} />);
    await waitFor(() => expect(fetchMarketReturnSummaries).toHaveBeenCalled());
    const row = screen.getByRole('button', { name: '上证指数走势' }).closest('tr')!;
    expect(within(row).getAllByRole('cell')[4]).toHaveTextContent(label);
    expect(within(row).queryByLabelText('实时行情') !== null).toBe(label === '开盘中');
  });

  it('does not infer live quotes from an open market or a historical fallback', async () => {
    const summary = marketSummary('sh000001');
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(new Map([['sina-cn:sh000001', summary]]));
    render(<RankingPage funds={[]} marketLoading={false} quotes={new Map()} marketStates={marketState('live')} />);
    const row = (await screen.findByRole('button', { name: '上证指数走势' })).closest('tr')!;
    await within(row).findByText('+2.00%');
    expect(row).toHaveTextContent('收盘价');
    expect(within(row).queryByLabelText('实时行情')).not.toBeInTheDocument();
    const missing = screen.getByRole('button', { name: '深证成指走势' }).closest('tr')!;
    expect(within(missing).getAllByRole('cell')[4]).toHaveTextContent('--');
  });

  it('expires LIVE locally without fetching history again, and restores it for a fresh quote', async () => {
    const props = { funds: [], marketLoading: false, marketStates: marketState('live') };
    const view = render(<RankingPage {...props} quotes={new Map([[quote.symbol, quote]])} />);
    await waitFor(() => expect(fetchMarketReturnSummaries).toHaveBeenCalledTimes(1));
    const row = screen.getByRole('button', { name: '上证指数走势' }).closest('tr')!;
    expect(within(row).getByLabelText('实时行情')).toBeInTheDocument();
    vi.setSystemTime(new Date('2026-10-13T10:06:00+08:00'));
    const localClock = vi.mocked(startAdaptivePolling).mock.calls.find(([, delay]) => delay() === 60_000)!;
    await act(async () => { await localClock[0](); });
    expect(within(row).queryByLabelText('实时行情')).not.toBeInTheDocument();
    expect(row).toHaveTextContent('延迟');
    expect(fetchMarketReturnSummaries).toHaveBeenCalledTimes(1);
    view.rerender(<RankingPage {...props} quotes={new Map([[quote.symbol, {
      ...quote, fetchedAt: Date.now(), time: '2026-10-13 10:05:00',
    }]])} />);
    expect(within(row).getByLabelText('实时行情')).toBeInTheDocument();
    expect(row).toHaveTextContent('开盘中');
  });

  it('never marks a confirmed fund NAV as live', () => {
    window.history.replaceState({}, '', '/returns?category=fund');
    vi.mocked(useFundReturnData).mockReturnValue({ loading: false, error: null, fundEstimates: [{
      fund: FUNDS[0], officialNAV: { nav: 1.2, officialChange: 1, navDate: '2026-10-12' },
    } as FundEstimate] });
    render(<RankingPage funds={FUNDS} marketLoading={false} quotes={new Map([[quote.symbol, quote]])}
      marketStates={marketState('live')} />);
    expect(screen.getByText('确认净值')).toBeInTheDocument();
    expect(screen.queryByLabelText('实时行情')).not.toBeInTheDocument();
  });

  it('does not substitute an index future for its cash close', async () => {
    const summary = marketSummary('.NDX');
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(new Map([['sina-us:.NDX', summary]]));
    render(<RankingPage funds={[]} marketLoading={false}
      quotes={new Map([['hf_NQ', { ...quote, symbol: 'hf_NQ' }]])}
      marketStates={new Map([['hf_NQ', { symbol: 'hf_NQ', market: 'us', state: 'live', source: 'calendar' }]])} />);
    const row = (await screen.findByRole('button', { name: '纳指100走势' })).closest('tr')!;
    await within(row).findByText('+2.00%');
    expect(row).toHaveTextContent('收盘价');
    expect(within(row).queryByLabelText('实时行情')).not.toBeInTheDocument();
  });
});

describe('pending history updates', () => {
  it('does not label a legacy undated holiday quote with the fetch date', async () => {
    const summary = marketSummary('sh000001');
    summary.latest = { ...summary.latest!, endDate: '2026-09-30' };
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(new Map([['sina-cn:sh000001', summary]]));
    const quote: QuoteData = { symbol: 'sh000001', name: '上证指数', price: 102, previousClose: 100,
      change: 2, changePercent: 2, time: '2026-10-03 12:00:00', fetchedAt: 1, dateReliable: false };
    render(<RankingPage funds={[]} marketLoading={false} quotes={new Map([['sh000001', quote]])}
      marketStates={new Map([['sh000001', { symbol: 'sh000001', market: 'cn', state: 'holiday', source: 'calendar',
        lastTradingDay: '2026-09-30' }]])} />);
    const row = (await screen.findByText('上证指数')).closest('tr')!;
    await within(row).findByText('2026-09-30');
    expect(row).not.toHaveTextContent('2026-10-03');
    expect(row).toHaveTextContent('+2.00%');
  });

  function summaries() {
    const stale = { ...marketSummary('SOX'), source: 'yahoo-index' as const,
      freshness: { latestDate: '2026-09-15', expectedDate: '2026-09-18', stale: true } };
    return new Map<string, MarketReturnSummary>([
      ['yahoo-index:SOX', stale],
      ['sina-cn:sh000001', { ...marketSummary('sh000001'), latest: { ...marketSummary('sh000001').latest!, returnPercent: 1 } }],
    ]);
  }

  it('keeps stale values and dates but excludes them from every ranking direction', async () => {
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(summaries());
    render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    const row = (await screen.findByText('费城半导体')).closest('tr')!;
    await within(row).findByText('待更新');
    expect(row).toHaveTextContent('+2.00%');
    expect(row).toHaveTextContent('2026-09-15');
    const assertUnranked = () => {
      expect(within(row).getAllByRole('cell')[0]).toHaveTextContent('--');
      expect(screen.getAllByRole('row')[1]).toHaveTextContent('上证指数');
      expect(screen.getAllByRole('row')[1]).toHaveTextContent('#1');
    };
    assertUnranked();
    fireEvent.click(screen.getByRole('button', { name: '涨跌幅 ↓' }));
    assertUnranked();
    fireEvent.click(screen.getByRole('button', { name: '近1月' }));
    for (const name of ['现值', '回撤', '收益回撤比', '胜率']) {
      fireEvent.click(screen.getByRole('button', { name }));
      assertUnranked();
      fireEvent.click(screen.getByRole('button', { name: `${name} ↓` }));
      assertUnranked();
    }
    expect(row).toHaveTextContent('3.00'); // Retain the actual return/drawdown ratio.
  });

  it.each([false, true])('explains pending data once without row markers (all pending: %s)', async (allPending) => {
    const data = summaries();
    if (allPending) data.get('sina-cn:sh000001')!.freshness = data.get('yahoo-index:SOX')!.freshness;
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(data);
    render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    const note = await screen.findByRole('note');
    const nameButton = screen.getByRole('button', { name: '费城半导体走势' });
    expect(screen.getAllByRole('note')).toHaveLength(1);
    expect(note.closest('table')).toBeNull();
    expect(note).toHaveTextContent('待更新数据保留实际数值和日期，不参与排名');
    expect(screen.getByRole('table')).not.toHaveTextContent('*');
    expect(within(nameButton.closest('tr')!).getAllByRole('button')).toHaveLength(1);
    expect(within(nameButton.closest('td')!).getByText('SOX')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(fetchMarketHistory).not.toHaveBeenCalled();
    fireEvent.click(nameButton);
    await screen.findByRole('dialog', { name: '费城半导体历史走势' });
  });

  it('uses the selected data source, not a hardcoded index blacklist', async () => {
    const summary = { ...marketSummary('sh000001'),
      freshness: { latestDate: '2026-09-15', expectedDate: '2026-09-18', stale: true } };
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(new Map([['sina-cn:sh000001', summary]]));
    const quote: QuoteData = { symbol: 'sh000001', name: '上证指数', price: 3100, previousClose: 3000,
      change: 100, changePercent: 3.33, time: '2026-09-21 10:00:00', fetchedAt: 1, dateReliable: true };
    render(<RankingPage funds={[]} quotes={new Map([['sh000001', quote]])} marketLoading={false} />);
    await waitFor(() => expect(fetchMarketReturnSummaries).toHaveBeenCalled());
    const row = screen.getByText('上证指数').closest('tr')!;
    expect(row).toHaveTextContent('#1');
    expect(row).not.toHaveTextContent('待更新');
    expect(row).toHaveTextContent('+3.33%');
    fireEvent.click(screen.getByRole('button', { name: '近1月' }));
    expect(row).toHaveTextContent('待更新');
    expect(within(row).getAllByRole('cell')[0]).toHaveTextContent('--');
  });

  it('restores ranking after a refreshed response and does not rank missing metrics', async () => {
    const data = summaries();
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(data);
    const view = render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    await screen.findByRole('note');
    view.unmount();
    const updated = { ...data.get('yahoo-index:SOX')!, freshness: {
      latestDate: '2026-09-18', expectedDate: '2026-09-18', stale: false,
    } };
    updated.latest = { ...updated.latest!, endDate: '2026-09-18' };
    data.set('yahoo-index:SOX', updated);
    render(<RankingPage funds={[]} quotes={new Map()} marketLoading={false} />);
    await waitFor(() => expect(screen.getAllByRole('row')[1]).toHaveTextContent('费城半导体'));
    expect(screen.getAllByRole('row')[1]).toHaveTextContent('#1');
    expect(screen.queryByRole('note')).not.toBeInTheDocument();
    expect(within(screen.getByText('科创50').closest('tr')!).getAllByRole('cell')[0]).toHaveTextContent('--');
  });

  it('does not let an old quote snapshot bypass the expected trading date', async () => {
    const summary = { ...marketSummary('sh000001'), freshness: {
      latestDate: '2026-09-15', expectedDate: '2026-09-18', stale: true,
    } };
    vi.mocked(fetchMarketReturnSummaries).mockResolvedValue(new Map([['sina-cn:sh000001', summary]]));
    const quote: QuoteData = { symbol: 'sh000001', name: '上证指数', price: 3100, previousClose: 3000,
      change: 100, changePercent: 3.33, time: '2026-09-16 15:00:00', fetchedAt: 1, dateReliable: true };
    render(<RankingPage funds={[]} quotes={new Map([['sh000001', quote]])} marketLoading={false} />);
    await screen.findByRole('note');
    const row = screen.getByRole('button', { name: '上证指数走势' }).closest('tr')!;
    expect(within(row).getAllByRole('cell')[0]).toHaveTextContent('--');
    expect(row).toHaveTextContent('+3.33%');
    expect(row).toHaveTextContent('2026-09-16');
    expect(row).toHaveTextContent('待更新');
  });
});
