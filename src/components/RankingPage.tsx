import { useEffect, useMemo, useRef, useState, type MouseEvent } from 'react';
import { displayRange, formatReturn, returnTone } from '../historyMetrics';
import { fetchMarketReturnSummaries } from '../api';
import { MARKET_ASSETS, RANKING_ETFS, RANKING_INDEX_ETFS, RANKING_INDICES, RANKING_SECTOR_ETFS } from '../constants';
import { getMarketState, marketLocalDate } from '../marketHours';
import { startAdaptivePolling } from '../polling';
import { displayStateLabel, quoteDisplayState } from '../displayStatus';
import TableSkeleton from './TableSkeleton';
import DataNotice from './DataNotice';
import RecentHistoryModal, { type RecentHistoryTarget } from './RecentHistoryModal';
import { useFundReturnData, useRankingMarketData } from '../hooks/usePageData';
import { choiceFromSearch, replaceSearchParams } from '../routing';
import { FUND_FILTERS, FUND_FILTER_KEYS, matchesFundFilter, fundStrategyLabel, type FundFilter } from '../fundClassification';
import type { FundEstimate } from '../hooks/useQuotes';
import type { Fund, FundReturnRangeKey, HistoryRangeKey, IndexConfig, MarketReturnSummary, MarketStateData, QuoteData } from '../types';
import styles from './RankingPage.module.css';

type RankingRangeKey = 'today' | FundReturnRangeKey;
type CategoryKey = 'all' | 'index' | 'asset' | 'etf' | 'fund';
type EtfFilterKey = 'all' | 'index' | 'sector';
type SortDirection = 'desc' | 'asc';
type SortKey = 'return' | 'value' | 'drawdown' | 'ratio' | 'winRate';

interface Props {
  funds: Fund[];
}

interface RankingItem {
  id: string;
  name: string;
  symbol: string;
  category: Exclude<CategoryKey, 'all'>;
  categoryLabel: string;
  strategy?: Fund['strategy'];
  returnPercent: number | null;
  currentValue: number | null;
  maxDrawdownPercent: number | null;
  winRatePercent: number | null;
  startDate?: string;
  endDate?: string;
  sourceLabel: string;
  isLive: boolean;
  freshness?: MarketReturnSummary['freshness'];
  historyTarget: RecentHistoryTarget;
}

const RANGES: Array<{ key: RankingRangeKey; label: string }> = [
  { key: 'today', label: '最新' },
  { key: 'ytd', label: '今年' },
  { key: '1w', label: '近1周' },
  { key: '1m', label: '近1月' },
  { key: '3m', label: '近3月' },
  { key: '6m', label: '近半年' },
  { key: '1y', label: '近1年' },
  { key: '3y', label: '近3年' },
  { key: '5y', label: '近5年' },
];

const CATEGORIES: Array<{ key: CategoryKey; label: string }> = [
  { key: 'all', label: '市场' },
  { key: 'index', label: '指数' },
  { key: 'asset', label: '资产' },
  { key: 'etf', label: 'ETF' },
  { key: 'fund', label: '基金' },
];

const ETF_FILTERS: Array<{ key: EtfFilterKey; label: string }> = [
  { key: 'all', label: '全部' },
  { key: 'index', label: '指数ETF' },
  { key: 'sector', label: '行业ETF' },
];

const CATEGORY_KEYS = CATEGORIES.map((item) => item.key);
const RANGE_KEYS = RANGES.map((item) => item.key);
const ETF_FILTER_KEYS = ETF_FILTERS.map((item) => item.key);
const RISK_SORT_KEYS: SortKey[] = ['drawdown', 'ratio', 'winRate'];
const SORT_KEYS: SortKey[] = ['return', 'value', ...RISK_SORT_KEYS];
const SORT_DIRECTIONS: SortDirection[] = ['desc', 'asc'];
const VALUE_COLUMNS: Array<{ key: SortKey; label: string; title?: string }> = [
  { key: 'return', label: '涨跌幅' },
  { key: 'value', label: '现值' },
  { key: 'drawdown', label: '回撤', title: '区间最大回撤，按幅度大小排序' },
  { key: 'ratio', label: '收益回撤比', title: '区间收益 / 最大回撤绝对值；回撤为零时不计算' },
  { key: 'winRate', label: '胜率', title: '区间内上涨交易日占比，平盘日计入分母' },
];

function finiteOrNull(value: number | null | undefined): number | null {
  return value != null && Number.isFinite(value) ? value : null;
}

function historyConfigs(configs: IndexConfig[]) {
  return configs
    .map((item) => item.history)
    .filter((history): history is NonNullable<IndexConfig['history']> => history != null);
}

function marketConfigs(category: CategoryKey, etfFilter: EtfFilterKey) {
  if (category === 'fund') return [];
  if (category === 'index') return RANKING_INDICES;
  if (category === 'asset') return MARKET_ASSETS;
  if (category === 'etf') {
    if (etfFilter === 'index') return RANKING_INDEX_ETFS;
    if (etfFilter === 'sector') return RANKING_SECTOR_ETFS;
    return RANKING_ETFS;
  }
  return [...RANKING_INDICES, ...MARKET_ASSETS, ...RANKING_ETFS];
}

function marketReturnKey(item: IndexConfig) {
  return item.history ? `${item.history.source}:${item.history.symbol}` : '';
}

function shouldUseLatestCloseReturn(item: IndexConfig, quote: QuoteData | undefined, state: MarketStateData['state']) {
  if (!quote || quote.dateReliable === false) return true;
  if (!item.sinaSymbol.startsWith('gb_')) return false;
  if (state === 'live') return false;
  return Math.abs(quote.changePercent) < 0.005;
}

function latestSourceLabel(quote: QuoteData | undefined, state: MarketStateData['state']) {
  if (!quote) return '--';
  if (quote.dateReliable === false || !Number.isFinite(quote.price) || quote.price <= 0
    || !Number.isFinite(quote.changePercent)) return '待更新';
  // A fetch timestamp or date-only close cannot establish a live observation.
  if (state === 'live' && (!Number.isFinite(quote.fetchedAt)
    || !/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}(?::\d{2})?$/.test(quote.time))) return '待更新';
  const displayState = quoteDisplayState({ quote, marketState: state });
  if (displayState === 'live') return '开盘中';
  if (['stale', 'break', 'pre', 'post'].includes(displayState)) return displayStateLabel(displayState);
  return '收盘价';
}

function makeMarketItems(
  configs: IndexConfig[],
  category: RankingItem['category'],
  categoryLabel: string,
  range: RankingRangeKey,
  quotes: Map<string, QuoteData>,
  marketReturns: Map<string, MarketReturnSummary>,
  marketStates: Map<string, MarketStateData>,
): RankingItem[] {
  return configs.map((item) => {
    const quote = item.quoteMode === 'close' ? undefined : quotes.get(item.sinaSymbol);
    const state = marketStates.get(item.sinaSymbol)?.state ?? getMarketState(item.sinaSymbol);
    const summary = item.history ? marketReturns.get(marketReturnKey(item)) : undefined;
    const latestReturn = summary?.latest;
    const rangeReturn = range === 'today' ? null : displayRange(range, summary?.ranges?.[range as FundReturnRangeKey]);
    const useLatestCloseReturn = range === 'today'
      && latestReturn != null
      && shouldUseLatestCloseReturn(item, quote, state);
    const quoteDate = quote && quote.dateReliable !== false
      ? marketLocalDate(item.sinaSymbol, quote.regularTime ?? quote.time) ?? quote.time?.slice(0, 10) : undefined;
    // A live quote can still rank even if its separate daily-history feed is behind.
    const usesHistory = range !== 'today' || useLatestCloseReturn || !quote;
    const freshness = usesHistory ? summary?.freshness : quoteDate && summary?.freshness ? {
      latestDate: quoteDate,
      expectedDate: summary.freshness.expectedDate,
      stale: Boolean(summary.freshness.expectedDate && quoteDate < summary.freshness.expectedDate),
    } : undefined;
    const sourceLabel = freshness?.stale ? '待更新'
      : range !== 'today' ? '收盘价'
      : usesHistory ? (latestReturn ? '收盘价' : '--')
      : latestSourceLabel(quote, state);
    return {
      id: `${category}:${item.sinaSymbol}`,
      name: item.name,
      symbol: item.symbol,
      category,
      categoryLabel,
      freshness,
      historyTarget: { kind: 'market', item },
      returnPercent: range === 'today'
        ? (useLatestCloseReturn ? latestReturn.returnPercent : quote?.changePercent ?? latestReturn?.returnPercent ?? null)
        : rangeReturn?.returnPercent ?? null,
      currentValue: range === 'today'
        ? (useLatestCloseReturn ? latestReturn.endClose : quote?.price ?? latestReturn?.endClose ?? null)
        : rangeReturn?.endClose ?? summary?.endClose ?? null,
      maxDrawdownPercent: finiteOrNull(rangeReturn?.maxDrawdownPercent),
      winRatePercent: finiteOrNull(rangeReturn?.winRatePercent),
      startDate: range === 'today'
        ? (useLatestCloseReturn ? latestReturn.startDate : quoteDate ?? latestReturn?.startDate)
        : rangeReturn?.startDate,
      endDate: range === 'today'
        ? (useLatestCloseReturn ? latestReturn.endDate : quoteDate ?? latestReturn?.endDate)
        : rangeReturn?.endDate,
      sourceLabel,
      isLive: sourceLabel === '开盘中',
    };
  });
}

function makeFundItems(
  funds: FundEstimate[],
  range: RankingRangeKey,
): RankingItem[] {
  return funds.map((estimate) => {
    const officialNAV = estimate.officialNAV;
    const rangeReturn = range === 'today' ? null : displayRange(range, estimate.rangeReturns?.ranges?.[range as FundReturnRangeKey]);
    return {
      id: `fund:${estimate.fund.code}`,
      name: estimate.fund.name,
      symbol: estimate.fund.code,
      category: 'fund',
      categoryLabel: fundStrategyLabel(estimate.fund),
      historyTarget: { kind: 'fund', item: estimate.fund },
      strategy: estimate.fund.strategy,
      returnPercent: range === 'today' ? officialNAV?.officialChange ?? null : rangeReturn?.returnPercent ?? null,
      currentValue: range === 'today' ? officialNAV?.nav ?? null : rangeReturn?.endNav ?? officialNAV?.nav ?? null,
      maxDrawdownPercent: finiteOrNull(rangeReturn?.maxDrawdownPercent),
      winRatePercent: finiteOrNull(rangeReturn?.winRatePercent),
      startDate: range === 'today' ? officialNAV?.navDate : rangeReturn?.startDate,
      endDate: range === 'today' ? officialNAV?.navDate : rangeReturn?.endDate,
      sourceLabel: '确认净值',
      isLive: false,
    };
  });
}

function formatValue(value: number | null) {
  if (value == null || !Number.isFinite(value)) return '--';
  if (Math.abs(value) >= 1000) return value.toLocaleString('zh-CN', { maximumFractionDigits: 2 });
  if (Math.abs(value) >= 10) return value.toFixed(2);
  return value.toFixed(4);
}

function formatAsOf(item: RankingItem) {
  return item.endDate || item.startDate || '--';
}

function rankStyle(index: number) {
  if (index === 0) return styles.gold;
  if (index === 1) return styles.silver;
  if (index === 2) return styles.bronze;
  return '';
}

function sortableValue(item: RankingItem, sortKey: SortKey) {
  if (sortKey === 'winRate') return item.winRatePercent;
  if (sortKey === 'drawdown') return item.maxDrawdownPercent == null ? null : Math.abs(item.maxDrawdownPercent);
  if (sortKey === 'ratio') {
    if (item.returnPercent == null || !item.maxDrawdownPercent) return null;
    return finiteOrNull(item.returnPercent / Math.abs(item.maxDrawdownPercent));
  }
  return finiteOrNull(sortKey === 'value' ? item.currentValue : item.returnPercent);
}

function rankingValue(item: RankingItem, sortKey: SortKey) {
  return item.freshness?.stale ? null : finiteOrNull(sortableValue(item, sortKey));
}

function formatRiskMetric(value: number | null, suffix = '%') {
  if (value == null || !Number.isFinite(value)) return '--';
  return `${value.toFixed(2)}${suffix}`;
}

function nextDirection(currentKey: SortKey, currentDirection: SortDirection, nextKey: SortKey): SortDirection {
  if (currentKey === nextKey) return currentDirection === 'desc' ? 'asc' : 'desc';
  return 'desc';
}

function useMarketReturnRefreshTick() {
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const refresh = () => setTick(Date.now());
    return startAdaptivePolling(refresh, () => 15 * 60 * 1000);
  }, []);

  return tick;
}

export default function RankingPage({ funds }: Props) {
  const [range, setRange] = useState<RankingRangeKey>(() => choiceFromSearch(window.location.search, 'range', RANGE_KEYS, 'today'));
  const showRisk = range !== 'today';
  const [category, setCategory] = useState<CategoryKey>(() => choiceFromSearch(window.location.search, 'category', CATEGORY_KEYS, 'index'));
  const [etfFilter, setEtfFilter] = useState<EtfFilterKey>(() => choiceFromSearch(window.location.search, 'etf', ETF_FILTER_KEYS, 'all'));
  const [fundFilter, setFundFilter] = useState<FundFilter>(() => choiceFromSearch(window.location.search, 'strategy', FUND_FILTER_KEYS, 'all'));
  const [sortKey, setSortKey] = useState<SortKey>(() => choiceFromSearch(window.location.search, 'sort', showRisk ? SORT_KEYS : ['return', 'value'], 'return'));
  const [sortDirection, setSortDirection] = useState<SortDirection>(() => {
    const requestedSort = choiceFromSearch(window.location.search, 'sort', SORT_KEYS, 'return');
    if (!showRisk && RISK_SORT_KEYS.includes(requestedSort)) return 'desc';
    return choiceFromSearch(window.location.search, 'order', SORT_DIRECTIONS, 'desc');
  });
  const [marketReturns, setMarketReturns] = useState<Map<string, MarketReturnSummary>>(new Map());
  const [returnsLoading, setReturnsLoading] = useState(true);
  const [selectedHistory, setSelectedHistory] = useState<{
    target: RecentHistoryTarget; initialRange: HistoryRangeKey; asOf?: string;
  } | null>(null);
  const tableRef = useRef<HTMLElement>(null);
  useEffect(() => {
    const table = tableRef.current?.querySelector('table');
    const head = table?.tHead;
    if (!table || !head || !window.matchMedia) return;
    // The horizontal scroller contains CSS sticky positioning on both axes.
    // Translate only the real header so its controls and pinned columns stay in sync.
    const mobile = window.matchMedia('(max-width: 720px)');
    let frame = 0;
    const update = () => {
      frame = 0;
      const rect = table.getBoundingClientRect();
      const offset = Math.min(rect.height - head.offsetHeight, -rect.top);
      head.style.setProperty('--table-offset', `${Math.round(offset)}px`);
    };
    const schedule = () => {
      if (mobile.matches && !frame) frame = requestAnimationFrame(update);
    };
    const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(schedule) : null;
    observer?.observe(table);
    if (tableRef.current?.previousElementSibling) observer?.observe(tableRef.current.previousElementSibling);
    window.addEventListener('scroll', schedule, { passive: true });
    window.addEventListener('resize', schedule);
    schedule();
    return () => {
      observer?.disconnect();
      window.removeEventListener('scroll', schedule);
      window.removeEventListener('resize', schedule);
      if (frame) cancelAnimationFrame(frame);
    };
  }, [category, range]);
  const gesture = useRef<{ x: number; y: number; scrollLeft: number; moved: boolean } | null>(null);
  const refreshTick = useMarketReturnRefreshTick();
  const handledRefresh = useRef(refreshTick);
  const [quoteClock, setQuoteClock] = useState(Date.now);
  const shouldLoadFunds = category === 'fund';
  const fundData = useFundReturnData(funds, shouldLoadFunds, showRisk);
  const configs = useMemo(() => marketConfigs(category, etfFilter), [category, etfFilter]);
  const { quotes, marketStates, loading: marketLoading, error } =
    useRankingMarketData(!showRisk && !shouldLoadFunds, configs);

  useEffect(() => {
    if (range !== 'today' || category === 'fund') return;
    // Expire LIVE even when quote refreshes fail; this never fetches data.
    return startAdaptivePolling(() => setQuoteClock(Date.now()), () => 60_000);
  }, [range, category]);

  useEffect(() => {
    replaceSearchParams({
      category: category === 'index' ? null : category,
      range: range === 'today' ? null : range,
      etf: category === 'etf' && etfFilter !== 'all' ? etfFilter : null,
      strategy: category === 'fund' && fundFilter !== 'all' ? fundFilter : null,
      sort: sortKey === 'return' ? null : sortKey,
      order: sortDirection === 'desc' ? null : sortDirection,
    });
  }, [category, etfFilter, fundFilter, range, sortDirection, sortKey]);
  const selectedMarketConfigs = useMemo(() => historyConfigs(configs), [configs]);
  const selectedMarketConfigKey = useMemo(
    () => selectedMarketConfigs.map((config) => `${config.source}:${config.symbol}`).join('|'),
    [selectedMarketConfigs],
  );

  useEffect(() => {
    let cancelled = false;
    const force = refreshTick !== handledRefresh.current;
    handledRefresh.current = refreshTick;
    async function loadReturns() {
      if (selectedMarketConfigs.length === 0) {
        setReturnsLoading(false);
        return;
      }
      setReturnsLoading(true);
      const summaries = await fetchMarketReturnSummaries(selectedMarketConfigs, { force });
      if (!cancelled) {
        setMarketReturns((prev) => new Map([...prev, ...summaries]));
        setReturnsLoading(false);
      }
    }
    void loadReturns();
    return () => {
      cancelled = true;
    };
  }, [refreshTick, selectedMarketConfigKey, selectedMarketConfigs]);

  const items = useMemo(() => {
    const allItems = [
      ...makeMarketItems(RANKING_INDICES, 'index', '指数', range, quotes, marketReturns, marketStates),
      ...makeMarketItems(MARKET_ASSETS, 'asset', '资产', range, quotes, marketReturns, marketStates),
      ...makeMarketItems(RANKING_INDEX_ETFS, 'etf', '指数ETF', range, quotes, marketReturns, marketStates),
      ...makeMarketItems(RANKING_SECTOR_ETFS, 'etf', '行业ETF', range, quotes, marketReturns, marketStates),
      ...makeFundItems(fundData.fundEstimates, range),
    ];
    return allItems
      .filter((item) => (category === 'all' ? item.category !== 'fund' : item.category === category))
      .filter((item) => category !== 'fund' || matchesFundFilter(item, fundFilter))
      .filter((item) => (
        category !== 'etf' ||
        etfFilter === 'all' ||
        (etfFilter === 'index' ? item.categoryLabel === '指数ETF' : item.categoryLabel === '行业ETF')
      ))
      .sort((a, b) => {
        const aValue = rankingValue(a, sortKey);
        const bValue = rankingValue(b, sortKey);
        if (aValue == null && bValue == null) return a.name.localeCompare(b.name);
        if (aValue == null) return 1;
        if (bValue == null) return -1;
        return sortDirection === 'desc' ? bValue - aValue : aValue - bValue;
      });
  }, [category, etfFilter, fundFilter, fundData.fundEstimates, marketReturns, marketStates, quotes, quoteClock, range, sortDirection, sortKey]);

  const loading = category === 'fund'
    ? fundData.loading
    : marketLoading || (returnsLoading && marketReturns.size === 0);
  const showSkeleton = (loading || returnsLoading) && !items.some(item => item.returnPercent !== null);

  function updateSort(nextKey: SortKey) {
    setSortDirection((currentDirection) => nextDirection(sortKey, currentDirection, nextKey));
    setSortKey(nextKey);
  }

  function updateRange(nextRange: RankingRangeKey) {
    if (nextRange === 'today' && RISK_SORT_KEYS.includes(sortKey)) {
      setSortKey('return');
      setSortDirection('desc');
    }
    setRange(nextRange);
  }

  function sortLabel(label: string, key: SortKey) {
    if (sortKey !== key) return label;
    return `${label} ${sortDirection === 'desc' ? '↓' : '↑'}`;
  }

  function openHistory(event: MouseEvent<HTMLTableRowElement>, item: RankingItem) {
    // A scroll, drag, or text selection is not a request to open the row.
    if (event.detail !== 0 && (gesture.current?.moved
      || (gesture.current && tableRef.current?.scrollLeft !== gesture.current.scrollLeft)
      || window.getSelection()?.toString())) return;
    event.currentTarget.querySelector('button')?.focus({ preventScroll: true });
    setSelectedHistory({
      target: item.historyTarget,
      initialRange: range === 'today' ? '1m' : range,
      asOf: range === 'today' ? undefined : item.endDate,
    });
  }

  return (
    <main className={styles.page}>
      <section className={styles.toolbar}>
        <div className={`${styles.controlBlock} ${styles.categoryControl}`} aria-label="分类筛选">
          <div className={styles.segmented}>
            {CATEGORIES.map((item) => (
              <button
                key={item.key}
                type="button"
                aria-pressed={category === item.key}
                className={`${styles.segmentButton} ${category === item.key ? styles.segmentButtonActive : ''}`}
                onClick={() => setCategory(item.key)}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>
        {category === 'etf' && (
          <div className={`${styles.controlBlock} ${styles.subControl}`} aria-label="ETF类型筛选">
            <div className={styles.segmented}>
              {ETF_FILTERS.map((item) => (
                <button
                  key={item.key}
                  type="button"
                  aria-pressed={etfFilter === item.key}
                  className={`${styles.segmentButton} ${etfFilter === item.key ? styles.segmentButtonActive : ''}`}
                  onClick={() => setEtfFilter(item.key)}
                >
                  {item.label}
                </button>
              ))}
            </div>
          </div>
        )}
        {category === 'fund' && (
          <div className={`${styles.controlBlock} ${styles.subControl}`} role="group" aria-label="基金类型筛选">
            <div className={styles.segmented}>
              {FUND_FILTERS.map(item => (
                <button key={item.key} type="button"
                  aria-pressed={fundFilter === item.key}
                  className={`${styles.segmentButton} ${fundFilter === item.key ? styles.segmentButtonActive : ''}`}
                  onClick={() => setFundFilter(item.key)}>{item.label}</button>
              ))}
            </div>
          </div>
        )}
        <div className={`${styles.controlBlock} ${styles.rangeControl}`} aria-label="表现区间">
          <div className={`${styles.segmented} ${styles.desktopRanges}`}>
            {RANGES.map((item) => (
              <button
                key={item.key}
                type="button"
                aria-pressed={range === item.key}
                className={`${styles.segmentButton} ${range === item.key ? styles.segmentButtonActive : ''}`}
                onClick={() => updateRange(item.key)}
              >
                {item.label}
              </button>
            ))}
          </div>
          <div className={styles.mobileRange}>
            <select className={styles.rangeSelect} aria-label="近期时间区间" value={range}
              onPointerDown={event => { event.currentTarget.dataset.pointerFocus = 'true'; }}
              onKeyDown={event => { if (event.key !== 'Escape') delete event.currentTarget.dataset.pointerFocus; }}
              onBlur={event => { delete event.currentTarget.dataset.pointerFocus; }}
              onChange={event => updateRange(event.target.value as RankingRangeKey)}>
              {RANGES.map(item => <option key={item.key} value={item.key}>{item.label}</option>)}
            </select>
          </div>
        </div>
      </section>

      <DataNotice loading={showSkeleton} message="近期表现加载中..." error={category === 'fund' ? fundData.error : showRisk ? null : error} />
      <section ref={tableRef} className={styles.tableWrap} aria-label="近期表现表格" tabIndex={0}
        onPointerDown={event => {
          gesture.current = { x: event.clientX, y: event.clientY, scrollLeft: event.currentTarget.scrollLeft, moved: false };
        }}
        onPointerMove={event => {
          const current = gesture.current;
          if (current && Math.hypot(event.clientX - current.x, event.clientY - current.y) > 8) current.moved = true;
        }}
        onPointerCancel={() => { if (gesture.current) gesture.current.moved = true; }}>
        <table className={`${styles.table} ${showRisk ? styles.withRisk : ''}`} aria-label="近期表现">
          <colgroup>
            <col className={styles.rankCol} />
            <col className={styles.nameCol} />
            <col className={styles.returnCol} />
            <col className={styles.valueCol} />
            {showRisk && <>
              <col className={styles.riskCol} />
              <col className={styles.ratioCol} />
              <col className={styles.winRateCol} />
            </>}
            <col className={styles.statusCol} />
            <col className={styles.categoryCol} />
            <col className={styles.dateCol} />
          </colgroup>
          <thead>
            <tr>
              <th scope="col">排名</th>
              <th scope="col">名称</th>
              {VALUE_COLUMNS.filter(column => showRisk || !RISK_SORT_KEYS.includes(column.key)).map(column => (
                <th key={column.key} scope="col" className={styles.numericCell} aria-sort={sortKey === column.key ? (sortDirection === 'desc' ? 'descending' : 'ascending') : 'none'}>
                  <button
                    type="button"
                    title={column.title}
                    className={styles.sortHeaderButton}
                    onClick={() => updateSort(column.key)}
                  >
                    {sortLabel(column.label, column.key)}
                  </button>
                </th>
              ))}
              <th scope="col" className={styles.numericCell}>状态</th>
              <th scope="col" className={styles.categoryCell}>分类</th>
              <th scope="col" className={styles.numericCell}>截至</th>
            </tr>
          </thead>
          <tbody aria-busy={showSkeleton}>
            {showSkeleton && <TableSkeleton rows={items.length || 10} columns={showRisk ? 10 : 7} />}
            {!loading && items.length === 0 && (
              <tr>
                <td colSpan={showRisk ? 10 : 7} className={styles.empty}>暂无区间表现数据</td>
              </tr>
            )}
            {!showSkeleton && items.map((item, index) => {
              const tone = returnTone(item.returnPercent, styles.up, styles.down);
              const ranked = rankingValue(item, sortKey) != null;
              return (
                <tr key={item.id} className={styles.historyRow} onClick={event => openHistory(event, item)}>
                  <td><span className={`${styles.rank} ${ranked ? rankStyle(index) : ''}`}>{ranked ? `#${index + 1}` : '--'}</span></td>
                  <td className={styles.nameCell}>
                    <div className={styles.nameDetails}>
                      <div className={styles.nameContent}>
                        <button type="button" className={styles.nameButton} aria-label={`${item.name}走势`} aria-haspopup="dialog" title={item.name}>
                          <strong>{item.name}</strong>
                        </button>
                      </div>
                      <span className={styles.symbol}>{item.symbol}</span>
                      {item.isLive && <span className={styles.liveBadge} aria-label="实时行情"
                        title="盘中行情，可能存在短时延迟">LIVE</span>}
                    </div>
                  </td>
                  <td className={`${styles.numericCell} ${styles.percent} ${tone}`}>{formatReturn(item.returnPercent)}</td>
                  <td className={`${styles.numericCell} ${styles.value}`}>{formatValue(item.currentValue)}</td>
                  {showRisk && <>
                    <td className={`${styles.numericCell} ${styles.risk}`}>{formatRiskMetric(item.maxDrawdownPercent)}</td>
                    <td className={`${styles.numericCell} ${styles.ratio}`}>{formatRiskMetric(sortableValue(item, 'ratio'), '')}</td>
                    <td className={`${styles.numericCell} ${styles.winRate}`}>{formatRiskMetric(item.winRatePercent)}</td>
                  </>}
                  <td className={`${styles.numericCell} ${styles.source}`}>{item.sourceLabel}</td>
                  <td className={styles.categoryCell}><span className={styles.category}>{item.categoryLabel}</span></td>
                  <td className={`${styles.numericCell} ${styles.dateRange}`}>{formatAsOf(item)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </section>
      <p className={styles.note}>
        {showRisk
          ? '* 涨跌幅与风险指标使用同区间历史收盘价或官方净值；缺失数据以 -- 显示，数据以官方披露为准。'
          : '* 最新涨跌幅可能包含盘中行情；基金涨跌幅使用已披露官方净值。数据可能存在延迟或误差，以官方披露为准。'}
      </p>
      {items.some(item => item.freshness?.stale) && <p role="note" className={styles.note}>* 待更新数据保留实际数值和日期，不参与排名；更新后自动恢复。</p>}
      {selectedHistory && <RecentHistoryModal {...selectedHistory} onClose={() => setSelectedHistory(null)} />}
    </main>
  );
}
