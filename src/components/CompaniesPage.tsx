import { useEffect, useMemo, useState, type KeyboardEvent, type PointerEvent } from 'react';
import { axisLabelWidth, chartPointerX, fitAxisTicks, nearestChartPoint, valueAxis } from '../chartLayout';
import { nextChartIndex } from '../chartKeyboard';
import { companyPlotSeries } from '../companyChart';
import { useChartWidth } from '../hooks/useChartWidth';
import { companyFundamentalsDataset, companySeries } from '../data/companyFundamentals';
import { COMPANY_INDUSTRIES, companyIndustry, type CompanyIndustry } from '../data/companyIndustries';
import { resolveCompanyReportReference } from '../data/companyReportSources';
import { companyMarketCaps, companyMarketCapCurrency, marketCapUnavailable, marketCapNotes, marketCapSourceName, marketCapQuoteBasis } from '../data/companyMarketCaps';
import { choiceFromSearch, replaceSearchParams } from '../routing';
import type {
  CompanyFrequency,
  CompanyFundamentalPoint,
  CompanyFundamentals,
  CompanyRegion,
} from '../types';
import CompanyReportCalendar from './CompanyReportCalendar';
import styles from './CompaniesPage.module.css';
import PageHeading from './PageHeading';

type MetricKey = 'revenue' | 'operatingProfit' | 'margin' | 'researchAndDevelopment' | 'employees' | 'marketCap';
type TrendMode = 'value' | 'yoy';
type CompanyPageMode = 'trend' | 'calendar';

interface ChangeValue {
  value: number | null;
  label: string;
}

const FREQUENCIES: Array<{ key: CompanyFrequency; label: string }> = [
  { key: 'quarterly', label: '季度' },
  { key: 'half', label: '半年' },
  { key: 'annual', label: '年度' },
];

const REGIONS = [
  { key: 'china', label: '中国' },
  { key: 'usa', label: '美国' },
  { key: 'europe', label: '欧洲' },
  { key: 'asiaPacific', label: '亚太' },
] as const;

const REGION_FILTERS = [{ key: 'all', label: '全部' }, ...REGIONS] as const;
type RegionFilter = 'all' | CompanyRegion;
const DEFAULT_REGION: CompanyRegion = 'usa';
type IndustryFilter = 'all' | CompanyIndustry;
const REGION_KEYS = REGION_FILTERS.map(item => item.key);
const INDUSTRY_KEYS: IndustryFilter[] = ['all', ...COMPANY_INDUSTRIES.map(item => item.key)];

const METRICS: Array<{ key: MetricKey; label: string }> = [
  { key: 'revenue', label: '营业收入' },
  { key: 'operatingProfit', label: '营业利润' },
  { key: 'margin', label: '营业利润率' },
  { key: 'researchAndDevelopment', label: '研发费用' },
  { key: 'employees', label: '员工人数' },
  { key: 'marketCap', label: '期末市值' },
];

function metricLabel(company: CompanyFundamentals, metric: MetricKey) {
  const profitLabel = company.profitMetricLabel ?? '营业利润';
  if (metric === 'operatingProfit') return profitLabel;
  if (metric === 'margin') return `${profitLabel}率`;
  if (metric === 'researchAndDevelopment') return company.researchMetricLabel ?? '研发费用';
  return METRICS.find((item) => item.key === metric)?.label ?? '';
}

const CURRENCY_SYMBOLS: Record<string, string> = {
  USD: '$',
  EUR: '€',
  CNY: '¥',
  JPY: '¥',
  INR: '₹',
  TWD: 'NT$',
  KRW: '₩',
  HKD: 'HK$',
};

const FREQUENCY_KEYS = FREQUENCIES.map((item) => item.key);
const METRIC_KEYS = METRICS.map((item) => item.key);
const TREND_MODE_KEYS: TrendMode[] = ['value', 'yoy'];
const COMPANY_PAGE_MODE_KEYS: CompanyPageMode[] = ['trend', 'calendar'];
const COMPANY_NAME_COLLATOR = new Intl.Collator('en', { numeric: true, sensitivity: 'base' });
const DEFAULT_DISCLOSURE_LIMIT = 12;

function formatMoney(value: number | null, currency: string, precision = 1) {
  if (value == null || !Number.isFinite(value)) return '--';
  const symbol = CURRENCY_SYMBOLS[currency] ?? `${currency} `;
  const absolute = Math.abs(value);
  const sign = value < 0 ? '-' : '';
  const scales = [
    { threshold: 1e12, divisor: 1e12, suffix: 'T' },
    { threshold: 1e9, divisor: 1e9, suffix: 'B' },
    { threshold: 1e6, divisor: 1e6, suffix: 'M' },
  ];
  const scale = scales.find((candidate) => absolute >= candidate.threshold) ?? {
    threshold: 0,
    divisor: 1,
    suffix: '',
  };
  const scaled = absolute / scale.divisor;
  return `${sign}${symbol}${scaled.toLocaleString('zh-CN', {
    maximumFractionDigits: scaled >= 100 ? 0 : precision,
  })}${scale.suffix}`;
}

function formatEmployees(value: number | null) {
  if (value == null || !Number.isFinite(value)) return '--';
  if (value >= 10_000) {
    return `${(value / 10_000).toLocaleString('zh-CN', { maximumFractionDigits: 1 })}万`;
  }
  return Math.round(value).toLocaleString('zh-CN');
}

function formatEmployeeDetail(value: number | null) {
  if (value == null || !Number.isFinite(value)) return '--';
  return Math.round(value).toLocaleString('zh-CN');
}

function formatPercent(value: number | null, signed = false) {
  if (value == null || !Number.isFinite(value)) return '--';
  const sign = signed && value > 0 ? '+' : '';
  return `${sign}${value.toFixed(1)}%`;
}

function compactDate(value: string) {
  return value.replace(/-/g, '.');
}

function priorPeriod(period: string) {
  const match = /^FY(\d{4})(.*)$/.exec(period);
  return match ? `FY${Number(match[1]) - 1}${match[2]}` : '';
}

const pointsByPeriod = new WeakMap<readonly CompanyFundamentalPoint[], Map<string, CompanyFundamentalPoint>>();
function previousComparablePoint(
  points: readonly CompanyFundamentalPoint[],
  point: CompanyFundamentalPoint,
) {
  const target = priorPeriod(point.period);
  let index = pointsByPeriod.get(points);
  if (!index) {
    index = new Map(points.map(item => [item.period, item]));
    pointsByPeriod.set(points, index);
  }
  return target ? index.get(target) : undefined;
}

function changeValue(
  points: readonly CompanyFundamentalPoint[],
  point: CompanyFundamentalPoint,
  getter: (candidate: CompanyFundamentalPoint) => number | null,
  profitSemantics = false,
): ChangeValue {
  const previous = previousComparablePoint(points, point);
  const currentValue = getter(point);
  const previousValue = previous ? getter(previous) : null;
  if (currentValue == null || previousValue == null || previousValue === 0) {
    return { value: null, label: '--' };
  }
  const value = ((currentValue - previousValue) / Math.abs(previousValue)) * 100;
  if (profitSemantics && previousValue < 0 && currentValue >= 0) return { value, label: '转盈' };
  if (profitSemantics && previousValue >= 0 && currentValue < 0) return { value, label: '转亏' };
  if (profitSemantics && previousValue < 0 && currentValue < 0) {
    return { value, label: value >= 0 ? '亏损收窄' : '亏损扩大' };
  }
  return { value, label: formatPercent(value, true) };
}

function operatingMargin(point: CompanyFundamentalPoint | undefined) {
  if (!point || point.operatingProfit == null || point.revenue === 0) return null;
  return (point.operatingProfit / point.revenue) * 100;
}

function researchIntensity(point: CompanyFundamentalPoint | undefined) {
  if (!point || point.researchAndDevelopment == null || point.revenue === 0) return null;
  return (point.researchAndDevelopment / point.revenue) * 100;
}

function changeClass(value: number | null) {
  if (value == null || Math.abs(value) < 0.05) return styles.neutral;
  return value > 0 ? styles.positive : styles.negative;
}

function metricValue(point: CompanyFundamentalPoint, metric: MetricKey) {
  if (metric === 'margin') return operatingMargin(point);
  if (metric === 'marketCap') return point.marketCap?.value ?? null;
  return point[metric];
}

function metricDisplay(value: number | null, metric: MetricKey, company: CompanyFundamentals) {
  if (metric === 'employees') return formatEmployees(value);
  if (metric === 'margin') return formatPercent(value);
  if (metric === 'marketCap') return formatMoney(value, companyMarketCapCurrency(company.id));
  return formatMoney(value, company.currency);
}

function trendValue(
  points: readonly CompanyFundamentalPoint[],
  point: CompanyFundamentalPoint,
  metric: MetricKey,
  mode: TrendMode,
) {
  return mode === 'value' ? metricValue(point, metric) : metricChange(points, point, metric).value;
}

function trendDisplay(
  value: number | null,
  metric: MetricKey,
  company: CompanyFundamentals,
  mode: TrendMode,
) {
  if (mode === 'value') return metricDisplay(value, metric, company);
  if (metric === 'margin') {
    if (value == null || !Number.isFinite(value)) return '--';
    return `${value >= 0 ? '+' : ''}${value.toFixed(1)} pct`;
  }
  return formatPercent(value, true);
}

function hasMetricSeries(
  company: CompanyFundamentals,
  frequency: CompanyFrequency,
  metric: MetricKey,
) {
  return companySeries(company, frequency).filter((point) => metricValue(point, metric) != null).length >= 2;
}

function hasMetricData(company: CompanyFundamentals, metric: MetricKey) {
  return FREQUENCIES.some((item) => hasMetricSeries(company, item.key, metric));
}

function metricChange(
  points: readonly CompanyFundamentalPoint[],
  point: CompanyFundamentalPoint,
  metric: MetricKey,
) {
  if (metric === 'margin') {
    const previous = previousComparablePoint(points, point);
    const currentMargin = operatingMargin(point);
    const previousMargin = operatingMargin(previous);
    if (currentMargin == null || previousMargin == null) return { value: null, label: '--' };
    const value = currentMargin - previousMargin;
    return { value, label: `${value >= 0 ? '+' : ''}${value.toFixed(1)} pct` };
  }
  return changeValue(
    points,
    point,
    (candidate) => metricValue(candidate, metric),
    metric === 'operatingProfit',
  );
}

interface DetailMetricProps {
  change: ChangeValue;
  value: string;
}

function DetailMetric({ change, value }: DetailMetricProps) {
  return (
    <span className={styles.detailMetric}>
      <strong>{value}</strong>
      {change.label !== '--' && (
        <small className={changeClass(change.value)}>同比 {change.label}</small>
      )}
    </span>
  );
}

interface TrendChartProps {
  company: CompanyFundamentals;
  points: CompanyFundamentalPoint[];
  frequency: CompanyFrequency;
  metric: MetricKey;
  mode: TrendMode;
}

function companyChartGeometry({company, points, frequency, metric, mode}: TrendChartProps, width: number) {
  const pointValues = points.map(point => trendValue(points, point, metric, mode));
  const values = pointValues
    .filter((value): value is number => value != null);
  const validPointIndices = pointValues
    .map((value, index) => value == null ? -1 : index)
    .filter((index) => index >= 0);
  const firstPlotIndex = validPointIndices[0] ?? 0;
  const lastPlotIndex = validPointIndices[validPointIndices.length - 1] ?? firstPlotIndex;
  const height = 296;
  const compact = width < 520;
  const axis = valueAxis(values, false, mode === 'yoy');
  const plot = { left: axisLabelWidth(axis.ticks.map(value => trendDisplay(value, metric, company, mode))), right: 18, top: 28, bottom: 42 };
  const innerWidth = width - plot.left - plot.right;
  const innerHeight = height - plot.top - plot.bottom;
  const series = companyPlotSeries(points, pointValues, frequency, plot.left, width - plot.right, metric === 'employees');
  const x = (index: number) => series.x(points[index].periodEnd);
  const y = (value: number) => plot.top + axis.ratio(value) * innerHeight;
  const coordinates = series.coordinates.map(point => ({ ...point, y: y(point.value) }));
  const maximumLabels = Math.max(2, Math.floor(innerWidth / (compact ? 72 : 84)));
  const labelCount = Math.min(maximumLabels, coordinates.length);
  const labelIndices = new Set(Array.from({ length: labelCount }, (_, index) => (
    coordinates[Math.round((index * (coordinates.length - 1)) / Math.max(labelCount - 1, 1))]?.index
  )).filter((index): index is number => index != null));
  const labels = fitAxisTicks(coordinates.filter(point => labelIndices.has(point.index)).map(point => ({
    x: point.x, label: point.point.period.replace(/^FY/, ''),
    anchor: point.index === firstPlotIndex ? 'start' as const : point.index === lastPlotIndex ? 'end' as const : 'middle' as const,
  })));
  const path = coordinates.map(point => `${point.breakBefore ? 'M' : 'L'} ${point.x} ${point.y}`).join(' ');
  const gapPath = coordinates.flatMap((point, index) => point.bridgeBefore
    ? [`M ${coordinates[index - 1].x} ${coordinates[index - 1].y} L ${point.x} ${point.y}`] : []).join(' ');
  const ticks = axis.ticks.map(value => ({ value, y: y(value) }));
  const showPoints = coordinates.length <= Math.max(2, Math.floor(innerWidth / 18));
  const markerDefinitions = [
    ...(metric === 'employees' ? company.employeeMarkers ?? [] : []),
    ...(metric === 'margin'
      ? []
      : (company.metricMarkers ?? []).filter((marker) => marker.metric === metric)),
  ];
  const methodologyMarkers = markerDefinitions.flatMap((marker) => {
    const referencePoint = [...company.annual, ...company.halfYear, ...company.quarterly]
      .find((point) => point.period === marker.period);
    const fiscalYear = marker.period.match(/^(FY\d{4})/)?.[1];
    const index = points.findIndex((point) => (
      point.period === marker.period
      || (referencePoint != null && point.periodEnd === referencePoint.periodEnd)
      || (fiscalYear != null && point.period === fiscalYear)
    ));
    return index >= firstPlotIndex && index <= lastPlotIndex ? [{ ...marker, index, x: x(index) }] : [];
  });
  const methodologyLabels = new Map<string, number>();
  let lastMarkerRight = -Infinity;
  // Dense histories retain every boundary and note; labels appear only where they fit.
  [...methodologyMarkers].sort((a, b) => a.x - b.x).forEach(marker => {
    const labelWidth = axisLabelWidth([marker.label]) - 18;
    const labelX = Math.min(width - plot.right - labelWidth / 2, Math.max(plot.left + labelWidth / 2, marker.x));
    if (labelX - labelWidth / 2 < lastMarkerRight + 8) return;
    methodologyLabels.set(`${marker.period}-${marker.label}`, labelX);
    lastMarkerRight = labelX + labelWidth / 2;
  });

  return { height, plot, innerHeight, y, coordinates, showPoints, ticks, path, gapPath, labels, methodologyMarkers, methodologyLabels };
}

function TrendChart({ company, points, frequency, metric, mode }: TrendChartProps) {
  const { width, ref } = useChartWidth();
  const [selectedIndex, setSelectedIndex] = useState<number | null>(null);
  const { height, plot, innerHeight, y, coordinates, showPoints, ticks, path, gapPath, labels, methodologyMarkers, methodologyLabels } =
    useMemo(() => companyChartGeometry({ company, points, frequency, metric, mode }, width), [company, points, frequency, metric, mode, width]);
  const active = coordinates[Math.min(selectedIndex ?? coordinates.length - 1, coordinates.length - 1)];
  const activeIndex = active?.index;
  const activePoint = active?.point;
  const activeValue = active?.value ?? null;
  const activeChange = activePoint ? metricChange(points, activePoint, metric) : { value: null, label: '--' };
  const activeResearchIntensity = activePoint ? researchIntensity(activePoint) : null;

  useEffect(() => {
    setSelectedIndex(null);
  }, [metric, mode, frequency, points.length, company.id]);

  if (!activePoint) {
    return <div className={styles.emptyState}>当前口径暂无数据</div>;
  }

  function pointer(event: PointerEvent<SVGSVGElement>) {
    setSelectedIndex(nearestChartPoint(chartPointerX(event.currentTarget, event.clientX, event.clientY, width), coordinates));
  }

  return (
    <div className={styles.chartBlock}>
      <div className={styles.chartReading} aria-live="polite">
        <div>
          <span>{activePoint.period}</span>
          <small>{compactDate(activePoint.periodEnd)}</small>
        </div>
        <strong>
          {mode === 'yoy' ? activeChange.label : trendDisplay(activeValue, metric, company, mode)}
        </strong>
        <em className={changeClass(activeChange.value)}>
          {mode === 'yoy' ? '较上年同期' : `同比 ${activeChange.label}`}
        </em>
        {metric === 'marketCap' && marketCapQuoteBasis[company.id] && (
          <small>{marketCapQuoteBasis[company.id]} · {companyMarketCapCurrency(company.id)}</small>
        )}
        {mode === 'value' && metric === 'researchAndDevelopment' && activeResearchIntensity != null && (
          <small className={styles.researchIntensity}>
            占营收 {formatPercent(activeResearchIntensity)}
          </small>
        )}
      </div>
      <div className={styles.chartFrame}>
        <svg
          ref={ref}
          className={styles.chart}
          height={height}
          viewBox={`0 0 ${width} ${height}`}
          width={width}
          role="img"
          tabIndex={0}
          onPointerMove={pointer}
          onPointerDown={pointer}
          onKeyDown={event => {
            const next = nextChartIndex(event.key, selectedIndex, coordinates.length);
            if (next != null) { event.preventDefault(); setSelectedIndex(next); }
          }}
          aria-label={`${company.name}${metricLabel(company, metric)}${mode === 'yoy' ? '同比' : ''}趋势`}
        >
          {ticks.map((tick) => (
            <g key={tick.y}>
              <line className={styles.gridLine} x1={plot.left} x2={width - plot.right} y1={tick.y} y2={tick.y} />
              <text className={styles.axisLabel} x={plot.left - 10} y={tick.y + 4} textAnchor="end">
                {trendDisplay(tick.value, metric, company, mode)}
              </text>
            </g>
          ))}
          {mode === 'yoy' && (
            <line
              className={styles.zeroLine}
              x1={plot.left}
              x2={width - plot.right}
              y1={y(0)}
              y2={y(0)}
            />
          )}
          {methodologyMarkers.map((marker) => {
            const labelX = methodologyLabels.get(`${marker.period}-${marker.label}`);
            return (
              <g key={`${marker.period}-${marker.label}`}>
                <title>{`${marker.period} · ${marker.label}`}</title>
                <line
                  className={styles.methodologyLine}
                  x1={marker.x}
                  x2={marker.x}
                  y1={plot.top}
                  y2={plot.top + innerHeight}
                />
                {labelX != null && <text
                  className={styles.methodologyLabel}
                  x={labelX}
                  y={plot.top - 10}
                  textAnchor="middle"
                >
                  {marker.label}
                </text>}
              </g>
            );
          })}
          <path className={styles.trendLine} d={path} />
          {gapPath && <path className={styles.disclosureBridge} d={gapPath} data-testid="company-disclosure-bridges" />}
          {active && selectedIndex != null && <g data-testid="company-crosshair">
            <line className={styles.crosshair} x1={active.x} x2={active.x} y1={plot.top} y2={height - plot.bottom} />
            <line className={styles.crosshair} x1={plot.left} x2={width - plot.right} y1={active.y} y2={active.y} />
          </g>}
          {coordinates.filter((coordinate, i) => showPoints || coordinate.index === activeIndex || coordinate.breakBefore || coordinates[i + 1]?.breakBefore).map((coordinate) => (
            <g
              key={`${coordinate.point.period}-${coordinate.point.periodEnd}`}
            >
              <circle
                className={`${styles.chartPoint} ${coordinate.index === activeIndex && selectedIndex != null ? styles.chartPointActive : ''}`}
                cx={coordinate.x}
                cy={coordinate.y}
                r={coordinate.index === activeIndex ? 4 : 3}
              />
            </g>
          ))}
          {labels.map(label => <text key={`${label.x}-${label.label}`} className={styles.periodLabel}
            x={label.x} y={height - 17} textAnchor={label.anchor}>{label.label}</text>)}
        </svg>
      </div>
      {(mode === 'yoy' || metric === 'employees' || metric === 'researchAndDevelopment' || metric === 'marketCap'
        || methodologyMarkers.length > 0) && (
        <div className={styles.chartNotes} role="note">
          {metric === 'marketCap' && (
            <p><strong>*</strong><span>
              市值币种：{companyMarketCapCurrency(company.id)}。按财报截止日匹配历史期末市值，非财报披露日；不以当前股本倒推，缺失期间不补值。
              {marketCapNotes[company.id]}
              {activePoint.marketCap && <> 来源：<a href={activePoint.marketCap.sourceUrl} target="_blank" rel="noreferrer">{marketCapSourceName(activePoint.marketCap.sourceUrl)}</a>。
                {activePoint.marketCap.calculation && <> {activePoint.marketCap.calculation.sharesBasis === 'exchange-issued' ? '同日发行股数' : '期末在外股数'} × <a href={activePoint.marketCap.calculation.priceSourceUrl}
                  target="_blank" rel="noreferrer">历史收盘价</a>，使用当时未复权价格。</>}
                {activePoint.marketCap.observationDate && activePoint.marketCap.observationDate !== activePoint.periodEnd
                  && <> 参考日：{compactDate(activePoint.marketCap.observationDate)}。</>}
              </>}
            </span></p>
          )}
          {mode === 'yoy' && (
            <p><strong>*</strong><span>同比按上一财年相同季度、半年或年度计算，不使用相邻期间环比。</span></p>
          )}
          {metric === 'employees' ? (
            <p><strong>*</strong><span>{company.employeeScope}；仅展示公司明确披露的期间。
              {gapPath && '虚线连接相邻披露点，期间未披露季度不补值。'}
            </span></p>
          ) : metric === 'researchAndDevelopment' ? (
            <p><strong>*</strong><span>{metricLabel(company, 'researchAndDevelopment')}按公司单列披露口径；研发强度为该指标占营业收入比例，缺失期间不推算。</span></p>
          ) : null}
          {methodologyMarkers.map((marker) => (
            <p key={`${marker.period}-${marker.note}`}><strong>*</strong><span>{marker.note}</span></p>
          ))}
        </div>
      )}
    </div>
  );
}

export default function CompaniesPage() {
  const companies = companyFundamentalsDataset.companies;
  const orderedCompanies = useMemo(
    () => [...companies].sort((left, right) => COMPANY_NAME_COLLATOR.compare(left.nameEn, right.nameEn)),
    [companies],
  );
  const defaultCompany = orderedCompanies.find(company => company.region === DEFAULT_REGION) ?? companies[0];
  const [frequency, setFrequency] = useState<CompanyFrequency>(() => (
    choiceFromSearch(window.location.search, 'period', FREQUENCY_KEYS, 'quarterly')
  ));
  const [metric, setMetric] = useState<MetricKey>(() => (
    choiceFromSearch(window.location.search, 'metric', METRIC_KEYS, 'revenue')
  ));
  const [trendMode, setTrendMode] = useState<TrendMode>(() => (
    choiceFromSearch(window.location.search, 'trend', TREND_MODE_KEYS, 'value')
  ));
  const [pageMode, setPageMode] = useState<CompanyPageMode>(() => (
    choiceFromSearch(window.location.search, 'panel', COMPANY_PAGE_MODE_KEYS, 'trend')
  ));
  const [selectedId, setSelectedId] = useState(
    () => new URLSearchParams(window.location.search).get('company') ?? defaultCompany.id,
  );
  const [selectedRegion, setSelectedRegion] = useState<RegionFilter>(() => {
    const requestedId = new URLSearchParams(window.location.search).get('company') ?? defaultCompany.id;
    const fallback = companies.find((company) => company.id === requestedId)?.region ?? DEFAULT_REGION;
    return choiceFromSearch(window.location.search, 'region', REGION_KEYS, fallback);
  });
  const [selectedIndustry, setSelectedIndustry] = useState<IndustryFilter>(() => (
    choiceFromSearch(window.location.search, 'industry', INDUSTRY_KEYS, 'all')
  ));
  const [companyQuery, setCompanyQuery] = useState(() => new URLSearchParams(window.location.search).get('q') ?? '');
  const [showAllDisclosures, setShowAllDisclosures] = useState(false);

  const searchCompanies = useMemo(() => {
    const query = companyQuery.trim().toLocaleLowerCase();
    return orderedCompanies.filter((company) => (
      !query || `${company.name} ${company.nameEn} ${company.ticker}`.toLocaleLowerCase().includes(query)
    ));
  }, [companyQuery, orderedCompanies]);
  const industrySearchCompanies = useMemo(() => (
    selectedIndustry === 'all' ? searchCompanies
      : searchCompanies.filter(company => companyIndustry(company.id) === selectedIndustry)
  ), [searchCompanies, selectedIndustry]);
  const regionSearchCompanies = useMemo(() => (
    selectedRegion === 'all' ? searchCompanies
      : searchCompanies.filter(company => company.region === selectedRegion)
  ), [searchCompanies, selectedRegion]);
  const filteredCompanies = useMemo(() => (
    selectedRegion === 'all' ? industrySearchCompanies
      : industrySearchCompanies.filter(company => company.region === selectedRegion)
  ), [industrySearchCompanies, selectedRegion]);
  const selectedCompany = filteredCompanies.find(company => company.id === selectedId)
    ?? filteredCompanies[0]
    ?? companies.find(company => company.id === selectedId)
    ?? defaultCompany;
  const companyListLabel = companyQuery.trim()
    ? '公司搜索结果'
    : selectedRegion === 'all'
      ? '全部公司'
      : `${REGIONS.find((region) => region.key === selectedRegion)?.label ?? ''}公司`;
  const effectiveMetric: MetricKey = hasMetricData(selectedCompany, metric) ? metric : 'revenue';
  const fallbackFrequency = FREQUENCIES.find((item) => (
    hasMetricSeries(selectedCompany, item.key, effectiveMetric)
  ))?.key ?? 'annual';
  const effectiveFrequency: CompanyFrequency = hasMetricSeries(selectedCompany, frequency, effectiveMetric)
    ? frequency
    : fallbackFrequency;
  const trendPoints = companySeries(selectedCompany, effectiveFrequency);
  const disclosurePoints = [...trendPoints].reverse();
  const visibleDisclosurePoints = showAllDisclosures
    ? disclosurePoints
    : disclosurePoints.slice(0, DEFAULT_DISCLOSURE_LIMIT);
  const latestPoint = trendPoints[trendPoints.length - 1];
  const annualEmployeePoints = selectedCompany.annual.filter((point) => point.employees != null);
  const quarterlyEmployeePoints = selectedCompany.quarterly.filter((point) => point.employees != null);
  const latestAnnualEmployee = annualEmployeePoints[annualEmployeePoints.length - 1];
  const latestQuarterlyEmployee = quarterlyEmployeePoints[quarterlyEmployeePoints.length - 1];
  const useQuarterlyEmployee = latestQuarterlyEmployee != null
    && (latestAnnualEmployee == null || latestQuarterlyEmployee.periodEnd > latestAnnualEmployee.periodEnd);
  const latestEmployeePoint = useQuarterlyEmployee ? latestQuarterlyEmployee : latestAnnualEmployee;
  const employeeComparisonPoints = useQuarterlyEmployee ? quarterlyEmployeePoints : annualEmployeePoints;
  const revenueChange = changeValue(trendPoints, latestPoint, (point) => point.revenue);
  const profitChange = changeValue(trendPoints, latestPoint, (point) => point.operatingProfit, true);
  const employeeChange = latestEmployeePoint
    ? changeValue(employeeComparisonPoints, latestEmployeePoint, (point) => point.employees)
    : { value: null, label: '--' };

  useEffect(() => {
    if (metric !== effectiveMetric) setMetric(effectiveMetric);
  }, [effectiveMetric, metric]);

  useEffect(() => {
    setShowAllDisclosures(false);
  }, [effectiveFrequency, selectedCompany.id]);

  useEffect(() => {
    setSelectedId(selectedCompany.id);
  }, [selectedCompany.id]);

  const selectCompany = (company: CompanyFundamentals) => {
    setSelectedId(company.id);
  };

  const clearFilters = () => {
    setCompanyQuery('');
    setSelectedRegion('all');
    setSelectedIndustry('all');
  };

  const handleCompanyOptionKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    let nextIndex = index;
    if (event.key === 'ArrowRight') nextIndex = (index + 1) % filteredCompanies.length;
    else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + filteredCompanies.length) % filteredCompanies.length;
    else if (event.key === 'Home') nextIndex = 0;
    else if (event.key === 'End') nextIndex = filteredCompanies.length - 1;
    else return;

    event.preventDefault();
    const nextCompany = filteredCompanies[nextIndex];
    if (!nextCompany) return;
    selectCompany(nextCompany);
    window.requestAnimationFrame(() => document.getElementById(`company-option-${nextCompany.id}`)?.focus());
  };

  useEffect(() => {
    replaceSearchParams({
      view: null,
      region: selectedRegion === selectedCompany.region ? null : selectedRegion,
      industry: selectedIndustry === 'all' ? null : selectedIndustry,
      q: companyQuery.trim() || null,
      company: selectedCompany.id !== defaultCompany.id ? selectedCompany.id : null,
      period: effectiveFrequency === 'quarterly' ? null : effectiveFrequency,
      metric: effectiveMetric !== 'revenue' ? effectiveMetric : null,
      trend: trendMode === 'value' ? null : trendMode,
      panel: pageMode === 'calendar' ? 'calendar' : null,
    });
  }, [companyQuery, defaultCompany.id, effectiveFrequency, effectiveMetric, pageMode, selectedCompany.id,
    selectedCompany.region, selectedIndustry, selectedRegion, trendMode]);

  return (
    <main className={styles.page}>
      <PageHeading title={pageMode === 'trend' ? '公司经营趋势' : '财报日历'}
        description={pageMode === 'trend'
            ? '聚焦营业收入、利润、研发投入与员工人数的长期变化'
            : '集中查看已披露报告与官方确认的财报日期'}>
        <nav className={styles.viewNav} aria-label="公司页面视图">
          <button
            type="button"
            aria-pressed={pageMode === 'trend'}
            onClick={() => setPageMode('trend')}
          >
            经营趋势
          </button>
          <button
            type="button"
            aria-pressed={pageMode === 'calendar'}
            onClick={() => setPageMode('calendar')}
          >
            财报日历
          </button>
        </nav>
      </PageHeading>

      {pageMode === 'calendar' ? <CompanyReportCalendar /> : <>
        <section className={styles.trendLayout}>
        <section className={styles.companyPicker} aria-label="公司选择">
          <div className={styles.pickerToolbar}>
            <div className={styles.regionSwitcher} aria-label="地区筛选">
              {REGION_FILTERS.map((regionItem) => {
                const count = regionItem.key === 'all'
                  ? industrySearchCompanies.length
                  : industrySearchCompanies.filter((company) => company.region === regionItem.key).length;
                return (
                  <button
                    key={regionItem.key}
                    type="button"
                    className={`${styles.regionButton} ${selectedRegion === regionItem.key ? styles.regionButtonActive : ''}`}
                    aria-pressed={selectedRegion === regionItem.key}
                    onClick={() => setSelectedRegion(regionItem.key)}
                  >
                    <span>{regionItem.label}</span>
                    <small>{count}</small>
                  </button>
                );
              })}
            </div>
            <div className={styles.pickerFilters}>
              <div className={styles.industryPicker}>
                <select
                  className={styles.industrySelect}
                  aria-label="行业筛选"
                  value={selectedIndustry}
                  onPointerDown={event => { event.currentTarget.dataset.pointerFocus = 'true'; }}
                  onKeyDown={event => { if (event.key !== 'Escape') delete event.currentTarget.dataset.pointerFocus; }}
                  onBlur={event => { delete event.currentTarget.dataset.pointerFocus; }}
                  onChange={event => setSelectedIndustry(event.target.value as IndustryFilter)}
                >
                  <option value="all">全部行业</option>
                  {COMPANY_INDUSTRIES.map(industry => (
                    <option key={industry.key} value={industry.key}>
                      {industry.label} · {regionSearchCompanies.filter(company => companyIndustry(company.id) === industry.key).length}
                    </option>
                  ))}
                </select>
              </div>
              <label className={styles.companySearch}>
                <span>搜索公司</span>
                <input
                  type="search"
                  className={styles.searchInput}
                  value={companyQuery}
                  placeholder="搜索名称或代码"
                  autoComplete="off"
                  onChange={(event) => setCompanyQuery(event.target.value)}
                />
              </label>
            </div>
          </div>
          {filteredCompanies.length > 0 ? (
            <div
              className={styles.companyOptions}
              role="group"
              aria-label={companyListLabel}
            >
              {filteredCompanies.map((company, index) => {
                const active = selectedCompany.id === company.id;
                return (
                  <button
                    key={company.id}
                    id={`company-option-${company.id}`}
                    type="button"
                    className={styles.companyOption}
                    aria-pressed={active}
                    aria-controls="company-trend-panel"
                    onClick={() => selectCompany(company)}
                    onKeyDown={(event) => handleCompanyOptionKeyDown(event, index)}
                  >
                    <strong>{company.name}</strong>
                  </button>
                );
              })}
            </div>
          ) : (
            <div className={styles.pickerEmpty} role="status">
              <p>未找到匹配公司</p>
              <button type="button" className={styles.clearFilters} onClick={clearFilters}>清除筛选</button>
            </div>
          )}
        </section>

        {filteredCompanies.length > 0 && <div
          id="company-trend-panel"
          className={styles.trendContent}
        >
          <header className={styles.companyHeader}>
            <div className={styles.companyIdentity}>
              <h3>{selectedCompany.name}</h3>
              <span className={styles.companyMeta}>
                {selectedCompany.nameEn} · {selectedCompany.ticker} · {selectedCompany.currency}
              </span>
              <a
                className={styles.sourceLink}
                href={selectedCompany.sourceUrl}
                target="_blank"
                rel="noreferrer"
                aria-label={`${selectedCompany.name}官方披露`}
                title={selectedCompany.sourceName}
              >
                官方披露
              </a>
              {selectedCompany.latestReport && (
                <a
                  className={styles.latestReportLink}
                  href={selectedCompany.latestReport.sourceUrl}
                  target="_blank"
                  rel="noreferrer"
                  title={selectedCompany.latestReport.sourceLabel}
                >
                  最新报告 · {compactDate(selectedCompany.latestReport.publishedAt)}
                </a>
              )}
            </div>
          </header>

          <div className={styles.kpiStrip}>
            <div>
              <span>{latestPoint.period} 营业收入</span>
              <strong>{formatMoney(latestPoint.revenue, selectedCompany.currency)}</strong>
              <em className={changeClass(revenueChange.value)}>同比 {revenueChange.label}</em>
            </div>
            <div>
              <span>{metricLabel(selectedCompany, 'operatingProfit')}</span>
              <strong>{formatMoney(latestPoint.operatingProfit, selectedCompany.currency)}</strong>
              <em className={changeClass(profitChange.value)}>同比 {profitChange.label}</em>
            </div>
            <div>
              <span>{metricLabel(selectedCompany, 'margin')}</span>
              <strong>{formatPercent(operatingMargin(latestPoint))}</strong>
              <em>{compactDate(latestPoint.periodEnd)}</em>
            </div>
            <div>
              <span>{latestEmployeePoint ? `${latestEmployeePoint.period} 员工` : '员工人数'}</span>
              <strong>{formatEmployees(latestEmployeePoint?.employees ?? null)}</strong>
              <em className={changeClass(employeeChange.value)}>
                {employeeChange.label === '--' ? '未持续披露' : `同比 ${employeeChange.label}`}
              </em>
            </div>
          </div>

          <div className={styles.trendToolbar}>
            <div className={styles.metricTabs} aria-label="趋势指标">
              {METRICS.map((item) => (
                <button
                  key={item.key}
                  type="button"
                  disabled={!hasMetricData(selectedCompany, item.key)}
                  title={item.key === 'marketCap' && !hasMetricData(selectedCompany, item.key)
                    ? marketCapUnavailable[selectedCompany.id] ?? '暂无足够的可核验期末市值数据' : undefined}
                  className={`${styles.metricButton} ${effectiveMetric === item.key ? styles.metricButtonActive : ''}`}
                  aria-pressed={effectiveMetric === item.key}
                  onClick={() => setMetric(item.key)}
                >
                  {metricLabel(selectedCompany, item.key)}
                </button>
              ))}
            </div>
            <div className={styles.viewControls}>
              <div className={styles.segmented} aria-label="趋势口径">
                <button
                  type="button"
                  className={`${styles.segmentButton} ${trendMode === 'value' ? styles.segmentButtonActive : ''}`}
                  aria-pressed={trendMode === 'value'}
                  onClick={() => setTrendMode('value')}
                >
                  数值
                </button>
                <button
                  type="button"
                  className={`${styles.segmentButton} ${trendMode === 'yoy' ? styles.segmentButtonActive : ''}`}
                  aria-pressed={trendMode === 'yoy'}
                  onClick={() => setTrendMode('yoy')}
                >
                  同比
                </button>
              </div>
              <div className={styles.segmented} aria-label="趋势周期">
                {FREQUENCIES.map((item) => (
                  <button
                    key={item.key}
                    type="button"
                    disabled={!hasMetricSeries(selectedCompany, item.key, effectiveMetric)}
                    className={`${styles.segmentButton} ${effectiveFrequency === item.key ? styles.segmentButtonActive : ''}`}
                    aria-pressed={effectiveFrequency === item.key}
                    onClick={() => setFrequency(item.key)}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <TrendChart
            company={selectedCompany}
            points={trendPoints}
            frequency={effectiveFrequency}
            metric={effectiveMetric}
            mode={trendMode}
          />

          <details
            key={`${selectedCompany.id}-${effectiveFrequency}`}
            className={styles.disclosureDetails}
            open
          >
            <summary className={styles.detailTableHeading}>
              <span className={styles.detailTableTitle}>
                <strong>披露明细</strong>
                <small>{effectiveFrequency === 'half'
                  ? trendPoints.some((point) => !point.derived)
                    ? trendPoints.some((point) => point.derived) ? '公司披露与区间汇总' : '公司直接披露口径'
                    : effectiveMetric === 'employees' ? '取半年度末披露值' : '由完整季度汇总'
                  : '公司原始披露口径'}</small>
              </span>
              <span className={styles.detailTableAction}>
                {trendPoints.length} 期
                <i aria-hidden="true" />
              </span>
            </summary>
            <div className={styles.tableScroller}>
              <table
                id="company-disclosure-table"
                className={styles.detailTable}
                aria-label={`${selectedCompany.name}披露明细`}
              >
                <thead>
                  <tr>
                    <th scope="col">期间</th>
                    <th scope="col">截止日期</th>
                    <th scope="col">营业收入</th>
                    <th scope="col">{metricLabel(selectedCompany, 'operatingProfit')}</th>
                    <th scope="col">{metricLabel(selectedCompany, 'researchAndDevelopment')}</th>
                    <th scope="col">{metricLabel(selectedCompany, 'margin')}</th>
                    <th scope="col">员工人数</th>
                    <th scope="col">期末市值<sup>*</sup></th>
                  </tr>
                </thead>
                <tbody>
                  {visibleDisclosurePoints.map((point) => {
                    const reportReference = resolveCompanyReportReference(selectedCompany, point);
                    return (
                      <tr key={`${point.period}-${point.periodEnd}`}>
                        <td>
                          <span className={styles.periodCell}>
                            <strong>{point.period}</strong>
                            {point.derived && <span className={styles.derivedTag}>汇总</span>}
                            <a
                              className={`${styles.periodSourceLink} ${reportReference.exact ? '' : styles.periodSourceArchive}`}
                              href={reportReference.sourceUrl}
                              target="_blank"
                              rel="noreferrer"
                              aria-label={`${selectedCompany.name} ${point.period}${reportReference.exact ? '官方报告' : '官方报告归档'}`}
                              title={`${reportReference.sourceLabel}${reportReference.publishedAt ? ` · 披露 ${compactDate(reportReference.publishedAt)}` : ''}`}
                            >
                              {reportReference.exact ? '报告' : '归档'}
                            </a>
                          </span>
                        </td>
                        <td>{compactDate(point.periodEnd)}</td>
                        <td>
                          <DetailMetric
                            value={formatMoney(point.revenue, selectedCompany.currency)}
                            change={metricChange(trendPoints, point, 'revenue')}
                          />
                        </td>
                        <td>
                          <DetailMetric
                            value={formatMoney(point.operatingProfit, selectedCompany.currency)}
                            change={metricChange(trendPoints, point, 'operatingProfit')}
                          />
                        </td>
                        <td>
                          <DetailMetric
                            value={formatMoney(point.researchAndDevelopment, selectedCompany.currency)}
                            change={metricChange(trendPoints, point, 'researchAndDevelopment')}
                          />
                        </td>
                        <td>
                          <DetailMetric
                            value={formatPercent(operatingMargin(point))}
                            change={metricChange(trendPoints, point, 'margin')}
                          />
                        </td>
                        <td>
                          <DetailMetric
                            value={formatEmployeeDetail(point.employees)}
                            change={metricChange(trendPoints, point, 'employees')}
                          />
                        </td>
                        <td title={point.marketCap
                          ? `${point.marketCap.currency} · 期末 ${point.marketCap.periodEnd} · ${marketCapSourceName(point.marketCap.sourceUrl)}${point.marketCap.observationDate ? ` · 参考日 ${point.marketCap.observationDate}` : ''}`
                          : marketCapUnavailable[selectedCompany.id] ?? '该期间暂无可核验市值'}>
                          <DetailMetric
                            value={point.marketCap ? formatMoney(point.marketCap.value, point.marketCap.currency) : '--'}
                            change={metricChange(trendPoints, point, 'marketCap')}
                          />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {disclosurePoints.length > DEFAULT_DISCLOSURE_LIMIT && (
              <div className={styles.detailTableFooter}>
                <button
                  type="button"
                  className={styles.detailTableToggle}
                  aria-expanded={showAllDisclosures}
                  aria-controls="company-disclosure-table"
                  onClick={() => setShowAllDisclosures((current) => !current)}
                >
                  {showAllDisclosures
                    ? `收起至最近 ${DEFAULT_DISCLOSURE_LIMIT} 期`
                    : `显示全部 ${disclosurePoints.length} 期`}
                </button>
              </div>
            )}
          </details>

          <p className={styles.companyNote}>
            * 期末市值{companyMarketCaps[selectedCompany.id]?.length
              ? <>来源：{[...new Map(companyMarketCaps[selectedCompany.id].map(point => [marketCapSourceName(point.sourceUrl), point.sourceUrl])).entries()].map(([name, url], index) => (
                <span key={name}>{index > 0 && '、'}<a href={url} target="_blank" rel="noreferrer">{name}</a></span>
              ))}（{companyMarketCapCurrency(selectedCompany.id)}）。年度、半年均取期末值，不相加；缺失不补值。不同来源的股本统计及汇率口径可能有小幅差异。{effectiveMetric !== 'marketCap' && marketCapNotes[selectedCompany.id]}</>
              : `：${marketCapUnavailable[selectedCompany.id] ?? '暂无可核验数据，不推算。'}`}
          </p>

          {companyMarketCaps[selectedCompany.id]?.some(point => point.calculation) && <p className={styles.companyNote}>
            * 部分历史市值按历史股数与当时收盘价计算，{companyMarketCaps[selectedCompany.id].some(point => point.calculation?.sharesBasis === 'exchange-issued')
              ? '使用交易所同日发行股数和未复权价格，不重复加计 ADR。'
              : '使用 SEC 期末在外股数并还原价格的拆股影响，不使用加权平均股数或当前股本倒推。'}
          </p>}

          {selectedCompany.methodologyNote && (
            <p className={styles.companyNote}>* {selectedCompany.methodologyNote}</p>
          )}
        </div>}
        </section>

        <footer className={styles.methodology}>
          <strong>口径说明</strong>
          {companyFundamentalsDataset.methodology.map((item) => <span key={item}>{item}</span>)}
        </footer>
      </>}
    </main>
  );
}
