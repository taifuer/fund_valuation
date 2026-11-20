# 公司数据维护

公司经营数据是随前端版本发布的离线数据，不在页面访问时抓取。每家公司独立存放在 `src/data/companies/`，聚合入口为 `src/data/companyFundamentals.ts`。这种结构便于逐家公司核验、审阅和回滚，也避免一次更新触碰整份数据集。

## 数据口径

- 优先采用公司投资者关系页面、定期报告和业绩公告；监管机构与交易所结构化数据用于发现更新、生成候选和交叉校验。
- 营业收入、利润和研发指标保留原始披露币种与 GAAP、IFRS 或公司明确说明的报表口径；若公司未持续披露合并营业利润或标准研发费用，页面会明确标注采用的替代口径。
- 直接披露的单季度值优先于累计值。只有全年和前三季度均可核验时，才以全年减前三季度得到第四季度。
- 研发指标和员工人数缺失时保留为空，不根据比例、约数或相邻期间补造。
- 重述、业务拆分、重大收购及统计范围变化通过方法标记保留，不能静默覆盖历史口径。
- 披露明细中的“报告”指向该期间已核验的原始报告；“归档”仅指向公司官方历史报告入口，表示该期间尚未建立精确文档映射，不能视作逐期核验链接。

## 行业筛选

`src/data/companyIndustries.ts` 维护公司页的主营业务分组，只用于导航，不宣称是 GICS 等官方分类或投资风格标签。每家公司仅归入一组，新增公司时必须同时补齐映射；测试检查遗漏、重复及无效代码。

多业务公司按主要经营业务归类：三星、小米、华为、中国移动归入电子与通信，亚马逊归入互联网与电商，博通归入半导体，IBM 归入软件与服务。该分组不代表公司仅经营该项业务，业务结构发生显著变化时人工复核。零售与支付服务单独列组，不为减少选项而合并无关业务。

地区、行业、名称或代码搜索取交集。地区计数反映行业和搜索条件下的公司数量；行业子类别的计数反映地区和搜索条件下的公司数量，不受当前所选行业限制，“全部行业”不显示数量。筛选保留在 URL 中；无匹配结果时不展示筛选外的公司详情，可清除筛选恢复完整列表。首次进入默认美国、全部行业，并选择按英文名称排序的首家公司；链接中明确指定的公司和地区优先。仅使用离线元数据，不增加接口请求。

## 中国移动

- 采用上市公司中国移动有限公司合并报表，不混入母公司集团数据。营业利润固定中国企业会计准则口径，不以港股营运利润或 EBITDA 填补；年度利润与费用化研发从 FY2018 开始，见[招股说明书](https://static.cninfo.com.cn/finalpage/2021-12-21/1211972455.PDF)，后续取正式报告；东方财富 `RPT_F10_FINANCE_GINCOME` 仅用于交叉校验。早期及 FY2021 以前的半年同口径利润、研发缺口为 `null`，不会显示为 0 或参与不完整加总。
- 2026-11-07 扩展后：年度营收及员工为 **FY1998–FY2025，共 28 年**；半年营收为 **FY1998 H1–FY2026 H1，共 57 期**；季度为 **FY2021 Q1–FY2026 Q3，共 23 期**。最新报告见 [FY2026 Q3](https://static.cninfo.com.cn/finalpage/2026-10-21/1225613028.PDF)。FY1997 为成立后的非完整会计期间，不冒充完整年度；不把 FY2020 前三季度累计值拆成未知单季度。每个期间保留原始报告链接，旧报告日期按报告中业绩公布/批准日记录。
- 老数据来自官网 `https://www.chinamobileltd.com/en/ir/reports/arYYYY.pdf` / `irYYYY.pdf`，分别为对应年报/半年报；年度采用当期正式合并营收而非并购备考营收。FY2009 客户奖励会计政策、FY2013 产品销售收入列报、FY2015 铁通并表均注明边界；历史数值同比不等同后续公告中的重列可比同比。H2 为同年全年减 H1，明确标记为汇总；**FY2015 H1 使用 [FY2016 半年报告](https://www.chinamobileltd.com/en/ir/reports/ir2016.pdf) 重列的 345,691 百万元**，不拿未并表的 340,727 百万元直接相减。
- 年度员工 28/28；半年员工 50/57。FY1998–FY2000 H1 未核验到人数，FY2015–FY2018 H1 用工披露含外包或无法对齐在职员工口径，均留空。其他半年官方约数保留原文精度，包括 FY2023–FY2025 H1 约 45 万人、FY2026 H1 约 45.7 万人。标记早期并购、FY2014–FY2015 用工结构调整、FY2025 香港宽频并表。季度仅在 Q2/Q4 使用同日披露人数；虚线连接不超过一个年度的相邻披露点，不生成中间人数或同比。
- 研发采用费用化支出，不混入资本化研发投入。自动公告检查使用巨潮已核验身份 `600941,gshk0000941`（`sse`），排除客户/运营数据公告，发现候选后仍需人工核验。
- 期末市值采用 [0941.HK 的供应商公司级历史数据](https://stockanalysis.com/quote/hkg/0941/financials/ratios/?p=quarterly)，固定港股报价口径与 HKD，不作为 A/H 分股类合计市值或仅港股股份市值。2026-11-07 共 **65/69 个不同期末**，FY2000 起当前收录期间全部匹配，1998–1999 四个期末仍缺；早期数据由 CompaniesMarketCap 港币序列通过独立重合期校验后补充。港股周末期末最多回看至前一周五，保留实际参考日，不跨缺失交易日随意沿用。页面不新增实时请求。

## 更新流程

1. 查找可能需要更新的公司：

   ```bash
   npm run data:companies:check
   ```

   `--offline` 只检查本地披露周期，`--all` 展示全部 SEC 与非美来源结果，`--strict` 在发现报告候选、来源故障或访问受限时返回非零状态。联网模式串行检查 SEC 申报及中国、欧洲和亚太公司的官方披露归档；`--companies=adbe,oracle` 可缩小范围，`--output=/tmp/company-review.json` 可保存待审阅结果。官方归档的 `403`、`429` 或超时归为“访问受限”，SEC 请求失败单独列出；都不能当作“没有更新”。JSON 的 `summary` 和 Actions Summary 单独列出未完成核验的来源，归档可访问不等于财务数字已核验。

   SEC 检查不只比较最新报告期：同时检查 10-Q、10-K、20-F、40-F、近期修订报告，以及已披露期间后续提交的正式报告，提示员工人数、研发费用等待核查字段。通过美国上市代码识别的非美公司也参与检查。最近 45 天的 8-K / 6-K 每家公司最多核查两份，串行读取正文和同一申报目录下最多两份业绩附件，发现候选后仍需人工确认财务期间和 GAAP / IFRS 口径。8-K 的事件日期不能用作财季截止日，季度未披露员工人数也不视作待补缺口。

   “未发现更新披露”只表示本次检查范围内未发现候选，不保证所有数据已完整。显式记录的原始报告表示已审阅；自动生成的来源索引只定位文件，不能代替核验。业绩公告先发布、正式财报后补充的情况应分别复核，避免同一报告期漏掉新增字段。

   披露核查窗口从预计期末后一周开始，不再等到季末后 50–65 天才提示关注；较晚的人工复核阈值仍保留，不表示公司逾期披露。非美归档只有出现匹配期间的报告链接才列为候选，会议邀请、业绩预告、指引和仅提及报告期的文字不视为正式财报。批量草稿也串行抓取，不增加上游并发。

   比亚迪、中国移动官网归档没有命中候选或访问受限时，串行补查巨潮公告接口，使用核验后的证券代码、机构 ID 和交易所分类，校验报告名称、PDF 路径和检查截止日期；接口失败必须保留异常，不能当作“没有更新”。电话会通知、接入说明不算财报，但实际业绩演示材料仍可作为候选。SEC 和归档正文按解码后的实际字节数限制在 8 MiB，超限取消读取，不依赖可能缺失的 Content-Length。

2. 对 SEC 申报公司生成待审阅候选：

   ```bash
   npm run data:companies:draft -- --ticker=CSCO
   ```

   日常维护优先使用批量增量模式，一次检查全部 SEC 公司，只为确有新申报的公司生成候选：

   ```bash
   npm run data:companies:draft -- --all-updates
   ```

   可通过 `SEC_USER_AGENT` 设置符合 SEC 要求的联系标识。工具读取最新 10-Q/10-K 与 Company Facts，筛选直接季度或完整年度事实，只向标准输出写 JSON，绝不会修改正式数据。8-K、6-K、非标准 XBRL 标签、累计口径和重述仍需回到原始报告人工核验。

3. 更新对应的 `src/data/companies/<company>.ts`，在 `reportReferences` 中保存每个已核验期间的披露日期和原始链接；无法确认精确文件时保留官方归档回退，不填猜测链接。录入后执行：

   ```bash
   npm run data:companies:audit
   npm run test:unit
   npm run build
   ```

4. 公司数据核验通过后，同步当年 SEC 正式申报日历：

   ```bash
   npm run data:companies:calendar -- --year=2026 --write
   ```

   命令只为离线数据中已经存在的报告期间生成事件；如出现 `pending`，应先完成财报数据更新，不能只把申报日期写进日历。

## 逐期来源补全

### 2026-11-20 核验

- 补入 11 月 19 日披露的[阿里巴巴 FY2027 Q2 和 H1](https://www.sec.gov/Archives/edgar/data/1577552/000110465926130115/tm2630263d1_ex99-1.htm)、[拼多多 FY2026 Q3](https://investor.pddholdings.com/news-releases/news-release-details/pdd-holdings-announces-third-quarter-2026-unaudited-financial) 和[沃尔玛 FY2027 Q3](https://www.sec.gov/Archives/edgar/data/104169/000010416926000168/earningsreleasefy27q3.htm)。阿里半年采用直接披露值，产品开发费用与两季原报对账，期末人数不累加；沃尔玛营业收入取总收入，不用净销售额。
- Salesforce 12 月 2 日、博通 12 月 9 日均为官方确认的美国当地盘后业绩日程，尚未录入业绩数字。

### 2026-11-18 核验

- 更新腾讯、京东、百度、中芯国际、鸿海 FY2026 Q3，英伟达 FY2027 Q3、思科 FY2027 Q1，以及西门子、应用材料 FY2026 Q4 和全年。西门子全年是公司公布的初步业绩，利润沿用 Industrial Business Profit；应用材料全年业绩稿未披露期末员工数，留空。
- 腾讯的研发费用取[报表附注](https://www.tencent.com/wp-content/uploads/2026/11/E700_3Qresults.pdf)中的研发支出总额。鸿海采用[公开资讯观测站合并损益表](https://mopsov.twse.com.tw/server-java/t164sb01?step=1&CO_ID=2317&SYEAR=2026&SSEASON=3&REPORT_ID=C)的单季列，千新台币换算为百万；西门子按季度报告的千人精度记录员工。Visa [正式 10-K](https://www.sec.gov/Archives/edgar/data/1403161/000140316126000134/v-20260930.htm)补入年度员工约 34,800 人，不回填季度。
- 补充 8 个新报告期的市值；中芯国际继续保留 A/H 合并口径缺口。阿里、拼多多、沃尔玛、小米和美团只记已公告的预定日期，不提前生成财务数据。

### 2026-11-05 核验

- 补充 21 家公司的最新披露：苹果、高通、Visa FY2026 全年与 Q4；微软 FY2027 Q1；Arm、丰田 FY2027 Q2；谷歌、亚马逊、AMD、Intel、Palantir、百济神州、礼来、默沙东、辉瑞、诺和诺德、比亚迪、恒瑞、联发科、三星及海力士 FY2026 Q3。逐期原始链接写入公司文件，日历随之更新，不增加浏览器抓取。
- 比亚迪与恒瑞的 Q3 利润、研发费用由正式前三季度累计减半年报计算，恒瑞先保留原始精度再取整；不得用净利润代替营业利润。苹果和高通 Q4 与直接披露的单季损益表交叉核对，高通全年与季度合计的百万美元取整差保留。
- 苹果、高通只补年度员工数；谷歌、亚马逊、丰田有明确季度末员工数。百济神州公告日期的员工约数、诺和诺德公司简介中的人数不充当季度末值；Visa 新年度尚未核实到员工数，保持为空。
- 三星最新利润表以 0.1 万亿韩元披露，保留该精度与未经外部审阅的说明。海力士季度研发费用未核实，保持为空。诺和诺德使用报告值而非调整后利润，重大减值和礼来已取得在研项目费用附图表说明。

### 2026-10-26 核验

- 新增台积电、ASML、宁德时代、Netflix、Tesla、Meta、IBM、德州仪器和强生 FY2026 Q3，以及 TCS FY2027 Q2；每期附已核验披露链接，日历自动读取这些记录。
- 宁德时代 Q3 营业利润、研发费用由前三季累计值减半年报得出；ASML 与强生使用实际财季末 9 月 27 日，不统一改为 9 月 30 日。IBM、强生保留税前利润口径。
- TCS 保留印度卢比，采用公司提交的卢比版公告公开存档，与官网美元公告交叉核验；不把美元数值写入卢比序列。未持续单列的研发费用保持为空。
- 美光 FY2026 正式年报补充员工约 6.1 万人；Meta Q3 披露 66,775 人。Meta 的 98.9 亿美元法律相关费用、强生的 55 亿美元诉讼相关费用添加图表说明，不擅自剔除。
- 业绩预告和未来发布安排不写成季度实绩；新财季市值仅采用已验证来源，未披露员工数保持为空。

```bash
npm run data:companies:sources -- --write
npm run data:companies:sources -- --company=apple --write
```

工具串行读取 SEC 当前及历史申报索引，按真实财年截止日和报告类型精确匹配，生成 `src/data/companyReportSources.sec.ts`。失败时不改写索引；既有来源保留，人工核验的 `reportReferences` 优先。它只补来源链接，不核验或改写每个财务数值，不把推导的 Q4 自动指向单个报告，也不自动覆盖重述口径。非美公司继续以逐期官方报告人工核验，无法精确匹配的明确显示“归档”。

## 期末市值

`src/data/companyMarketCaps.json` 单独保存市值、币种、财报截止日、来源 URL 和采集时间，不改变官方财报原始数据。公司页新增可选指标和明细最后一列，默认仍显示营业收入；不增加市盈率。数据随前端发布，页面不请求行情接口。

主来源为 [Stock Analysis 财务比率页](https://stockanalysis.com/stocks/aapl/financials/ratios/?p=quarterly) 的历史 Market Capitalization 字段（页面注明的数据供应商为 S&P Global）。公开窗口通常为最近 20 个季度和 5 个年度。更早时期通过该站的 [Market Cap 历史页](https://stockanalysis.com/stocks/aapl/market-cap/) 与 [CompaniesMarketCap](https://companiesmarketcap.com/apple/marketcap/) 补充，仅收录公开且通过交叉核验的数据；不是公司官方披露指标，也不保证覆盖全部历史。

- 按 `periodEnd` 精确匹配，不按财报发布日或自然季度近似匹配；苹果等非自然季度公司也使用真实财季末。
- 市值是存量，半年/年度取对应期末值，不能像收入一样相加。同比只匹配上一财年同期间。
- 财务比率页未给出实际交易日，不伪造该日期。历史页额外保存 `observationDate`，表示来源记录的参考日，不保证是交易日。仅取精确期末记录、明确的年度/季度收盘记录，或美股财季末为周末时紧邻的前一交易日；不把较早周采样或未来点当成期末数据。
- 保留该市值字段的原始币种，可能不同于营收币种，例如腾讯市值为 HKD，财务报表为 CNY；ADR 公司使用供应商公司级市值，不再叠加另一上市地的相同权益。
- 中国移动明确标记“港股口径”，仅用于同一报价口径下的历史观察，不与 A 股估值序列拼接，也不代表 A/H 分股类加总值。其他 A/H 公司不据此自动启用，需分别核验来源。
- 补充来源必须与原始财务比率页至少 3 个期末重合，偏差中位数不超过 2%、最大偏差不超过 5%；不以此前补数自证。通过后只补缺失日期，不替换原始值。存在明显股本口径差异的来源整组拒绝，而不是放宽阈值。
- 宁德时代、恒瑞医药采用东方财富 `RPT_VALUEANALYSIS_DET` 的完整日频总市值历史，仅限港股上市前（分别为 [2025-05-20](https://www.catl.com/en/news/6451.html)、[2025-05-23](https://www.hengrui.com/media/detail-773.html)）。逐条校验总市值等于收盘价乘总股本，取期末之前最近交易日；港股上市后不把 A 股价格乘总股本当作 A/H 股合计市值。
- 三星采用包含普通股和优先股的来源口径。核验样本：2024 年末普通股 5,969,782,550 股、优先股 822,886,700 股，2024-12-30 收盘价分别为 53,200 和 44,200 韩元，合计 353,964,023,800,000 韩元，与来源一致。股本见[三星上市信息](https://www.samsung.com/global/ir/stock-information/listing-Info/)，历史收盘价由 NAVER `siseJson.naver` 的 005930、005935 日线复核；不重复加计存托凭证。
- 美股较早的特殊财年末可通过 [SEC Company Facts](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) 与 Yahoo 历史收盘价补充：优先采用精确期末的 `CommonStockSharesOutstanding`；缺少时仅接受同一申报、同一期末的已发行股数减库存股，或日期恰好一致的封面股数。采用最早及时申报，不使用加权平均股数、较晚封面日期、后续拆股重述的比较数；期末至申报之间发生拆股的记录暂不计算。价格取 `quote.close` 而非含分红复权的 `adjclose`，还原之后发生的拆股，再乘当时股数。保存 `calculation` 中的股数口径、申报日期、价格、拆股系数和价格 URL，图表选点可追溯两项来源。
- 台积电、联发科和鸿海通过台湾证券交易所的 [MI_QFIIS 发行股数](https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS?date=20190329&selectType=ALLBUT0999&response=json) 与 [MI_INDEX 未复权收盘价](https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date=20190329&type=ALLBUT0999&response=json) 补历史。必须是同一交易日、同一股票代码，保持 TWD 和当地发行股本口径，不使用 ADR 价格或重复加计 ADR。期末休市日通过日频行情前后相邻交易日核验，不跳过空价格、停牌或截断响应；同一方法也用于核验 CompaniesMarketCap 周末/假日期末缺口。
- 华为未上市；比亚迪、中芯国际、百济神州的多地上市合计口径尚未核验，暂留空，具体原因见 `marketCapUnavailable`。其他公司也可能缺少早期或上市前的记录。缺失不表示零市值，不插值、不沿用相邻期、不用当前股本倒推。

2026-10-13 补数后，共有 1,409 个不同期末（新增 167 个），27 家公司覆盖当前收录的全部财报期末。按页面实际序列统计：年度 360/419、半年 698/817、季度 1,374/1,612。三种频率共享相同期末，不能将覆盖数相加当作独立记录数；分母含未上市及多地上市口径暂缺的公司。美股特殊财年、台湾三家公司和部分港欧公司得到补充，礼来、Visa 等未通过股本口径交叉核验的旧来源仍拒绝写入。

离线维护命令：

```bash
npm run data:companies:market-cap -- --company=apple --write
npm run data:companies:market-cap -- --write
npm run data:companies:market-cap -- --offline --write
npm run data:companies:market-cap:backfill -- --write
npm run data:companies:market-cap:backfill -- --companies=apple,tencent --write
npm run data:companies:market-cap:backfill -- --offline --write
npm run data:companies:market-cap:shares -- --companies=apple,tsmc --write
npm run data:companies:market-cap:shares -- --offline --write
# 强制重新获取股数与价格缓存；不指定公司时检查全部公司缺口
npm run data:companies:market-cap:shares -- --refresh --write
```

脚本串行访问，各项维护命令也应依次运行。原始响应缓存于 git 忽略的 `data/company-market-caps/`、`data/company-market-cap-history/`、`data/company-market-cap-shares/`。后两者生成 `coverage.json`，列出覆盖数、缺失日期和拒绝原因；股数补数报告还按年度、半年、季度分别统计。股数脚本优先复用缓存，`--refresh` 重抓，`--offline` 只用缓存；CompaniesMarketCap 原始页需先运行历史补数命令获取。没有 `--write` 时仅校验。只解析 JSON 或 JavaScript 字面量，不执行上游代码，不读取付费墙后数据。校验来源路径、币种、日期、值和年度/季度同日期一致性。主来源任一所选公司失败时不覆盖正式文件；补历史按来源隔离失败，仅合并核验通过的新增记录。始终保留已保存的较早历史及原始值。更新后执行 `npm test`、`npm run data:companies:audit` 和 `npm run build`，审阅差异后再发布；不是 worker 自动更新任务。

## 财报日历

日历与公司数据一样离线维护，日期分为两类：

- `已披露`：报告已经发布，链接指向原始报告或监管申报文件。
- `已确认`：公司、监管机构或交易所已正式公布披露日期，链接指向确认公告。

来源按可信度使用：

- [SEC `submissions` 与 Company Facts](https://www.sec.gov/about/developer-resources) 适合识别美国公司已经提交的 10-Q/10-K 和提取候选指标，但不提供可靠的未来披露安排。
- 港交所[董事会会议日期公告](https://www1.hkexnews.hk/search/predefineddoc.xhtml?predefineddocuments=5)和[巨潮资讯预约披露页](https://www.cninfo.com.cn/new/commonUrl?url=data%2Fyuyuepilu)适合核验港股、A 股正式日程；日期变更时需同步更新。
- 公司投资者关系财务日历适合补充其他市场的正式确认日期。
- [Alpha Vantage](https://www.alphavantage.co/documentation/#earnings-calendar) 和 [Finnhub](https://finnhub.io/docs/api/earnings-calendar) 提供财报日历接口，但需要令牌，且未来日期包含预期数据。它们可用于维护时发现候选，不作为页面运行时依赖，也不能直接标记为官方确认。

当年 SEC 历史事件由维护命令生成到 `src/data/companyReportCalendar.sec.ts`；非美市场已核验报告、最新报告和未来正式日程在 `src/data/companyReportCalendar.ts` 合并并按公司与报告期间去重。日历允许快速切换已有事件月份，但不是全部上市公司的穷举披露清单。没有原始来源链接的预测日期不进入日历，避免用户把估计时间误认为公司公告。
