import styles from './AboutPage.module.css';

const UPDATES = [
  {
    date: '2026年9月',
    title: '增加长期市场历史与年度收益',
    description: '新增主要指数与资产的月度长期走势、年度收益及多年区间涨幅，支持复合年化、完整自然年比较和各自全部历史。',
  },
  {
    date: '2026年8月',
    title: '扩展公司财报趋势与 QDII 估算',
    description: '新增代表性公司财报趋势，明确待公布估值、实时参考和已披露净值的日期口径，并更新基金季度持仓与日韩个股行情支持。',
  },
  {
    date: '2026年7月',
    title: '提升数据稳定性与使用体验',
    description: '将行情、历史和基金数据改为后台持续更新，优化移动端表格、基金详情、管理权限和运行诊断。',
  },
  {
    date: '2026年6月',
    title: '形成独立的数据分析页面',
    description: '新增基金、收益和风险页面，支持可分享路由、区间收益、最大回撤、收益回撤比和胜率等指标。',
  },
  {
    date: '2026年5月',
    title: '接入历史数据与本地服务',
    description: '加入官方基金净值、市场历史走势和详情查看，并使用 Flask 与 SQLite 管理数据抓取、缓存和增量更新。',
  },
] as const;

export default function AboutPage() {
  const analyticsEnabled = typeof __BAIDU_ANALYTICS_ID__ !== 'undefined' && /^[a-f0-9]{32}$/i.test(__BAIDU_ANALYTICS_ID__);
  return (
    <main className={styles.page} aria-labelledby="about-title">
      <header className={styles.pageHeader}>
        <h2 id="about-title" className={styles.pageTitle}>关于本站</h2>
      </header>

      <div>
        <section className={styles.section} aria-labelledby="about-introduction">
          <h3 id="about-introduction">本站简介</h3>
          <p>
            全球资产看板聚合主要市场指数、资产、ETF、代表性公司和 QDII 基金公开数据，提供市场概览、公司财报趋势、官方净值、持仓估算、长期走势、区间收益与风险指标，帮助了解不同市场、公司和基金的表现。
          </p>
          <p>
            行情主要来自新浪财经、腾讯财经、台湾证券交易所、Naver Finance 和 Coin Metrics，历史参考汇率来自欧洲中央银行；基金净值、资料及持仓主要来自天天基金、东方财富等公开接口。公司经营数据根据官方披露离线整理，并使用监管机构、交易所或证券行情结构化公开数据交叉校验，不在访问时实时抓取。不同数据源可能存在延迟、缺失或误差；基金估算基于已披露持仓、行情与汇率计算，不代表基金公司正式净值。基金净值以基金管理人正式披露为准，所有数据仅供参考，不构成投资建议。
          </p>
          <p>交流与问题反馈请联系邮箱：<a href="mailto:taifu@taifua.com">taifu@taifua.com</a>。</p>
          <p className={styles.privacyNote}><span aria-hidden="true">*</span>隐私说明：基金列表和筛选偏好保存在当前浏览器。本部署{analyticsEnabled ? '使用百度统计了解访问情况，统计服务可能记录访问设备、页面和 Cookie。' : '未启用第三方访问统计。'}</p>
        </section>

        <section className={styles.section} aria-labelledby="update-history">
          <h3 id="update-history">更新记录</h3>
          <ol className={styles.timeline}>
            {UPDATES.map((update) => (
              <li key={update.date}>
                <time>{update.date}</time>
                <div>
                  <h4>{update.title}</h4>
                  <p>{update.description}</p>
                </div>
              </li>
            ))}
          </ol>
        </section>
      </div>
    </main>
  );
}
