import { useEffect, useMemo, useState } from 'react';
import { fetchLongHistory } from '../api';
import { chartPointerX, fitAxisTicks } from '../chartLayout';
import { nextChartIndex } from '../chartKeyboard';
import { useChartWidth } from '../hooks/useChartWidth';
import { formatReturn } from '../historyMetrics';
import { formatHistoryNumber, longHistoryChart, nearestHistoryPoint, normalizedHistory } from '../longHistory';
import type { LongHistoryAsset, LongHistoryRange, LongHistorySeries } from '../longHistory';
import styles from './LongHistoryPage.module.css';

const colors = ['#0b7c89', '#4054bc', '#aa5b0a', '#a33873'];

interface Props {
  assets: LongHistoryAsset[];
  current?: string;
  requested: string;
  range: LongHistoryRange;
  onChange: (value: string) => void;
}

export default function HistoryOverlay({ assets, current, requested, range, onChange }: Props) {
  const choices = [...new Set([ ...requested.split(','), current, 'NDX', ...assets.map(a => a.id) ])]
    .filter((id): id is string => !!id && assets.some(asset => asset.id === id));
  const explicit = new Set(requested.split(',').filter(id => choices.includes(id)));
  const ids = choices.slice(0, Math.min(4, Math.max(2, explicit.size)));
  const key = ids.join(',');
  const [result, setResult] = useState<{key: string; series?: LongHistorySeries[]}>();
  const [retry, setRetry] = useState(0);
  const [cursor, setCursor] = useState<number | null>(null);
  const { width, ref } = useChartWidth();

  useEffect(() => {
    if (!key) return;
    let cancelled = false;
    async function load() {
      setResult(undefined);
      try {
        const series: LongHistorySeries[] = [];
        for (const id of key.split(',')) {
          const payload = await fetchLongHistory(id, retry > 0);
          if (cancelled) return;
          if (!payload || !('points' in payload)) throw new Error('Missing history');
          series.push(payload);
        }
        setResult({ key, series });
      } catch {
        if (!cancelled) setResult({ key });
      }
    }
    void load();
    return () => { cancelled = true; };
  }, [key, retry]);

  useEffect(() => setCursor(null), [range, key]);
  const series = result?.key === key ? result.series : undefined;
  const data = useMemo(() => series && normalizedHistory(series, range), [series, range]);
  const { charts, log } = useMemo(() => {
    if (!data) return { charts: [], log: false };
    const domain = data.lines.flatMap(line => line.map(point => point.close));
    const log = Math.max(...domain) / Math.min(...domain) > 25;
    return { charts: data.lines.map(line => longHistoryChart(line, width, log, domain)), log };
  }, [data, width]);
  const chart = charts[0];
  const last = (data?.periods.length ?? 0) - 1;
  const index = Math.min(cursor ?? last, last);
  const ticks = data ? fitAxisTicks(data.periods.flatMap((period, i) => {
    if (i && i !== last && !period.endsWith('-01')) return [];
    return [{ label: i === 0 || i === last ? period : period.slice(0, 4), x: chart.positions[i].x,
      anchor: i === 0 ? 'start' as const : i === last ? 'end' as const : 'middle' as const }];
  })) : [];
  function pointer(event: React.PointerEvent<SVGSVGElement>) {
    const x = chartPointerX(event.currentTarget, event.clientX, event.clientY, width);
    setCursor(nearestHistoryPoint(x, chart.positions));
  }
  if (assets.length < 2) return <p className={styles.message}>当前分类不足两个标的。</p>;
  return <>
    <div className={styles.selectors} role="group" aria-label="对比标的">
      {ids.map((id, i) => <div className={styles.picker} key={i}>
        <span className={styles.swatch} style={{ backgroundColor: colors[i] }} />
        <div className={styles.pickSelect}>
          <select aria-label={`对比标的 ${i + 1}`} className={styles.rangeSelect} value={id}
            onChange={event => onChange(ids.map((item, j) => i === j ? event.target.value : item).join(','))}>
            {assets.map(a => <option key={a.id} value={a.id} disabled={a.id !== id && ids.includes(a.id)}>{a.name}</option>)}
          </select>
        </div>
        {ids.length > 2 && <button type="button" aria-label={`移除${assets.find(a => a.id === id)?.name}`}
          onClick={() => onChange(ids.filter(item => item !== id).join(','))}>×</button>}
      </div>)}
      {ids.length < Math.min(4, assets.length) && <button type="button" className={styles.addSeries}
        onClick={() => onChange(choices.slice(0, ids.length + 1).join(','))}>+ 添加标的</button>}
    </div>
    {result?.key !== key ? <div className={styles.placeholder} aria-busy="true" /> :
      !series ? <div className={styles.message} role="status">部分历史数据加载失败<button type="button" onClick={() => setRetry(v => v + 1)}>重试</button></div> :
      !data ? <p role="status" className={styles.message}>共同月末记录不足，缺少所选区间的起止值。</p> : <>
        <div className={styles.overlayReading} aria-live="polite">
          <span>{data.periods[index]}</span>
          {series.map(({ asset }, i) => <strong key={asset.id} style={{ color: colors[i] }}>
            {asset.name} {formatReturn(data.lines[i][index].close - 100)}
          </strong>)}
        </div>
        <svg ref={ref} className={styles.chart} viewBox={`0 0 ${width} 296`} role="img" tabIndex={0}
          aria-label={series.map(s => s.asset.name).join('、') + '同区间对比'}
          onPointerDown={pointer} onPointerMove={pointer} onKeyDown={e => {
            const next = nextChartIndex(e.key, cursor, last + 1);
            if (next != null) { e.preventDefault(); setCursor(next); }
          }}>
          {chart.ticks.map(tick => <g key={tick.value}>
            <line x1={chart.left} x2={chart.right} y1={tick.y} y2={tick.y} className={styles.gridline} />
            <text className={styles.axisLabel} x={chart.left - 8} y={tick.y + 4} textAnchor="end">{formatHistoryNumber(tick.value, true)}</text>
          </g>)}
          <line className={styles.crosshair} x1={chart.positions[index].x} x2={chart.positions[index].x}
            y1={chart.top} y2={chart.bottom} />
          {charts.map((line, i) => <g key={ids[i]}>
            <path className={styles.line} d={line.path} style={{ stroke: colors[i] }} />
            <circle cx={line.positions[index].x} cy={line.positions[index].y} r={4} className={styles.dot} style={{ stroke: colors[i] }} />
          </g>)}
          {ticks.map(tick => <text className={styles.axisLabel} key={tick.x} x={tick.x} y={279} textAnchor={tick.anchor}>{tick.label}</text>)}
        </svg>
        <div className={styles.notes}>
          <p>{data.start} 至 {data.end} · 共同月末起点为 100，{log && '采用对数坐标，'}按各自原币价格计算，不含汇率与股息再投资。
            {series.some(s => s.asset.basis === 'futures') && '连续期货含换月影响。'}
            {data.gaps > 0 && `缺少 ${data.gaps} 个月的共同记录，缺口未插值。`}</p>
        </div>
      </>}
  </>;
}
