# 乘极 · A 股实时研判 Agent（在线 MVP）

基于 Tushare 官方 MCP（首选）+ Tushare REST + 公开行情源（腾讯 / 东方财富）的 A 股实时分析 Agent 系统：行情总览、指数/板块/个股详情、龙虎榜、连板梯队、分时联动、异动触发、财经资讯与因果链、六维评分热门个股策略、定时任务、回溯与回测、策略进化、AI 接口配置与系统设置，全部在同一个中文 Web 系统中提供。

> 本项目仅用于技术研究与复盘演示，所有输出不构成任何投资建议。演示模式下的行情、资讯、龙虎榜席位、因果链均为**可复现合成数据**。

---

## 1. 访问地址与演示入口

- 在线入口：<http://127.0.0.1:8000/overview>（本机 / 云桌面）
- 登录页：<http://127.0.0.1:8000/login>
- 行情总览：<http://127.0.0.1:8000/overview>（右上角可切换 D1 扩散日 / D2 退潮日情景）
- 热门个股策略：<http://127.0.0.1:8000/strategies/hot-stocks>
- 回溯与回测 / 快照回放：<http://127.0.0.1:8000/research/backtest>
- 策略进化：<http://127.0.0.1:8000/research/evolution>
- 定时任务：<http://127.0.0.1:8000/ops/jobs>
- AI 接口配置（含 MCP 连接状态 / 工具清单 / 白名单调用）：<http://127.0.0.1:8000/ops/ai>
- 系统设置（数据模式、数据源、用户、通知、留存、审计）：<http://127.0.0.1:8000/ops/settings>
- 接口文档（Swagger）：<http://127.0.0.1:8000/api/docs>
- 健康检查：<http://127.0.0.1:8000/api/v1/health>

**演示账号**（默认开启 `AUTO_DEMO_LOGIN=true`，未登录时自动以管理员进入，也可从顶栏用户菜单退出后切换）：

| 账号 | 密码 | 角色 | 权限 |
|------|------|------|------|
| `admin` | `admin123` | 管理员 | 全部功能（含 AI 配置、系统设置、审批、启停与回滚） |
| `analyst` | `analyst123` | 策略研究员 | 查看、异动确认、回测、发起策略实验（不能自审批/改系统设置） |
| `viewer` | `viewer123` | 观察者 | 只读（写操作返回 403） |

---

## 2. 启动方式

### 2.1 直接启动（推荐，当前沙箱已就绪）

```bash
cd /workspace/tushare_longhead-0isqxbtu
# 后台启动（避免随终端退出）
nohup .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 > /tmp/ashare_uvicorn.log 2>&1 &
# 或前台
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

- 首次启动会自动建库（`data_live/ashare.db`，SQLite）并写入完整演示种子（用户、120 个交易日行情、40 只股票、8 板块、6 指数、龙虎榜、连板、异动、资讯、因果链、策略信号、回测、进化实验、24 个任务、AI Mock 提供方等），无需任何外部服务或凭证。
- 前端已构建到 `web/dist`，由后端同源托管；启动后直接访问 <http://127.0.0.1:8000/overview>。
- **从头重置演示数据**：停服后删除 `data_live/ashare.db*` 再启动即可（或运行 `.venv/bin/python /tmp/reseed.py`，该脚本非仓库文件，仅本次环境存在）。

### 2.2 从零安装

```bash
cd /workspace/tushare_longhead-0isqxbtu
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env   # 按需填入 TUSHARE_MCP_URL / TUSHARE_TOKEN / AI 配置
cd web && npm install && npm run build && cd ..
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

前端开发模式（可选）：`cd web && npm run dev`（Vite 在 5173 端口，`/api` 代理到 `127.0.0.1:8000`）。

### 2.3 环境变量（`.env`，已在 `.gitignore` 中忽略）

| 变量 | 默认 | 说明 |
|------|------|------|
| `DATA_MODE` | `demo` | `demo`（零凭证离线）/ `live`（真实数据，需同步成功） |
| `AUTO_DEMO_LOGIN` | `true` | 默认自动管理员会话（仅演示/内网使用，生产请关闭） |
| `DATABASE_URL` | `sqlite:///data_live/ashare.db` | 换 PostgreSQL 时改为 `postgresql+psycopg://...` 即可，模型层未使用 SQLite 专有方言 |
| `TUSHARE_MCP_ENABLED` | `true` | 是否启用 MCP 首选通道 |
| `TUSHARE_MCP_URL` | `https://api.tushare.pro/mcp/` | MCP 服务地址；令牌请放在本地 `.env`，形如 `...?token=<REDACTED>`，**不要提交、不要写进文档/前端** |
| `TUSHARE_MCP_TOKEN` | 空 | 也可单独放令牌，运行时拼接，不入库 |
| `TUSHARE_MCP_TIMEOUT_S` | `20` | MCP 超时 |
| `TUSHARE_TOKEN` | 空 | Tushare REST 备用通道令牌（可选） |
| `TENCENT_ENABLED` / `EASTMONEY_ENABLED` | `true` | 公开行情源开关 |
| `AI_ENABLED` / `AI_DAILY_BUDGET_USD` | `true` / `20` | AI 总开关与全局日预算（USD） |
| `DEMO_TICK_SECONDS` | `4` | 演示模式增量推送间隔（秒） |
| `SCHEDULER_ENABLED` | `true` | APScheduler 调度开关 |
| `SECRET_KEY` / `APP_ENCRYPTION_KEY` | 开发默认值 | 会话签名与 API Key 加密（Fernet），生产必须替换 |

**密钥安全**：MCP 令牌只从 `.env` 读取，不写入数据库、不出现在前端代码、日志、接口响应或本文档；所有接口只返回掩码（如 `••••••••••••••••00ec`、URL 参数 `token=***`）。AI Provider 的 API Key 提交后以 Fernet 加密存库，接口只返回 `••••••••` + 末四位；界面不允许写入 MCP 令牌（返回 `MCP_TOKEN_ENV_ONLY`）。

---

## 3. 功能地图

| 页面 | 路由 | 核心内容 |
|------|------|----------|
| 行情总览 | `/overview` | 6 大指数卡（mini 分时）、市场情绪仪表与阶段矩阵、数据质量、板块热力图、连板摘要、6 类榜单（涨幅/跌幅/成交额/换手/量比/涨速）、AI 日报、资讯、自选、告警；SSE 实时刷新；D1/D2 情景切换 |
| 指数详情 | `/indices/:code` | 分时走势、市场宽度、五日走势、相关板块、事件时间线、逐字段双源核验表 |
| 板块详情 | `/boards/:code` | 板块行情、成分股、领涨股、资金、核验状态 |
| 个股详情 | `/stocks/:code` | 分时/日 K、评分与证据（六维拆解、风险扣分、反证、置信度 D/E/V/S/T、证据链、失效条件）、龙虎榜与核验、资讯·因果链·异动、AI 解释生成、自选增删 |
| 龙虎榜 | `/dragon-tiger` | 上榜记录、原因/版本/核验/排序筛选、汇总指标、席位明细抽屉（买卖五席位、机构净额、修订对比、冲突说明） |
| 连板梯队 | `/limit-ladder` | 涨停/跌停/炸板、连板高度梯队、晋级率、炸板率、梯队个股下钻 |
| 分时联动 | `/intraday-linkage` | 主板 + 最多 3 只对照标的叠加分时、相关系数/背离、覆盖率与缺口、预设组合、重新计算 |
| 异动触发 | `/alerts` | 异动事件流（SSE 实时插入高亮）、确认/忽略（写审计）、规则库版本、阈值编辑与预览发布 |
| 财经资讯与因果链 | `/news-chains` | 资讯列表与详情、因果链图谱（ECharts 图）、证据/反证/失效条件/缺失、确认/否决/重开、AI 抽取 |
| 热门个股策略 | `/strategies/hot-stocks` | 分层卡（核心/观察/候选/风险剔除/数据不足）、筛选、导出 CSV、重算信号、六维评分与置信度抽屉、证据链与反证、AI 解释、跟踪池历史 |
| 回溯与回测 | `/research/backtest` | 走步回测（T+1 买 / T+2 卖、费用 bp、情绪过滤、涨停跳过）、净值/回撤/IC 图、分桶与交易明细、多记录对比、时点快照只读回放播放器（校验和验证） |
| 策略进化 | `/research/evolution` | 版本历史与启停/回滚、实验列表与新建、审批中心、影子运行、门禁与约束（10 项）、单管理员模式限制与自审批显式确认 |
| 定时任务 | `/ops/jobs` | 按阶段/依赖展示 16 类 24 个任务、立即运行/强制重跑/编辑 cron、运行记录分页/重试/取消/日志抽屉、补数向导、一键模拟 |
| AI 接口配置 | `/ops/ai` | MCP 连接状态（已连接/不可用、工具数、最近调用时间、启动探测结果、能力覆盖、工具清单、白名单调用、调用审计）、模型提供方、任务路由、提示词草稿/测试/发布/回滚、调用审计、用量与降级场景测试 |
| 系统设置 | `/ops/settings` | 基本与核验容差、数据模式切换 / 真实同步 / D0–D3 演练场景、数据源与脱敏凭证测试、用户与角色、通知渠道、留存策略、审计日志、合规与关于 |

所有页面均由真实后端接口驱动，无静态占位页；导航分组：市场 / 洞察 / 研究 / 运营。`/ops/ai` 与 `/ops/settings` 仅管理员可见。

---

## 4. Tushare 官方 MCP（首选数据通道）

### 4.1 连接器实现

- 位置：`app/services/mcp_client.py`（通用 MCP 连接器）与 `app/services/real_sync.py`（数据采集编排），配置见 `.env` 与 `configs/mcp_tools_catalog.json`。
- 协议：Streamable HTTP（`POST` JSON-RPC 2.0，`Accept: application/json, text/event-stream`，兼容 SSE 响应），支持 `initialize`（协议版本协商 `2025-03-26`，记录 `Mcp-Session-Id`）→ `notifications/initialized` → `tools/list`（自动翻页）→ `tools/call`。
- 令牌只在运行时由 `mcp_effective_url()` 拼接，日志/错误信息经过 `redact_text()` / `redact_url()` 脱敏；数据库 `mcp_servers.base_url` 仅存脱敏地址。
- 启动探测（`app/services/runtime.py::_startup_probe`）：服务启动后自动测试连通性、列出工具并真实调用一个行情工具（`index_daily`）写入设置 `mcp_startup_probe` 与 MCP 状态；失败只记录状态并自动降级，不阻塞启动，演示模式零凭证可运行。

### 4.2 本环境实测结果（2026-12-22）

| 项目 | 实测结果 |
|------|----------|
| 连通性 | 已连接，`initialize` 成功，协议 `2025-03-26`，服务 `tushare v0.0.1` |
| 工具列表 | **300 个**（完整清单见 `configs/mcp_tools_catalog.json` 与「AI 接口配置 → 工具清单」，已做名称/描述/参数脱敏） |
| 启动探测真实调用 | `index_daily(ts_code=000001.SH, 20261208–20261222)` 返回 11 行；20261222 上证指数 close **3603.0574**、pct_chg **-0.5851%**（延迟约 30ms） |
| 涨停池 | `limit_list_d(trade_date=20261222, limit_type=U)` 返回 **32 行** |
| 龙虎榜 | `top_list(trade_date=20261222)` 返回 **77 行** |
| 板块 | `dc_index(trade_date=20261222, idx_type=行业板块)` 返回 **495 行** |
| 连板 | `limit_step(trade_date=20261222)` 返回 **13 行** |
| 资讯 | `news` 返回 `tushare API 错误 [40203]`（当前令牌无新闻接口权限）→ 真实模式资讯标注「待配置」，演示模式使用内置合成资讯 |
| 安全 | 接口、页面、日志、README 均只显示掩码 `••••••••••••••••00ec` / `token=***`，无明文回显 |

### 4.3 覆盖的数据类型与系统用途

| 数据类型 | 覆盖 | MCP 工具 | 系统用途 |
|----------|------|----------|----------|
| 交易日历 | 已覆盖 | `trade_cal` | 确定最新交易日与补数窗口 |
| 指数 | 已覆盖 | `index_daily`, `index_basic`, `index_dailybasic`, `rt_idx_min_daily` | 真实模式 6 大指数行情与双源交叉验证 |
| 板块 | 已覆盖 | `dc_index`, `dc_daily`, `dc_member`, `ths_index`, `ths_daily`, `moneyflow_ind_dc` | 行业/概念板块、成分股与领涨股 |
| 个股 | 已覆盖 | `stock_basic`, `daily`, `daily_basic`, `stk_limit`, `rt_min_daily`, `moneyflow` | 涨停/跌停/炸板/自选股日线与指标 |
| 龙虎榜 | 已覆盖 | `top_list`, `top_inst`, `hm_detail` | 龙虎榜记录与机构/席位数据 |
| 连板梯队 | 已覆盖 | `limit_list_d`, `limit_step`, `limit_list_ths`, `kpl_list`, `limit_cpt_list` | 涨停/跌停/炸板池、连板高度与晋级统计 |
| 异动与资金 | 已覆盖（结构保留） | `moneyflow_dc`, `moneyflow_ths`, `moneyflow_mkt_dc`, `kpl_list` | 真实模式默认未启用异动规则，保留扩展 |
| 新闻公告 | 工具存在，令牌无权限（待配置） | `news`, `major_news`, `anns_d`, `cctv_news`, `idx_anns` | 真实资讯接入待申请权限 |
| 停复牌 | 工具存在（结构保留） | `suspend_d` | 真实模式暂未拉取 |

真实模式手工调用仅有白名单（14 个只读行情工具）：`daily, daily_basic, dc_index, dc_member, index_basic, index_daily, limit_list_d, limit_step, moneyflow, stk_limit, stock_basic, top_inst, top_list, trade_cal`；其他工具（如 `news`）返回 `403 TOOL_NOT_ALLOWED`，交易/写类工具永不被调用。

---

## 5. 数据层与双源交叉验证

### 5.1 两种严格隔离的数据模式

- **演示模式（默认）**：零凭证、离线可启动。内置固定种子（`demo_seed=20261222`）：6 指数、8 板块、40 只合成股票（含龙头、跟风、ST、次新、停牌、单源降级、主辅源冲突样本）、120 个交易日日线、241 个分钟点、龙虎榜（含临时版/修订/冲突）、连板梯队、异动、资讯与因果链。两个独立情景日：D1=`2026-12-22`（扩散日）、D2=`2026-12-18`（退潮日）。演示 ticker 每 4 秒产生增量并通过 SSE 推送（市场快照、异动、资讯、排名）。
- **真实模式**：在「系统设置 → 数据源与模式」或顶栏点击「切换真实数据」/「真实同步」。同步流程：MCP `trade_cal` 校验交易日 → MCP `index_daily`（6 指数）+ 腾讯公开源实时快照双源验证 → MCP `dc_index` 行业/概念板块 + `dc_member` 成分映射 → MCP `limit_list_d` 涨停/炸板/跌停池 → MCP `daily` / `daily_basic` / `stk_limit` 个股行情 → MCP `top_list` / `top_inst` 龙虎榜 → 写入隔离的 `live` 数据集。同步失败自动保持演示模式。

### 5.2 数据源优先级与降级

1. **Tushare 官方 MCP（首选主源 A）**：`index_daily`、`dc_index`、`limit_list_d`、`daily`、`daily_basic`、`top_list` 等。
2. **Tushare REST（备用主源）**：`TUSHARE_TOKEN` 配置后作为 A 源回退。
3. **公开行情源（辅源 B）**：腾讯 `qt.gtimg.cn`（GBK 实时快照，本环境实测可用：`sh000001` = 3603.06 / -0.58%）；东方财富 `push2.eastmoney.com` 适配器已实现，但本沙箱访问时 TLS 握手失败，状态标记为不可用并自动跳过。
4. 演练场景 D0–D3：D0 正常；D1 主源降级（单源标注、不产生正式信号）；D2 双源中断（暂停增量，保留最后有效数据）；D3 强调冲突隔离与修订留痕。

### 5.3 核验状态机

状态：`verified`（双源一致）/ `single_source`（仅单源）/ `conflict`（冲突，不取平均、不静默覆盖，主源 A 权威并隔离）/ `stale`（过期）/ `missing`（缺失）/ `corrected`（已修订留痕）。

默认容差（可配置）：价格 `max(0.01 元, 0.05%)`；涨跌幅 `max(0.2pp, 5%)`；成交额 `max(1 元, 1%)`；新鲜度 120 秒。逐字段核验记录写入 `ValidationRecord`，在指数/个股详情与龙虎榜抽屉中展示。

### 5.4 缓存与限频

- MCP 与公开源适配器均有内存缓存与最小调用间隔（限频），失败重试带退避；结果写入 `MCPCall` 调用审计。
- 演示模式完全离线，不产生任何外网请求（AI 外部调用默认也禁止）。

### 5.5 真实模式实测（本环境）

一次真实同步约 7 秒完成：6 指数（4 `verified`、2 `conflict`：深证成指/创业板指口径差异已隔离）、94 只个股（93 `verified`、1 `conflict`）、8 板块（`single_source`）、77 条龙虎榜（`single_source`）、涨停 32 / 跌停 22 / 炸板 28 / 炸板率 46.7% / 最高 4 板 / 指数均值 -2.08%。真实模式下不输出策略信号、回测与进化（样本不足），资讯标注待配置，分时联动不可用；切回演示模式后演示数据完整保留。

---

## 6. 策略层（六维评分与热门个股）

- 六维权重（v1.2.0，参数可配置并随版本生效）：动量强度 `M 20%`、板块共振 `B 20%`、资金交易 `F 20%`、持续性 `P 15%`、催化 `C 15%`、流动性 `Q 10%`。
- 风险扣分与反证：高位连板拥挤、ST/*ST、次新、停牌、主辅源冲突、单源降级、龙虎榜净卖出等，输出 `risk_flags`、`risk_deduction` 与 `counter_evidence`；触发硬约束进入「风险剔除」层。
- 置信度五因子：数据充分度 `D 35%`、证据强度 `E 25%`、核验状态 `V 20%`、信号稳定性 `S 10%`、时效性 `T 10%`。
- 分层：`core` 核心 / `watch` 观察 / `candidate` 候选 / `risk_excluded` 风险剔除 / `insufficient_data` 数据不足；跟踪池记录入池、层级变动、移出历史。
- 市场状态：`freeze` 冰点 / `repair` 修复 / `ferment` 扩散 / `climax` 高潮 / `retreat` 退潮；不同状态对应不同核心上限与仓位纪律（退潮/冰点不开新仓）。
- 每条信号包含：`score_breakdown`、`risk_flags`、`confidence_breakdown`、`evidence`（含来源与核验状态）、`counter_evidence`、`missing_data`、`key_reasons`、`invalidation`、`ai_explanation`、`tracking`、`valid_until`。
- 盘中可重算信号（`POST /api/v1/strategy/recompute`），收盘由任务幂等固化；导出 CSV（`/api/v1/strategy/export.csv`）。

---

## 7. 定时任务

- 24 个任务，覆盖阶段：盘前（交易日历、主数据、预热、集合竞价）、盘中（实时行情、榜单/梯队、异动、分时联动、新闻采集/去重、因果链、策略评分、告警）、收盘（临时固化、龙虎榜、EOD 同步、交叉校验、最终评分、复盘快照/摘要、标签回填）、周度进化、数据质量巡检、清理归档、回测。
- 能力：列表与依赖 DAG、启停与 cron 编辑（校验非法 cron 返回 422）、立即运行 / 强制重跑、运行记录分页与日志/指标抽屉、失败重试、等待中取消、幂等键（同 key 重复触发返回 `deduplicated`）、补数向导（按任务 `backfill_capable` 过滤，干跑预检）、一键模拟（演示模式手动触发全部任务）。
- 调度器：APScheduler（`Asia/Shanghai`），按任务 cron 注册；重启时重置残留的 running 状态。

---

## 8. 回溯、回测与策略进化

- **快照**：7 个不可变时点快照（D2 09:05/15:10；D1 09:05/10:31/14:00/15:05/19:30），带 `SHA-256(payload)[:16]` 校验和，只读回放播放器自动播放并校验一致性。
- **回测**：走步回测，T+1 开盘买入、T+2 开盘卖出，费用可配（默认 30bp），冰点/退潮空仓、高潮 TopK−1、涨停无法买入跳过；输出累计/年化/基准/超额收益、最大回撤、夏普、日胜率、RankIC 均值、ICIR、TopK 胜率、盈亏比、交易笔数、净值曲线、回撤、每日 IC、评分分桶、交易明细；同一配置确定性可复现，多记录对比。种子回测：v1.2.0 累计 +53.45% / 超额 +82.23% / 最大回撤 -5.83% / RankIC 0.151 / 325 笔。
- **进化**：策略版本 `v1.0.0 archived` → `v1.1.0 rolled_back` → `v1.2.0 active`；`v1.3.0 pending_approval`、`v1.4.0 shadow`。实验 EXP-001（已上线）、EXP-002（待审批）、EXP-003（门禁未通过：权重边界/样本外 IC/样本外收益）、EXP-004（影子运行）。支持新建统计校准或 AI 辅助假设实验、10 项门禁（权重边界、历史/样本外 IC 与收益、回撤、换手、过拟合等）、提交审批、审批通过/驳回、启用、回滚（需原因）；提议人与审批人强制分离，单管理员模式默认关闭，开启后仍需显式确认自审批并写审计。

---

## 9. AI 层

- 提供方：`mock`（演示 Mock，零凭证，默认启用）、`openai_compat`、`deepseek_compat`（待配置，可新增任意 OpenAI 兼容接口，填写 `base_url` / `api_key` / `model`）。
- 任务路由（5 个）：`ai.news_classify`、`ai.causal_extract`、`ai.strategy_explain`、`ai.daily_brief`、`ai.evolve_hypothesis`，每个任务可配置主提供方、备用提供方、模型、超时、max_tokens、温度、降级模板。
- 调用 `/chat/completions`；结构化输出做 JSON 解析、字段/证据引用校验；支持缓存、每日预算、超时、401 鉴权失败处理；任何失败或未配置密钥时降级为 Mock/规则模板，不阻塞启动与核心功能。
- 可观测：调用审计（分页、筛选、延迟、token、成本、状态）、用量汇总、Mock 场景测试（`normal / invalid_json / invalid_evidence / timeout / unauthorized / budget_exceeded`）、提示词版本管理（草稿→测试→发布→回滚，未测试的草稿发布返回 409）。
- 演示模式下默认禁止外部 AI 访问（`allow_external_ai_in_demo=false`），真实提供方需要显式开启并配置密钥。

---

## 10. 实时更新（SSE）

- `GET /api/v1/stream?channels=market,ops`（`text/event-stream`），事件带递增 `id` 与心跳，支持 `Last-Event-ID` / `lastEventId` 重放。
- 演示模式每 `DEMO_TICK_SECONDS=4` 秒推送：`market.tick`（指数、涨跌榜变动、成交额、情绪阶段、板块、数据质量），每 5 tick 生成一条 `anomaly.created`，每 7 tick `news.ingested`，每 10 tick `ranking.updated`；D2 场景或演练 D2 自动暂停增量。
- 前端 EventSource 自动重连（3.5s），总览/异动/告警铃铛/全局元数据实时响应。

---

## 11. 能力边界：真实打通 vs 演示 vs 待配置

### 已真实打通（本环境实测）

- **Tushare 官方 MCP**：连接器 `initialize / tools/list / tools/call` 全链路真实成功；启动探测自动运行；`index_daily`、`limit_list_d`、`top_list`、`dc_index`、`limit_step` 真实返回并用于真实模式同步（详情见 §4.2）。
- **腾讯公开行情源**：`qt.gtimg.cn` 实时快照真实可用，参与指数双源交叉验证。
- **真实模式同步**：MCP + 腾讯双源交叉验证、冲突隔离、涨停/连板/龙虎榜/板块入库，7 秒级完成；失败自动回退演示模式。
- **AI 层**：OpenAI 兼容协议实现、Mock 输出、结构化校验、降级/预算/超时/鉴权失败、缓存与审计全流程可运行（真实大模型密钥未配置，属待配置）。
- **全站功能**：15 个页面 + 认证/RBAC + SSE + 定时任务 + 回测/快照 + 进化/审批/回滚 + 系统设置均在本环境运行验证（GET 接口冒烟全部 200，写接口与权限回归通过，浏览器自动化遍历页面无脚本错误）。

### 演示模式 / 合成能力

- 所有演示行情（指数、板块、个股、分时、日 K）、龙虎榜席位、异动事件、资讯、因果链、AI Mock 输出、策略信号、回测与进化历史均为可复现合成数据，用于展示完整产品闭环与流程。
- 真实模式下策略信号、回测、进化、分时联动、异动规则暂不启用（真实历史样本与盘中数据不足）。

### 待配置

- Tushare MCP 的 `news` / `major_news` / `anns_d` 等新闻接口权限（当前令牌返回 40203）→ 真实资讯与 AI 因果链抽取待配置；`suspend_d` 停复牌、资金流异动规则待接入。
- 东方财富 `push2.eastmoney.com`：本沙箱 TLS 握手失败，适配器保留并自动跳过。
- 真实 OpenAI / DeepSeek API Key、Tushare REST Token（`TUSHARE_TOKEN`，当前 MCP 已满足主数据需求）。
- 通知渠道（企业微信/飞书 Webhook、SMTP）默认关闭，需在系统设置中配置；URL 中如含 token 会脱敏展示。
- PostgreSQL：通过 `DATABASE_URL` 切换，本环境使用 SQLite。

---

## 12. 已知限制

1. 演示数据为合成数据，板块涨跌与指数数值不代表真实市场；D1 与 D2 是两个独立情景日，并非连续交易日。
2. 真实模式依赖外部网络与令牌权限；当前令牌无新闻权限，真实资讯/因果链不可用；东财源在当前沙箱不可用。
3. 真实模式仅完成 EOD/快照级同步，尚未接入盘中逐笔/分钟级分时与实时异动计算；真实模式不生成策略信号与回测。
4. 龙虎榜与板块在真实模式为单源（MCP 或公开源单一来源），标记 `single_source`；深证成指/创业板指因源间口径差异标为 `conflict` 隔离。
5. AI 真实模型未做端到端联调（无可用密钥）；默认使用 Mock 验证协议与降级路径。
6. 实时推送基于单机内存 EventBus + 数据库 outbox，适合单实例 MVP；多实例部署需换 Redis/消息队列。
7. 定时任务在单进程 APScheduler 中运行，服务重启后按 cron 重新注册；补数与重试为 MVP 级。
8. 自动管理员登录（`AUTO_DEMO_LOGIN=true`）仅用于演示环境，生产部署需关闭并配置 `SECRET_KEY` / `APP_ENCRYPTION_KEY`。
9. 前端为单页大包（ECharts 未拆包，约 1.5MB gzip 500KB），首屏加载较慢，可在后续做代码分割。
10. 回测仅覆盖演示合成历史（120 个交易日），真实模式暂无历史样本回测能力。

---

## 13. 目录结构

```text
tushare_longhead-0isqxbtu/
├── app/                      # 新系统后端（FastAPI）
│   ├── main.py               # 入口、生命周期、异常处理、SPA 托管
│   ├── config.py             # 环境变量、密钥加密/脱敏、MCP 运行时 URL
│   ├── models.py             # SQLAlchemy 模型（30+ 表）
│   ├── db.py / security.py   # 会话、RBAC、密码哈希
│   ├── bus.py                # 内存 EventBus + 非阻塞 outbox
│   ├── demo_market.py / demo_content.py / seed.py  # 演示种子
│   ├── routers/              # market / content / research / ops 四组 API
│   └── services/             # mcp_client、real_sync、verification、strategy、
│                             # backtest、evolution、ai_gateway、jobs、runtime
├── configs/mcp_tools_catalog.json   # MCP 工具清单（300 个，脱敏）
├── web/                      # 前端（React 18 + Vite 5 + ECharts 5）
│   ├── src/App.jsx、lib/、pages/（16 个页面组件）
│   └── dist/                 # 构建产物（由后端托管）
├── data_live/                # SQLite 数据库（运行时生成，已 gitignore）
├── modules/、main.py、data/  # 旧仓库 tushare_longhead（保留，新系统复用其评分/情绪/跟踪池/自进化思路）
├── .env.example              # 环境变量样例（无真实密钥）
└── README.md
```

旧仓库复用说明：新系统在 `app/services/strategy.py`、`evolution.py`、`backtest.py` 中参考并扩展了 `modules/` 的特征提取、六维评分、市场情绪阶段、跟踪池分层和自进化门禁思路，但作为独立应用运行，不依赖旧 CLI 入口。

---

## 14. 安全与合规

- 令牌与 API Key 只从 `.env` 或加密存储读取；前端、日志、接口、README 一律脱敏或不回显。
- 所有写接口做 RBAC 校验与审计日志记录（登录、异动处理、因果链评审、实验审批、版本启停/回滚、设置修改、数据源变更、用户管理等）。
- 输入校验：AI 结构化输出校验、cron 校验、参数边界、URL 校验；错误统一为 `{"error":{"code","message"}}`。
- 系统所有输出与 AI 文本均附带免责声明，不构成投资建议。
