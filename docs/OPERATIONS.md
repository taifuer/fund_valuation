# 部署运维

## 本地开发

要求 Node.js 24 LTS（见 `.nvmrc`）、npm、Python 3 和 SQLite。CI 固定 Ubuntu 24.04，与 Docker 前端构建均使用 Node 24；不要求升级宿主机 Docker 引擎。首次安装：

```bash
git clone https://github.com/taifuer/fund_valuation.git
cd fund_valuation
npm install
npm run backend:setup
```

分别在三个终端启动：

```bash
npm run backend         # Flask API，默认 http://127.0.0.1:8000
npm run backend:worker  # 独立数据刷新进程
npm run dev             # Vite，默认 http://localhost:5173
```

Vite 将 `/api/*` 代理至本地 Flask。首次运行建议执行一次 `npm run backend:backfill`。

## 历史回填

回填脚本默认读取 `config/universe.json`，增量写入 `data/fund_valuation.db`：

```bash
npm run backend:backfill
npm run backend:backfill -- --full
npm run backend:backfill -- --skip-markets
npm run backend:backfill -- --skip-funds
npm run backend:backfill -- --use-cache
npm run backend:backfill -- --fund-code 118001
npm run backend:backfill -- --fund-codes 118001,457001
npm run backend:backfill -- --holdings-years 5
npm run backend:backfill -- --fx-years 6
npm run backend:backfill -- --skip-fx
```

页面请求不会补抓历史或基金资料。新增基金的身份/净值查询沿用管理权限，后续资料、净值、持仓和行情由 worker 维护；缺失资料等待维护任务，不阻塞打开详情。

普通行情读取也不联系上游或写日历、汇率历史。日经和台湾指数的来源替换在采集时完成；回退行情保留原采集时间。交易日历在启动及跨年时写入。每年第四季度按交易所公告复核下一年；仅确认部分日期的市场仍列为待核验，不能把工作日推断当作全年官方日历。

2027 年 A 股已按[上交所年度公告](https://www.sse.com.cn/disclosure/announcement/general/c/c_20261223_10841920.shtml)核对，周末补班不开市。韩国按[韩国交易所公告](https://kind.krx.co.kr/external/2026/12/17/000119/20261216003059/99303.htm)处理 2026 年末休市和 2027 年首日延迟开盘（1 月 4 日北京时间 09:00 开市，收盘不变），全年仍标为部分核验。

期货独立核查：[港交所](https://www.hkex.com.hk/-/media/HKEX-Market/Services/Circulars-and-Notices/Participant-and-Members-Circulars/HKFE/2026/MO_DT_247_26_c.pdf)指定半日市不再开夜盘，凌晨交易归属于前一日的夜盘。美国期货按[芝商所交易时段](https://www.cmegroup.com/trading-hours)及[年末品种安排](https://lpfutures.com/christmas-new-year-2026-futures-trading-hours/)区分股指和金属、能源，配置使用芝加哥时间。已录入的特殊安排不代表全年核验完成。

长期走势另存完整月份的月末收盘，不替代现有日线，当月不纳入。首次可串行补齐台湾历史月份，并核验更早的FRED/Yahoo档案，随后由 worker 小批维护；无需新增服务：

```bash
npm run backend:history -- --twse-months=360
npm run backend:history -- --extend
npm run backend:history -- --audit-only
npm run backend:history -- --publish-only
```

预览或测试应设置 `FUND_VALUATION_DATA_DIR` 到隔离目录。`--audit-only` 检查覆盖与缺月，`--publish-only` 只重建年度快照，两者不访问上游；覆盖范围、线上网络核验和来源许可限制见 [长期历史](./LONG_TERM_HISTORY.md)。

## Docker Compose

```bash
cp .env.example .env
# 按需生成独立随机令牌；未配置时诊断和基金管理保持关闭
docker compose up --build -d
```

默认访问 `http://localhost:8080`，仅绑定 `127.0.0.1`。服务包括 Nginx 前端、Gunicorn 后端和独立 worker；SQLite 与备份目录挂载到宿主机。对外访问由外层反向代理提供 HTTPS。

重要配置：

- `FUND_VALUATION_DIAGNOSTICS_TOKEN`：内部诊断令牌
- `FUND_VALUATION_ENABLE_FUND_MANAGEMENT`：是否开放基金管理入口
- `FUND_VALUATION_FUND_MANAGEMENT_TOKEN`：基金管理独立令牌
- `FUND_VALUATION_CORS_ORIGINS`：可选跨域来源白名单，逗号分隔；默认同源，不开放任意来源
- `FUND_VALUATION_HTTP_HOST`：Compose 对外绑定地址
- `FUND_VALUATION_BACKUP_HOST_DIR`：宿主机备份目录
- `FUND_VALUATION_SNAPSHOT_RETENTION_DAYS`：行情快照保留天数
- `FUND_VALUATION_FX_HISTORY_YEARS`：历史汇率覆盖年数
- `FUND_VALUATION_BAIDU_ANALYTICS_ID`：可选的百度统计站点 ID

完整默认值和说明以 `.env.example` 为准。不要把令牌写入仓库。管理功能必须同时配置启用标志和非空令牌，不再支持匿名开放模式；已知示例占位令牌会使启动失败。可用 `openssl rand -hex 32` 分别生成两个令牌。

`refresh=1` 和诊断时间参数 `now=` 需要通过 `X-Diagnostics-Token` 传入维护令牌；无令牌返回 403。基金相关刷新也接受有效的基金管理令牌，但不能据此刷新任意市场数据或模拟时间。维护请求另设每客户端每进程 20 次/分钟限制，认证响应均为 `private, no-store`；日常更新仍运行 worker，不由浏览器轮询强制刷新。

Worker 的 Docker 健康检查只读取刷新租约，不发起上游请求，也不因正常休市而失败。历史任务失败、日历覆盖和上游详情保留在需要令牌的诊断中；公开 `/api/datahealth` 仅返回 worker 预发布的数量/时间摘要，不暴露路径、主机标识或原始错误。容器标记 unhealthy 不等于自动重启，需由运维监测处理。

反向代理限流通过 `FUND_VALUATION_TRUSTED_PROXIES` 指定可信 IP/CIDR，从直连地址向左逐级验证转发链，不直接采用用户可伪造的最左 IP。本地默认只信任 loopback；Compose 默认额外信任标准 Docker 网桥 `172.16.0.0/12`，生产应收窄为实际代理网段，非标准 Docker 网段需显式配置。保持 backend 端口不对公网开放。多进程下严格总配额应配置在最外层可信 Nginx，当前应用内限流是每进程保护。

## 数据库维护

SQLite 在后端、worker 或回填脚本启动时自动执行向前兼容迁移：

```bash
npm run backend:db -- status
npm run backend:db -- migrate
npm run backend:db -- backup
npm run backend:db -- restore data/backups/fund_valuation-YYYYMMDD-HHMMSS.db --confirm RESTORE
```

Docker 环境可使用工具 profile：

```bash
docker compose --profile tools run --rm db-tools python -m backend.db_admin status
docker compose --profile tools run --rm db-tools python -m backend.db_admin backup
docker compose --profile tools run --rm db-tools python -m backend.db_admin optimize
```

`optimize` 只执行在线维护。`--vacuum` 会重建数据库文件，应先停止 backend 与 worker，并确认已有可恢复备份后再执行。

## 备份与清理

Docker worker 默认每天创建一次通过完整性校验的 SQLite 备份，仅保留最近 1 份。部署前备份独立保留最近 1 份，仅在新备份验证和部署验收通过后轮换；失败部署不会触发清理。规则按标准时间戳文件名匹配；自定义名称的手工备份和恢复前安全备份不自动删除。生产环境应把 `FUND_VALUATION_BACKUP_HOST_DIR` 设置到 Web 根目录之外，并由独立任务同步到异地或对象存储。已有部署如在 `.env` 中设置了保留数，需同步设为 `FUND_VALUATION_BACKUP_MAX_FILES=1`，否则环境变量会覆盖新默认值。

行情快照、原始响应和响应缓存属于可再生成数据，会按配置周期清理并执行非阻塞 WAL checkpoint 与 `PRAGMA optimize`；基金净值、市场日线和季度持仓不会被自动删除。恢复数据库前会自动备份当前文件，生产恢复仍建议先停止 backend 和 worker。

新原始响应使用 gzip 保存；旧文件按原保留周期自然轮换。响应缓存默认限制为 64 MiB，维护时优先淘汰最旧缓存。最新行情另存小表，清理旧分钟采样不会清空最新行情。已对账且超过 30 天的估值审计仅移除大型逐持仓明细，保留日级结果、质量和校准字段；不删除校准样本，不自动 `VACUUM`。备份仍为日常 1 份 + 部署前 1 份。

Schema 18 增加摘要修订号、预计算收益摘要和最新行情表，不重建大历史表。Worker 启动及增量维护时发布收益/风险摘要；接口只读已发布结果，启动后暂缺摘要时等待 worker，不回退到请求内计算。财务数据修正、分红和拆股因子修改会触发重算，单纯刷新抓取时间不会触发。

## 构建与测试

```bash
npm test
npm run test:e2e
npm run build
npm run preview
```

CI 在 `main`、`dev` 的 push 和 pull request 上执行后端、前端和浏览器测试，并构建 Docker 镜像、启动临时 Compose 环境、验证健康检查、API、SPA 路由和数据库完整性。CI 不连接生产服务器。

浏览器测试默认使用独立端口 5174/8001 和 `test-results/backend-data`，拒绝复用已运行服务；占用时通过 `FUND_E2E_FRONTEND_PORT` / `FUND_E2E_BACKEND_PORT` 指定其他空闲端口。无障碍检查覆盖主要页面的颜色对比度、名称和 ARIA 语义。

## 串行更新与恢复验收

已经部署过的环境可以先预演，确认后加 `--execute`：

```bash
.venv/bin/python -m backend.deployment --project fund_valuation --commit <完整提交SHA> --url http://127.0.0.1:8080
```

执行时要求工作区干净且提交匹配；复用现有 `.env`，依次构建四个镜像，保存旧镜像引用，停止本项目两个写进程，备份并验证隔离恢复，再迁移、启动、检查 API 和页面路由。脚本不拉取代码、不操作其他 Compose 项目、不清理全局 Docker 缓存，也不会自动恢复线上数据库。首次部署仍使用前面的 Compose 命令。

恢复清单位于 `data/deployments/`，不含令牌。兼容数据库版本时，可用 `--rollback data/deployments/<时间>.json --execute` 回退镜像；数据库版本高于旧镜像支持范围时会拒绝回退，必须先人工评估是否恢复备份及期间新增数据。失败后按清单检查阶段，不自动覆盖数据。

独立验证现有备份，不接触运行中的数据库：

```bash
npm run backend:db -- verify-backup /path/to/backup.db
```

命令在临时目录恢复、迁移并检查完整性和历史行数，然后删除临时副本。CI 也执行这项验收。生产仍需浏览器检查数据、console 和移动端交互，HTTP 验收不能替代这些检查。

## 内部监测与财报检查

首页状态点反映服务和主要市场数据的可用性，不代表全部持仓行情都已更新。worker 超过 20 分钟未成功刷新、市场行情缺失或异常，以及持仓/估值行情异常同时达到 3 项和该类总数的 10%（该类不足 3 项时全部异常），会显示橙色；请求失败时显示灰色。少量持仓异常不改变绿色状态，但悬停提示和受令牌保护的诊断页仍保留异常数量、范围与原因，不修改原始行情的有效性判断。

worker 每5分钟发布轻量状态快照。`/api/status` 仅读取该快照和心跳，不在访问页面时遍历全部持仓；快照未生成或超过20分钟未检查会标记「状态检查待更新」，不继续沿用绿色。完整诊断仍由受保护接口按需计算。行情源的交易时间与抓取时间独立保存，长假期间不把旧收盘时间改成今天。

SQLite 清理按批次提交，压缩在写事务之外完成，写回前检查缓存内容未被其他进程更新。worker 租约、心跳遇到短暂锁竞争最多重试3次，仍失败则留待下一轮，不退出进程；其他数据库异常不静默忽略。

数据库 v17 兼容早期开发库版本号与表结构不一致的情况，补齐净值详情、复权因子和披露元数据表，并允许缺失净值涨跌幅为空；保留已有净值和历史数据，不回写旧迁移。

受令牌保护的运行诊断读取 worker 发布的上游检查结果和采集时间；首次发布前显示待更新，不使用 Web 进程的空计数。接口 P95 是当前 Gunicorn 进程每条路由最近 256 个样本，不是跨进程全站统计。后台任务状态保存在共享数据库；行情刷新成功不会抹去历史维护任务的失败记录。运行中标记也可能是进程中断后遗留，需结合 worker 心跳判断。

- 日线维护在独立 worker 的维护队列里逐个完成抓取与入库，不再启动线程后立即报成功。`market_history_sync` 保存各标的检查结果、入库行数、最近成功与下次重试时间；HTTP 200 返回旧数据仍记为未追平。诊断页对照各市场最近已完成交易日显示截止日期，不影响公开页面加载。
- 来源晚更新时30分钟后复查；请求或解析连续失败从30分钟逐次退避，最长6小时。重启后继续遵守退避时间，跳过重试不抹除尚未解决的错误。旧历史始终保留。
- 早期日线回补不影响最新行情的状态。诊断页单列回补失败、待复核标的与下次检查时间；如需手动复查一个来源，见[长期历史](./LONG_TERM_HISTORY.md)。跨年后，“今年”只展示当年已有收盘价或已公布净值的区间，不沿用上年的全年收益。
- `/api/fundnav` 优先返回已入库的官方净值；自动预热只读 SQLite，不再批量轮询 `fundgz`。官方净值仍由原有定时任务更新，新基金无本地记录时保留显式查询，普通页面请求不补抓历史。

[估值质量说明](VALUATION_QUALITY.md) 记录持仓识别、价格防护和内部观察口径。

```bash
npm run data:companies:check -- --all --output=data/company-review.json
npm run data:companies:check -- --companies=samsung,tencent --output=data/company-review.json
```

检查器串行检查 SEC 和非美官方归档，输出更新候选与历史逐期链接，失败不会改动离线数据。候选必须人工核对报告期、币种、合并范围和披露日期后才能录入来源；数字不会自动覆盖。

SEC 日历写入会校验抓取失败、空结果及已归档披露缺失。校验通过才原子替换目标文件，并保留其他年份；失败时不要提交不完整的日历。

`Company report review` 工作流支持手动执行，计划每周一、四检查 `dev` 数据并保存 14 天 artifact，不依赖生产服务器、不提交数据。GitHub 定时触发要求该工作流文件存在于仓库默认分支；仅推送到 `dev` 不会自动启用日程。上游检查与主 CI 分开，不因财报网站暂时受限阻断部署。

运行摘要和 JSON 中的 `summary.coverage` 区分 `completed`、`partial`、`offline`。访问受限或需人工检查会在 Actions Summary 和警告中列出；工作流成功只表示检查程序已运行，不代表所有来源已核验。已复核公告和正式报告分别记入公司的 `reportReferences`，下次不重复列为候选。
