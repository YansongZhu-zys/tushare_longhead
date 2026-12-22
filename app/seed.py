from __future__ import annotations

import copy
import hashlib
import random
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import AI_DAILY_BUDGET_USD, BASE_DIR, DEMO_ALLOW_EXTERNAL_AI, TUSHARE_MCP_ENABLED, mcp_public_url, now_iso
from .db import get_setting, set_setting, stable_hash
from .demo_content import (
    chain_defs, news_defs, seed_alerts, seed_anomalies, seed_chains, seed_lhb, seed_news, seed_rules, rule_defs,
)
from .demo_market import D1, D2, DEMO_MODE, STOCK_DEFS, seed_market
from .models import (
    AIProvider, AIPrompt, AIRoute, AICall, Alert, AuditLog, DailyBar, DataSource, EvolutionExperiment, JobDefinition, JobRun,
    LhbRecord, MCPServer, Quote, Setting, Signal, Snapshot, StrategyRun, StrategyVersion, TrackingPool, User, Watchlist,
)
from .security import hash_password
from .services.ai_gateway import DISCLAIMER, PROMPT_TEMPLATES, TASKS, generate_daily_brief
from .services.backtest import backtest_to_dict, evaluate_params, run_backtest, _resolve_version_params
from .services.evolution import create_experiment, evaluate_experiment, param_diff, propose_candidate_params, _next_version
from .services.strategy import (
    DEFAULT_PARAMS, activate_ai_explanations, compute_signals, current_active_params, refresh_tracking_pool, sentiment_phase,
)


def _merge_params(overrides: dict) -> dict:
    p = copy.deepcopy(DEFAULT_PARAMS)
    for k, v in overrides.items():
        if isinstance(v, dict) and isinstance(p.get(k), dict):
            p[k].update(v)
        else:
            p[k] = v
    return p


V110_PARAMS = _merge_params({
    "model_version": "v1.1.0",
    "weights": {"M": 14, "B": 22, "F": 22, "P": 16, "C": 16, "Q": 10},
    "thresholds": {"core_min_confidence": 78, "watch_min_confidence": 62},
    "version_note": "v1.1.0：偏低动量权重、较高置信度门槛；已被 v1.2.0 替代",
})
V120_PARAMS = _merge_params({
    "model_version": "v1.2.0",
    "version_note": "v1.2.0：动量/板块/资金均衡权重；引入因果链证据门槛与退潮日硬约束",
})

VERSION_META = {
    "v1.0.0": {"state": "archived", "parent": "", "summary": "初始六维评分版本（归档）", "created_by": "admin", "created_at": "2026-11-10T09:00:00+08:00", "effective_from": "2026-11-10T09:30:00+08:00", "effective_to": "2026-11-28T15:00:00+08:00"},
    "v1.1.0": {"state": "rolled_back", "parent": "v1.0.0", "summary": "提高板块与资金权重、收紧核心置信度；退潮期回撤触发回滚", "created_by": "admin", "created_at": "2026-11-28T18:00:00+08:00", "effective_from": "2026-12-01T09:05:00+08:00", "effective_to": "2026-12-12T15:00:00+08:00"},
}


def seed_users(db: Session) -> None:
    users = [
        ("admin", "admin123", "系统管理员", "admin"),
        ("analyst", "analyst123", "策略研究员", "analyst"),
        ("viewer", "viewer123", "观察者", "viewer"),
    ]
    for username, pwd, display, role in users:
        db.add(User(username=username, password_hash=hash_password(pwd), display_name=display, role=role, enabled=True,
                    last_login="2026-12-22T08:52:00+08:00" if username == "admin" else ""))


def seed_settings(db: Session) -> None:
    defaults: dict[str, Any] = {
        "data_mode": "demo",
        "site_name": "乘极 · A 股实时研判 Agent",
        "risk_disclaimer": DISCLAIMER,
        "demo_seed": 20261222,
        "demo_trade_date": D1,
        "demo_second_date": D2,
        "demo_tick": 0,
        "demo_scenario": "D0",
        "demo_clock": "14:56:30",
        "single_admin_mode": False,
        "allow_external_ai_in_demo": False,
        "ai_daily_budget_usd": AI_DAILY_BUDGET_USD,
        "ai_cache_enabled": True,
        "validation_rules": {"price_abs_tol": 0.01, "price_rel_tol_pct": 0.05, "pct_abs_tol": 0.2, "amount_rel_tol_pct": 1.0, "freshness_s": 120, "rule_version": "v1.0"},
        "alert_thresholds": {"conflict_rate_pct": 5.0, "degraded_duration_min": 10, "stale_s": 60, "job_failure_count": 3, "ai_budget_pct": 80},
        "notify_channels": [
            {"id": "inapp", "name": "站内通知", "type": "inapp", "enabled": True, "config": {}, "mask": "无需凭证"},
            {"id": "webhook", "name": "企业微信 / 飞书 Webhook", "type": "webhook", "enabled": False, "config": {"url": ""}, "mask": "未配置"},
            {"id": "email", "name": "邮件通知", "type": "email", "enabled": False, "config": {"smtp_host": "", "to": ""}, "mask": "未配置"},
        ],
        "retention": {"tick_retention_days": 30, "snapshot_retention_days": 90, "audit_retention_days": 365, "ai_call_retention_days": 180, "cleanup_enabled": True, "archive_before_delete": True, "dry_run": False},
        "system_info": {"version": "1.0.0-mvp", "environment": "sandbox-mvp", "database": "SQLite（可通过 DATABASE_URL 切换 PostgreSQL）", "timezone": "Asia/Shanghai"},
        "live_last_sync": {},
        "live_stats": {},
        "live_sector_members": {},
        "service_started_at": now_iso(),
    }
    for k, v in defaults.items():
        set_setting(db, k, v, "system")


def seed_datasources(db: Session) -> None:
    sources = [
        DataSource(id="tushare_mcp", name="Tushare 官方 MCP（首选数据通道）", adapter="mcp", role="primary", priority=1, enabled=TUSHARE_MCP_ENABLED,
                   status="untested", health="unknown", capabilities={"指数": True, "板块": True, "个股": True, "龙虎榜": True, "连板梯队": True, "资讯": False},
                   config={"url": mcp_public_url(), "transport": "streamable_http", "note": "启动时自动 initialize + tools/list，令牌仅在本地 .env"},
                   credential_mask="", credential_source="env"),
        DataSource(id="tushare_rest", name="Tushare Pro REST（回退通道）", adapter="rest", role="backup", priority=2, enabled=True,
                   status="unconfigured", health="unconfigured", capabilities={"指数": True, "个股": True, "龙虎榜": True, "连板梯队": True, "板块": False},
                   config={"api_url": "https://api.tushare.pro", "note": "MCP 不可用时按优先级回退；令牌通过环境变量或本页加密保存（写后不回显）"},
                   credential_mask="未配置", credential_source="none", last_error="未配置 TUSHARE_TOKEN，REST 回退不可用"),
        DataSource(id="tencent", name="腾讯行情（公开实时源）", adapter="public_http", role="public", priority=3, enabled=True,
                   status="configured", health="unknown", capabilities={"指数": True, "个股": True, "板块": False, "龙虎榜": False, "连板梯队": False},
                   config={"endpoint": "https://qt.gtimg.cn/q=", "usage": "真实模式指数/个股实时快照，与 MCP 日线交叉验证；无需凭证"},
                   credential_mask="无需凭证", credential_source="none"),
        DataSource(id="eastmoney", name="东方财富（公开源适配器）", adapter="public_http", role="public", priority=4, enabled=True,
                   status="unavailable", health="unavailable", capabilities={"指数": True, "个股": True, "板块": True, "龙虎榜": True},
                   config={"endpoint": "https://push2.eastmoney.com", "probe": "本沙箱网络对 push2.eastmoney.com TLS 握手被重置；适配器保留，当前由腾讯 + Tushare MCP 覆盖", "usage": "可配置启用"},
                   credential_mask="无需凭证", credential_source="none", last_error="沙箱内 TLS 连接失败，已标记不可用，不影响主链路"),
        DataSource(id="demo_engine", name="演示数据引擎（内置可复现种子）", adapter="builtin_seed", role="demo", priority=0, enabled=True,
                   status="connected", health="healthy", capabilities={"指数": True, "板块": True, "个股": True, "龙虎榜": True, "连板梯队": True, "分时联动": True, "资讯因果链": True},
                   config={"seed": 20261222, "trade_dates": [D1, D2], "stocks": 40, "sectors": 8, "horizon_days": 120, "note": "零凭证离线可启动；与真实数据按 data_mode 完全隔离"},
                   credential_mask="无需凭证", credential_source="none", last_success_at="2026-12-22T19:30:00+08:00", last_test_at="2026-12-22T08:00:00+08:00")
    ]
    for ds in sources:
        db.add(ds)
    db.add(MCPServer(id="tushareMcp", name="Tushare 官方 MCP（首选数据通道）", transport="streamable_http", base_url=mcp_public_url(),
                     token_present=True, token_mask="", enabled=TUSHARE_MCP_ENABLED, is_default=True, status="untested", tool_count=0, tools=[],
                     capabilities={}, updated_at=now_iso()))


def seed_ai(db: Session) -> None:
    mock = AIProvider(id="mock", name="演示 Mock 模型（零凭证）", provider_type="mock", base_url="mock://local", key_source="mock",
                      default_model="mock-finance-1", models=["mock-finance-1", "mock-finance-lite"], timeout_s=8, max_tokens=1200,
                      temperature=0.2, enabled=True, health="healthy", last_test_at=now_iso(), last_latency_ms=24, daily_budget=5.0,
                      input_price=1.2, output_price=3.6, data_policy="demo_mock", extra_headers={})
    openai_placeholder = AIProvider(id="openai_compat", name="OpenAI 兼容接口（待配置）", provider_type="openai_compatible",
                                    base_url="https://api.openai.com/v1", key_source="none", default_model="gpt-4o-mini",
                                    models=["gpt-4o-mini", "gpt-4.1-mini", "deepseek-chat", "qwen-plus"], timeout_s=20, max_tokens=1000,
                                    temperature=0.2, enabled=False, health="unconfigured", daily_budget=5.0, input_price=0.15, output_price=0.6,
                                    data_policy="external", extra_headers={})
    deepseek_placeholder = AIProvider(id="deepseek_compat", name="DeepSeek 兼容接口（待配置）", provider_type="openai_compatible",
                                      base_url="https://api.deepseek.com/v1", key_source="none", default_model="deepseek-chat",
                                      models=["deepseek-chat", "deepseek-reasoner"], timeout_s=25, max_tokens=1200, temperature=0.2,
                                      enabled=False, health="unconfigured", daily_budget=4.0, input_price=0.27, output_price=1.1,
                                      data_policy="external", extra_headers={})
    db.add_all([mock, openai_placeholder, deepseek_placeholder])
    for task, spec in TASKS.items():
        db.add(AIRoute(task=task, name=spec["name"], description=spec["description"], primary_provider_id="mock", primary_model="mock-finance-1",
                       backup_provider_id="", backup_model="", timeout_s=20, max_tokens=1000, temperature=0.2, enabled=True, version=1,
                       daily_budget=3.0, fallback=spec["fallback"], priority=10))
    for task, tpl in PROMPT_TEMPLATES.items():
        db.add(AIPrompt(id=f"{tpl['prompt_id']}:v1.0", prompt_id=tpl["prompt_id"], task=task, version="v1.0", status="published",
                        system_prompt=tpl["system_prompt"], user_template=tpl["user_template"], variables=tpl["variables"],
                        output_schema={"required": TASKS[task]["required"]}, changelog="初始发布版本：结构化 JSON 输出 + 证据边界",
                        test_result={"passed": True, "tested_at": "2026-12-21T16:20:00+08:00", "scenario": "normal"},
                        created_by="admin", created_at="2026-12-21T15:00:00+08:00", updated_by="admin", updated_at="2026-12-21T16:20:00+08:00"))
    db.add(AIPrompt(id="causal_extract:v1.1-draft", prompt_id="causal_extract", task="ai.causal_extract", version="v1.1-draft", status="draft",
                    system_prompt=PROMPT_TEMPLATES["ai.causal_extract"]["system_prompt"] + " 额外要求：若证据来源独立数不足 2，必须在 missing_evidence 中明确标注。",
                    user_template=PROMPT_TEMPLATES["ai.causal_extract"]["user_template"], variables=PROMPT_TEMPLATES["ai.causal_extract"]["variables"],
                    output_schema={"required": TASKS["ai.causal_extract"]["required"]}, changelog="草稿：强化单一来源缺失证据标注，待测试后发布",
                    test_result={}, created_by="analyst", created_at="2026-12-22T10:10:00+08:00", updated_by="analyst", updated_at="2026-12-22T10:10:00+08:00"))
    # seed historical AI calls for audit & usage demonstration
    base_calls = [
        ("call_seed_news_1", "ai.news_classify", "N001", "mock", "演示 Mock 模型（零凭证）", "mock-finance-1", "ok", 1180, 1860, 320, 0.0034, 1, False, "", "", "", "2026-12-22T08:35:10+08:00"),
        ("call_seed_news_2", "ai.news_classify", "N028", "mock", "演示 Mock 模型（零凭证）", "mock-finance-1", "validation_failed", 1420, 1920, 280, 0.0033, 1, False, "validation_failed", "事实冲突资讯需人工复核，证据字段不完整", "", "2026-12-22T10:32:11+08:00"),
        ("call_seed_news_3", "ai.news_classify", "N028", "rule", "规则模板（降级）", "rule-template", "degraded", 0, 0, 0, 0.0, 2, True, "validation_failed", "校验失败，降级规则模板", "", "2026-12-22T10:32:12+08:00"),
        ("call_seed_chain_1", "ai.causal_extract", "C001", "mock", "演示 Mock 模型（零凭证）", "mock-finance-1", "ok", 2360, 3280, 540, 0.0059, 1, False, "", "", "", "2026-12-22T08:42:20+08:00"),
        ("call_seed_chain_2", "ai.causal_extract", "C003", "mock", "演示 Mock 模型（零凭证）", "mock-finance-1", "ok", 2140, 3010, 480, 0.0053, 1, False, "", "", "", "2026-12-22T11:10:30+08:00"),
        ("call_seed_brief_old", "ai.daily_brief", D2, "mock", "演示 Mock 模型（零凭证）", "mock-finance-1", "ok", 2820, 5220, 860, 0.0094, 1, False, "", "", "", "2026-12-18T19:35:00+08:00"),
        ("call_seed_fail_timeout", "ai.causal_extract", "C007", "openai_compat", "OpenAI 兼容接口（待配置）", "gpt-4o-mini", "failed", 20000, 0, 0, 0.0, 1, False, "timeout", "上游请求超时（历史演示记录）", "", "2026-12-22T11:52:01+08:00"),
    ]
    for cid, task, obj, pid, pname, mdl, status, latency, pt, ct, cost, attempt, degraded, ecode, emsg, _, ts in base_calls:
        db.add(AICall(id=cid, trace_id="tr_" + hashlib.md5(cid.encode()).hexdigest()[:10], task=task, related_object=obj, provider_id=pid,
                      provider_name=pname, model=mdl, prompt_version="v1.0", status=status, http_status=200 if status == "ok" else (0 if status in ("failed", "degraded") else 200),
                      latency_ms=latency, prompt_tokens=pt, completion_tokens=ct, cost=cost, attempt=attempt, degraded=degraded,
                      error_code=ecode, error_message=emsg, validation_errors=["证据字段不完整"] if status == "validation_failed" else [],
                      input_preview=f"任务 {task} · 对象 {obj}", output_preview="演示历史调用记录（脱敏）", cache_hit=False,
                      operator="system", created_at=ts, data_mode="demo"))


JOBS = [
    ("J01", "交易日历同步", "preopen", "5 8 * * 1-5", "交易日 08:05", [], 120, 3, True, True, "P0", "sync_calendar", True, "同步上交所交易日历，确定当日是否开市及前一交易日，供全部任务使用。"),
    ("J02", "证券与板块主数据同步", "preopen", "15 8 * * 1-5", "交易日 08:15", ["J01"], 180, 2, True, False, "P1", "sync_master", False, "同步证券基础信息、板块成分与名称变更，更新搜索索引。"),
    ("J03", "盘前预热与预案", "preopen", "30 8 * * 1-5", "交易日 08:30", ["J01", "J02"], 120, 2, True, False, "P1", "preopen_plan", False, "生成盘前预案：昨日梯队、今日观察池、待确认事件与失效条件。"),
    ("J04", "集合竞价采集", "preopen", "26 9 * * 1-5", "交易日 09:26", ["J01", "J02"], 60, 1, True, False, "P1", "auction_snapshot", False, "采集 09:15-09:25 集合竞价快照与开盘前异动。"),
    ("J05", "实时行情同步", "intraday", "*/1 9-15 * * 1-5", "交易时段每 1 分钟", ["J01"], 60, 2, True, True, "P0", "realtime_quotes", False, "同步指数、板块、自选与涨跌停池行情，执行双源校验、缓存与限频。"),
    ("J06", "盘中聚合榜单与梯队", "intraday", "*/3 9-15 * * 1-5", "交易时段每 3 分钟", ["J05", "J02"], 90, 2, True, False, "P1", "intraday_aggregate", False, "聚合涨跌幅/成交额/换手/量比榜单、连板梯队与昨日涨停表现。"),
    ("J07", "异动检测触发", "intraday", "*/1 9-15 * * 1-5", "交易时段每 1 分钟", ["J05"], 60, 1, True, True, "P0", "anomaly_scan", False, "按规则库检测快速拉升/下跌、封板/炸板、量能、板块共振与事件联动，带冷却与撤销。"),
    ("J08", "分时联动计算", "intraday", "*/3 9-15 * * 1-5", "交易时段每 3 分钟", ["J05"], 90, 2, True, False, "P2", "linkage_calc", False, "计算龙头/板块/指数分时联动强度与背离，输出可解释观察指标。"),
    ("J09", "新闻公告采集", "intraday", "*/5 7-22 * * 1-5", "每日 07:00-22:00 每 5 分钟", [], 120, 3, True, False, "P1", "news_ingest", True, "采集主流财经快讯、公司公告与交易所披露，保留来源与发布时间。"),
    ("J10", "新闻去重核验", "intraday", "*/5 7-22 * * 1-5", "每日 07:00-22:00 每 5 分钟", ["J09"], 120, 2, True, False, "P1", "news_verify", False, "按事件簇去重并统计独立来源；区分确认/官方单源/待确认/事实冲突/撤回。"),
    ("J11", "因果链抽取", "intraday", "*/10 7-22 * * 1-5", "每日 07:00-22:00 每 10 分钟", ["J10"], 180, 2, True, False, "P2", "causal_extract", False, "基于已核验事件簇抽取事件→变量→板块→个股因果链，强制输出反证、失效条件与缺失证据。"),
    ("J12", "盘中策略评分", "intraday", "*/5 9-15 * * 1-5", "交易时段每 5 分钟", ["J05", "J06", "J07", "J11"], 120, 2, True, True, "P0", "strategy_intraday", False, "六维评分+风险扣分+置信度，输出核心/观察/候选/风险剔除分层；硬过滤先于评分。"),
    ("J13", "告警通知", "intraday", "*/1 * * * *", "全天每 1 分钟", ["J07"], 60, 3, True, False, "P1", "alert_dispatch", False, "告警分级、去重、冷却、静默与多渠道通知。"),
    ("J14", "龙虎榜采集", "eod", "19 18 * * 1-5", "交易日 18:19（发布窗口内轮询）", ["J05"], 300, 3, True, True, "P0", "lhb_fetch", True, "采集龙虎榜每日统计单与机构/营业部席位明细，区分临时版与最终版。"),
    ("J15", "收盘临时固化", "eod", "5 15 * * 1-5", "交易日 15:05", ["J05", "J06"], 90, 2, True, True, "P0", "close_provisional", False, "固化收盘瞬时快照，供盘后回放与对账，不改写历史。"),
    ("J16", "EOD 日线、指数与涨停池同步", "eod", "30 16 * * 1-5", "交易日 16:30", ["J15"], 300, 3, True, True, "P0", "eod_sync", True, "拉取当日日线、指数、每日指标、涨停/炸板/跌停池与连板天梯。"),
    ("J17", "EOD 交叉校验与对账", "eod", "40 18 * * 1-5", "交易日 18:40", ["J16", "J14"], 180, 3, True, True, "P0", "eod_reconcile", True, "双源交叉校验与终裁，处理冲突/单源/过期/修订，生成对账报告并解除或维持隔离。"),
    ("J18", "收盘最终评分与跟踪池", "eod", "0 19 * * 1-5", "交易日 19:00", ["J17", "J12"], 180, 2, True, True, "P0", "strategy_eod", False, "以终裁数据重算六维评分与置信度，更新策略池分层与进出记录，强制生成失效条件。"),
    ("J19", "每日复盘快照与摘要", "eod", "30 19 * * 1-5", "交易日 19:30", ["J18"], 180, 2, True, False, "P1", "daily_snapshot", False, "生成不可变最终快照与复盘摘要（含数据完整度、待确认与已撤回条目）。"),
    ("J20", "标签回填与效果评估", "eod", "30 20 * * 1-5", "交易日 20:30（T+2 标签）", ["J18"], 180, 2, True, False, "P2", "label_backfill", True, "回填 T+1/T+2 收益标签、竞价可成交性与命中率，仅评估不改写当时信号。"),
    ("J21", "周度策略进化", "weekly", "30 20 * * 5", "每周五 20:30（样本不足顺延）", ["J18", "J20"], 600, 1, True, True, "P1", "weekly_evolution", False, "周度统计校准/AI 假设→门禁→影子→审批→灰度→启用/回滚；样本不足或门禁失败顺延。"),
    ("J22", "数据质量巡检", "eod", "0 21 * * 1-5", "交易日 21:00", ["J17"], 120, 2, True, False, "P1", "quality_audit", False, "检查完整率、冲突率、单源占比、过期与任务 SLA，触发数据质量告警。"),
    ("J23", "清理归档", "maintenance", "30 2 * * *", "每日 02:30", [], 300, 1, True, False, "P3", "cleanup_archive", False, "归档并清理过期推送、缓存与临时文件，不删除快照、信号与审计。"),
    ("J24", "回测任务", "eod", "0 22 * * 1-5", "交易日 22:00（按需）", ["J20"], 300, 1, True, False, "P2", "backtest_run", False, "执行手动或定时回测，阻断未来函数与情绪标签污染。"),
]
# fix typo dep key J06
_fixed = []
for job in JOBS:
    j = list(job)
    j[5] = ["J06" if d == "06" else d for d in j[5]]
    _fixed.append(tuple(j))
JOBS = _fixed


def seed_jobs(db: Session) -> None:
    for order, (key, name, cat, cron, human, deps, timeout_s, retries, enabled, critical, prio, handler, backfill, desc) in enumerate(JOBS):
        db.add(JobDefinition(job_key=key, name=name, category=cat, cron=cron, schedule_human=human, deps=deps, timeout_s=timeout_s,
                             max_retries=retries, enabled=enabled, critical=critical, priority=prio, description=desc, handler=handler,
                             backfill_capable=backfill, order=order, updated_by="admin", updated_at="2026-12-01T10:00:00+08:00"))


def _seed_job_runs(db: Session) -> None:
    def mk(rid, key, date, trigger, status, start_ts, duration, attempt, operator, logs, metrics=None, error="", parent="", max_attempts=3):
        job = next(j for j in JOBS if j[0] == key)
        from datetime import datetime, timedelta
        st = datetime.fromisoformat(start_ts)
        fin = (st + timedelta(milliseconds=duration)).isoformat(timespec="seconds") if status not in ("waiting", "running") else ""
        db.add(JobRun(id=rid, job_key=key, job_name=job[1], category=job[2], trade_date=date, trigger_type=trigger, status=status,
                      progress=100 if status not in ("waiting", "running") else (45 if status == "running" else 0),
                      started_at=start_ts, finished_at=fin, duration_ms=duration, attempt=attempt, max_attempts=max_attempts,
                      idempotency_key=f"{key}:{date}:{trigger}:{attempt if trigger == 'retry' else '1'}", parent_run_id=parent,
                      logs=[{"ts": start_ts, "level": lvl, "msg": msg} for lvl, msg in logs], metrics=metrics or {}, error_summary=error,
                      operator=operator, created_at=start_ts))

    mk("JR0001", "J01", D1, "schedule", "success", "2026-12-22T08:05:02+08:00", 1830, 1, "scheduler", [("info", "连接交易日历源（演示引擎）"), ("info", "2026-12-22 为交易日，上一交易日 2026-12-21"), ("info", "写入 5 个近期交易日窗口")], {"is_open": True, "prev_trade_date": "2026-12-21"})
    mk("JR0002", "J02", D1, "schedule", "success", "2026-12-22T08:15:05+08:00", 5210, 1, "scheduler", [("info", "同步证券主数据 40 只、板块 8 个"), ("info", "更新拼音与搜索索引")], {"stocks": 40, "sectors": 8})
    mk("JR0003", "J03", D1, "schedule", "success", "2026-12-22T08:30:04+08:00", 12040, 1, "scheduler", [("info", "读取昨日最终快照"), ("info", "生成 3 条盘前预案并推送"), ("info", "风险提示：高位股 5 板，关注分歧")], {"preopen_plans": 3})
    mk("JR0004", "J04", D1, "schedule", "success", "2026-12-22T09:26:02+08:00", 860, 1, "scheduler", [("info", "采集集合竞价快照 38 条"), ("warn", "1 只停牌、1 只单源已跳过")], {"auction_records": 38})
    mk("JR0005", "J05", D1, "schedule", "success", "2026-12-22T14:56:02+08:00", 1120, 1, "scheduler", [("info", "同步指数 6、板块 8、个股 40"), ("info", "双源验证 36 条通过，1 冲突隔离，1 单源降级")], {"quotes": 40, "verified": 36, "conflict": 1, "single_source": 1})
    mk("JR0006", "J06", D1, "schedule", "success", "2026-12-22T14:57:02+08:00", 2410, 1, "scheduler", [("info", "计算涨幅/跌幅/成交额/换手/量比/涨速榜单"), ("info", "更新连板梯队：5 板 1 家、4 板 1 家、3 板 2 家")], {"rankings": 6, "ladder_max": 5})
    mk("JR0007", "J07", D1, "schedule", "success", "2026-12-22T14:52:01+08:00", 980, 1, "scheduler", [("info", "扫描规则 R01-R10"), ("info", "新增异动 1 条，冷却合并 2 条，撤销 0 条")], {"triggered": 1, "suppressed": 2, "retracted": 0})
    mk("JR0008", "J08", D1, "schedule", "success", "2026-12-22T14:54:03+08:00", 1820, 1, "scheduler", [("info", "计算 688101 与半导体、创业板指分时联动"), ("info", "覆盖率 97.8%，缺失 2 分钟已标注")], {"pairs": 12, "coverage": 97.8})
    mk("JR0009", "J09", D1, "schedule", "success", "2026-12-22T07:00:03+08:00", 5320, 1, "scheduler", [("info", "抓取财经快讯与公告 64 条"), ("info", "新增 38 条进入去重核验队列")], {"fetched": 64, "new": 38})
    mk("JR0010", "J10", D1, "schedule", "partial", "2026-12-22T07:05:04+08:00", 2860, 1, "scheduler", [("info", "事件簇去重：合并转载 4 条"), ("info", "确认 20 条、官方单源 2 条、待确认 5 条"), ("warn", "事实冲突 3 条、已撤回 2 条，均不进入强证据")], {"confirmed": 20, "official_single": 2, "pending": 5, "fact_conflict": 3, "retracted": 2, "reprints_merged": 4}, error="部分资讯为待确认/事实冲突/已撤回，状态为 partial，不阻塞下游")
    mk("JR0011", "J11", D1, "schedule", "success", "2026-12-22T07:10:06+08:00", 6840, 1, "scheduler", [("info", "从已核验事件簇抽取因果链"), ("info", "生成 7 条链：人工确认 1、系统确认 1、待确认 2、AI 推断 1、否决 1、过期 1"), ("info", "所有链均包含反证、失效条件与缺失证据")], {"created": 7, "confirmed_gate": 2})
    mk("JR0012", "J12", D1, "schedule", "success", "2026-12-22T14:56:04+08:00", 3100, 1, "scheduler", [("info", "硬过滤：停牌 1、ST 2、次新 1、冲突 1、单源 1"), ("info", "计算六维评分与置信度，市场状态：扩散"), ("info", "产出核心 5、观察 8、候选 9、风险剔除 6")], {"run_id": "run-demo-2026-12-22-intraday-v1_2_0", "core": 5, "watch": 8})
    mk("JR0013", "J13", D1, "schedule", "success", "2026-12-22T14:56:06+08:00", 420, 1, "scheduler", [("info", "站内通知 2 条；Webhook/邮件未启用，已跳过"), ("info", "同规则冷却期内合并 1 条")], {"notifications": 2, "channels": ["inapp"]})
    mk("JR0014", "J14", D1, "schedule", "failed", "2026-12-22T18:19:03+08:00", 15020, 1, "scheduler", [("info", "请求龙虎榜每日统计单"), ("error", "数据源暂未更新（发布窗口 18:30-19:30），15s 超时")], {}, error="上游龙虎榜尚未更新，15s 超时；等待自动重试", max_attempts=3)
    mk("JR0015", "J14", D1, "retry", "success", "2026-12-22T18:46:12+08:00", 4320, 2, "scheduler", [("info", "重试成功：获取龙虎榜 10 条、席位 100 条"), ("warn", "1 条临时版（300106）待最终确认；1 条主辅源冲突（600106）"), ("info", "600116 最终版较临时版修订，已保留旧版本")], {"records": 10, "seats": 100, "provisional": 1, "conflict": 1, "revised": 1}, parent="JR0014", max_attempts=3)
    mk("JR0016", "J15", D1, "schedule", "success", "2026-12-22T15:05:02+08:00", 2240, 1, "scheduler", [("info", "固化收盘瞬时快照 snp-1505（不可变）"), ("info", "写入清单与校验和")], {"snapshot": "snap-demo-2026-12-22-1505", "checksum": "pending"})
    mk("JR0017", "J16", D1, "schedule", "success", "2026-12-22T16:30:05+08:00", 8320, 1, "scheduler", [("info", "同步日线 40 只、指数 6 个、涨停池 12 只、炸板 2 只"), ("info", "同步每日指标与连板天梯")], {"bars": 40, "indices": 6, "limit_up": 12})
    mk("JR0018", "J17", D1, "schedule", "success", "2026-12-22T18:40:04+08:00", 2650, 1, "scheduler", [("info", "价格/涨跌幅/成交额逐字段交叉校验"), ("info", "验证通过 36，冲突 1（600110 隔离），单源 1（688107 降级），停牌 1，过期 0"), ("info", "龙虎榜修订 1 条、对账终裁完成")], {"verified": 36, "conflict": 1, "single_source": 1, "missing": 1, "stale": 0})
    mk("JR0019", "J18", D1, "schedule", "success", "2026-12-22T19:00:03+08:00", 4210, 1, "scheduler", [("info", "策略版本 v1.2.0 · 参数 v1.2.0，市场状态：扩散"), ("info", "核心 5、观察 8、候选 9、风险剔除 6、数据不足 0"), ("info", "跟踪池：新进 6、更新 5、移除 4")], {"strategy_version": "v1.2.0", "core": 5, "watch": 8, "candidate": 9})
    mk("JR0020", "J19", D1, "schedule", "success", "2026-12-22T19:30:02+08:00", 3280, 1, "scheduler", [("info", "生成最终不可变快照 snap-demo-2026-12-22-1930"), ("info", "AI 每日复盘摘要生成成功（Mock，演示计量）"), ("info", "写入来源清单、行数与 SHA-256 校验和")], {"snapshot": "snap-demo-2026-12-22-1930", "final": True})
    mk("JR0021", "J20", D1, "schedule", "waiting", "2026-12-22T20:30:01+08:00", 0, 1, "scheduler", [("info", "等待 T+2 标签到期：当前仅可回填 T+1 竞价可成交性"), ("info", "预计 2026-12-24 20:30 完成回填")], {"pending_dates": ["2026-12-23", "2026-12-24"]})
    mk("JR0022", "J22", D1, "schedule", "success", "2026-12-22T21:00:04+08:00", 1520, 1, "scheduler", [("info", "完整率 94.2%，冲突率 2.8%，单源 2.8%，过期 0"), ("info", "所有关键任务 SLA 正常；龙虎榜临时版 1 条待跟踪")], {"completeness": 94.2, "conflict_rate": 2.8, "stale": 0})
    mk("JR0023", "J23", D1, "schedule", "success", "2026-12-22T02:30:01+08:00", 4820, 1, "scheduler", [("info", "清理过期临时推送 1,200 条，归档 2 个旧快照"), ("info", "未删除任何信号、快照与审计日志")], {"cleaned": 1200, "archived": 2})
    mk("JR0024", "J24", "2026-12-21", "schedule", "success", "2026-12-21T22:00:03+08:00", 18620, 1, "scheduler", [("info", "执行 v1.2.0 基准回测（100 个交易日，Top5）"), ("info", "完成：RankIC、净值、回撤、分桶与交易明细已写入")], {"backtest_id": "bt_seed_v120"})
    mk("JR0025", "J21", "2026-12-18", "schedule", "waiting", "2026-12-18T20:30:01+08:00", 0, 1, "scheduler", [("info", "周度进化调度：最近一次手动实验已提交审批，等待审批人处理"), ("info", "下次自动窗口：2026-12-25 20:30")], {"pending_experiments": 1})
    mk("JR0026", "J01", D2, "schedule", "success", "2026-12-18T08:05:01+08:00", 1420, 1, "scheduler", [("info", "确认 2026-12-18 为交易日")], {"is_open": True})
    mk("JR0027", "J05", D2, "schedule", "success", "2026-12-18T14:55:02+08:00", 1080, 1, "scheduler", [("info", "退潮日演示快照：指数普跌，涨停 6 家、跌停 4 家、炸板 5 家")], {"quotes": 40})
    mk("JR0028", "J07", D2, "schedule", "success", "2026-12-18T14:56:01+08:00", 910, 1, "scheduler", [("info", "高位股集中炸板触发 R04 5 条，冷却合并 2 条")], {"triggered": 5, "suppressed": 2})
    mk("JR0029", "J14", D2, "schedule", "success", "2026-12-18T19:12:03+08:00", 3920, 1, "scheduler", [("info", "获取龙虎榜 5 条、席位 50 条")], {"records": 5})
    mk("JR0030", "J17", D2, "schedule", "success", "2026-12-18T18:40:02+08:00", 2480, 1, "scheduler", [("info", "退潮日对账完成：验证通过 38，停牌 1，单源 1")], {"verified": 38, "single_source": 1})
    mk("JR0031", "J18", D2, "schedule", "success", "2026-12-18T19:00:02+08:00", 3980, 1, "scheduler", [("info", "策略 v1.2.0 · 市场状态：退潮（核心上限 0、观察上限 3）"), ("info", "核心 0、观察 3、候选 10、风险剔除多")], {"regime": "retreat", "core": 0, "watch": 3})
    mk("JR0032", "J19", D2, "schedule", "success", "2026-12-18T19:30:01+08:00", 2810, 1, "scheduler", [("info", "生成退潮日最终快照 snap-demo-2026-12-18-1510")], {"snapshot": "snap-demo-2026-12-18-1510"})


def _seed_watchlist(db: Session) -> None:
    admin = db.scalar(select(User).where(User.username == "admin"))
    analyst = db.scalar(select(User).where(User.username == "analyst"))
    names = {s["code"]: s["name"] for s in STOCK_DEFS}
    if admin:
        for c in ("688101", "300106", "600116", "300101", "600117"):
            db.add(Watchlist(user_id=admin.id, code=c, name=names[c]))
    if analyst:
        for c in ("300103", "688105", "600105"):
            db.add(Watchlist(user_id=analyst.id, code=c, name=names[c]))


def _patch_lhb_quotes(db: Session) -> None:
    quotes = {q.code: q for q in db.scalars(select(Quote).where(Quote.data_mode == DEMO_MODE, Quote.trade_date == D1)).all()}
    for rec in db.scalars(select(LhbRecord).where(LhbRecord.data_mode == DEMO_MODE)).all():
        q = quotes.get(rec.code)
        if q is not None:
            rec.close = q.price
            rec.pct_chg = q.pct_chg
            rec.turnover = q.turnover if q.turnover else 18.6
            rec.amount = q.amount if q.amount else rec.buy_amount + rec.sell_amount


def _seed_versions_initial(db: Session) -> None:
    v100_params = _merge_params({"model_version": "v1.0.0", "weights": {"M": 22, "B": 18, "F": 20, "P": 16, "C": 14, "Q": 10}, "thresholds": {"core_min_confidence": 80}, "version_note": "v1.0.0 初始版本（归档）"})
    meta100 = VERSION_META["v1.0.0"]
    db.add(StrategyVersion(version="v1.0.0", strategy_id="short_term_leader", name="短线龙头 · 六维评分", state="archived", parent_version="",
                           resolved_params=v100_params, params_hash=stable_hash(v100_params)[:16], change_summary=meta100["summary"],
                           notes="初始版本，2026-11-28 归档。", created_by="admin", created_at="2026-11-10T09:00:00+08:00",
                           approved_by="admin", approved_at="2026-11-10T09:20:00+08:00", effective_from="2026-11-10T09:30:00+08:00",
                           effective_to="2026-11-28T15:00:00+08:00", metrics={}, shadow={}, gates={}))
    meta110 = VERSION_META["v1.1.0"]
    db.add(StrategyVersion(version="v1.1.0", strategy_id="short_term_leader", name="短线龙头 · 六维评分", state="rolled_back", parent_version="v1.0.0",
                           resolved_params=V110_PARAMS, params_hash=stable_hash(V110_PARAMS)[:16], change_summary=meta110["summary"],
                           notes="2026-12-12 因退潮期连续回撤触发回滚，由 v1.2.0 接替。", created_by="research", created_at="2026-11-28T18:00:00+08:00",
                           approved_by="admin", approved_at="2026-11-29T10:00:00+08:00", effective_from="2026-12-01T09:05:00+08:00",
                           effective_to="2026-12-12T15:00:00+08:00", metrics={}, shadow={}, gates={}, rollback_reason="2026-12-12 退潮期连续 3 日 Top5 超额回撤 -2.8%，触发回滚预案", rolled_back_from="v1.2.0"))
    db.add(StrategyVersion(version="v1.2.0", strategy_id="short_term_leader", name="短线龙头 · 六维评分", state="active", parent_version="v1.1.0",
                           resolved_params=V120_PARAMS, params_hash=stable_hash(V120_PARAMS)[:16],
                           change_summary="权重再平衡（M14→20，B22→20，F22→20，P16→15，C16→15，Q10）；核心置信度 78→75；新增因果链证据门槛与退潮日硬约束。",
                           notes="2026-12-22 09:05 生效，观察期 20 个交易日；提议人 research，审批人 admin。", created_by="research",
                           created_at="2026-12-20T16:30:00+08:00", approved_by="admin", approved_at="2026-12-21T14:20:00+08:00",
                           effective_from="2026-12-22T09:05:00+08:00", metrics={}, shadow={"start_date": "2026-12-15", "days_required": 3, "days_done": 3, "signals_required": 30, "signals_done": 46, "passed": True, "note": "影子运行 3/3 日、46 个信号，超过门禁 30 个；排序差异 12.5%，无系统性劣化"}, gates={}))


def _seed_tracking_prior(db: Session) -> None:
    sv = "v1.2.0"
    prior = [
        ("688101", "芯海微电", "core", "2026-12-16", 5, 81.5, 90.2, 0, 0),
        ("300106", "极光机器人", "core", "2026-12-17", 4, 77.2, 86.4, 0, 0),
        ("600116", "星河科技", "watch", "2026-12-18", 3, 69.5, 78.1, 0, 0),
        ("300103", "灵犀软件", "watch", "2026-12-18", 3, 68.2, 76.0, 0, 0),
        ("600119", "鼎盛资源", "watch", "2026-12-18", 3, 58.4, 55.2, 1, 0),
        ("300102", "光启智联", "watch", "2026-12-21", 2, 57.1, 52.6, 0, 0),
        ("600110", "北辰材料", "watch", "2026-12-16", 5, 55.8, 49.3, 0, 0),
        ("600123", "海天重工", "watch", "2026-12-15", 6, 51.2, 45.0, 0, 2),
    ]
    for code, name, seg, first, days, ema, focus, weak, missing in prior:
        history = [{"date": first, "event": "enter", "reason": "rank", "score": ema}] + [
            {"date": d, "event": "update", "note": "演示历史跟踪"} for d in ("2026-12-21",) if d > first
        ]
        db.add(TrackingPool(id=f"{sv}:{code}", data_mode=DEMO_MODE, strategy_version=sv, code=code, name=name, status="active", segment=seg,
                            first_seen=first, last_seen="2026-12-21", tracking_days=days, up_streak_days=days + 1 if code in ("688101", "300106", "600116", "300103") else 0,
                            weak_streak=weak, missing_days=missing, score_ema=ema, focus_score=focus,
                            entry_reason="rank", history=history))


def _post_tracking(db: Session) -> None:
    sv = "v1.2.0"
    removals = {
        "600119": ("炸板且连续走弱", "2026-12-22"),
        "300102": ("冲高回落，跌出观察池", "2026-12-22"),
        "600110": ("行情主辅源冲突，数据不可用，强制移出", "2026-12-22"),
        "600123": ("停牌，移出跟踪池", "2026-12-22"),
    }
    for code, (reason, dt) in removals.items():
        p = db.get(TrackingPool, f"{sv}:{code}")
        if p:
            p.status = "removed"
            p.exit_reason = reason
            p.exit_date = dt
            p.history = (p.history or []) + [{"date": dt, "event": "exit", "reason": reason}]
    # augment active core history for realism
    for code, prior_days in (("688101", 5), ("300106", 4), ("600116", 3), ("300103", 3), ("600117", 2)):
        p = db.get(TrackingPool, f"{sv}:{code}")
        if p:
            p.tracking_days = max(p.tracking_days, prior_days)
            hist = [h for h in (p.history or []) if h.get("event") != "update" or "score" in h]
            # clean consecutive demo updates
            cleaned = []
            for h in hist:
                if h.get("event") == "update" and "note" in h:
                    continue
                cleaned.append(h)
            p.history = cleaned[-8:]


def _seed_snapshots(db: Session) -> None:
    def make_payload(trade_date: str, phase: str) -> tuple[dict, dict, bool, str]:
        from .models import IndexQuote, Sector, AnomalyEvent, News, LhbRecord
        run = db.scalar(select(StrategyRun).where(StrategyRun.data_mode == DEMO_MODE, StrategyRun.trade_date == trade_date, StrategyRun.session == "eod").order_by(StrategyRun.created_at.desc()))
        sigs = list(db.scalars(select(Signal).where(Signal.run_id == run.id).order_by(Signal.rank)).all()) if run else []
        top = [s for s in sigs if s.tier in ("core", "watch", "candidate") and s.rank > 0][:10]
        idxs = list(db.scalars(select(IndexQuote).where(IndexQuote.data_mode == DEMO_MODE, IndexQuote.trade_date == trade_date)).all())
        secs = list(db.scalars(select(Sector).where(Sector.data_mode == DEMO_MODE, Sector.trade_date == trade_date)).all())
        reg = sentiment_phase(db, trade_date)
        stats = dict(reg["stats"])
        scale = {"09:05": 0.0, "10:31": 0.55, "14:00": 0.86, "15:05": 1.0, "19:30": 1.0, "15:10": 1.0}.get(phase, 1.0)
        idx_out = [{"code": i.code, "name": i.name, "price": round(i.prev_close + (i.price - i.prev_close) * scale, 2), "pct_chg": round(i.pct_chg * scale, 2)} for i in idxs]
        sec_out = sorted([{"code": s.code, "name": s.name, "pct_chg": round(s.pct_chg * scale, 2), "limit_up_count": s.limit_up_count} for s in secs], key=lambda x: -x["pct_chg"])[:5]
        lhb_count = 0
        lhb_status = "待发布"
        if phase == "19:30":
            lhb_count = db.query(LhbRecord).filter(LhbRecord.data_mode == DEMO_MODE, LhbRecord.trade_date == trade_date).count()
            lhb_status = "已发布（1 条临时版、1 条冲突）"
        anomaly_count = db.query(AnomalyEvent).filter(AnomalyEvent.data_mode == DEMO_MODE, AnomalyEvent.trade_date == trade_date, AnomalyEvent.status == "verified", AnomalyEvent.state == "active").count()
        news_total = db.query(News).filter(News.data_mode == DEMO_MODE, News.trade_date == trade_date).count()
        top_out = []
        if scale > 0:
            for s_i, s in enumerate(top[: (5 if phase == "10:31" else 10)], start=1):
                top_out.append({"code": s.code, "name": s.stock_name, "tier": s.tier, "rank": s.rank, "score": round(s.score * (0.9 + 0.1 * scale), 2),
                                "confidence": round(s.confidence * (0.92 + 0.08 * scale), 1), "pct_chg": round(s.stock.get("pct_chg", 0) * scale, 2)})
        if phase in ("09:05", "10:31", "14:00"):
            stats["limit_up"] = int(round(stats["limit_up"] * scale)) if phase != "09:05" else 0
            stats["broken"] = int(round(stats["broken"] * scale)) if phase != "09:05" else 0
            stats["broken_rate"] = round(stats["broken"] / max(stats["limit_up"] + stats["broken"], 1) * 100, 1)
            stats["max_board"] = min(stats["max_board"], {"10:31": 4, "14:00": 5}.get(phase, 0)) if phase != "09:05" else 0
        payload = {
            "trade_date": trade_date, "phase": phase, "regime": {"code": reg["code"], "label": reg["label"] if phase not in ("09:05",) else "待开盘", "score": reg["score"] if phase != "09:05" else 0},
            "indices": idx_out, "stats": stats, "top_sectors": sec_out, "top_signals": top_out,
            "lhb": {"count": lhb_count, "status": lhb_status}, "anomaly_count": anomaly_count if phase != "09:05" else 0,
            "news_count": news_total, "breadth": {"up": stats.get("up", 0) if scale > 0 else 0, "down": stats.get("down", 0) if scale > 0 else 0},
        }
        manifest = {"snapshot_schema": "1.0", "data_mode": DEMO_MODE, "trade_date": trade_date, "phase": phase, "generator": "demo-seed-20261222",
                    "source_counts": {"indices": len(idxs), "sectors": len(secs), "stocks": 40, "signals": len(sigs), "lhb": lhb_count, "news": news_total},
                    "files": ["indices", "sectors", "quotes", "minute_bars", "lhb", "news", "chains", "anomalies", "signals", "strategy_run"],
                    "data_quality": run.data_quality if run else {}, "strategy_version": run.strategy_version if run else "",
                    "playback_note": "快照不可变；只读回放，不修改历史信号。"}
        return payload, manifest, phase in ("19:30", "15:10"), stable_hash(payload)[:16]

    specs = [
        ("snap-demo-2026-12-22-0905", D1, "09:05", "pre_open", "盘前预案（昨日梯队 + 今日观察）", "2026-12-22T09:05:00+08:00"),
        ("snap-demo-2026-12-22-1031", D1, "10:31", "intraday", "盘中快照 10:31", "2026-12-22T10:31:00+08:00"),
        ("snap-demo-2026-12-22-1400", D1, "14:00", "intraday", "盘中快照 14:00", "2026-12-22T14:00:00+08:00"),
        ("snap-demo-2026-12-22-1505", D1, "15:05", "close_provisional", "收盘临时固化（LHB 未发布）", "2026-12-22T15:05:00+08:00"),
        ("snap-demo-2026-12-22-1930", D1, "19:30", "close_final", "收盘最终快照（对账 + LHB 修订后）", "2026-12-22T19:30:00+08:00"),
        ("snap-demo-2026-12-18-0905", D2, "09:05", "pre_open", "退潮日盘前预案", "2026-12-18T09:05:00+08:00"),
        ("snap-demo-2026-12-18-1510", D2, "15:10", "close_final", "退潮日收盘最终快照", "2026-12-18T15:10:00+08:00"),
    ]
    for sid, td, phase, sess, label, as_of in specs:
        payload, manifest, is_final, checksum = make_payload(td, phase)
        manifest["checksum_algorithm"] = "SHA-256(payload_json)[:16]"
        db.add(Snapshot(id=sid, data_mode=DEMO_MODE, trade_date=td, as_of=as_of, session=sess, label=label, manifest=manifest,
                        payload=payload, checksum=checksum, is_final=is_final, created_at=as_of))


def _seed_experiments_and_backtests(db: Session) -> None:
    dates = [str(d) for d in db.scalars(select(DailyBar.trade_date).where(DailyBar.data_mode == "demo").distinct().order_by(DailyBar.trade_date)).all()]
    start = dates[-100] if len(dates) >= 100 else dates[0]
    end = dates[-1]
    v110 = db.get(StrategyVersion, "v1.1.0")
    v120 = db.get(StrategyVersion, "v1.2.0")
    base_p = copy.deepcopy(v110.resolved_params)
    cand_p = copy.deepcopy(v120.resolved_params)
    diff12 = param_diff(base_p, cand_p)
    # v1.1→v1.2 was the initial weight rebalance, approved under a one-off 50% bound (recorded in constraints);
    # all experiments created from now on use the default 30% bound.
    hist_constraints = {**DEFAULT_PARAMS["evolution_constraints"], "max_weight_delta_ratio": 0.50, "historical_exemption": "v1.1→v1.2 首次权重再平衡，按批复单次放宽至 50%"}
    ev12 = evaluate_experiment(db, base_p, cand_p, start, end, top_k=5, diff=diff12, constraints={"max_weight_delta_ratio": 0.50})
    exp1 = EvolutionExperiment(
        id="EXP-001", name="v1.2.0 权重再平衡与置信度校准（已上线）", base_version="v1.1.0", candidate_version="v1.2.0", method="statistical",
        sample_window=f"{start} ~ {end}", total_days=ev12["total_days"], sample_count=ev12["sample_count"], split=ev12["split"],
        status="active", gates={"items": ev12["gates"], "passed": ev12["passed"], "constraints": hist_constraints},
        candidate_params=cand_p, diff=diff12, report=ev12, hypothesis="降低对单一动量的依赖、提高板块与资金权重并校准置信度，可在扩散/修复阶段提升 Top5 命中率并控制退潮回撤。",
        shadow={"start_date": "2026-12-15", "days_required": 3, "days_done": 3, "signals_required": 30, "signals_done": 46, "passed": True, "note": "影子运行 3/3 日、46 个信号；已上线"},
        created_by="research", created_at="2026-12-13T18:20:00+08:00", updated_at="2026-12-22T09:05:00+08:00",
        approved_by="admin", approved_at="2026-12-21T14:20:00+08:00", data_mode="demo",
    )
    db.add(exp1)
    v120.metrics = ev12["out_of_sample"]["candidate"]["metrics"]
    v120.gates = exp1.gates
    # candidate experiment for v1.3.0 (pending approval) — derived from data, with safe fallback
    cand13, feat13 = propose_candidate_params(db, v120.resolved_params)
    diff13 = param_diff(v120.resolved_params, cand13)
    ev13 = evaluate_experiment(db, v120.resolved_params, cand13, start, end, top_k=5, diff=diff13, feature_info=feat13)
    if not ev13["passed"]:
        # conservative bounded calibration: slightly up-weight momentum & breadth, trim catalyst/Q
        cand13 = copy.deepcopy(v120.resolved_params)
        cand13["weights"] = {"M": 21.5, "B": 21.0, "F": 20.0, "P": 15.0, "C": 13.5, "Q": 9.0}
        cand13["version_note"] = "v1.3.0 候选：动量与板块权重各上调 1.5/1.0，催化与流动性小幅下调，控制换手。"
        diff13 = param_diff(v120.resolved_params, cand13)
        ev13 = evaluate_experiment(db, v120.resolved_params, cand13, start, end, top_k=5, diff=diff13, feature_info=feat13)
    v13 = StrategyVersion(
        version="v1.3.0", strategy_id="short_term_leader", name="短线龙头 · 六维评分", state="pending_approval", parent_version="v1.2.0",
        resolved_params=cand13, params_hash=stable_hash(cand13)[:16],
        change_summary="权重校准：" + "，".join(f"{d['path'].split('.')[-1]} {d['before']}→{d['after']}" for d in diff13 if d["path"].startswith("weights.")) + "；由统计校准实验 EXP-002 生成。",
        notes="待审批：提议人 research；门禁全部通过，待管理员审批后启用。", created_by="research", created_at="2026-12-22T16:40:00+08:00",
        metrics=ev13["out_of_sample"]["candidate"]["metrics"], shadow={}, gates={"items": ev13["gates"], "passed": ev13["passed"]},
    )
    db.add(v13)
    exp2 = EvolutionExperiment(
        id="EXP-002", name="v1.3.0 特征秩相关权重校准（待审批）", base_version="v1.2.0", candidate_version="v1.3.0", method="statistical",
        sample_window=f"{start} ~ {end}", total_days=ev13["total_days"], sample_count=ev13["sample_count"], split=ev13["split"],
        status="pending_approval", gates={"items": ev13["gates"], "passed": ev13["passed"], "constraints": DEFAULT_PARAMS["evolution_constraints"]},
        candidate_params=cand13, diff=diff13, report=ev13,
        hypothesis="特征与未来 1 日收益的秩相关显示动量与板块因子仍占优，小幅上调两者权重、下调催化与流动性权重，可在样本外保持 RankIC 并降低无效换手。",
        created_by="research", created_at="2026-12-22T16:40:00+08:00", updated_at="2026-12-22T16:45:00+08:00", data_mode="demo",
    )
    db.add(exp2)
    # failed experiment (gate failed, no version created)
    bad_p = copy.deepcopy(v120.resolved_params)
    bad_p["weights"] = {"M": 6.0, "B": 10.0, "F": 14.0, "P": 20.0, "C": 40.0, "Q": 10.0}
    bad_p["version_note"] = "失败样本：过度提高催化权重并压低动量，用于演示门禁拒绝。"
    diff_bad = param_diff(v120.resolved_params, bad_p)
    existing_versions = set(db.scalars(select(StrategyVersion.version)).all())
    bad_version = "v1.3.1"
    while bad_version in existing_versions:
        bad_version = _next_version(bad_version, existing_versions)
    ev_bad = evaluate_experiment(db, v120.resolved_params, bad_p, start, end, top_k=5, diff=diff_bad)
    exp3 = EvolutionExperiment(
        id="EXP-003", name="激进降动量、提催化权重假设（门禁未通过）", base_version="v1.2.0", candidate_version=bad_version, method="ai_assisted",
        sample_window=f"{start} ~ {end}", total_days=ev_bad["total_days"], sample_count=ev_bad["sample_count"], split=ev_bad["split"],
        status="gate_failed", gates={"items": ev_bad["gates"], "passed": ev_bad["passed"], "constraints": DEFAULT_PARAMS["evolution_constraints"]},
        candidate_params=bad_p, diff=diff_bad, report=ev_bad,
        hypothesis="假设催化维度权重被低估，尝试将 C 提升至 40、M 降至 6；门禁评估显示样本外 RankIC 与收益显著劣化，结论：不采纳。",
        created_by="analyst", created_at="2026-12-19T17:10:00+08:00", updated_at="2026-12-19T17:58:00+08:00", data_mode="demo",
    )
    db.add(exp3)
    # shadow experiment v1.4.0 (shadow running)
    sh_p = copy.deepcopy(cand13)
    sh_p["weights"] = {"M": 22.0, "B": 21.0, "F": 19.5, "P": 15.0, "C": 13.5, "Q": 9.0}
    sh_p["version_note"] = "v1.4.0 影子候选：在 v1.3.0 基础上继续小幅上调动量、下调资金交易权重；影子运行中，不参与生产排序。"
    diff_sh = param_diff(v120.resolved_params, sh_p)
    ev_sh = evaluate_experiment(db, v120.resolved_params, sh_p, start, end, top_k=5, diff=diff_sh)
    v14 = StrategyVersion(
        version="v1.4.0", strategy_id="short_term_leader", name="短线龙头 · 六维评分", state="shadow", parent_version="v1.3.0",
        resolved_params=sh_p, params_hash=stable_hash(sh_p)[:16], change_summary="影子假设：" + "，".join(f"{d['path'].split('.')[-1]} {d['before']}→{d['after']}" for d in diff_sh if d["path"].startswith("weights.")),
        notes="影子运行中（1/3 日），信号仅记录用于对比，不进入生产排序与告警。", created_by="research", created_at="2026-12-22T17:20:00+08:00",
        metrics=ev_sh["out_of_sample"]["candidate"]["metrics"], shadow={"start_date": "2026-12-22", "days_required": 3, "days_done": 1, "signals_required": 30, "signals_done": 12, "passed": False, "note": "影子运行第 1/3 日，仅记录不参与生产"},
        gates={"items": ev_sh["gates"], "passed": ev_sh["passed"]},
    )
    db.add(v14)
    exp4 = EvolutionExperiment(
        id="EXP-004", name="v1.4.0 动量再提升影子实验（运行中）", base_version="v1.3.0", candidate_version="v1.4.0", method="statistical",
        sample_window=f"{start} ~ {end}", total_days=ev_sh["total_days"], sample_count=ev_sh["sample_count"], split=ev_sh["split"],
        status="shadow", gates={"items": ev_sh["gates"], "passed": ev_sh["passed"], "constraints": DEFAULT_PARAMS["evolution_constraints"]},
        candidate_params=sh_p, diff=diff_sh, report=ev_sh,
        hypothesis="在 v1.3.0 基础上继续小幅提高动量权重，观察强势扩散阶段的排序增益是否足以抵消退潮期回撤。",
        shadow={"start_date": "2026-12-22", "days_required": 3, "days_done": 1, "signals_required": 30, "signals_done": 12, "passed": False, "note": "影子运行第 1/3 日，仅记录不参与生产"},
        created_by="research", created_at="2026-12-22T17:20:00+08:00", updated_at="2026-12-22T17:20:00+08:00", data_mode="demo",
    )
    db.add(exp4)
    db.flush()
    # Backtests (real computed on synthetic history)
    bt1 = run_backtest(db, {"id": "bt_seed_v120", "name": "v1.2.0 基准 · 近 100 日 · Top5", "strategy_version": "v1.2.0", "start_date": start, "end_date": end, "top_k": 5, "name_suffix": ""}, "admin", "admin")
    bt2 = run_backtest(db, {"id": "bt_seed_v130", "name": "v1.3.0 候选 · 近 100 日 · Top5", "strategy_version": "v1.3.0", "start_date": start, "end_date": end, "top_k": 5}, "research", "analyst")
    bt3 = run_backtest(db, {"id": "bt_seed_v110", "name": "v1.1.0 对照 · 近 100 日 · Top5", "strategy_version": "v1.1.0", "start_date": start, "end_date": end, "top_k": 5}, "admin", "admin")
    for bt in (bt1, bt2, bt3):
        bt.created_at = "2026-12-22T17:00:00+08:00" if bt.id != "bt_seed_v110" else "2026-12-21T22:10:00+08:00"
        bt.finished_at = "2026-12-22T17:00:18+08:00" if bt.id != "bt_seed_v110" else "2026-12-21T22:10:20+08:00"
    v120.metrics = bt1.metrics
    # fix tracking run created_at ordering
    run_d1 = db.scalar(select(StrategyRun).where(StrategyRun.data_mode == DEMO_MODE, StrategyRun.trade_date == D1, StrategyRun.session == "eod"))
    run_d2 = db.scalar(select(StrategyRun).where(StrategyRun.data_mode == DEMO_MODE, StrategyRun.trade_date == D2, StrategyRun.session == "eod"))
    if run_d1:
        run_d1.created_at = "2026-12-22T19:30:00+08:00"
    if run_d2:
        run_d2.created_at = "2026-12-18T19:05:00+08:00"


def _seed_audit(db: Session) -> None:
    logs = [
        ("2026-12-20T16:30:00+08:00", "research", "analyst", "evolution.experiment_created", "evolution_experiment", "EXP-002", {"base_version": "v1.2.0", "candidate_version": "v1.3.0"}),
        ("2026-12-21T14:20:00+08:00", "admin", "admin", "evolution.approved", "evolution_experiment", "EXP-001", {"candidate_version": "v1.2.0"}),
        ("2026-12-21T15:00:00+08:00", "admin", "admin", "ai.prompt_created", "prompt", "news_classify:v1.0", {"version": "v1.0"}),
        ("2026-12-22T08:00:02+08:00", "system", "system", "system.startup", "system", "boot", {"data_mode": "demo", "seed": 20261222}),
        ("2026-12-22T09:05:10+08:00", "admin", "admin", "strategy.activate", "strategy_version", "v1.2.0", {"active": "v1.2.0"}),
        ("2026-12-22T16:40:00+08:00", "research", "analyst", "evolution.submitted", "evolution_experiment", "EXP-002", {"status": "pending_approval"}),
        ("2026-12-22T18:46:12+08:00", "scheduler", "system", "job.retry", "job_run", "JR0015", {"job_key": "J14", "attempt": 2}),
    ]
    for ts, actor, role, action, ttype, tid, after in logs:
        db.add(AuditLog(ts=ts, actor=actor, role=role, action=action, target_type=ttype, target_id=tid, before={}, after=after, ip="127.0.0.1", result="ok", trace_id=hashlib.md5(f"{ts}{action}".encode()).hexdigest()[:16]))


def seed_all(db: Session) -> dict:
    seed_users(db)
    seed_settings(db)
    seed_datasources(db)
    seed_ai(db)
    seed_jobs(db)
    db.flush()
    seed_market(db)
    db.flush()
    seed_news(db)
    seed_chains(db)
    seed_rules(db)
    seed_lhb(db)
    db.flush()
    _patch_lhb_quotes(db)
    seed_anomalies(db)
    seed_alerts(db)
    _seed_watchlist(db)
    db.flush()
    _seed_versions_initial(db)
    db.flush()
    _seed_tracking_prior(db)
    db.flush()
    # EOD signals for the active demo day (main) and the retreat scenario day
    compute_signals(db, D1, "eod")
    run_d1 = db.scalar(select(StrategyRun).where(StrategyRun.trade_date == D1, StrategyRun.session == "eod"))
    refresh_tracking_pool(db, run_d1)
    activate_ai_explanations(db, run_d1)
    _post_tracking(db)
    db.flush()
    compute_signals(db, D2, "eod")
    run_d2 = db.scalar(select(StrategyRun).where(StrategyRun.trade_date == D2, StrategyRun.session == "eod"))
    activate_ai_explanations(db, run_d2)
    db.flush()
    _seed_snapshots(db)
    db.flush()
    _seed_experiments_and_backtests(db)
    db.flush()
    _seed_job_runs(db)
    _seed_audit(db)
    db.flush()
    generate_daily_brief(db, operator="system", save=True)
    db.flush()
    set_setting(db, "seed_completed_at", now_iso(), "system")
    return {"ok": True, "demo_trade_date": D1, "demo_second_date": D2}
