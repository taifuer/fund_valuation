import { fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { FundEstimateProjection, Holding, QuoteData } from '../types';
import HoldingsTable from './HoldingsTable';

const holding: Holding = {
  symbol: 'AMD',
  name: 'AMD',
  sinaSymbol: 'gb_amd',
  weight: 0.1,
  currency: 'USD',
  reportDate: '2026-06-30',
};

const quote: QuoteData = {
  symbol: 'gb_amd',
  name: 'AMD',
  price: 107,
  previousClose: 100,
  change: 7,
  changePercent: 7,
  time: '2026-08-05 07:59:00',
  dateReliable: true,
  fetchedAt: Date.now(),
  session: 'post',
};

const projection = {
  kind: 'preview',
  targetDate: '2026-08-05',
  comparisonDate: '2026-08-04',
  estimatedNav: 0.997,
  changePercent: -0.3,
  rawChangePercent: -0.3,
  cumulativeChangePercent: -0.3,
  localChangePercent: -0.2,
  coverage: 0.1,
  residualWeight: 0.9,
  pricedHoldingCount: 1,
  missingQuoteCount: 0,
  benchmarkSource: 'sina-us',
  benchmarkSymbol: '.NDX',
  model: 'holdingsBenchmark',
  calibration: { applied: false, sampleCount: 0, reason: 'insufficientSamples' },
  phase: 'POST',
  complete: false,
  asOf: Date.now(),
  holdingContributions: [{
    sinaSymbol: 'gb_amd',
    symbol: 'AMD',
    name: 'AMD',
    weight: 0.1,
    currency: 'USD',
    basePrice: 100,
    targetPrice: 98,
    priceChangePercent: -2,
    baseFxRate: 7,
    targetFxRate: 7,
    fxChangePercent: 0,
    combinedChangePercent: -2,
    contributionPercent: -0.2,
  }],
  holdingContributionPercent: -0.2,
  residualContributionPercent: -0.1,
  calibrationContributionPercent: 0,
} satisfies FundEstimateProjection;

describe('HoldingsTable projection details', () => {
  const props = {
    quotes: [quote], computedChange: 0.7, normalizedChange: 7, quoteCoverage: 0.1,
    totalConfiguredWeight: 0.1, missingQuoteCount: 0, staleQuoteCount: 0,
    missingFxCount: 0, currencyChanges: { USD: 0 },
  };

  const disclosure = {
    kind: 'topHoldings', reportDate: '2026-09-30', count: 10, weight: 0.6733,
    equityWeight: 0.9292, allocationApplied: true, revision: 'r1', checkedAt: null,
    sourceUrl: 'https://fundf10.eastmoney.com/ccmx_017436.html',
  } as const;

  it('uses a single disclosure period, distinguishes benchmark weight and avoids duplicate coverage', () => {
    render(<HoldingsTable {...props} holdings={[{ ...holding, weight: 0.0906 }]} disclosure={disclosure}
      projection={{ ...projection, coverage: 0.6733, residualWeight: 0.2559, holdingContributionPercent: 1.4244,
        residualContributionPercent: 0.3602, changePercent: 1.7846 }} />);
    const details = screen.getByRole('group', { name: '持仓披露' });
    expect(details).toHaveTextContent('2026年第三季度（截至9月30日）');
    expect(screen.queryByText(/第二季度|2026-09-30|直接计价/)).not.toBeInTheDocument();
    expect(details).toHaveTextContent('前十大持仓 67.33%');
    expect(details).toHaveTextContent('股票仓位 92.92%');
    expect(within(details).getByRole('link', { name: '披露来源' })).toHaveAttribute('href', disclosure.sourceUrl);
    expect(screen.getByText('25.59% 仓位参考纳指100')).toBeInTheDocument();
    expect(screen.getByText('9.06%')).toBeInTheDocument();
  });

  it('identifies a combined stock and depositary receipt allocation', () => {
    render(<HoldingsTable {...props} holdings={[holding]} disclosure={{ ...disclosure,
      equityWeight: 0.5976, depositaryReceiptWeight: 0.167, disclosedEquityWeight: 0.7646,
      weight: 0.64, allocationApplied: false }} projection={{ ...projection, coverage: .64, residualWeight: .36 }} />);
    expect(screen.getByLabelText('持仓披露')).toHaveTextContent('权益合计 76.46%');
    expect(screen.getByText(/股票 59.76%/)).toHaveTextContent('存托凭证 16.70%。基准覆盖全部未直接计价的仓位。');
    expect(screen.queryByText(/低于持仓合计/)).not.toBeInTheDocument();
  });

  it('shows missing coverage and applied calibration separately, without treating a configured portfolio as inconsistent', () => {
    const view = render(<HoldingsTable {...props} holdings={[holding]}
      disclosure={{ ...disclosure, equityWeight: 0.5976, allocationApplied: false }}
      projection={{ ...projection, calibrationContributionPercent: -0.12 }} />);
    expect(screen.getByText(/直接计价/)).toHaveTextContent('10.00%');
    expect(screen.getByText(/低于持仓合计/)).toHaveTextContent('59.76%');
    expect(screen.getByLabelText('估算分解（含汇率）')).toHaveTextContent('模型校准-0.12%');
    view.rerender(<HoldingsTable {...props} holdings={[holding]} projectionRequired
      disclosure={{ ...disclosure, kind: 'configured', equityWeight: 0, allocationApplied: false, sourceUrl: '' }} />);
    expect(screen.getByText(/配置组合/)).toBeInTheDocument();
    expect(screen.queryByText(/低于持仓合计|直接计价|披露来源|基准贡献/)).not.toBeInTheDocument();
  });

  it('does not invent a contribution for rows omitted by the server projection', () => {
    render(<HoldingsTable {...props} holdings={[holding]} projectionRequired
      projection={{...projection, holdingContributions:[]}} />);
    expect(screen.getByText('未计入')).toBeInTheDocument();
    expect(screen.queryByText('+7.00%')).not.toBeInTheDocument();
    expect(screen.queryByText('+0.70%')).not.toBeInTheDocument();
  });

  it('keeps expanded portfolios compact without changing calculation totals', () => {
    const rows = Array.from({length:30}, (_, index) => ({...holding, symbol:`S${index}`}));
    render(<HoldingsTable {...props} holdings={rows} />);
    expect(screen.getAllByRole('row')).toHaveLength(21);
    fireEvent.click(screen.getByRole('button', {name:'显示全部 30 项'}));
    expect(screen.getAllByRole('row')).toHaveLength(31);
    fireEvent.click(screen.getByRole('button', {name:'收起'}));
    expect(screen.getAllByRole('row')).toHaveLength(21);
  });
  it('uses date-aligned contribution data instead of the raw quote change', () => {
    render(
      <HoldingsTable
        holdings={[holding]}
        quotes={[quote]}
        computedChange={0.7}
        normalizedChange={7}
        quoteCoverage={0.1}
        totalConfiguredWeight={0.1}
        missingQuoteCount={0}
        staleQuoteCount={0}
        missingFxCount={0}
        currencyChanges={{ USD: 0 }}
        projection={projection}
      />,
    );

    expect(screen.getByText('98')).toBeInTheDocument();
    expect(screen.getByText('-2.00%')).toBeInTheDocument();
    expect(within(screen.getByRole('table')).getByText('-0.20%')).toBeInTheDocument();
    expect(screen.getByText('-0.30%')).toBeInTheDocument();
    expect(screen.getByLabelText('估算分解（含汇率）')).toHaveTextContent('持仓贡献-0.20%基准贡献-0.10%');
    expect(screen.getByText('90.00% 仓位参考纳指100')).toBeInTheDocument();
    expect(screen.queryByText('+7.00%')).not.toBeInTheDocument();
  });

  it('explains when the estimate falls back to normalized covered holdings', () => {
    render(
      <HoldingsTable
        holdings={[holding]}
        quotes={[quote]}
        computedChange={0.7}
        normalizedChange={7}
        quoteCoverage={0.1}
        totalConfiguredWeight={0.1}
        missingQuoteCount={0}
        staleQuoteCount={0}
        missingFxCount={0}
        currencyChanges={{ USD: 0 }}
        projection={{ ...projection, model: 'coverageNormalizedFallback' }}
      />,
    );

    expect(screen.getByText('未披露仓位暂无稳定基准，本次估算按已覆盖持仓权重归一化。')).toBeInTheDocument();
    expect(screen.queryByText(/基准贡献|仓位参考/)).not.toBeInTheDocument();
  });

  it('uses the selected price input time instead of the unrelated live quote time', () => {
    render(<HoldingsTable {...props} holdings={[holding]} projection={{ ...projection,
      holdingContributions: projection.holdingContributions.map(row => ({ ...row,
        priceInput: { date: '2026-11-30', time: '2026-12-01 05:00:00', source: 'stock-history', session: 'closed' },
        fxInput: { date: '2026-11-27', time: '2026-11-27', source: 'fx-history' },
      })),
    }} />);
    expect(screen.getByText('12/01 05:00')).toBeInTheDocument();
    expect(screen.queryByText('08/05 04:00')).not.toBeInTheDocument();
    expect(screen.queryByText('08/05 07:59')).not.toBeInTheDocument();
    expect(screen.getByTitle('汇率参考日期 2026-11-27')).toBeInTheDocument();
    expect(screen.getByText('已收盘')).toBeInTheDocument();
  });
});
