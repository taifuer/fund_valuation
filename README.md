# 全球资产看板

[![CI](https://github.com/taifuer/fund_valuation/actions/workflows/ci.yml/badge.svg)](https://github.com/taifuer/fund_valuation/actions/workflows/ci.yml)

聚合全球主要指数、资产、ETF、代表性公司与 QDII 基金公开数据，提供市场概览、区间表现、经营趋势和按目标日期对齐的基金估算净值。

[在线访问](https://fund.taifua.com/) · [数据与估算](./docs/DATA.md) · [部署运维](./docs/OPERATIONS.md)

## 核心能力

- **全球市场**：首页聚焦指数、资产、ETF 与汇率；覆盖 A 股、美股、港股及日韩台主要指数，现货闭市时可按规则展示活跃期货参考行情
- **走势分析**：近期视图支持最新至近5年的涨跌幅、现值与风险指标，支持表头排序、点击查看走势；长期视图提供指数和资产的月线、年度收益及 2 至 4 个标的同区间对比
- **QDII 基金**：独立基金页按需加载，按主动、指数分类，展示官方净值与历史表现；主动基金另提供待公布估值、实时参考和持仓穿透。默认指数基金统一仅采用官方净值，不参与持仓估算
- **公司趋势**：以离线数据呈现 53 家代表企业的经营指标，并补充可核验的期末市值、逐期来源与官方财报日程
- **本地数据层**：Flask API 只读取 SQLite 快照，独立 worker 负责抓取、校验、持久化与定期维护

## 技术架构

React 18 + TypeScript + Vite 6 · Flask + SQLite · Nginx + Gunicorn + Docker Compose

```text
浏览器 -> Vite / Nginx -> Flask API -> SQLite 快照与历史数据
                                        ^
独立 worker -> 公开数据源 ----------------+
```

页面请求不直接等待上游接口；公开数据源短暂异常时继续使用最近一次有效快照。详细设计见 [架构说明](./docs/ARCHITECTURE.md)。

## 快速开始

```bash
git clone https://github.com/taifuer/fund_valuation.git
cd fund_valuation
npm install
npm run backend:setup
```

分别启动后端、worker 和前端：

```bash
npm run backend
npm run backend:worker
npm run dev
```

首次运行可执行 `npm run backend:backfill` 初始化历史数据，随后访问 `http://localhost:5173`。Docker 部署、环境变量、备份与数据库维护见 [部署运维](./docs/OPERATIONS.md)。

## 演示

### 首页

![首页](./demo/overview.png)

### 走势

![走势](./demo/rank.png)

### 公司

![公司](./demo/company.png)

更多界面：[基金](./demo/fund.png) · [长期历史](./demo/history.png) · [区间涨幅](./demo/history_returns.png) · [长期对比](./demo/history_compare.png) · [股票走势](./demo/stock_history.png) · [基金详情](./demo/fund_detail.png) · [基金走势](./demo/fund_history.png) · [基金净值](./demo/fund_value.png)

## 文档

- [架构说明](./docs/ARCHITECTURE.md)：运行时拓扑、刷新策略、模块边界与状态接口
- [数据与估算](./docs/DATA.md)：数据来源、估算公式、公司数据口径与已知局限
- [公司数据维护](./docs/COMPANY_DATA.md)：离线财报数据、候选生成、审阅流程与财报日历来源
- [长期历史](./docs/LONG_TERM_HISTORY.md)：指数与资产覆盖范围、年度收益口径及补全方式
- [图表规范](./docs/CHARTS.md)：基础样式、坐标口径与桌面、触屏交互
- [部署运维](./docs/OPERATIONS.md)：本地开发、Docker、回填、备份、数据库维护与测试
- [项目复盘](./docs/PROJECT_RETROSPECTIVE.md)：从 QDII 估值工具演进为全球资产看板的决策与经验

## 免责声明

数据来自公开接口及公司披露，可能存在延迟、缺失或误差；估算结果仅供参考，不构成投资建议，基金净值以基金管理人正式披露为准。

## License

MIT
