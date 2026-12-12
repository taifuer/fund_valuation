import { lazy, memo, Suspense, useEffect, useState } from 'react';
import { formatReturn, returnTone } from '../historyMetrics';
import type {
  Fund,
  FundEstimateProjection,
  MarketStateData,
  QuoteData,
} from '../types';
import type { FundEstimate } from '../hooks/useQuotes';
import { overnightIsCurrent, quoteDisplayTime } from '../displayStatus';
import { useQuoteExpiry } from '../hooks/useQuoteExpiry';
import { choiceFromSearch, expandedFundCodeFromPathname, replaceSearchParams } from '../routing';
import styles from './FundCard.module.css';

const HoldingsTable = lazy(() => import('./HoldingsTable'));
const FundHoldingsPanel = lazy(() => import('./FundHoldingsPanel'));
const FundNavTable = lazy(() => import('./FundNavTable'));
const FundHistoryChart = lazy(() => import('./FundHistoryChart'));
const FundProfilePanel = lazy(() => import('./FundProfilePanel'));

// Module-level empty Map so the default prop keeps a stable reference (a fresh
// `new Map()` default would defeat React.memo).
const EMPTY_MARKET_STATES: Map<string, MarketStateData> = new Map();

interface Props {
  fund: Fund;
  estimate?: FundEstimate;
  rank: number;
  sortMode: 'pending' | 'preview' | 'official';
  loading: boolean;
  marketStates?: Map<string, MarketStateData>;
  onRemove?: (fund: Fund) => void;
  /** When provided, expansion is controlled by the parent and URL state. */
  expanded?: boolean;
  onExpandedChange?: (code: string, expanded: boolean) => void;
}

const RANK_STYLE: Record<number, string> = {
  1: 'gold',
  2: 'silver',
  3: 'bronze',
};

type FundTab = 'holdings' | 'nav' | 'trend' | 'profile';

function FundDetails({
  fund,
  estimate,
  projection,
  activeTab,
  onTabChange,
  marketStates,
  estimateEnabled,
  projectionRequired,
}: {
  fund: Fund;
  estimate?: FundEstimate;
  projection: FundEstimateProjection | null;
  activeTab: FundTab;
  onTabChange: (tab: FundTab) => void;
  marketStates: Map<string, MarketStateData>;
  estimateEnabled: boolean;
  projectionRequired: boolean;
}) {
  return (
    <div className={styles.expanded}>
      <div className={styles.tabs}>
        <div className={styles.tabGroup} role="group" aria-label="基金详情视图">
          {estimateEnabled && <button
            type="button"
            className={`${styles.tabButton} ${activeTab === 'holdings' ? styles.tabButtonActive : ''}`}
            aria-pressed={activeTab === 'holdings'}
            onClick={() => onTabChange('holdings')}
          >
            持仓
          </button>}
          <button
            type="button"
            className={`${styles.tabButton} ${activeTab === 'nav' ? styles.tabButtonActive : ''}`}
            aria-pressed={activeTab === 'nav'}
            onClick={() => onTabChange('nav')}
          >
            净值
          </button>
          <button
            type="button"
            className={`${styles.tabButton} ${activeTab === 'trend' ? styles.tabButtonActive : ''}`}
            aria-pressed={activeTab === 'trend'}
            onClick={() => onTabChange('trend')}
          >
            走势
          </button>
          <button
            type="button"
            className={`${styles.tabButton} ${activeTab === 'profile' ? styles.tabButtonActive : ''}`}
            aria-pressed={activeTab === 'profile'}
            onClick={() => onTabChange('profile')}
          >
            资料
          </button>
        </div>
      </div>
      <Suspense fallback={<div className={styles.tabLoading}>详情加载中...</div>}>
        {activeTab === 'holdings' && (estimate?.holdingsQuotes.length ? (
          <HoldingsTable
            holdings={fund.holdings}
            quotes={estimate.holdingsQuotes}
            computedChange={estimate.computedChange}
            normalizedChange={estimate.normalizedChange}
            quoteCoverage={estimate.quoteCoverage}
            totalConfiguredWeight={estimate.totalConfiguredWeight}
            missingQuoteCount={estimate.missingQuoteCount}
            staleQuoteCount={estimate.staleQuoteCount}
            missingFxCount={estimate.missingFxCount}
            currencyChanges={estimate.currencyChanges}
            projection={projection}
            disclosure={estimate.projections?.holdingDisclosure}
            marketStates={marketStates}
            estimateEnabled={estimateEnabled}
            projectionRequired={projectionRequired}
          />
        ) : (
          <FundHoldingsPanel fund={fund} projection={projection} marketStates={marketStates} />
        ))}
        {activeTab === 'nav' && <FundNavTable fundCode={fund.code} />}
        {activeTab === 'trend' && <FundHistoryChart fundCode={fund.code} />}
        {activeTab === 'profile' && (
          <FundProfilePanel fundCode={fund.code} fallbackProfile={fund.profile} strategy={fund.strategy} trackingIndex={fund.trackingIndex}
            shareClass={fund.shareClass} navCurrency={fund.navCurrency} />
        )}
      </Suspense>
    </div>
  );
}

// Format YYYY-MM-DD → MM/DD
function formatDate(yyyymmdd: string): string {
  if (!yyyymmdd) return '';
  const m = yyyymmdd.match(/^\d{4}-(\d{2})-(\d{2})$/);
  if (m) return `${m[1]}/${m[2]}`;
  return yyyymmdd;
}

function formatAsOf(timestamp: number): string {
  if (!Number.isFinite(timestamp) || timestamp <= 0) return '';
  const parts = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(new Date(timestamp));
  const value = (type: string) => parts.find((part) => part.type === type)?.value ?? '';
  return `${value('month')}/${value('day')} ${value('hour')}:${value('minute')}`;
}

function estimateTimeLabel(quotes: QuoteData[]): string | null {
  const candidates = quotes
    .map(quoteDisplayTime)
    .filter(item => item.label)
    .sort((a, b) => b.sort.localeCompare(a.sort));
  return candidates[0]?.label ?? null;
}

const FundCard = memo(function FundCard({
  fund,
  estimate,
  rank,
  sortMode,
  loading,
  marketStates = EMPTY_MARKET_STATES,
  onRemove,
  expanded: controlledExpanded,
  onExpandedChange,
}: Props) {
  const [internalExpanded, setInternalExpanded] = useState(false);
  const expanded = controlledExpanded ?? internalExpanded;
  const defaultTab = fund.estimateMode === 'official' ? 'nav' : 'holdings';
  const readTab = () => expandedFundCodeFromPathname(window.location.pathname) === fund.code
    ? choiceFromSearch(window.location.search, 'tab', fund.estimateMode === 'official'
      ? ['nav', 'trend', 'profile'] as const : ['holdings', 'nav', 'trend', 'profile'] as const, defaultTab)
    : defaultTab;
  const [activeTab, setActiveTab] = useState<FundTab>(readTab);
  useEffect(() => {
    if (!expanded) return;
    const sync = () => setActiveTab(readTab());
    sync();
    window.addEventListener('popstate', sync);
    return () => window.removeEventListener('popstate', sync);
  }, [expanded, fund.code, fund.estimateMode]);
  function changeTab(tab: FundTab) {
    setActiveTab(tab);
    if (expandedFundCodeFromPathname(window.location.pathname) === fund.code) {
      replaceSearchParams({ tab });
    }
  }
  function toggleExpanded() {
    const next = !expanded;
    if (controlledExpanded == null) setInternalExpanded(next);
    onExpandedChange?.(fund.code, next);
  }
  const rankStyle = RANK_STYLE[rank];
  const officialOnly = fund.estimateMode === 'official';
  useQuoteExpiry(estimate?.projections?.preview?.overnightUntil);
  const compositeBenchmark = Boolean(fund.benchmark?.components?.length);
  const titleNode = (
    <div className={styles.topRow}>
      <span className={styles.name}>{fund.name}<span className={styles.code}>{fund.code}</span></span>
    </div>
  );
  const cardClassName = [
    styles.card,
    onRemove ? styles.cardRemovable : '',
  ].filter(Boolean).join(' ');
  const rankNode = (
    <div className={styles.rankGroup}>
      <div className={`${styles.rankNumber} ${rankStyle ? styles[rankStyle] : ''}`}>#{rank}</div>
    </div>
  );

  if (loading) {
    return <div className={styles.skeleton} style={{ height: 96, width: '100%' }} />;
  }

  if (!estimate || !estimate.officialNAV) {
    return (
      <div id={`fund-${fund.code}`} className={cardClassName}>
        <div
          className={styles.cardToggle}
          role="button"
          tabIndex={0}
          aria-expanded={expanded}
          aria-label={`${fund.name} ${fund.code}，${expanded ? '收起详情' : '展开详情'}`}
          onClick={toggleExpanded}
          onKeyDown={(event) => {
            if (event.key === 'Enter' || event.key === ' ' || event.key === 'Spacebar') {
              event.preventDefault();
              toggleExpanded();
            }
          }}
        >
          {rankNode}
          <div className={styles.main}>
            {titleNode}
            <div className={`${styles.dualNav} ${officialOnly ? styles.officialOnlyNav : ''}`}>
              <div className={`${styles.navBox} ${styles.primaryNavBox}`}>
                <span className={styles.navKindLabel}>{officialOnly ? '官方净值' : '基金数据'}</span>
                <span className={styles.navBoxValue}>--</span>
                <span className={styles.navBoxChange}>暂无数据</span>
                {officialOnly && <span className={styles.officialOnlyTag}>仅官方净值</span>}
              </div>
            </div>
          </div>
        </div>
        {onRemove && (
          <button
            type="button"
            className={styles.removeButton}
            aria-label={`删除 ${fund.name}`}
            onClick={(event) => {
              event.stopPropagation();
              onRemove(fund);
            }}
          >
            ×
          </button>
        )}
        {expanded && (
          <FundDetails
            fund={fund}
            estimate={estimate}
            projection={null}
            activeTab={activeTab}
            onTabChange={changeTab}
            marketStates={marketStates}
            estimateEnabled={!officialOnly}
            projectionRequired={compositeBenchmark}
          />
        )}
      </div>
    );
  }

  const {
    officialNAV,
    normalizedChange,
    normalizedNAV,
    estimateState: legacyEstimateState,
  } = estimate;
  const requestedProjection = officialOnly
    ? null
    : sortMode === 'preview'
    ? estimate.projections?.preview
    : estimate.projections?.pending;
  const projection = officialOnly
    ? null
    : requestedProjection
      ?? estimate.projections?.pending
      ?? estimate.projections?.preview
      ?? null;
  const displayNav = projection?.estimatedNav ?? (compositeBenchmark ? null : normalizedNAV);
  const displayChange = projection?.changePercent ?? (compositeBenchmark ? 0 : normalizedChange);
  const unavailableEstimateLabel = compositeBenchmark && !projection ? '代理准备中' : '数据不足';
  const phase = projection?.phase ?? legacyEstimateState;
  const displayState = phase === 'OVERNIGHT' && !overnightIsCurrent(projection?.overnightUntil) ? 'STALE' : phase;
  const estimateKindLabel = projection
    ? `${formatDate(projection.targetDate)} ${projection.kind === 'pending' ? '待公布' : '实时参考'}`
    : '实时估算';
  const officialKindLabel = `${formatDate(officialNAV.navDate)} 已出净值`;
  const estimateReturn = displayNav == null ? null : displayChange;
  const estimateTone = returnTone(estimateReturn, styles.up, styles.down);
  const officialTone = returnTone(officialNAV.officialChange, styles.up, styles.down);
  const estBoxCls = returnTone(estimateReturn, styles.estimateBox, styles.estimateBoxDown);
  const officialBoxCls = returnTone(officialNAV.officialChange, styles.estimateBox, styles.estimateBoxDown);
  const estimateIsPrimary = !officialOnly && sortMode !== 'official';
  const tagCls = displayState === 'LIVE'
    ? styles.estLiveTagUp
    : displayState === 'PRE' || displayState === 'POST' || displayState === 'OVERNIGHT'
      ? styles.estLiveTagExtended
    : displayState === 'PARTIAL'
      ? styles.estLiveTagPartial
      : styles.estLiveTagClosed;
  const estimateStateLabel = {
    LIVE: '实时',
    PRE: '盘前',
    POST: '盘后',
    OVERNIGHT: '夜盘',
    STALE: '延迟',
    PARTIAL: '部分',
    CLOSED: '已收盘',
  }[displayState];
  const timeLabel = projection
    ? (projection.kind === 'preview' ? formatAsOf(projection.quoteAsOf ?? projection.asOf) : '')
    : estimateTimeLabel(estimate.holdingsQuotes);
  return (
    <div id={`fund-${fund.code}`} className={cardClassName}>
      <div
        className={styles.cardToggle}
        role="button"
        tabIndex={0}
        aria-expanded={expanded}
        aria-label={`${fund.name} ${fund.code}，${expanded ? '收起详情' : '展开详情'}`}
        onClick={toggleExpanded}
        onKeyDown={(event) => {
          if (event.key === 'Enter' || event.key === ' ' || event.key === 'Spacebar') {
            event.preventDefault();
            toggleExpanded();
          }
        }}
      >
        {rankNode}
        <div className={styles.main}>
          {titleNode}

          <div className={`${styles.dualNav} ${officialOnly ? styles.officialOnlyNav : ''}`}>
          {/* T-day: Live estimate */}
          {!officialOnly && (
            <div
              className={`${styles.navBox} ${styles.estimateNavBox} ${estimateIsPrimary ? `${styles.primaryNavBox} ${estBoxCls}` : styles.secondaryNavBox}`}
              role="group"
              aria-label={`${estimateKindLabel}（含汇率），状态${estimateStateLabel}`}
            >
              <span className={`${styles.navKindLabel} ${styles.estimateKindLabel}`}>{estimateKindLabel}
                {projection?.quality?.status === 'limited' && <sup className={styles.qualityNote}
                  title="部分估算输入受限，详情见持仓说明" aria-label="估算输入受限">*</sup>}
              </span>
              <span className={`${styles.navBoxValue} ${estimateTone}`}>
                {displayNav !== null ? displayNav.toFixed(4) : '--'}
              </span>
              <span className={`${styles.navBoxChange} ${estimateTone}`}>
                {displayNav !== null ? formatReturn(displayChange) : unavailableEstimateLabel}
              </span>
              <span className={`${styles.estLiveTag} ${tagCls}`}>{estimateStateLabel}</span>
              <span className={styles.navDataTime} title={projection ? `行情时间为北京时间；快照计算时间 ${formatAsOf(projection.asOf)}` : '北京时间'}>{timeLabel ?? ''}</span>
            </div>
          )}

          {/* Latest disclosed official NAV. QDII publication may lag by more than one day. */}
          <div
            className={`${styles.navBox} ${styles.officialNavBox} ${officialOnly ? `${styles.primaryNavBox} ${officialBoxCls}` : estimateIsPrimary ? styles.secondaryNavBox : `${styles.primaryNavBox} ${officialBoxCls}`}`}
            role="group"
            aria-label={officialKindLabel}
          >
            <span className={styles.navKindLabel}>{officialKindLabel}</span>
            <span className={`${styles.navBoxValue} ${officialOnly || !estimateIsPrimary ? officialTone : ''}`}>
              {officialNAV.nav.toFixed(4)}
            </span>
            <span className={`${styles.navBoxChange} ${officialTone}`}>
              {formatReturn(officialNAV.officialChange)}
            </span>
            {officialOnly && <span className={styles.officialOnlyTag}>仅官方净值</span>}
          </div>
          </div>
        </div>
      </div>

      {onRemove && (
        <button
          type="button"
          className={styles.removeButton}
          aria-label={`删除 ${fund.name}`}
          onClick={(event) => {
            event.stopPropagation();
            onRemove(fund);
          }}
        >
          ×
        </button>
      )}

      {expanded && (
        <FundDetails
          fund={fund}
          estimate={estimate}
          projection={projection}
          activeTab={activeTab}
          onTabChange={changeTab}
          marketStates={marketStates}
          estimateEnabled={!officialOnly}
          projectionRequired={compositeBenchmark}
        />
      )}
    </div>
  );
});

export default FundCard;
