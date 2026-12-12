export interface QuoteData {
  symbol: string;
  name: string;
  price: number;
  previousClose: number;
  change: number;
  changePercent: number;
  regularPrice?: number;
  regularChangePercent?: number;
  regularTime?: string;
  regularTradeDate?: string;
  tradeDate?: string;
  session?: 'regular' | 'pre' | 'post' | 'overnight';
  overnightUntil?: number;
  time: string; // 行情更新时间
  dateReliable: boolean;
  fetchedAt: number;
}

export interface Holding {
  symbol: string;
  name: string;
  sinaSymbol: string; // sina format: gb_AAPL, sz300502, etc.
  weight: number;
  currency: 'CNY' | 'USD' | 'EUR' | 'JPY' | 'KRW' | 'HKD' | 'TWD' | '';
  market?: string;
  reportDate?: string;
  quoteSupported?: boolean;
}

export type FundEstimateMode = 'holdings' | 'official';
export type FundStrategy = 'active' | 'index';

export interface FundBenchmarkComponent {
  kind?: 'market' | 'stable';
  source?: string;
  symbol: string;
  sinaSymbol?: string;
  currency?: Holding['currency'];
  weight: number;
  label?: string;
}

export interface FundBenchmark {
  id?: string;
  name?: string;
  source?: string;
  symbol?: string;
  currency?: Holding['currency'];
  components?: FundBenchmarkComponent[];
}

export interface Fund {
  symbol: string;
  name: string;
  code: string; // Chinese fund code for NAV fetch
  shareClass?: string;
  navCurrency?: 'CNY' | 'USD' | 'HKD';
  estimateMode?: FundEstimateMode;
  strategy?: FundStrategy;
  trackingIndex?: string;
  holdingsReport?: {
    reportDate: string;
    publishedAt: string;
    sourceUrl: string;
  };
  benchmark?: FundBenchmark;
  profile?: {
    inceptionDate: string;
    assetScale: string;
    scaleDate: string;
    managementFee: string;
    custodianFee: string;
    salesServiceFee: string;
  };
  holdings: Holding[];
}

export interface FundNavData {
  code: string;
  name: string;
  navDate: string; // 净值日期
  nav: number; // 单位净值
  officialChange: number | null; // Missing disclosure is not a zero return.
  estimatedNav: number; // 实时估算净值
  estimatedChange: number; // 平台估算涨跌幅 (%)
}

export interface FundValuationBasis {
  navDate: string;
  holdingPrices: Record<string, { date: string; close: number }>;
  fxRates: Record<string, { date: string; rate: number }>;
}

export type FundEstimatePhase = 'LIVE' | 'PRE' | 'POST' | 'OVERNIGHT' | 'PARTIAL' | 'CLOSED';

export interface EstimateInput {
  date?: string;
  time?: string;
  source?: string;
  fetchedAt?: number;
  session?: 'live' | 'pre' | 'post' | 'overnight' | 'closed';
  overnightUntil?: number;
  stale?: boolean;
}

export interface FundHoldingContribution {
  sinaSymbol: string;
  symbol: string;
  name: string;
  weight: number;
  currency: Holding['currency'];
  basePrice: number;
  targetPrice: number;
  priceChangePercent: number;
  baseFxRate: number;
  targetFxRate: number;
  fxChangePercent: number;
  combinedChangePercent: number;
  contributionPercent: number;
  priceInput?: EstimateInput;
  comparisonPriceInput?: EstimateInput;
  fxInput?: EstimateInput;
  comparisonFxInput?: EstimateInput;
}

export interface FundEstimateProjection {
  kind: 'pending' | 'preview';
  targetDate: string;
  comparisonDate?: string;
  estimatedNav: number;
  changePercent: number;
  rawChangePercent: number;
  cumulativeChangePercent: number;
  localChangePercent: number;
  coverage: number;
  residualWeight: number;
  pricedHoldingCount: number;
  missingQuoteCount: number;
  benchmarkSource: string;
  benchmarkSymbol: string;
  benchmarkLabel?: string;
  holdingContributions?: FundHoldingContribution[];
  holdingContributionPercent?: number;
  residualContributionPercent?: number;
  benchmarkChangePercent?: number;
  benchmarkFxChangePercent?: number;
  calibrationContributionPercent?: number;
  model: 'holdingsBenchmark' | 'holdingsCompositeBenchmark' | 'coverageNormalizedFallback';
  calibration: {
    applied: boolean;
    sampleCount: number;
    reason: string;
  };
  phase: FundEstimatePhase;
  overnightUntil?: number;
  complete: boolean;
  asOf: number;
  quoteAsOf?: number;
  inputSignature?: string;
  snapshotId?: string;
  quality?: {
    status: 'ok' | 'limited';
    reasons: string[];
    oldestPriceTime: string;
    oldestFxDate: string;
    fxCarried: boolean;
  };
}

export interface FundEstimateResult {
  code: string;
  modelVersion: string;
  officialNavDate: string;
  officialNav: number;
  officialChange: number | null;
  holdingReportDate: string;
  holdingDisclosure?: {
    reportDate: string;
    count: number;
    weight: number;
    equityWeight: number | null;
    depositaryReceiptWeight?: number | null;
    disclosedEquityWeight?: number | null;
    allocationApplied: boolean;
    sourceUrl: string;
    revision: string;
    checkedAt: number | null;
    kind: 'configured' | 'proxy' | 'expanded' | 'topHoldings';
  };
  holdings?: Holding[];
  holdingQuotes?: Record<string, QuoteData>;
  holdingMarketStates?: Record<string, MarketStateData>;
  pending: FundEstimateProjection | null;
  preview: FundEstimateProjection | null;
}

export interface FundPurchaseData {
  code: string;
  name: string;
  fundType: string;
  navDate: string;
  purchaseStatus: string;
  redeemStatus: string;
  nextOpenDate: string;
  minPurchase: string;
  dailyLimit: string;
  feeRate: string;
  fetchedAt: number;
}

export interface FundHistoryPoint {
  date: string;
  nav: number;
  changePercent: number | null;
  returnValue?: number;
  returnSegment?: number;
  adjusted?: boolean;
}

export type FundReturnRangeKey = '1w' | '1m' | '3m' | '6m' | '1y' | '3y' | '5y' | 'ytd';

export interface FundRangeReturn {
  key: FundReturnRangeKey;
  label: string;
  returnPercent: number;
  maxDrawdownPercent?: number | null;
  winRatePercent?: number | null;
  startDate: string;
  endDate: string;
  startNav: number;
  endNav: number;
}

export interface FundReturnSummary {
  code: string;
  asOf: string;
  ranges: Partial<Record<FundReturnRangeKey, FundRangeReturn>>;
}

export interface MarketHistoryPoint {
  adjusted?: boolean;
  date: string;
  close: number;
  rawClose?: number;
  returnSegment?: number;
  quality?: string;
}

export interface MarketReturnSummary {
  source: MarketHistoryConfig['source'];
  symbol: string;
  asOf?: string;
  freshness?: {
    latestDate: string;
    expectedDate: string;
    stale: boolean;
  };
  latest?: MarketLatestReturn;
  ranges?: Partial<Record<FundReturnRangeKey, MarketRangeReturn>>;
  label: string;
  returnPercent: number | null;
  startDate: string;
  endDate: string;
  startClose: number;
  endClose: number;
}

export interface MarketLatestReturn {
  key: 'latest';
  label: string;
  returnPercent: number | null;
  startDate: string;
  endDate: string;
  startClose: number;
  endClose: number;
}

export interface MarketRangeReturn {
  key: FundReturnRangeKey;
  label: string;
  returnPercent: number;
  maxDrawdownPercent?: number | null;
  winRatePercent?: number | null;
  startDate: string;
  endDate: string;
  startClose: number;
  endClose: number;
}

export type MarketState = 'live' | 'break' | 'closed' | 'holiday' | 'weekend';

export interface MarketStateData {
  symbol: string;
  market: string;
  date?: string;
  state: MarketState;
  source: string;
  /** Most recent trading day the symbol's quote could reflect (today if open,
   *  else previous trading day). Used to date quotes from sources that omit
   *  the date field (e.g. Sina int_nikkei). */
  lastTradingDay?: string | null;
}

export interface SystemStatus {
  status: 'ok' | 'degraded' | 'offline';
  updatedAt: number;
  quoteIssueCount: number;
  quoteTotal: number;
  workerLastSuccessAt: number;
  marketQuoteIssueCount?: number;
  holdingQuoteIssueCount?: number;
  reasons?: Array<'worker-stale' | 'market-quotes' | 'holding-quotes' | 'status-stale'>;
}

export type HistoryRangeKey = '1w' | '1m' | '3m' | '6m' | '1y' | '3y' | '5y' | 'ytd' | 'all';

export interface MarketHistoryConfig {
  source: 'sina-cn' | 'sina-us' | 'sina-futures' | 'tencent-hk' | 'twse-official' | 'naver-korea' | 'coinmetrics-crypto' | 'yahoo-index' | 'nikkei-index';
  symbol: string;
}

export interface FxRateData {
  currency: string;
  pair: string;
  rate: number;
  changePercent: number;
  date: string;
  time?: string;
  datetime?: string;
  fetchedAt: number;
}

export interface IndexConfig {
  symbol: string;
  name: string;
  sinaSymbol: string;
  quoteMode?: 'close';
  recentEnabled?: boolean;
  futures?: {
    sinaSymbol: string;
    label: string;
  };
  history?: MarketHistoryConfig;
}

export type CompanyFrequency = 'annual' | 'half' | 'quarterly';
export type CompanyRegion = 'china' | 'usa' | 'europe' | 'asiaPacific';

export interface CompanyFundamentalPoint {
  period: string;
  periodEnd: string;
  revenue: number;
  operatingProfit: number | null;
  researchAndDevelopment: number | null;
  employees: number | null;
  marketCap?: CompanyMarketCapObservation;
  derived?: boolean;
}

export interface CompanyMarketCapObservation {
  periodEnd: string;
  observationDate?: string;
  value: number;
  currency: string;
  sourceUrl: string;
  retrievedAt: string;
  calculation?: {
    shares: number;
    sharesFiled?: string;
    sharesBasis: 'outstanding' | 'issued-minus-treasury' | 'exchange-issued';
    close: number;
    splitFactor: number;
    priceSourceUrl: string;
  };
}

export interface CompanyEmployeeMethodologyMarker {
  period: string;
  label: string;
  note: string;
}

export type CompanyFundamentalMetric =
  | 'revenue'
  | 'operatingProfit'
  | 'researchAndDevelopment'
  | 'employees';

export interface CompanyMetricMethodologyMarker {
  metric: CompanyFundamentalMetric;
  period: string;
  label: string;
  note: string;
}

export interface CompanyReportReference {
  period: string;
  publishedAt: string;
  sourceUrl: string;
  sourceLabel?: string;
}

export interface CompanyReportEvent extends CompanyReportReference {
  companyId: string;
  status: 'reported' | 'scheduled';
}

export interface CompanyFundamentals {
  id: string;
  name: string;
  nameEn: string;
  ticker: string;
  region: CompanyRegion;
  regionLabel: string;
  currency: string;
  sourceName: string;
  sourceUrl: string;
  latestReport?: CompanyReportReference;
  reportReferences?: CompanyReportReference[];
  methodologyNote?: string;
  profitMetricLabel?: string;
  researchMetricLabel?: string;
  employeeScope: string;
  employeeMarkers?: CompanyEmployeeMethodologyMarker[];
  metricMarkers?: CompanyMetricMethodologyMarker[];
  annual: CompanyFundamentalPoint[];
  halfYear: CompanyFundamentalPoint[];
  quarterly: CompanyFundamentalPoint[];
}

export interface CompanyFundamentalsDataset {
  version: number;
  updatedAt: string;
  coverage: string;
  methodology: string[];
  companies: CompanyFundamentals[];
}
