import { useState } from 'react';
import { fetchQuoteDiagnostics } from '../api';
import styles from './DiagnosticsPage.module.css';

const TOKEN_KEY = 'fund_valuation:diagnostics_token';
const MARKET_NAMES: Record<string, string> = {
  cn: 'A 股', hk: '港股', us: '美股', jp: '日股', kr: '韩股', tw: '台股',
  hk_futures: '恒指期货', us_futures: '美国期货', jp_futures: '日经期货',
};

function readToken() {
  try {
    return window.sessionStorage.getItem(TOKEN_KEY) ?? '';
  } catch {
    return '';
  }
}

function numberValue(record: Record<string, unknown> | null, key: string) {
  const value = record?.[key];
  return typeof value === 'number' ? value : 0;
}

export default function DiagnosticsPage() {
  const [token, setToken] = useState(readToken);
  const [payload, setPayload] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  async function load() {
    if (!token.trim()) {
      setError('请输入诊断令牌');
      return;
    }
    setLoading(true);
    setError('');
    try {
      const next = await fetchQuoteDiagnostics(token.trim());
      try { window.sessionStorage.setItem(TOKEN_KEY, token.trim()); } catch { /* optional in private browsing */ }
      setPayload(next);
    } catch (reason) {
      setPayload(null);
      setError(reason instanceof Error ? reason.message : '诊断请求失败');
    } finally {
      setLoading(false);
    }
  }

  const background = payload?.backgroundRefresh as Record<string, unknown> | undefined;
  const serviceStatus = payload?.publicStatus as Record<string, unknown> | undefined;
  const requestMetrics = payload?.requestMetrics as Record<string, unknown> | undefined;
  const health = payload?.dataHealth as Record<string, unknown> | undefined;
  const upstream = health?.upstream as Record<string, unknown> | undefined;
  const checkedAt = Number(health?.updatedAt);
  const requestRoutes = (requestMetrics?.routes ?? []) as Array<Record<string, unknown>>;
  const workerTasks = (payload?.workerTasks ?? []) as Array<Record<string, unknown>>;
  const calendars = payload?.calendarCoverage as Record<string, {
    pending?: string[]; futuresPending?: string[]; reviewDue?: boolean;
  }> | undefined;
  const historyCoverage = payload?.historyCoverage as Record<string, unknown> | undefined;
  const coverageSummary = historyCoverage?.summary as Record<string, unknown> | undefined;
  const coverageFunds = Array.isArray(historyCoverage?.funds)
    ? historyCoverage.funds as Array<Record<string, unknown>>
    : [];
  const coverageMarkets = Array.isArray(historyCoverage?.markets)
    ? historyCoverage.markets as Array<Record<string, unknown>>
    : [];
  const archiveIssues = coverageMarkets.flatMap(market => {
    const archive = market.archive as Record<string, unknown> | undefined;
    if (!archive || (archive.status !== 'review' && archive.status !== 'error')) return [];
    return [{ archive, name: String(market.name || market.item), key: String(market.item) }];
  });
  const issues = Array.isArray(payload?.issues) ? payload.issues as Array<Record<string, unknown>> : [];

  return (
    <main className={styles.page}>
      <div className={styles.headerRow}>
        <div>
          <h2 className={styles.title}>运行诊断</h2>
          <p>行情快照与后台刷新状态</p>
        </div>
        <div className={styles.authForm}>
          <input
            className={styles.tokenInput}
            type="password"
            value={token}
            placeholder="诊断令牌"
            aria-label="诊断令牌"
            onChange={(event) => setToken(event.target.value)}
            onKeyDown={(event) => { if (event.key === 'Enter') void load(); }}
          />
          <button type="button" className={styles.queryButton} onClick={load} disabled={loading}>{loading ? '加载中' : '查询'}</button>
        </div>
      </div>
      {error && <div className={styles.error} role="alert">{error}</div>}
      {payload && (
        <>
          <section className={styles.metrics} aria-label="诊断摘要">
            <div><span>服务状态</span><strong>{serviceStatus?.status === 'ok' ? '正常' : serviceStatus?.status === 'degraded' ? '异常' : '--'}</strong></div>
            <div><span>行情状态</span><strong>{payload.status === 'ok' ? '正常' : payload.status === 'degraded' ? '部分异常' : '--'}</strong></div>
            <div><span>行情总数</span><strong>{numberValue(payload, 'total')}</strong></div>
            <div><span>正常</span><strong>{numberValue(payload, 'healthy')}</strong></div>
            <div><span>异常</span><strong>{numberValue(payload, 'issueCount')}</strong></div>
            <div><span>市场行情异常</span><strong>{numberValue(payload, 'marketQuoteIssueCount')}</strong></div>
            <div><span>持仓行情异常</span><strong>{numberValue(payload, 'holdingQuoteIssueCount')}</strong></div>
            <div><span>兜底</span><strong>{numberValue(payload, 'fallbackCount')}</strong></div>
            <div><span>刷新次数</span><strong>{numberValue(background ?? null, 'runCount')}</strong></div>
            <div><span>进程请求</span><strong>{numberValue(requestMetrics ?? null, 'requestCount')}</strong></div>
            <div><span>后台上游异常 / 总数</span><strong>{upstream ? `${upstream.errorCount} / ${upstream.total}` : '--'}</strong></div>
            <div><span>后台采集检查 · 北京时间</span><strong>{checkedAt > 0 ? new Date(checkedAt).toLocaleTimeString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '--'}</strong></div>
            <div><span>平均耗时</span><strong>{numberValue(requestMetrics ?? null, 'averageDurationMs')} ms</strong></div>
            <div><span>最大耗时</span><strong>{numberValue(requestMetrics ?? null, 'maxDurationMs')} ms</strong></div>
            <div><span>缺净值基金</span><strong>{numberValue(coverageSummary ?? null, 'fundsWithoutNav')}</strong></div>
            <div><span>持仓缺口</span><strong>{numberValue(coverageSummary ?? null, 'missingHoldingPeriods')}</strong></div>
            <div><span>缺历史标的</span><strong>{numberValue(coverageSummary ?? null, 'marketsWithoutHistory')}</strong></div>
            <div><span>历史未追平</span><strong>{numberValue(coverageSummary ?? null, 'marketsStale')}</strong></div>
            <div><span>历史更新失败</span><strong>{numberValue(coverageSummary ?? null, 'marketRefreshErrors')}</strong></div>
            <div><span>汇率缺失</span><strong>{numberValue(coverageSummary ?? null, 'fxCurrenciesMissing')}</strong></div>
            <div><span>回补复核 / 失败</span>
              <strong>{numberValue(coverageSummary ?? null, 'archiveReviews')} / {numberValue(coverageSummary ?? null, 'archiveErrors')}</strong>
            </div>
            {Object.entries(calendars ?? {}).map(([year, calendar]) => {
              if (calendar.reviewDue === false) return null;
              const pending = [...(calendar.pending ?? []), ...(calendar.futuresPending ?? [])];
              if (!pending.length) return null;
              return <div key={year} className={styles.calendar}><span>{year} 年交易日历待核实</span>
                <strong>{pending.map(market => MARKET_NAMES[market] ?? market).join('、')}</strong>
              </div>;
            })}
          </section>
          <section className={styles.panel}>
            <h3>接口耗时 · 当前进程最近 256 次请求</h3>
            <div className={styles.tableWrap}><table>
              <thead><tr><th>接口</th><th>请求数</th><th>平均 / ms</th><th>P95 / ms</th><th>样本数</th></tr></thead>
              <tbody>{requestRoutes.map(route => <tr key={String(route.route)}>
                <td>{String(route.route)}</td><td>{String(route.count)}</td><td>{String(route.averageDurationMs)}</td>
                <td>{String(route.p95DurationMs ?? '--')}</td><td>{String(route.sampleCount ?? '--')}</td>
              </tr>)}</tbody>
            </table></div>
          </section>
          <section className={styles.panel}>
            <h3>后台任务</h3>
            <div className={styles.tableWrap}><table>
              <thead><tr><th>任务</th><th>状态</th><th>最近成功 · 北京时间</th><th>耗时 / 秒</th><th>错误</th></tr></thead>
              <tbody>{workerTasks.map(task => <tr key={String(task.name)}>
                <td>{String(task.name)}</td>
                <td>{Number(task.startedAt) > Number(task.finishedAt) ? '运行中 / 待完成' : task.error ? '失败' : '完成'}</td>
                <td>{task.lastSuccessAt ? new Date(Number(task.lastSuccessAt)).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '--'}</td>
                <td>{(Number(task.durationMs) / 1000).toFixed(1)}</td><td>{String(task.error || '--')}</td>
              </tr>)}</tbody>
            </table></div>
          </section>
          <section className={styles.panel}>
            <h3>异常项目</h3>
            {issues.length === 0 ? <div className={styles.empty}>当前没有异常快照</div> : (
              <div className={styles.tableWrap}>
                <table>
                  <thead><tr><th>标的</th><th>范围</th><th>状态</th><th>时间</th><th>来源</th><th>原因</th></tr></thead>
                  <tbody>{issues.map((issue, index) => (
                    <tr key={`${String(issue.symbol ?? '')}-${index}`}>
                      <td>{String(issue.symbol ?? '--')}</td>
                      <td>{issue.scope === 'market' ? '市场' : issue.scope === 'holding' ? '持仓/估值' : '--'}</td>
                      <td>{String(issue.state ?? '--')}</td>
                      <td>{String(issue.quoteTime ?? '--')}</td>
                      <td>{String(issue.source ?? '--')}</td>
                      <td>{String(issue.reason ?? '--')}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            )}
          </section>
          <section className={styles.panel}>
            <h3>行情历史更新</h3>
            {coverageMarkets.length === 0 ? <div className={styles.empty}>暂无历史更新记录</div> : (
              <div className={styles.tableWrap}><table>
                <thead><tr><th>名称</th><th>数据截止</th><th>应到交易日</th><th>状态</th><th>最近成功 · 北京时间</th><th>最近检查结果</th></tr></thead>
                <tbody>{coverageMarkets.map(market => {
                  const refresh = market.refresh as Record<string, unknown> | undefined;
                  const status = !Number(market.count) ? '缺数据' : market.stale ? '未追平' : '已追平';
                  return <tr key={String(market.item)}>
                    <td>{String(market.name || market.item)}</td>
                    <td>{String(market.endDate || '--')}</td>
                    <td>{String(market.expectedDate || '--')}</td>
                    <td>{status}</td>
                    <td>{refresh?.lastSuccessAt ? new Date(Number(refresh.lastSuccessAt)).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '--'}</td>
                    <td>{String(refresh?.error || (refresh ? '完成' : '尚未检查'))}</td>
                  </tr>;
                })}</tbody>
              </table></div>
            )}
          </section>
          {archiveIssues.length > 0 && (
            <section className={styles.panel}>
              <h3>早期日线回补</h3>
              <div className={styles.tableWrap}><table>
                <thead><tr><th>名称</th><th>已有起点</th><th>状态</th><th>下次检查 · 北京时间</th><th>原因</th></tr></thead>
                <tbody>{archiveIssues.map(({ key, name, archive }) => (
                  <tr key={key}>
                    <td>{name}</td><td>{String(archive.oldestDate || '--')}</td>
                    <td>{archive.status === 'review' ? '待复核' : '等待重试'}</td>
                    <td>{archive.nextCheckAt ? new Date(Number(archive.nextCheckAt)).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '--'}</td>
                    <td>{String(archive.error || '--')}</td>
                  </tr>
                ))}</tbody>
              </table></div>
            </section>
          )}
          <section className={styles.panel}>
            <h3>历史数据覆盖</h3>
            {coverageFunds.length === 0 ? <div className={styles.empty}>暂无覆盖度数据</div> : (
              <div className={styles.tableWrap}>
                <table>
                  <thead><tr><th>基金</th><th>净值截止</th><th>持仓季度</th><th>缺失报告期</th></tr></thead>
                  <tbody>{coverageFunds.map((fund) => {
                    const nav = fund.nav as Record<string, unknown> | undefined;
                    const missing = Array.isArray(fund.missingHoldingPeriods) ? fund.missingHoldingPeriods.map(String) : [];
                    return (
                      <tr key={String(fund.code ?? '')}>
                        <td>{String(fund.code ?? '--')}</td>
                        <td>{String(nav?.endDate ?? '--')}</td>
                        <td>{numberValue(fund, 'holdingPeriodCount')} / {numberValue(fund, 'expectedHoldingPeriodCount')}</td>
                        <td>{missing.length ? `${missing.slice(0, 3).join('、')}${missing.length > 3 ? ` 等${missing.length}期` : ''}` : '完整'}</td>
                      </tr>
                    );
                  })}</tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </main>
  );
}
