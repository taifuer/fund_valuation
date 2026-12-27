import { useEffect, useMemo, useRef, useState, memo } from 'react';
import type { QuoteData, IndexConfig, MarketReturnSummary, MarketStateData } from '../types';
import { marketLocalDate } from '../marketHours';
import { displayRange, formatReturn, returnTone } from '../historyMetrics';
import { INDICES, MARKET_ASSETS, ETF_ASSETS } from '../constants';
import { fetchMarketReturnSummaries } from '../api';
import {
  displayStateLabel,
  quoteDisplayState,
  quoteDisplayTime,
  quoteMarketState,
  type QuoteDisplayState,
} from '../displayStatus';
import MarketHistoryModal from './MarketHistoryModal';
import DataNotice from './DataNotice';
import { shouldUseFuturesQuote } from './IndexCards.logic';
import styles from './IndexCards.module.css';

interface Props {
  quotes: Map<string, QuoteData>;
  marketStates?: Map<string, MarketStateData>;
  loading: boolean;
  error?: string | null;
}

const EMPTY_MARKET_STATES: Map<string, MarketStateData> = new Map();

interface SelectedHistory {
  item: IndexConfig;
  quote: QuoteData;
}

const COLLAPSED_GROUPS_KEY = 'fund_valuation:collapsed_market_groups';

const GROUPS = [
  { title: 'A股', symbols: ['sh000001', 'sz399006', 'sh000300', 'sh000905'], cols: 'grid4' },
  { title: '美股', symbols: ['gb_ixic', 'gb_ndx', 'gb_inx', 'gb_dji'], cols: 'grid4' },
  { title: '亚太', symbols: ['hkHSI', 'int_nikkei', 'b_KOSPI', 'b_TWSE'], cols: 'grid4' },
  { title: '资产', symbols: ['hf_GC', 'hf_SI', 'hf_CL', 'fx_sbtcusd'], cols: 'grid4' },
  { title: 'ETF', symbols: ['sz159695', 'sz159558', 'sz159326', 'sz159770', 'sz159755', 'sz159206', 'sh510170', 'sh512890'], cols: 'grid4' },
] as const;

function readCollapsedGroups(): Record<string, boolean> {
  try {
    const raw = window.localStorage.getItem(COLLAPSED_GROUPS_KEY);
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

function writeCollapsedGroups(value: Record<string, boolean>) {
  try {
    window.localStorage.setItem(COLLAPSED_GROUPS_KEY, JSON.stringify(value));
  } catch { /* skip */ }
}

function Card({
  idx,
  data,
  futuresData,
  ytdReturn,
  marketStates,
  loading,
  onOpenHistory,
}: {
  idx: IndexConfig;
  data?: QuoteData;
  futuresData?: QuoteData;
  ytdReturn?: MarketReturnSummary;
  marketStates: Map<string, MarketStateData>;
  loading: boolean;
  onOpenHistory?: (quote: QuoteData) => void;
}) {
  const wasUsingFuturesRef = useRef(false);
  const state = quoteMarketState(idx.sinaSymbol, marketStates);
  const futuresState = idx.futures
    ? quoteMarketState(idx.futures.sinaSymbol, marketStates)
    : 'closed';
  const useFutures = shouldUseFuturesQuote({
    spot: data,
    futures: futuresData,
    spotState: state,
    futuresState,
    wasUsingFutures: wasUsingFuturesRef.current,
  });
  useEffect(() => {
    wasUsingFuturesRef.current = useFutures;
  }, [useFutures]);

  if (loading && !data && !futuresData) {
    return (
      <div className={`${styles.card} ${idx.history ? styles.cardClickable : ''}`}>
        <div className={styles.label}>{idx.name}</div>
        <div className={styles.skeleton} style={{ height: 24, width: 90, margin: '4px auto' }} />
        <div className={styles.skeleton} style={{ height: 14, width: 60, margin: '3px auto 0' }} />
      </div>
    );
  }
  const displayData = useFutures && futuresData ? futuresData : data;
  if (!displayData) {
    return (
      <div className={`${styles.card} ${idx.history ? styles.cardClickable : ''}`}>
        <span className={`${styles.state} ${styles.stateStale}`}>无行情</span>
        <div className={styles.label}>{idx.name}</div>
        <div className={styles.price}>--</div>
        <div className={styles.change}>--</div>
        <span className={styles.quoteDate}>--</span>
      </div>
    );
  }
  const change = displayData.changePercent;
  const activeState = useFutures && idx.futures ? futuresState : state;
  const displayState = quoteDisplayState({
    quote: displayData,
    marketState: activeState,
    futuresLive: useFutures,
  });
  // Sources like Sina int_nikkei omit the date, so the parser stamps the quote
  // with the fetch time (today). On a closed/holiday market that mislabels a
  // prior-day close as "today's close". When the quote date is unreliable,
  // re-stamp it with the market's last trading day so the displayed date
  // reflects the day the price actually reflects.
  const lastTradingDay = !useFutures
    ? (marketStates.get(idx.sinaSymbol)?.lastTradingDay ?? null)
    : null;
  const datedQuote = displayData.dateReliable === false && lastTradingDay
    ? { ...displayData, time: lastTradingDay }
    : displayData;
  const displayTime = quoteDisplayTime(datedQuote);
  const settled = ['closed', 'holiday', 'weekend'].includes(displayState);
  const tradeDate = settled && !useFutures && !idx.sinaSymbol.startsWith('hf_')
    ? marketLocalDate(idx.sinaSymbol, datedQuote.time) ?? datedQuote.time.slice(0, 10) : null;
  const hasTradeDate = tradeDate && /^\d{4}-\d\d-\d\d$/.test(tradeDate);

  function stateClassName(currentState: QuoteDisplayState): string {
    if (currentState === 'futuresLive') return styles.stateFutures;
    if (currentState === 'live' || currentState === 'pre' || currentState === 'post') return styles.stateLive;
    if (currentState === 'stale') return styles.stateStale;
    return styles.stateClosed;
  }

  return (
    <button
      type="button"
      className={`${styles.card} ${idx.history ? styles.cardClickable : ''}`}
      onClick={() => onOpenHistory?.(displayData)}
      disabled={!idx.history}
    >
      <span
        className={`${styles.state} ${stateClassName(displayState)}`}
      >
        {displayStateLabel(displayState)}
      </span>
      <div className={styles.label}>{useFutures ? idx.futures?.label : idx.name}</div>
      <div className={styles.price}>{displayData.price.toLocaleString()}</div>
      <div className={`${styles.change} ${returnTone(change, styles.up, styles.down, styles.neutral)}`}>
        {formatReturn(change)}
      </div>
      <div className={styles.cardMeta}>
        {ytdReturn && (
          <span className={styles.ytdReturn}>
            今年 {formatReturn(displayRange('ytd', ytdReturn)?.returnPercent ?? null)}
          </span>
        )}
        <span className={`${styles.quoteDate} ${displayTime.estimated ? styles.quoteDateEstimated : ''}`}
          title={displayTime.estimated ? '最近交易日' : `行情时间（北京）${displayData.time}`}>
          {hasTradeDate ? `交易日 ${tradeDate.slice(5).replace('-', '/')}` : displayTime.label}
        </span>
      </div>
    </button>
  );
}

const IndexCards = memo(function IndexCards({ quotes, marketStates = EMPTY_MARKET_STATES, loading, error }: Props) {
  const [selectedHistory, setSelectedHistory] = useState<SelectedHistory | null>(null);
  const [collapsedGroups, setCollapsedGroups] = useState<Record<string, boolean>>(readCollapsedGroups);
  const [marketReturns, setMarketReturns] = useState<Map<string, MarketReturnSummary>>(new Map());
  const cards = useMemo(() => [...INDICES, ...MARKET_ASSETS, ...ETF_ASSETS], []);

  useEffect(() => {
    const configs = cards.map((item) => item.history).filter((item): item is NonNullable<IndexConfig['history']> => item != null);
    let cancelled = false;
    fetchMarketReturnSummaries(configs).then((data) => {
      if (!cancelled) setMarketReturns(data);
    });
    return () => {
      cancelled = true;
    };
  }, [cards]);

  function toggleGroup(title: string) {
    setCollapsedGroups((prev) => {
      const next = { ...prev, [title]: !prev[title] };
      writeCollapsedGroups(next);
      return next;
    });
  }

  return (
    <div className={styles.container}>
      <DataNotice loading={loading && quotes.size === 0} message="行情数据加载中..." error={error} />
      {GROUPS.map((g) => (
        <div key={g.title}>
          <button
            type="button"
            className={styles.sectionToggle}
            aria-expanded={!collapsedGroups[g.title]}
            onClick={() => toggleGroup(g.title)}
          >
            <span className={styles.toggleIcon}>{collapsedGroups[g.title] ? '+' : '-'}</span>
            <span>{g.title}</span>
            <span className={styles.groupCount}>· {g.symbols.length}</span>
          </button>
          {!collapsedGroups[g.title] && (
            <div className={`${styles.grid} ${styles[g.cols]}`}>
              {g.symbols.map((sym) => {
                const idx = cards.find((i) => i.sinaSymbol === sym)!;
                return (
                  <Card
                    key={sym}
                    idx={idx}
                    data={quotes.get(sym)}
                    futuresData={idx.futures ? quotes.get(idx.futures.sinaSymbol) : undefined}
                    ytdReturn={idx.history ? marketReturns.get(`${idx.history.source}:${idx.history.symbol}`) : undefined}
                    marketStates={marketStates}
                    loading={loading}
                    onOpenHistory={idx.history ? (quote) => setSelectedHistory({ item: idx, quote }) : undefined}
                  />
                );
              })}
            </div>
          )}
        </div>
      ))}
      {selectedHistory && (
        <MarketHistoryModal
          item={selectedHistory.item}
          currentQuote={selectedHistory.quote}
          onClose={() => setSelectedHistory(null)}
        />
      )}
    </div>
  );
});

export default IndexCards;
