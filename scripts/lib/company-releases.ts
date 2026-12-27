import type { CompanyFundamentals } from '../../src/types';
import type { CompanyReportFreshness } from '../../src/data/companyReportMaintenance';
import { parse, type DefaultTreeAdapterMap } from 'parse5';
import { readReportText } from './report-response';

export type CompanyReleaseProvider =
  | '港交所'
  | '巨潮资讯'
  | '台湾公开资讯观测站'
  | '韩国 DART'
  | '上海清算所'
  | '官方投资者关系';

export interface CompanyReleaseProbe {
  company: string;
  ticker: string;
  provider: CompanyReleaseProvider;
  latest: string;
  expected: string;
  status: '来源可用' | '需要人工核查' | '命中报告候选' | '访问受限' | '来源异常';
  source: string;
  error?: string;
  candidateLinks?: Array<{ period: string; title: string; url: string }>;
}

type FetchLike = (input: string | URL | Request, init?: RequestInit) => Promise<Response>;

// Verified CNINFO identities; these A-share listings use their existing HK org IDs.
const CNINFO_LISTINGS: Record<string, { code: string; orgId: string; column: string }> = {
  byd: { code: '002594', orgId: 'gshk0001211', column: 'szse' },
  chinaMobile: { code: '600941', orgId: 'gshk0000941', column: 'sse' },
};

export function companyReleaseProvider(url: string): CompanyReleaseProvider {
  const hostname = new URL(url).hostname.toLowerCase();
  if (hostname.endsWith('hkexnews.hk')) return '港交所';
  if (hostname.endsWith('cninfo.com.cn')) return '巨潮资讯';
  if (hostname.includes('mops.twse.com.tw') || hostname.endsWith('twse.com.tw')) {
    return '台湾公开资讯观测站';
  }
  if (hostname.endsWith('dart.fss.or.kr')) return '韩国 DART';
  if (hostname.endsWith('shclearing.com.cn')) return '上海清算所';
  return '官方投资者关系';
}

function normalizeSearchText(value: string): string {
  return value
    .normalize('NFKD')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

export function expectedPeriodSearchTerms(period: string): string[] {
  const quarter = /^FY(\d{4}) Q([1-4])$/.exec(period);
  if (quarter) {
    const [, year, number] = quarter;
    const ordinal = ['first', 'second', 'third', 'fourth'][Number(number) - 1];
    const chineseOrdinal = ['一', '二', '三', '四'][Number(number) - 1];
    return [
      `fy${year} q${number}`,
      `q${number} ${year}`,
      `${year} q${number}`,
      `${number}q ${year}`,
      `${year} ${number}q`,
      `${number}q${year}`,
      `${year}q${number}`,
      `${ordinal} quarter ${year}`,
      `${year} ${ordinal} quarter`,
      `${year}年第${chineseOrdinal}季度`,
      `${year}年第${chineseOrdinal}季度报告`,
      `${year}年${chineseOrdinal}季度报告`,
      `${year}年第${chineseOrdinal}季度報告`,
      `${year}年${chineseOrdinal}季度報告`,
      `${year} ${number}분기`,
      ...(number === '2' ? [`${year}年半年度报告`, `${year}年半年度報告`] : []),
      ...(number === '4' ? [`${year}年年度报告`, `${year}年年度報告`] : []),
    ];
  }

  const half = /^FY(\d{4}) H([12])$/.exec(period);
  if (half) {
    const [, year, number] = half;
    const ordinal = number === '1' ? 'first' : 'second';
    return [
      `fy${year} h${number}`,
      `h${number} ${year}`,
      `${year} h${number}`,
      `${ordinal} half ${year}`,
      `${year} ${ordinal} half`,
      `${year} half year results`,
      `${year}年半年度报告`,
      `${year}年半年度報告`,
      `${year}年中期业绩`,
      `${year}年中期業績`,
    ];
  }

  const annual = /^FY(\d{4})$/.exec(period);
  if (annual) {
    const year = annual[1];
    return [
      `fy${year} results`,
      `${year} full year results`,
      `full year ${year} results`,
      `${year} annual results`,
      `${year} annual report`,
      `${year}年度报告`,
      `${year}年度報告`,
      `${year}年年度报告`,
      `${year}年年度報告`,
      `${year}年报`,
      `${year} 사업보고서`,
    ];
  }
  return [];
}

export function sourceMentionsExpectedPeriod(source: string, period?: string): boolean {
  if (!period) return false;
  const normalized = normalizeSearchText(source);
  return expectedPeriodSearchTerms(period)
    .some((term) => normalized.includes(normalizeSearchText(term)));
}

export function extractReportCandidates(body: string, baseUrl: string, periods: string[]) {
  const links: Array<{ title: string; url: string }> = [];
  type Node = DefaultTreeAdapterMap['node'];
  const text = (node: Node): string => node.nodeName === '#text' && 'value' in node ? node.value
    : 'childNodes' in node ? node.childNodes.map(text).join(' ') : '';
  const walk = (node: Node) => {
    if ('tagName' in node && node.tagName === 'a') {
      const href = node.attrs.find(attr => attr.name === 'href')?.value;
      if (href) {
        try {
          const url = new URL(href, baseUrl);
          if (url.protocol === 'https:') links.push({ title: text(node).trim(), url: url.href });
        } catch { /* malformed upstream link */ }
      }
    }
    if ('childNodes' in node) node.childNodes.forEach(walk);
  };
  walk(parse(body));
  const seen = new Set<string>();
  return periods.flatMap(period => links.filter(link => {
    let decodedUrl = link.url;
    try { decodedUrl = decodeURI(decodedUrl); } catch { /* keep the original URL */ }
    const evidence = `${link.title} ${decodedUrl}`;
    const key = `${period}:${link.url}`;
    if (/^(?:live\s+)?webcast(?:\s+replay)?$/i.test(link.title)) return false;
    const titleYears: string[] = link.title.match(/\b20\d{2}\b/g) ?? [];
    if (titleYears.length && !titleYears.includes(period.slice(2, 6))) return false;
    const schedulingOnly = /invitation|\binvite\b|guidance|preliminary|\bcalendar\b|will\s+(?:report|announce|release)|to\s+(?:report|announce|release)|announcement\s+of\s+(?:a\s+)?(?:webcast\s+)?conference\s+call|conference\s+call\s+(?:access|registration|details)|邀请|邀請|预告|預告|业绩预期|業績預期|公告日期|发布日期|發佈日期|잠정|안내/i.test(evidence);
    if (seen.has(key) || !/\.pdf(?:[?#]|$)|report|results|earnings|报告|報告|业绩|業績|실적/i.test(evidence)
      || schedulingOnly || !sourceMentionsExpectedPeriod(evidence, period)) return false;
    seen.add(key);
    return true;
  }).map(link => ({ period, ...link })));
}

async function probeInvestorRelations(
  company: CompanyFundamentals,
  freshness: CompanyReportFreshness,
  fetchImpl: FetchLike,
  expectedPeriod: string | undefined,
): Promise<CompanyReleaseProbe> {
  const common = {
    company: company.name,
    ticker: company.ticker,
    provider: companyReleaseProvider(company.sourceUrl),
    latest: `${freshness.latestPeriod} · ${freshness.latestPeriodEnd}`,
    expected: freshness.expectedPeriod
      ? `${freshness.expectedPeriod} · ${freshness.expectedPeriodEnd}`
      : '-',
    source: company.sourceUrl,
  };

  try {
    const response = await fetchImpl(company.sourceUrl, {
      headers: {
        Accept: 'text/html,application/xhtml+xml,application/pdf;q=0.8,*/*;q=0.5',
        'User-Agent': 'fund-valuation company-data maintenance taifu@taifua.com',
      },
      redirect: 'follow',
      signal: AbortSignal.timeout(12_000),
    });
    if (!response.ok) {
      const accessRestricted = response.status === 401
        || response.status === 403
        || response.status === 429;
      return {
        ...common,
        status: accessRestricted ? '访问受限' : '来源异常',
        error: `HTTP ${response.status}`,
      };
    }

    const contentType = response.headers.get('content-type') ?? '';
    const body = contentType.includes('html') || contentType.includes('text')
      ? await readReportText(response)
      : '';
    const periods = [...new Set([...company.annual, ...company.halfYear, ...company.quarterly].map(point => point.period))];
    if (expectedPeriod) periods.push(expectedPeriod);
    const candidateLinks = extractReportCandidates(body, company.sourceUrl, periods);
    if (candidateLinks.some(link => link.period === expectedPeriod)) {
      return { ...common, status: '命中报告候选', candidateLinks };
    }
    if (freshness.status === 'review' || sourceMentionsExpectedPeriod(body, expectedPeriod)) {
      return { ...common, status: '需要人工核查', candidateLinks };
    }
    return { ...common, status: '来源可用', candidateLinks };
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    const accessRestricted = /abort|timeout/i.test(message);
    return {
      ...common,
      status: accessRestricted ? '访问受限' : '来源异常',
      error: message,
    };
  }
}

interface CninfoAnnouncement {
  secCode?: string;
  announcementTitle?: string;
  adjunctUrl?: string;
}

export function cninfoReportCandidates(
  announcements: readonly CninfoAnnouncement[], code: string, periods: readonly string[], asOf: string,
) {
  return announcements.flatMap(item => {
    if (item.secCode !== code || typeof item.announcementTitle !== 'string'
      || typeof item.adjunctUrl !== 'string') return [];
    const path = /^finalpage\/(\d{4}-\d{2}-\d{2})\/\d+\.pdf$/i.exec(item.adjunctUrl);
    if (!path || path[1] > asOf || /摘要|取消|预约|預約|预告|預告/.test(item.announcementTitle)) return [];
    const title = item.announcementTitle;
    if (!/报告|報告|业绩|業績/.test(title) || /客户数据|客戶數據|运营数据|運營數據/.test(title)) return [];
    return periods.filter(period => sourceMentionsExpectedPeriod(title, period))
      .map(period => ({ period, title, url: `https://static.cninfo.com.cn/${item.adjunctUrl}` }));
  });
}

export async function probeCompanyReleaseSource(
  company: CompanyFundamentals,
  freshness: CompanyReportFreshness,
  fetchImpl: FetchLike = fetch,
  asOf = new Date().toISOString().slice(0, 10),
): Promise<CompanyReleaseProbe> {
  // Investor pages often link to the calendar or outlook before a reporting period ends.
  const expectedPeriod = freshness.expectedPeriodEnd && freshness.expectedPeriodEnd > asOf
    ? undefined : freshness.expectedPeriod;
  const primary = await probeInvestorRelations(company, freshness, fetchImpl, expectedPeriod);
  const listing = CNINFO_LISTINGS[company.id];
  if (!listing || primary.status === '命中报告候选') return primary;
  const source = 'https://www.cninfo.com.cn/new/hisAnnouncement/query';
  try {
    const response = await fetchImpl(source, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
        'User-Agent': 'fund-valuation company-data maintenance taifu@taifua.com',
        Referer: 'https://www.cninfo.com.cn/',
      },
      body: new URLSearchParams({
        pageNum: '1', pageSize: '30', column: listing.column, tabName: 'fulltext',
        stock: `${listing.code},${listing.orgId}`, searchkey: '',
        category: 'category_ndbg_szsh;category_bndbg_szsh;category_yjdbg_szsh;category_sjdbg_szsh;',
        seDate: `${asOf.slice(0, 4)}-01-01~${asOf}`, isHLtitle: 'false',
      }),
      signal: AbortSignal.timeout(12_000),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const payload = JSON.parse(await readReportText(response)) as {
      announcements?: CninfoAnnouncement[] | null; totalAnnouncement?: number; hasMore?: boolean;
    };
    if (!Number.isFinite(payload.totalAnnouncement)
      || (payload.announcements != null && !Array.isArray(payload.announcements))) {
      throw new Error('Invalid CNINFO response');
    }
    const periods = [...new Set([...company.annual, ...company.halfYear, ...company.quarterly]
      .map(point => point.period))];
    if (expectedPeriod) periods.push(expectedPeriod);
    const candidateLinks = cninfoReportCandidates(payload.announcements ?? [], listing.code, periods, asOf);
    const status = candidateLinks.some(link => link.period === expectedPeriod)
      ? '命中报告候选' : payload.hasMore || freshness.status === 'review' ? '需要人工核查' : '来源可用';
    return { ...primary, provider: '巨潮资讯', source, status, candidateLinks, error: undefined };
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return { ...primary, status: /401|403|429|abort|timeout/i.test(message) ? '访问受限' : '来源异常',
      error: `CNINFO fallback: ${message}` };
  }
}
