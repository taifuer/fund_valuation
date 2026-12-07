# 架构说明

## 运行时拓扑

```text
浏览器 -> Nginx -> React SPA
               -> Flask API -> SQLite
                                  ^
独立 worker -> 公开数据源 ---------+
```

普通页面的 Flask Web 请求只读取 SQLite 或持久化快照，不在请求过程中同步抓取公开接口，缺少基金资料时也不启动抓取线程。独立 worker 负责行情、基金净值、持仓、基金资料和历史数据的刷新，校验完整后原子发布看板快照。显式维护刷新和已授权基金管理查询为例外，受鉴权与限流约束。公司经营数据随前端版本发布，不进入运行时抓取链路。

这种设计把上游延迟与用户请求隔离：多位用户读取同一份服务器快照，上游异常时页面继续使用最近一次有效数据，冷启动也不会触发每位用户重复抓取。

## 数据刷新

- 现货交易时段通常每 1 分钟更新，开盘前 30 分钟提高检查频率
- 活跃期货通常每 2 分钟更新，加密资产每 5 分钟更新
- 全部相关市场闭市后，行情检查降低为约 15 分钟一次
- 最新基金净值在北京时间 16:00–23:30 每 30 分钟检查，其余时段每 2 小时检查
- 市场日线至少每 30 分钟检查；基金完整历史、历史汇率和数据库维护按日执行
- 早期日线补齐每30分钟最多4个串行请求，按可用覆盖优先补足5年；记录来源与进度、价格冲突待复核，不进入页面请求链路
- 最新季度持仓每天检查，基金规模、费率等低频资料每周检查

刷新任务使用 SQLite 租约避免多 worker 重复抓取；维护任务进入合并队列顺序执行，避免重任务堆积。行情快照、原始响应和上游缓存按保留周期自动清理，官方净值、日线和持仓等业务历史不会自动删除。

美股个股自 2026-12-07 交易日起支持夜盘成交。美东 21:00 至次日 04:00 为夜盘观察窗口，午夜前的成交归下一交易日；周末、假期及 20:00–21:00 维护时段不据时钟推算行情。仅当持仓有同一时段、同一估值目标日、不到 20 分钟的真实成交时，实时参考才采用夜盘价，涨跌以最近常规收盘价为基准。没有有效成交时沿用可核验的常规报价或日线；仅有旧夜盘快照时页面标为「延迟」。待公布估值、官方净值和历史收益不采用夜盘价，美股现货指数、期货时段和轮询频率不变。参见 [Nasdaq 上线公告](https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2026-77) 与 [NYSE Arca 交易日归属规则](https://www.nyse.com/publicdocs/nyse/markets/nyse-arca/rule-interpretations/2026/Extended_Hours_Trading_%28Arca_Equities%29_%2811.10.2026%29.pdf)。

## 前端边界

- `src/App.tsx`：全局路由、页面装配和共享市场状态
- `src/hooks/useQuotes.ts`：基金卡片轻量快照；估值只采用服务端结果
- `src/hooks/usePageData.ts`：概览、收益与独立汇率数据协调
- `src/components/`：市场卡片、基金详情、收益风险、公司经营和诊断页面
- `src/data/companies/*.ts`：按公司拆分的版本化经营数据与原始披露元数据
- `src/data/companyFundamentals.ts`：数据集聚合、口径说明与半年派生逻辑
- `src/data/companyReportCalendar.ts`：已披露及官方确认的财报日程
- `src/api.ts`、`src/http.ts`：API 契约、请求截止时间和响应解析
- `src/marketHours.ts`：按北京时间统一的市场时段与状态逻辑

收益、风险、长期历史、公司、关于和基金详情子模块按需加载，减少首次访问的 JavaScript 体积。页面路由保留筛选参数，刷新或分享链接后可恢复当前视图。`/history` 位于收益二级导航，只读取年度目录与选中标的的月度序列，不启动基金估值和大盘实时行情请求。

概览仅展示指数、资产、ETF 与汇率，通过 `/api/dashboard` 读取大盘快照，不请求基金净值、估值、持仓或历史数据。切回概览保留已加载行情，后台刷新不会把可用卡片替换成骨架屏。

基金页首屏使用 `/api/fundestimates?view=cards`，一次读取官方净值、服务端估值、汇率和市场状态，不包含逐项持仓行情。展开持仓后才读取该基金的完整估值快照，资料与走势继续按标签懒加载。快照缺失时不触发请求内计算，等待 worker 发布。正常重复快照直接返回，不进行额外 15 秒等待或强制重试。

卡片聚合快照与压缩详情分开存储，静态持仓按内容版本复用，每只基金保留最近三个详情版本供卡片固定引用。排除纯抓取/计算时钟后内容一致则跳过写入；真实报价时间、交易日期、价格、汇率和质量变化仍产生新版本，避免把旧行情伪装成新行情。闭市估算检查间隔最低为 5 分钟，有交易时最低为 1 分钟；实际刷新仍跟随行情任务，新官方净值由维护任务立即触发估算。

基金页首次进入默认筛选主动基金，之后在当前浏览器记住分类选择；链接中的 `strategy=active|index|all` 优先于本地偏好。指数基金默认按官方净值涨跌排序，主动基金首次进入按实时参考排序。收益页保留自身独立筛选，不受基金页偏好影响。

基金链接保留 `mode=preview|pending|official`、`order=asc|desc` 和展开标签 `tab=holdings|nav|trend|profile`；默认实时参考、降序可省略参数。指数基金不提供持仓估算标签，非法参数回退默认视图。

扩展持仓表默认只渲染前 20 项，可展开全部；展示截断不影响估算使用的持仓。未进入服务端日期对齐估算的行不在浏览器另外推算贡献。

浏览器请求超时覆盖响应体读取。历史图表缓存 5 分钟后再次访问会后台刷新；页面切换保留已加载卡片和各页筛选，加载提示预留高度，收益/风险表首次加载使用等高骨架行。

基金和市场走势图按容器宽度重算坐标，坐标字号保持固定；窄屏减少重叠刻度，不缩小整张图。刷新失败保留已有图表并标注缓存状态。

## 后端边界

- `backend/server.py`：Flask API 与鉴权入口
- `backend/worker.py`：数据刷新、快照发布和维护调度
- `backend/storage.py`：SQLite 连接、迁移和持久化
- `backend/estimation.py`：日期对齐、残差代理与校准门控
- `backend/performance.py`：历史收益、分红拆分调整与风险指标
- `backend/fund_disclosures.py`：基金净值趋势、累计净值和资产配置的纯数据解析
- `backend/backfill.py`：基金净值、市场日线、汇率和持仓历史回填
- `backend/daily_archive.py`：有界、可恢复的早期日线补齐，保留原始价格与独立校验状态
- `backend/long_history.py`：独立月末历史补全、年末基准校验、同区间涨跌及复合年化快照
- `backend/db_admin.py`：状态检查、备份、恢复和在线优化
- `backend/contracts.py`：API Schema 版本与结构校验
- `backend/snapshots.py`：内容寻址、压缩和固定版本的估值发布
- `backend/return_summaries.py`：历史修订检测与收益/风险摘要预计算
- `backend/worker_health.py`：无上游调用的 worker 心跳检查

前后端共用的标的与默认基金配置位于 `config/universe.json`，避免行情、历史和估值使用不同代码映射。

## API 与可观测性

核心页面使用聚合快照接口，基金详情和历史数据按需加载。主要接口包括：

- `/api/dashboard`：市场行情与汇率快照，概览页使用
- `/api/overview`：兼容旧版客户端的概览与基金净值摘要，新版概览不再调用
- `/api/fundnav`、`/api/fundestimates`、`/api/fundreturns`：基金净值与估值
- `/api/markethistory`、`/api/marketreturns`：市场历史与区间表现
- `/api/longhistory`：长期历史目录及单个标的月度序列、年度收益，只读持久化快照
- `/api/fundhistory`、`/api/fundholdings`：基金历史与持仓
- `/api/status`、`/api/meta`：公开状态和 API 契约信息
- `/api/health`、`/api/ready`：进程存活与数据库就绪检查

内部诊断位于 `/diagnostics`，需要 `FUND_VALUATION_DIAGNOSTICS_TOKEN`。API 响应包含 `X-Request-ID`、`X-Elapsed-ms` 和 `X-API-Schema-Version`，慢请求与未处理异常写入结构化日志。

Web 响应缓存按进程维护，限制为 512 项/16 MiB，写入时清理过期项并按 LRU 淘汰，不依赖独立 worker 清理内存。请求锁采用弱引用，只要仍有调用者持有或等待锁就保留，最后一个调用者释放引用后回收。限流桶同样有容量上限；这些限制仍为单进程约束，不承诺跨 Gunicorn 进程的严格总配额。

收益/风险摘要通过 SQLite 修订号触发 worker 重算，发布前再次校验修订号，防止并发写入把旧计算标记为新版本。API 不扫描全量历史、不依赖另一进程清理内存缓存；主要公共快照支持 ETag，认证响应禁止公共缓存。

修改收益或风险计算口径时，须同步递增 `backend/return_summaries.py` 的 `MODEL_VERSION`，使 worker 重建旧摘要；页面不展示模型版本不符的缓存。

页面级错误边界保留 header 导航，并在运行错误或旧页面引用已删除的懒加载文件时提供刷新入口；不自动循环重载。导航采用真实链接，支持新标签页和键盘操作；标题与摘要随路由更新。

## 日历覆盖

`config/holidays.json` 由前后端共用。2027 年已核验的现金市场日历来自 [NYSE](https://www.nyse.com/trade/hours-calendars) 和 [JPX](https://www.jpx.co.jp/english/corporate/about-jpx/calendar/index.html)。其他市场没有录入经核验的下一年安排前，诊断接口 `calendarCoverage` 会列入 `pending`，数据库来源标记为未核验的工作日兜底。不得把周末规则当成完整交易所日历；期货节假日交易安排仍需按合约单独核实。
