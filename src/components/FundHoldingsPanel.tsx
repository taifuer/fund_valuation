import { useEffect, useState } from 'react';
import { fetchFundEstimates, fetchFundHoldings } from '../api';
import type { Fund, FundEstimateProjection, FundEstimateResult, MarketStateData } from '../types';
import HoldingsTable from './HoldingsTable';
import styles from './FundCard.module.css';

interface Props {
  fund: Fund;
  projection: FundEstimateProjection | null;
  marketStates: Map<string, MarketStateData>;
}

export default function FundHoldingsPanel({ fund, projection, marketStates }: Props) {
  const group = [fund.code, projection?.kind, projection?.targetDate].join(':');
  const version = [group, projection?.snapshotId, projection?.asOf, projection?.inputSignature].join(':');
  const [frame, setFrame] = useState<{group: string; version: string; result: FundEstimateResult | null;
    holdings: Fund['holdings']; selected: FundEstimateProjection | null; states: Map<string, MarketStateData>} | null>(null);
  const [failure, setFailure] = useState<{version: string; message: string} | null>(null);
  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const estimates = await fetchFundEstimates([fund.code], projection?.snapshotId);
        const next = estimates.get(fund.code) ?? null;
        const selected = projection ? next?.[projection.kind] ?? null : null;
        if (projection && (!selected || projection.snapshotId !== selected.snapshotId || projection.asOf !== selected.asOf
          || projection.targetDate !== selected.targetDate || (projection.inputSignature && projection.inputSignature !== selected.inputSignature))) {
          if (!cancelled) setFailure({version, message: '估值快照已更新，等待卡片同步。'});
          return;
        }
        const rows = next?.holdings ?? (await fetchFundHoldings([fund.code])).get(fund.code) ?? fund.holdings;
        if (!cancelled) {
          setFrame({group, version, selected, result: next, holdings: rows,
            states: new Map([...marketStates, ...Object.entries(next?.holdingMarketStates ?? {})])});
          setFailure(null);
        }
      } catch {
        if (!cancelled) setFailure({version, message: '持仓详情加载失败'});
      }
    }
    void load();
    return () => { cancelled = true; };
  }, [version]);
  const message = failure?.version === version ? failure.message : '';
  if (!frame || frame.group !== group) return <div className={styles.tabLoading} role="status">{message || '持仓数据加载中...'}</div>;
  const {result, selected, holdings} = frame;
  const quotes = Object.values(result?.holdingQuotes ?? {});
  const disclosure = result?.holdingDisclosure;
  return <><HoldingsTable
    holdings={holdings} quotes={quotes} marketStates={frame.states}
    computedChange={selected?.holdingContributionPercent ?? 0}
    normalizedChange={selected?.changePercent ?? 0}
    quoteCoverage={selected?.coverage ?? 0}
    totalConfiguredWeight={holdings.reduce((sum, holding) => sum + holding.weight, 0)}
    missingQuoteCount={selected?.missingQuoteCount ?? 0} staleQuoteCount={0} missingFxCount={0}
    currencyChanges={{}} projection={selected} estimateEnabled={fund.estimateMode !== 'official'} projectionRequired
  />
    {frame.version !== version && <p className={styles.disclosureNote} role="status">{message || '持仓同步中'} · 暂显示上次快照</p>}
    {disclosure && <p className={styles.disclosureNote}>
      {disclosure.reportDate} · {disclosure.kind === 'configured' ? '配置组合' : disclosure.kind === 'proxy' ? '目标ETF披露持仓' : disclosure.kind === 'expanded' ? '扩展披露持仓' : '前十大披露持仓'} {disclosure.count} 项 · 权重 {(disclosure.weight * 100).toFixed(2)}%
      {disclosure.allocationApplied ? ` · 股票仓位 ${(disclosure.equityWeight! * 100).toFixed(2)}%` : ''}
      {disclosure.equityWeight !== null && disclosure.equityWeight < disclosure.weight ? ' · 资产配置与持仓权重口径不一致，未应用现金仓位修正' : ''}
      {disclosure.sourceUrl && <> · <a href={disclosure.sourceUrl} target="_blank" rel="noreferrer">披露来源</a></>}
    </p>}
  </>;
}
