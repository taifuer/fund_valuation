import { useState } from 'react';
import { formatReturn as signedPercent, returnTone } from '../historyMetrics';
import type { FundEstimateProjection, Holding, MarketStateData, QuoteData } from '../types';
import {
  displayStateLabel,
  formatQuoteTime,
  overnightIsCurrent,
  quoteDisplayState,
  quoteDisplayTime,
  quoteMarketState,
  type QuoteDisplayState,
} from '../displayStatus';
import { isHoldingQuoteSupported } from '../quoteCapabilities';
import { useQuoteExpiry } from '../hooks/useQuoteExpiry';
import styles from './HoldingsTable.module.css';

interface Props {
  holdings: Holding[];
  quotes: QuoteData[];
  computedChange: number;
  normalizedChange: number;
  quoteCoverage: number;
  totalConfiguredWeight: number;
  missingQuoteCount: number;
  staleQuoteCount: number;
  missingFxCount: number;
  currencyChanges: Record<string, number>;
  projection?: FundEstimateProjection | null;
  marketStates?: Map<string, MarketStateData>;
  estimateEnabled?: boolean;
  projectionRequired?: boolean;
}

function stateClassName(state: QuoteDisplayState): string {
  if (state === 'live') return styles.stateLive;
  if (state === 'pre' || state === 'post' || state === 'overnight' || state === 'futuresLive') return styles.stateExtended;
  if (state === 'stale') return styles.stateStale;
  return styles.stateClosed;
}

function shortDate(value: string): string {
  const match = value.match(/^\d{4}-(\d{2})-(\d{2})$/);
  return match ? `${match[1]}/${match[2]}` : value;
}


export function formatHoldingPeriod(holdings: Holding[]): string {
  const reportDates = holdings
    .map((holding) => holding.reportDate ?? '')
    .filter((value) => /^\d{4}-\d{2}-\d{2}$/.test(value))
    .sort();
  const reportDate = reportDates[reportDates.length - 1];
  if (!reportDate) return '持仓数据：参考配置（暂无有效季度披露日期）';

  const [year, month, day] = reportDate.split('-').map(Number);
  const quarter = Math.ceil(month / 3);
  const quarterLabel = ['', '一', '二', '三', '四'][quarter];
  return `持仓数据：${year}年第${quarterLabel}季度（截至${year}年${month}月${day}日）`;
}

export default function HoldingsTable({
  holdings,
  quotes,
  computedChange,
  normalizedChange,
  quoteCoverage,
  totalConfiguredWeight,
  missingQuoteCount,
  staleQuoteCount,
  missingFxCount,
  currencyChanges,
  projection = null,
  marketStates = new Map(),
  estimateEnabled = true,
  projectionRequired = false,
}: Props) {
  const [showAll, setShowAll] = useState(false);
  const displayedHoldings = showAll ? holdings : holdings.slice(0, 20);
  const quoteMap = new Map(quotes.map((q) => [q.symbol, q]));
  const contributionMap = new Map(
    (projection?.holdingContributions ?? []).map((item) => [item.sinaSymbol, item]),
  );
  const deadlines = projection?.holdingContributions?.map(item => item.priceInput?.overnightUntil)
    ?? quotes.map(quote => quote.overnightUntil);
  const now = Date.now();
  useQuoteExpiry(deadlines.reduce<number | undefined>((next, t) =>
    t && t > now && (!next || t < next) ? t : next, undefined));
  const coveragePct = projection
    ? projection.coverage * 100
    : totalConfiguredWeight > 0 ? (quoteCoverage / totalConfiguredWeight) * 100 : 0;
  const estimateChange = projection?.changePercent ?? normalizedChange;
  const holdingContribution = projection?.holdingContributionPercent ?? computedChange;
  const residualContribution = projection?.residualContributionPercent ?? 0;
  const calibrationContribution = projection?.calibrationContributionPercent ?? 0;
  const holdingPeriod = formatHoldingPeriod(holdings);
  const unsupportedQuoteCount = holdings.filter((holding) => (
    !isHoldingQuoteSupported(holding.sinaSymbol, holding.quoteSupported)
  )).length;
  const unavailableQuoteCount = Math.max(missingQuoteCount - unsupportedQuoteCount, 0);

  return (
    <div className={styles.container} onClick={(e) => e.stopPropagation()}>
      <div className={styles.scroll} tabIndex={0} role="region" aria-label="持仓明细">
      <table className={styles.table}>
        <colgroup>
          <col className={styles.colStock} />
          <col className={styles.colWeight} />
          <col className={styles.colChange} />
          <col className={styles.colContrib} />
          <col className={styles.colPrice} />
          <col className={styles.colCurrency} />
          <col className={styles.colFx} />
          <col className={styles.colDate} />
          <col className={styles.colState} />
        </colgroup>
        <thead>
          <tr>
            <th>股票</th>
            <th className={styles.right}>权重</th>
            <th className={styles.right}>涨跌幅</th>
            <th className={styles.right}>贡献</th>
            <th className={styles.right}>现价</th>
            <th className={styles.right}>币种</th>
            <th className={styles.right}>汇率</th>
            <th className={styles.right} title="行情时间（北京时间）">日期</th>
            <th className={styles.right}>状态</th>
          </tr>
        </thead>
        <tbody>
          {displayedHoldings.map((h) => {
            const quoteSupported = isHoldingQuoteSupported(h.sinaSymbol, h.quoteSupported);
            const contribution = contributionMap.get(h.sinaSymbol);
            const excluded = estimateEnabled && projectionRequired && !contribution;
            const q = quoteSupported && !excluded ? quoteMap.get(h.sinaSymbol) : undefined;
            const priceChange = contribution?.priceChangePercent ?? q?.changePercent ?? null;
            const fxChange = contribution?.fxChangePercent ?? currencyChanges[h.currency] ?? 0;
            const rmbChange = priceChange == null
              ? 0
              : ((1 + priceChange / 100) * (1 + fxChange / 100) - 1) * 100;
            const contrib = estimateEnabled
              ? contribution?.contributionPercent ?? (excluded ? null : q ? rmbChange * h.weight : 0)
              : null;
            const marketState = quoteMarketState(h.sinaSymbol, marketStates);
            const displayState = q ? quoteDisplayState({ quote: q, marketState }) : marketState;
            const input = contribution?.priceInput;
            const effectiveState: QuoteDisplayState = contribution
              ? input?.stale || (input?.session === 'overnight' && !overnightIsCurrent(input.overnightUntil))
                ? 'stale' : input?.session ?? 'closed'
              : displayState;
            const displayTime = contribution
              ? { label: input?.time ? formatQuoteTime(input.time) : shortDate(projection?.targetDate ?? ''), estimated: !input?.time }
              : q && quoteSupported
              ? quoteDisplayTime(q)
              : null;
            const displayPrice = contribution?.targetPrice ?? q?.price ?? null;
            const hasValue = contribution != null || q != null;
            return (
              <tr key={h.symbol}>
                <td className={styles.stockCell}>
                  <div className={styles.stockContent}>
                    <span className={styles.symbol}>{h.symbol}</span>
                    <span className={styles.stockName}>{h.name}</span>
                  </div>
                </td>
                <td className={styles.right}>{(h.weight * 100).toFixed(h.weight < 0.01 ? 2 : 1)}%</td>
                <td className={`${styles.right} ${returnTone(priceChange, styles.up, styles.down)}`}>
                  {priceChange == null ? '-' : signedPercent(priceChange)}
                </td>
                <td className={`${styles.right} ${returnTone(contrib, styles.up, styles.down)}`}>
                  {estimateEnabled && hasValue && contrib != null ? signedPercent(contrib) : '-'}
                </td>
                <td className={styles.right}>{displayPrice ?? '-'}</td>
                <td className={styles.right}>{h.currency || '--'}</td>
                <td className={`${styles.right} ${returnTone(fxChange, styles.up, styles.down)}`}
                  title={contribution?.fxInput?.date ? `汇率参考日期 ${contribution.fxInput.date}` : undefined}>
                  {h.currency === 'CNY' || excluded ? '-' : signedPercent(fxChange)}
                </td>
                <td className={`${styles.right} ${displayTime?.estimated ? styles.estimatedDate : ''}`}
                  title={input?.time ? `${input.time}（北京时间）；${input.session === 'overnight' ? `美股交易日 ${input.date}；` : ''}来源 ${input.source ?? '--'}` : contribution ? '旧快照未记录实际行情时间，仅显示估值目标日' : '北京时间'}>
                  {displayTime?.label ?? '-'}
                </td>
                <td className={styles.right}>
                  <span
                    className={`${styles.stateTag} ${!estimateEnabled ? styles.stateOfficial : quoteSupported ? stateClassName(effectiveState) : styles.stateUnavailable}`}
                  >
                    {!estimateEnabled ? '官方披露' : excluded ? '未计入' : quoteSupported ? displayStateLabel(effectiveState) : '暂无行情'}
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      </div>
      {holdings.length > 20 && <div className={styles.moreRow}>
        <button type="button" className={styles.moreButton} onClick={() => setShowAll(value => !value)} aria-expanded={showAll}>
          {showAll ? '收起' : `显示全部 ${holdings.length} 项`}
        </button>
      </div>}
      {estimateEnabled && projectionRequired && !projection ? (
        <div className={styles.footer}>估算输入不足或无法对齐，暂不生成估值。</div>
      ) : estimateEnabled ? (
        <div className={styles.footer}>
          <span className={styles.footerLabel}>估算涨跌</span>
          <span className={`${styles.footerStrong} ${returnTone(estimateChange, styles.up, styles.down)}`}>
            {signedPercent(estimateChange)}
          </span>
          <span style={{ fontSize: 11, color: 'var(--ink-faint)' }}>
            （覆盖 {coveragePct.toFixed(0)}%；持仓 {signedPercent(holdingContribution)}
            {projection?.model !== 'coverageNormalizedFallback' && (
              `；未披露仓位 ${signedPercent(residualContribution)}${projection?.model === 'holdingsCompositeBenchmark' ? '（复合代理）' : ''}`
            )}
            {Math.abs(calibrationContribution) >= 0.005 && `；校准 ${signedPercent(calibrationContribution)}`}
            ；外币已折算）
          </span>
        </div>
      ) : (
        <div className={styles.footer}>该基金仅展示官方净值，持仓行情不用于实时估算。</div>
      )}
      <div className={styles.notes}>
        <div>{holdingPeriod}</div>
        <div>行情时间为北京时间，价格与时间取自同一估算输入。</div>
        {projection?.quality?.oldestPriceTime && projection.quality.status === 'limited' && (
          <div>部分输入受限，最早持仓行情：{projection.quality.oldestPriceTime}。</div>
        )}
        {projection?.quality?.fxCarried && (
          <div>部分汇率沿用最近可用参考值，最早参考日期：{projection.quality.oldestFxDate}；折算口径可能与基金实际采用值不同。</div>
        )}
        {projection?.model === 'coverageNormalizedFallback' && (
          <div>未披露仓位暂无稳定基准，本次估算按已覆盖持仓权重归一化。</div>
        )}
        {unsupportedQuoteCount > 0 && (
          <div>
            {unsupportedQuoteCount} 项持仓的数据源暂不支持行情，已从T日持仓估算覆盖权重中排除。
          </div>
        )}
        {unavailableQuoteCount > 0 && (
          <div>
            当前有 {unavailableQuoteCount} 项持仓未获取到行情，T日持仓估算未包含这些持仓的实时涨跌。
          </div>
        )}
        {staleQuoteCount > 0 && (
          <div>{staleQuoteCount} 项行情不晚于最新已出净值日，已从本次估算中剔除。</div>
        )}
        {missingFxCount > 0 && (
          <div>{missingFxCount} 项外币持仓缺少汇率，未参与本次估算。</div>
        )}
      </div>
    </div>
  );
}
