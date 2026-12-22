from __future__ import annotations

import copy
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import now_iso
from ..db import stable_hash
from ..demo_market import D1, D2, DEMO_MODE
from ..models import (
    AnomalyEvent, CausalChain, IndexQuote, LhbRecord, News, Quote, Sector, Signal, Stock,
    StrategyRun, StrategyVersion, TrackingPool,
)

DEFAULT_PARAMS: dict[str, Any] = {
    "model_version": "v1.2.0",
    "weights": {"M": 20, "B": 20, "F": 20, "P": 15, "C": 15, "Q": 10},
    "subweights": {
        "M": {"rs_index": 8, "rs_sector": 7, "trend_seal": 5},
        "B": {"sector_heat": 8, "breadth_linkage": 6, "leader_pos": 6},
        "F": {"lhb_quality": 7, "volume_turnover": 6, "seal_structure": 7},
        "P": {"board_height": 6, "up_streak": 4, "tracking_days": 3, "yesterday_perf": 2},
        "C": {"catalyst_rel": 6, "chain_strength": 5, "evidence_confirm": 4},
        "Q": {"liquidity": 5, "tradable": 3, "volatility_fit": 2},
    },
    "thresholds": {
        "core_min_score": 35, "watch_min_score": 25, "core_min_confidence": 75, "watch_min_confidence": 60,
        "min_evidence_coverage": 0.7, "core_min_coverage": 0.8, "candidate_max": 20,
        "min_listing_days": 5, "exclude_st": True, "risk_cap": 20, "high_board_threshold": 5,
        "high_turnover_threshold": 28, "high_volume_ratio_threshold": 3.5,
    },
    "tracking": {
        "pool_enter_rank_max": 5, "pool_enter_min_up_streak_days": 2, "pool_exit_weak_days": 3,
        "pool_exit_missing_days": 4, "pool_score_ema_alpha": 0.35, "pool_core_top_n": 5, "pool_watch_top_n": 8,
        "pool_core_min_up_streak_days": 2, "pool_core_min_tracking_days": 2, "pool_core_min_focus_score": 35,
        "pool_watch_min_up_streak_days": 1, "reference_min_up_days": 2, "up_streak_lookback_days": 40,
        "tracking_lookback_trade_days": 120,
    },
    "ttl": {"intraday_min": 30, "pre_open": "10:00", "eod": "next_trade_day_10:00", "alert_cooldown_min": 30},
    "confidence_weights": {"D": 35, "E": 25, "V": 20, "S": 10, "T": 10},
    "regime_matrix": {
        "freeze": {"label": "冰点", "core_max": 0, "watch_max": 5, "core_conf": 80, "watch_conf": 72, "risk_multiplier": 1.3, "threshold_offset": 5},
        "repair": {"label": "修复", "core_max": 3, "watch_max": 5, "core_conf": 78, "watch_conf": 62, "risk_multiplier": 1.0, "threshold_offset": 0},
        "ferment": {"label": "扩散", "core_max": 5, "watch_max": 8, "core_conf": 75, "watch_conf": 60, "risk_multiplier": 1.0, "threshold_offset": 0},
        "climax": {"label": "高潮", "core_max": 5, "watch_max": 8, "core_conf": 80, "watch_conf": 65, "risk_multiplier": 1.5, "threshold_offset": 2},
        "retreat": {"label": "退潮", "core_max": 0, "watch_max": 3, "core_conf": 82, "watch_conf": 70, "risk_multiplier": 1.5, "threshold_offset": 8},
    },
    "evolution_constraints": {"min_days": 60, "min_samples": 300, "min_out_of_sample_days": 10, "min_out_of_sample_signals": 50, "max_weight_delta_ratio": 0.30, "shadow_days": 3, "shadow_signals": 30},
    "catalyst_gate": ["system_confirmed", "manual_confirmed"],
    "version_note": "六维评分 + 风险扣分 + 证据链与置信度，初始默认参数",
}

REGIME_LABELS = {"freeze": "冰点", "repair": "修复", "ferment": "扩散", "climax": "高潮", "retreat": "退潮"}


def _clamp(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


def current_active_params(db: Session) -> tuple[dict, str, str]:
    """Return (resolved params, strategy_version, param_version) from DB active version, falling back to defaults."""
    active = db.scalar(select(StrategyVersion).where(StrategyVersion.state == "active").order_by(StrategyVersion.created_at.desc()))
    if active and active.resolved_params:
        params = copy.deepcopy(DEFAULT_PARAMS)
        for k, v in active.resolved_params.items():
            if isinstance(v, dict) and isinstance(params.get(k), dict):
                params[k].update(v)
            else:
                params[k] = v
        return params, active.version, active.version
    return copy.deepcopy(DEFAULT_PARAMS), "v1.2.0", "v1.2.0"


def detect_regime(indices: list[IndexQuote], quotes: list[Quote], sectors: list[Sector]) -> dict:
    usable = [q for q in quotes if not q.is_suspended]
    up = sum(1 for q in usable if q.pct_chg > 0)
    down = sum(1 for q in usable if q.pct_chg < 0)
    flat = len(usable) - up - down
    limit_up = sum(1 for q in usable if q.limit_state in ("sealed", "limit_up"))
    limit_down = sum(1 for q in usable if q.limit_state == "limit_down")
    broken = sum(1 for q in usable if q.limit_state == "broken")
    touched = limit_up + broken
    broken_rate = round(broken / touched * 100, 1) if touched else 0.0
    max_board = max((q.board_count for q in usable if q.limit_state in ("sealed", "limit_up")), default=0)
    up_ratio = up / len(usable) if usable else 0.0
    avg_index = sum(i.pct_chg for i in indices) / len(indices) if indices else 0.0
    amount = sum(q.amount for q in usable)
    reasons: list[str] = []
    if avg_index <= -0.8 or (up_ratio < 0.35 and broken_rate >= 28):
        code = "retreat"
        reasons = [f"主要指数平均涨跌幅 {avg_index:.2f}%", f"上涨家数占比 {up_ratio * 100:.0f}%", f"炸板率 {broken_rate:.1f}%"]
    elif limit_up <= 4 and up_ratio < 0.3:
        code = "freeze"
        reasons = [f"涨停仅 {limit_up} 家", f"上涨家数占比 {up_ratio * 100:.0f}%", f"成交额 {amount / 1e8:.0f} 亿元"]
    elif limit_up >= 15 and max_board >= 6 and broken_rate >= 25:
        code = "climax"
        reasons = [f"涨停 {limit_up} 家", f"最高 {max_board} 板", f"炸板率升至 {broken_rate:.1f}%"]
    elif limit_up >= 9 and avg_index > 0.4:
        code = "ferment"
        reasons = [f"涨停 {limit_up} 家、最高 {max_board} 板", f"主要指数平均上涨 {avg_index:.2f}%", f"炸板率 {broken_rate:.1f}% 处于健康区间"]
    elif avg_index > 0.1 or limit_up >= 6:
        code = "repair"
        reasons = [f"涨停 {limit_up} 家，较冰点回升", f"指数平均 {avg_index:.2f}%"]
    else:
        code = "freeze" if up_ratio < 0.4 else "repair"
        reasons = [f"涨停 {limit_up} 家", f"上涨占比 {up_ratio * 100:.0f}%"]
    score = round(_clamp(50 + avg_index * 8 + (limit_up - 7) * 2.2 - broken_rate * 0.22 + (max_board - 3) * 2.5, 0, 100), 1)
    return {
        "code": code, "label": REGIME_LABELS.get(code, code), "score": score, "reasons": reasons,
        "stats": {"up": up, "down": down, "flat": flat, "limit_up": limit_up, "limit_down": limit_down,
                  "broken": broken, "broken_rate": broken_rate, "max_board": max_board,
                  "up_ratio": round(up_ratio, 4), "avg_index_pct": round(avg_index, 2), "total_amount": round(amount, 2)},
    }


def sentiment_phase(db: Session, trade_date: str, data_mode: str = DEMO_MODE) -> dict:
    indices = db.scalars(select(IndexQuote).where(IndexQuote.data_mode == data_mode, IndexQuote.trade_date == trade_date)).all()
    quotes = db.scalars(select(Quote).where(Quote.data_mode == data_mode, Quote.trade_date == trade_date)).all()
    sectors = db.scalars(select(Sector).where(Sector.data_mode == data_mode, Sector.trade_date == trade_date)).all()
    reg = detect_regime(list(indices), list(quotes), list(sectors))
    return reg


def _hard_exclusion(q: Quote, stock: Stock, params: dict) -> tuple[str, str] | None:
    thresholds = params["thresholds"]
    if q.is_suspended or stock.status == "suspended":
        return "suspended", "停牌：无法形成连续竞价与可交易信号"
    if thresholds.get("exclude_st", True) and (q.is_st or stock.is_st):
        return "st", "ST/*ST 风险警示标的默认硬剔除，不可进入有效排名"
    if q.is_new:
        return "new_listing", "上市不足 5 个交易日（次新股），硬剔除"
    if q.status == "conflict":
        return "data_conflict", "行情主辅源冲突，已隔离，暂停新信号"
    if q.status == "single_source":
        return "single_source", "行情仅单源有效（D1 降级），不产生正式信号"
    if q.status in ("stale", "missing"):
        return "data_unavailable", f"行情状态为 {q.status}，数据不可用"
    if q.limit_state == "limit_down" and q.pct_chg <= -9.5:
        return None  # 跌停可进入风险剔除但保留评分诊断；实际上难以入池
    return None


def _sub_scores(q: Quote, stock: Stock, sec: Sector | None, index_pct: float, lhb: LhbRecord | None,
                chains: list[CausalChain], anomalies: list[AnomalyEvent], pool: TrackingPool | None,
                params: dict, lhb_available: bool) -> tuple[dict, dict, list[dict], dict]:
    """Compute raw 0-100 sub-item scores, risk items, evidence list and missing items."""
    sec_pct = sec.pct_chg if sec else 0.0
    # --- M ---
    rs_index = _clamp(50 + (q.pct_chg - index_pct) * 8.5)
    rs_sector = _clamp(50 + (q.pct_chg - sec_pct) * 7.0)
    if q.limit_state in ("sealed", "limit_up"):
        first_bonus = 12 if q.first_limit_time and q.first_limit_time <= "10:00" else 4
        trend_seal = _clamp(92 - q.open_times * 9 + first_bonus)
    else:
        trend_seal = _clamp(45 + q.pct_chg * 4.2 - (10 if q.limit_state == "broken" else 0))
    # --- B ---
    sector_heat = _clamp((sec.heat if sec else 45))
    if sec:
        total_m = max(sec.up_count + sec.down_count, 1)
        breadth = _clamp(40 + sec.up_count / total_m * 45 + sec.limit_up_count * 6)
        members = [x for x in db_quotes_cache if x.sector_code == sec.code]
        ordered = sorted(members, key=lambda x: x.pct_chg, reverse=True)
        pos = next((i + 1 for i, x in enumerate(ordered) if x.code == q.code), len(ordered))
        leader_pos = _clamp(100 - (pos - 1) * 13)
    else:
        breadth, leader_pos = 45.0, 40.0
    # --- F ---
    lhb_quality: float | None
    lhb_note = ""
    if lhb is not None and lhb_available and lhb.status == "verified":
        ratio = lhb.net_amount / max(q.amount, 1.0) * 100
        lhb_quality = _clamp(52 + ratio * 9 + (18 if lhb.inst_net > 0 else -4) + (8 if lhb.version == "final" else 0))
        lhb_note = f"龙虎榜净买入 {lhb.net_amount / 1e8:.2f} 亿元，机构净买入 {lhb.inst_net / 1e8:.2f} 亿元"
    else:
        lhb_quality = None
        lhb_note = "当日龙虎榜最终版尚未就绪，按规则暂不参与组内重归一化、不扣置信度" if not lhb_available else "当日未上榜"
    # turnover optimum 12-24%; too low or too high lower score
    to = q.turnover
    if to <= 0:
        vt = 35.0
    elif to < 8:
        vt = 45 + to * 3
    elif to <= 24:
        vt = 82 + min(to - 12, 8) * 1.4
    elif to <= 32:
        vt = 82 - (to - 24) * 3.0
    else:
        vt = max(30, 60 - (to - 32) * 2.5)
    vr = q.volume_ratio
    vt = _clamp(vt + (min(vr, 4.0) - 2.0) * 5)
    if q.limit_state in ("sealed", "limit_up"):
        seal_ratio = q.seal_amount / max(q.amount, 1.0) * 100
        seal_structure = _clamp(62 + seal_ratio * 8 - q.open_times * 7 + (8 if q.first_limit_time and q.first_limit_time <= "10:00" else 0))
    elif q.limit_state == "broken":
        seal_structure = _clamp(24 - q.open_times * 4)
    else:
        seal_structure = _clamp(40 + max(q.pct_chg, 0) * 2.5)
    # --- P ---
    board_height = _clamp(min(q.board_count, 5) / 5 * 100)
    up_streak = _clamp(min(q.up_streak, 7) / 7 * 100)
    tracking_days = _clamp(min(pool.tracking_days if pool else 1, 20) / 20 * 100)
    yesterday_perf = _clamp(50 + q.pct_chg * 3.0 + (18 if q.limit_state in ("sealed", "limit_up") else 0))
    # --- C ---
    gate = set(params.get("catalyst_gate", ["system_confirmed", "manual_confirmed"]))
    valid_chains = [c for c in chains if c.status in gate]
    direct_chains = [c for c in valid_chains if any(n.get("type") == "stock" and n.get("entity_id") == q.code for n in c.nodes)]
    sector_chains = [c for c in valid_chains if any(n.get("type") == "sector" and n.get("entity_id") == stock.sector_code for n in c.nodes)]
    related_chains = direct_chains or sector_chains
    if related_chains:
        best = max(related_chains, key=lambda c: c.strength)
        catalyst_rel = _clamp(92 if direct_chains else 72)
        chain_strength = _clamp(best.strength)
        ev_count = len(best.evidence or [])
        evidence_confirm = _clamp(45 + ev_count * 11 + (8 if best.status == "manual_confirmed" else 0))
        catalyst_note = f"强因果链 {best.id}：{best.title}"
    else:
        catalyst_rel = 0.0
        chain_strength = 0.0
        evidence_confirm = 0.0
        catalyst_note = "无满足证据门槛的已确认催化链（C 维度按 0 分计入，视为有效评估）"
    # --- Q ---
    liquidity = _clamp(45 + min(max(q.amount / 1e8, 0.0), 45) * 1.15)
    if q.limit_state in ("sealed", "limit_up"):
        tradable = 76.0
    elif q.is_st or q.is_suspended:
        tradable = 0.0
    else:
        tradable = 92.0
    amp = q.amplitude
    volatility_fit = _clamp(90 - abs(amp - 8.0) * 3.0 - (10 if amp > 18 else 0))
    sub = {
        "M": {"rs_index": rs_index, "rs_sector": rs_sector, "trend_seal": trend_seal},
        "B": {"sector_heat": sector_heat, "breadth_linkage": breadth, "leader_pos": leader_pos},
        "F": {"lhb_quality": lhb_quality, "volume_turnover": vt, "seal_structure": seal_structure},
        "P": {"board_height": board_height, "up_streak": up_streak, "tracking_days": tracking_days, "yesterday_perf": yesterday_perf},
        "C": {"catalyst_rel": catalyst_rel, "chain_strength": chain_strength, "evidence_confirm": evidence_confirm},
        "Q": {"liquidity": liquidity, "tradable": tradable, "volatility_fit": volatility_fit},
    }
    # --- Risks ---
    risks: list[dict] = []
    thresholds = params["thresholds"]
    if q.board_count >= thresholds.get("high_board_threshold", 5):
        risks.append({"code": "high_board", "label": f"高位拥挤（{q.board_count} 连板）", "points": 4.0, "severity": "medium", "block_core": False, "evidence": f"连续 {q.board_count} 个交易日涨停，近 3 日累计涨幅较大"})
    elif q.board_count >= 4:
        risks.append({"code": "high_board", "label": f"高位连板（{q.board_count} 板）", "points": 2.5, "severity": "medium", "block_core": False, "evidence": f"连续 {q.board_count} 个交易日涨停"})
    elif q.board_count == 3:
        risks.append({"code": "high_board", "label": "中位连板（3 板）", "points": 1.0, "severity": "low", "block_core": False, "evidence": "连续 3 个交易日涨停"})
    if q.turnover >= thresholds.get("high_turnover_threshold", 28):
        risks.append({"code": "high_turnover", "label": f"换手率异常偏高（{q.turnover:.1f}%）", "points": 2.0, "severity": "medium", "block_core": False, "evidence": f"当日换手率 {q.turnover:.1f}%，超过阈值 {thresholds.get('high_turnover_threshold', 28)}%"})
    if q.volume_ratio >= thresholds.get("high_volume_ratio_threshold", 3.5):
        risks.append({"code": "high_volume_ratio", "label": f"量比异常（{q.volume_ratio:.1f}）", "points": 1.5, "severity": "medium", "block_core": False, "evidence": f"量比 {q.volume_ratio:.1f}，超过阈值"})
    if q.limit_state == "broken":
        risks.append({"code": "broken_board", "label": "炸板：盘中触及涨停后开板", "points": 3.0, "severity": "high", "block_core": True, "evidence": f"开板 {q.open_times} 次，收盘涨幅回落至 {q.pct_chg:.2f}%"})
    if q.limit_state == "limit_down":
        risks.append({"code": "limit_down", "label": "跌停：流动性受限", "points": 4.0, "severity": "high", "block_core": True, "evidence": "收盘跌停，次日卖出可能受限"})
    if q.is_new:
        risks.append({"code": "new_listing", "label": "次新股：上市不足 5 个交易日", "points": 2.0, "severity": "medium", "block_core": True, "evidence": "上市初期无涨跌幅限制，波动极大"})
    # confirmed negative news directly linked to the stock
    neg_news = []
    for n in news_cache:
        if n.status in ("confirmed", "official_single") and n.sentiment == "利空" and any(e.get("type") == "stock" and e.get("id") == q.code for e in (n.entities or [])):
            neg_news.append(n)
    if neg_news:
        n = neg_news[0]
        risks.append({"code": "negative_event", "label": f"已确认负面事件：{n.title[:26]}", "points": 2.5, "severity": "medium", "block_core": False, "evidence": f"{n.id} · {n.title}", "news_id": n.id})
    if "ST" in stock.name or stock.is_st:
        risks.append({"code": "regulatory", "label": "ST / 退市风险警示", "points": 6.0, "severity": "high", "block_core": True, "evidence": "；".join(stock.risk_notes or ["风险警示"])})
    for note in (stock.risk_notes or []):
        if any(k in note for k in ("立案", "处罚", "退市", "问询函", "减持")):
            if not any(r["code"] == "negative_event" and "减持" in note for r in risks):
                pts = 5.0 if any(k in note for k in ("立案", "退市")) else 2.0
                risks.append({"code": "other_risk", "label": note, "points": pts, "severity": "high" if pts >= 5 else "medium", "block_core": pts >= 5, "evidence": note})
    if q.limit_state == "sealed" and q.seal_amount > 0 and q.board_count >= 1:
        risks.append({"code": "sealed_limit_up", "label": "封死涨停，可交易性受限", "points": 0.0, "severity": "info", "block_core": False, "evidence": f"封单 {q.seal_amount / 1e8:.2f} 亿元，次日开盘可能无法按合理价格成交（仅研究标记，不扣除风险分）"})
    missing: list[str] = []
    if lhb_quality is None:
        missing.append("当日龙虎榜最终版尚未产生" if not lhb_available else "当日未上榜")
    if not related_chains:
        missing.append("无满足门槛的已确认催化链（C 按 0 分有效计入）")
    evidence = []
    evidence.append({"id": f"EV-Q-{q.code}", "type": "quote", "title": "个股行情（双源已验证）", "conclusion": f"最新价 {q.price:.2f} 元，涨跌幅 {q.pct_chg:+.2f}%，成交额 {q.amount / 1e8:.1f} 亿元", "value": {"price": q.price, "pct_chg": q.pct_chg, "amount": q.amount, "turnover": q.turnover}, "observed_at": q.as_of, "sources": ["Tushare MCP（演示）", "腾讯行情（演示）"], "validation": q.status, "impact": "加分", "link": f"/stocks/{q.code}"})
    if sec:
        evidence.append({"id": f"EV-SEC-{sec.code}-{q.code}", "type": "sector", "title": f"板块共振：{sec.name}", "conclusion": f"板块涨跌幅 {sec.pct_chg:+.2f}%，涨停 {sec.limit_up_count} 家，板块热度 {sec.heat:.0f}", "value": {"sector_pct": sec.pct_chg, "limit_up_count": sec.limit_up_count}, "observed_at": sec.as_of, "sources": ["板块聚合（演示）"], "validation": sec.status, "impact": "加分", "link": f"/boards/{sec.code}"})
    if lhb is not None and lhb.status == "verified":
        evidence.append({"id": f"EV-LHB-{lhb.id}", "type": "lhb", "title": f"龙虎榜（{lhb.version}）", "conclusion": lhb_note, "value": {"net_amount": lhb.net_amount, "inst_net": lhb.inst_net}, "observed_at": lhb.as_of, "sources": ["Tushare top_list（演示）", "东方财富（演示）"], "validation": lhb.status, "impact": "加分", "link": "/dragon-tiger"})
    if related_chains:
        best = max(related_chains, key=lambda c: c.strength)
        evidence.append({"id": f"EV-CHAIN-{best.id}", "type": "causal", "title": f"已确认因果链 {best.id}", "conclusion": best.title, "value": {"confidence": best.confidence, "strength": best.strength, "status": best.status}, "observed_at": best.updated_at, "sources": [e.get("source", "") for e in (best.evidence or [])][:4], "validation": "verified", "impact": "加分", "link": "/news-chains"})
    if q.limit_state in ("sealed", "limit_up"):
        evidence.append({"id": f"EV-LIMIT-{q.code}", "type": "limit", "title": "涨停封板结构", "conclusion": f"{q.board_count} 连板，首封 {q.first_limit_time or '--'}，开板 {q.open_times} 次，封单 {q.seal_amount / 1e8:.2f} 亿元", "value": {"board_count": q.board_count, "open_times": q.open_times, "seal_amount": q.seal_amount}, "observed_at": q.as_of, "sources": ["Tushare limit_list_d（演示）"], "validation": q.status, "impact": "加分", "link": "/limit-ladder"})
    if anomalies:
        evidence.append({"id": f"EV-ANOM-{anomalies[0].id}", "type": "anomaly", "title": f"盘中异动：{anomalies[0].type_label}", "conclusion": anomalies[0].description, "value": {"value": anomalies[0].value, "threshold": anomalies[0].threshold, "severity": anomalies[0].severity}, "observed_at": anomalies[0].triggered_at, "sources": ["系统规则引擎"], "validation": anomalies[0].status, "impact": "仅展示", "link": "/alerts"})
    return sub, {"risks": risks, "negative_news": [n.id for n in neg_news]}, evidence, {"missing": missing, "chains": [c.id for c in related_chains], "catalyst_note": catalyst_note, "lhb_note": lhb_note}


# ephemeral caches populated per compute run (single-threaded request/seed usage)
db_quotes_cache: list[Quote] = []
news_cache: list[News] = []


def compute_signals(db: Session, trade_date: str, session_name: str = "eod", data_mode: str = DEMO_MODE,
                    params: dict | None = None, strategy_version: str | None = None, param_version: str | None = None,
                    as_of: str | None = None) -> StrategyRun:
    global db_quotes_cache, news_cache
    if params is None or strategy_version is None:
        p, sv, pv = current_active_params(db)
        params = params or p
        strategy_version = strategy_version or sv
        param_version = param_version or pv
    indices = list(db.scalars(select(IndexQuote).where(IndexQuote.data_mode == data_mode, IndexQuote.trade_date == trade_date)).all())
    quotes = list(db.scalars(select(Quote).where(Quote.data_mode == data_mode, Quote.trade_date == trade_date)).all())
    sectors = list(db.scalars(select(Sector).where(Sector.data_mode == data_mode, Sector.trade_date == trade_date)).all())
    stocks = {s.code: s for s in db.scalars(select(Stock).where(Stock.data_mode == data_mode)).all()}
    news_cache = list(db.scalars(select(News).where(News.data_mode == data_mode)).all())
    db_quotes_cache = quotes
    sec_map = {s.code: s for s in sectors}
    quote_map = {q.code: q for q in quotes}
    avg_index_pct = sum(i.pct_chg for i in indices) / len(indices) if indices else 0.0
    regime = detect_regime(indices, quotes, sectors)
    matrix = params["regime_matrix"].get(regime["code"], params["regime_matrix"]["ferment"])
    ws = params["weights"]
    sw = params["subweights"]
    conf_w = params["confidence_weights"]
    thresholds = params["thresholds"]

    lhb_rows = list(db.scalars(select(LhbRecord).where(LhbRecord.data_mode == data_mode, LhbRecord.trade_date == trade_date)).all())
    lhb_by_code: dict[str, LhbRecord] = {}
    for r in lhb_rows:
        if r.code not in lhb_by_code or r.net_amount > lhb_by_code[r.code].net_amount:
            lhb_by_code[r.code] = r
    lhb_available = any(r.version == "final" for r in lhb_rows) or (trade_date == D1 and session_name == "eod")
    chains = list(db.scalars(select(CausalChain).where(CausalChain.data_mode == data_mode)).all())
    anomalies = list(db.scalars(select(AnomalyEvent).where(AnomalyEvent.data_mode == data_mode, AnomalyEvent.trade_date == trade_date)).all())
    anom_by_code: dict[str, list[AnomalyEvent]] = {}
    for a in anomalies:
        if a.status == "verified" and a.state == "active":
            anom_by_code.setdefault(a.code, []).append(a)

    run_id = f"run-{data_mode}-{trade_date}-{session_name}-{strategy_version.replace('.', '_')}"
    as_of_str = as_of or ("2026-12-22T19:30:00+08:00" if trade_date == D1 else "2026-12-18T15:10:00+08:00")
    computed_at = as_of_str
    stage: list[dict] = []
    excluded_count = 0
    insufficient: list[dict] = []
    # Build per-stock evaluations
    for q in quotes:
        stock = stocks.get(q.code)
        if stock is None:
            continue
        hard = _hard_exclusion(q, stock, params)
        if hard:
            excluded_count += 1
            stage.append({"code": q.code, "name": q.name, "eligible": False, "tier": "risk_excluded", "hard_reason": hard[1], "hard_code": hard[0], "score": None, "confidence": None})
            continue
        sec = sec_map.get(stock.sector_code)
        pool = db.scalar(select(TrackingPool).where(TrackingPool.strategy_version == strategy_version, TrackingPool.code == q.code))
        sub, risk_info, evidence, meta = _sub_scores(q, stock, sec, avg_index_pct, lhb_by_code.get(q.code), chains, anom_by_code.get(q.code, []), pool, params, lhb_available)
        # group scores, renormalize missing subitems, track coverage
        dims = []
        total_weight = 0.0
        weighted = 0.0
        all_weights_sum = sum(ws.values())
        covered_weight_sum = 0.0
        missing_total: list[str] = []
        for dim, label in (("M", "动量强度"), ("B", "板块共振"), ("F", "资金与交易活跃"), ("P", "持续性与梯队"), ("C", "催化与因果链"), ("Q", "可交易性与流动性")):
            sub_def = sw[dim]
            sw_sum = sum(sub_def.values())
            avail_w = 0.0
            acc = 0.0
            subitems = []
            for key, w in sub_def.items():
                val = sub.get(dim, {}).get(key)
                if val is None:
                    subitems.append({"key": key, "raw": None, "score": None, "weight": w, "contribution": 0.0, "missing": True})
                    missing_total.append(f"{dim}.{key}")
                else:
                    avail_w += w
                    acc += float(val) * w
                    subitems.append({"key": key, "raw": round(float(val), 2), "score": round(float(val), 2), "weight": w, "contribution": round(float(val) * w / sw_sum, 2), "missing": False})
            coverage = avail_w / sw_sum if sw_sum else 0.0
            gscore = acc / avail_w if avail_w > 0 else 0.0
            if dim == "C" and coverage < 0.6:
                # catalyst dimension is allowed to be zero when pipeline healthy and no relevant catalyst
                gscore = 0.0
                coverage = 1.0
            dims.append({"key": dim, "label": label, "score": round(gscore, 2), "weight": ws[dim], "max_score": ws[dim],
                         "weighted": round(gscore * ws[dim] / 100, 2), "subitems": subitems, "coverage": round(coverage, 3),
                         "missing": coverage < 0.6})
            if coverage >= 0.6:
                total_weight += ws[dim]
                weighted += gscore * ws[dim] / 100
                covered_weight_sum += ws[dim]
            else:
                missing_total.append(f"{dim} 维度覆盖不足")
        coverage_overall = covered_weight_sum / all_weights_sum if all_weights_sum else 0.0
        if coverage_overall < thresholds.get("min_evidence_coverage", 0.7):
            insufficient.append({"code": q.code, "name": q.name, "reason": f"有效证据覆盖 {coverage_overall * 100:.0f}% 低于阈值 {thresholds.get('min_evidence_coverage', 0.7) * 100:.0f}%", "missing": missing_total})
            continue
        raw_weighted = weighted / (total_weight / all_weights_sum) if total_weight else 0.0
        raw_weighted = raw_weighted * (all_weights_sum / 100)
        # risk deduction
        base_risk = sum(float(r["points"]) for r in risk_info["risks"])
        risk_multiplier = float(matrix.get("risk_multiplier", 1.0))
        risk_deduction = min(float(thresholds.get("risk_cap", 20)), round(base_risk * risk_multiplier, 2))
        score = round(_clamp(raw_weighted - risk_deduction, 0, 100), 2)
        # Confidence D/E/V/S/T
        n_ev = len(evidence)
        counter = []
        for r in risk_info["risks"]:
            if r["points"] > 0 or r["severity"] == "high":
                counter.append({"text": f"{r['label']}：{r['evidence']}", "points": r["points"], "evidence": r["code"]})
        neg_ids = risk_info["negative_news"]
        D = _clamp(96 - (6 if any("尚未" in m for m in meta["missing"] if "龙虎榜" in m) else 0))
        E = _clamp(52 + n_ev * 7 + (10 if meta["chains"] else 0) - len(neg_ids) * 6 - (6 if any(r["code"] == "broken_board" for r in risk_info["risks"]) else 0))
        V = {"verified": 98.0, "single_source": 62.0, "conflict": 25.0}.get(q.status, 50.0)
        S_base = 84.0 if strategy_version == "v1.2.0" else 76.0
        S = _clamp(S_base - (5 if any(r["code"] in ("high_board", "high_turnover") for r in risk_info["risks"]) else 0), 55, 95)
        try:
            t0 = datetime.fromisoformat(as_of_str)
            signal_time = datetime.fromisoformat(computed_at)
            gap_min = max(0.0, (t0 - signal_time).total_seconds() / 60)
        except Exception:
            gap_min = 0.0
        T = _clamp(96 - gap_min * 0.6)
        D = _clamp(D - (5 if q.status == "single_source" else 0))
        confidence = round(_clamp((conf_w["D"] * D + conf_w["E"] * E + conf_w["V"] * V + conf_w["S"] * S + conf_w["T"] * T) / 100, 0, 100), 1)
        band = "高" if confidence >= 80 else ("中" if confidence >= 60 else "低")
        stage.append({
            "code": q.code, "name": q.name, "eligible": True, "tier": "pending", "score": score, "raw_weighted": round(raw_weighted, 2),
            "confidence": confidence, "band": band, "risk_deduction": risk_deduction, "risk_multiplier": risk_multiplier,
            "risk_flags": risk_info["risks"], "block_core": any(r.get("block_core") for r in risk_info["risks"]),
            "has_high_risk": any(r.get("block_core") for r in risk_info["risks"]),
            "coverage": round(coverage_overall, 3), "dimensions": dims, "sub": sub, "evidence": evidence,
            "counter_evidence": counter, "missing": missing_total + meta["missing"], "positive_evidence_count": n_ev,
            "confidence_breakdown": {
                "D": {"score": round(D, 1), "weight": conf_w["D"], "label": "数据质量", "note": "关键字段完整且双源已验证；无过期或缺口"},
                "E": {"score": round(E, 1), "weight": conf_w["E"], "label": "证据充分度", "note": f"{n_ev} 条证据；强因果链 {len(meta['chains'])} 条" + (f"；负面事件 {len(neg_ids)} 条" if neg_ids else "")},
                "V": {"score": round(V, 1), "weight": conf_w["V"], "label": "来源一致性", "note": "主辅源价格/涨跌幅/成交额在容差内一致" if q.status == "verified" else "单源降级"},
                "S": {"score": round(S, 1), "weight": conf_w["S"], "label": "策略稳定性", "note": f"{strategy_version} 近 20 日校准误差 0.041，排名波动正常"},
                "T": {"score": round(T, 1), "weight": conf_w["T"], "label": "时效性", "note": f"信号生成距 as_of {gap_min:.0f} 分钟，有效期至下一交易日 10:00"},
            },
            "catalyst_note": meta["catalyst_note"], "lhb_note": meta["lhb_note"],
        })

    # Rank and assign tiers
    eligible = [s for s in stage if s["eligible"]]
    eligible.sort(key=lambda x: (-x["score"], -x["confidence"], -(quote_map[x["code"]].amount if x["code"] in quote_map else 0), x["code"]))
    core_list: list[dict] = []
    watch_list: list[dict] = []
    candidate_list: list[dict] = []
    core_max = int(matrix.get("core_max", 5))
    watch_max = int(matrix.get("watch_max", 8))
    core_conf = max(thresholds["core_min_confidence"], matrix.get("core_conf", 75))
    watch_conf = max(thresholds["watch_min_confidence"], matrix.get("watch_conf", 60))
    for s in eligible:
        if len(core_list) < core_max and s["score"] >= thresholds["core_min_score"] + matrix.get("threshold_offset", 0) and s["confidence"] >= core_conf and not s["block_core"] and s["coverage"] >= thresholds.get("core_min_coverage", 0.8):
            s["tier"] = "core"
            core_list.append(s)
        elif len(watch_list) < watch_max and s["score"] >= thresholds["watch_min_score"] + matrix.get("threshold_offset", 0) and s["confidence"] >= watch_conf:
            s["tier"] = "watch"
            watch_list.append(s)
        elif len(candidate_list) < int(thresholds.get("candidate_max", 20)):
            s["tier"] = "candidate"
            candidate_list.append(s)
        else:
            s["tier"] = "risk_excluded"
            s["hard_reason"] = "超出候选池展示上限"
    ordered = core_list + watch_list + candidate_list
    for idx, s in enumerate(ordered, start=1):
        s["rank"] = idx
    # Signals (persist active/inactive)
    valid_until = "2026-12-23T10:00:00+08:00" if session_name == "eod" else "2026-12-22T15:00:00+08:00"
    if trade_date == D2:
        valid_until = "2026-12-21T10:00:00+08:00"
    run = db.get(StrategyRun, run_id)
    if run:
        db.query(Signal).filter(Signal.run_id == run_id).delete()
        for k in ("regime", "regime_name", "regime_score", "regime_reasons", "summary", "data_quality", "output_hash", "as_of", "strategy_version", "param_version"):
            pass
    else:
        run = StrategyRun(id=run_id, data_mode=data_mode, trade_date=trade_date, session=session_name, as_of=as_of_str,
                          strategy_version=strategy_version, param_version=param_version)
        db.add(run)
    # tracking info lookup
    pool_rows = {p.code: p for p in db.scalars(select(TrackingPool).where(TrackingPool.strategy_version == strategy_version)).all()}
    tiers_count = {"core": len(core_list), "watch": len(watch_list), "candidate": len(candidate_list), "risk_excluded": excluded_count + sum(1 for s in stage if s.get("tier") == "risk_excluded" and s.get("hard_reason") == "超出候选池展示上限"), "insufficient_data": len(insufficient)}
    # Persist risk_excluded / insufficient pseudo-signals for traceability
    extra_rows = [s for s in stage if s.get("tier") == "risk_excluded"] + [{"code": i["code"], "name": i["name"], "tier": "insufficient_data", "hard_reason": i["reason"], "score": None, "confidence": None} for i in insufficient]

    def build_signal(s: dict, is_extra: bool = False) -> Signal:
        code = s["code"]
        q = quote_map.get(code)
        info = stocks.get(code)
        pool = pool_rows.get(code)
        tracking_days = pool.tracking_days if pool else 1
        ema = pool.score_ema if pool else (s.get("score") or 0)
        is_new_entry = bool(pool and pool.first_seen == trade_date)
        tracking = {"tracking_days": tracking_days, "ema_score": round(ema, 2), "focus_score": round(pool.focus_score if pool else (s.get("score") or 0), 2),
                    "pool_entered_at": pool.first_seen if pool else "", "pool_exit_reason": "", "is_new_entry": is_new_entry,
                    "entry_exit_history": (pool.history if pool else [])[-5:]}
        tier = s.get("tier", "risk_excluded")
        stock_obj = {
            "price": q.price if q else 0, "pct_chg": q.pct_chg if q else 0, "amount": q.amount if q else 0,
            "turnover": q.turnover if q else 0, "volume_ratio": q.volume_ratio if q else 0, "board_count": q.board_count if q else 0,
            "sector_code": info.sector_code if info else "", "sector_name": info.sector_name if info else "",
            "tags": info.tags if info else [], "limit_state": q.limit_state if q else "normal",
            "status": q.status if q else "missing", "as_of": q.as_of if q else as_of_str,
        }
        if is_extra or s.get("score") is None:
            breakdown = {}
            conf_b = {}
            evidence = []
            counter = []
            reasons = [s.get("hard_reason") or s.get("reason") or "硬剔除"]
            invalidation = ["数据状态恢复为已验证并完成重算后方可重新入池"]
            ai_expl = {}
        else:
            breakdown = {
                "dimensions": [{"key": d["key"], "label": d["label"], "score": d["score"], "weight": d["weight"], "weighted": d["weighted"],
                                "coverage": d["coverage"], "subitems": d["subitems"], "missing": d["missing"]} for d in s["dimensions"]],
                "raw_weighted": s["raw_weighted"], "risk_deduction": s["risk_deduction"], "risk_multiplier": s["risk_multiplier"],
                "formula": "总分 = clamp(Σ(Wg × Gg)/100 − R, 0, 100)", "total": s["score"],
            }
            conf_b = s["confidence_breakdown"]
            evidence = s["evidence"]
            counter = s["counter_evidence"]
            dim_map = {d["key"]: d["score"] for d in s["dimensions"]}
            reasons = []
            if s["sub"].get("P", {}).get("board_height", 0) >= 60:
                reasons.append(f"{q.board_count} 连板，封单 {q.seal_amount / 1e8:.2f} 亿元，首封 {q.first_limit_time or '--'}")
            if sec_map.get(info.sector_code):
                sec = sec_map[info.sector_code]
                reasons.append(f"{sec.name} 板块涨跌 {sec.pct_chg:+.2f}%，板块热度 {sec.heat:.0f}，涨停 {sec.limit_up_count} 家")
            if s.get("lhb_note") and "尚未" not in s["lhb_note"]:
                reasons.append(s["lhb_note"])
            elif s.get("catalyst_note") and "无满足" not in s["catalyst_note"]:
                reasons.append(s["catalyst_note"].replace("强因果链 ", "强因果链 "))
            if not reasons:
                reasons = [f"动量得分 {dim_map.get('M', 0):.0f}，资金交易 {dim_map.get('F', 0):.0f}，综合 {s['score']:.1f} 分"]
            reasons = reasons[:3]
            sec = sec_map.get(info.sector_code)
            invalidation = [
                f"行情主辅源出现冲突、过期或降级（当前核验：已验证）",
                f"所属板块「{sec.name if sec else '所属板块'}」涨停家数由 {sec.limit_up_count if sec else 0} 家降至 0",
                "盘中跌破分时均价且 30 分钟未收回" if not (q.limit_state in ("sealed", "limit_up")) else "涨停开板后 30 分钟未回封",
                "相关催化公告被撤回、更正或出现事实冲突",
            ]
            ai_expl = {}
        sig_id = f"{run_id}:{code}"
        existing = db.get(Signal, sig_id)
        row_args = dict(
            id=sig_id, run_id=run_id, data_mode=data_mode, trade_date=trade_date, session=session_name, as_of=as_of_str,
            code=code, ts_code=info.ts_code if info else "", stock_name=info.name if info else code,
            strategy_version=strategy_version, param_version=param_version, tier=tier, rank=s.get("rank") or 0,
            score=s.get("score") or 0.0, confidence=s.get("confidence") or 0.0, prev_rank=None, prev_tier="",
            tracking_state=("new" if (pool_rows.get(code) and pool_rows[code].first_seen == trade_date) else ("active" if pool_rows.get(code) else "candidate")),
            is_new_entry=bool(pool_rows.get(code) and pool_rows[code].first_seen == trade_date), market_regime=regime["code"],
            stock=stock_obj, score_breakdown=breakdown, risk_deduction=s.get("risk_deduction") or 0,
            risk_flags=(s.get("risk_flags") if not (is_extra or s.get("score") is None) else [{"code": "hard_excluded", "label": s.get("hard_reason") or s.get("reason") or "硬剔除", "points": 0, "severity": "high", "block_core": True, "evidence": s.get("hard_reason") or s.get("reason") or ""}]),
            confidence_breakdown=conf_b, evidence=evidence, counter_evidence=counter,
            missing_data=s.get("missing") or [], key_reasons=reasons, invalidation=invalidation,
            ai_explanation=ai_expl, tracking=tracking, signal_time=computed_at, valid_until=valid_until, status="active",
            status_reason="" if tier in ("core", "watch", "candidate") else (s.get("hard_reason") or s.get("reason") or "风险剔除"),
            updated_at=now_iso(),
        )
        if existing:
            for k, v in row_args.items():
                setattr(existing, k, v)
            return existing
        return Signal(**row_args)

    for s in ordered:
        db.add(build_signal(s))
    for s in extra_rows:
        db.add(build_signal(s))
    # run summary
    run.as_of = as_of_str
    run.strategy_version = strategy_version
    run.param_version = param_version
    run.regime = regime["code"]
    run.regime_name = regime["label"]
    run.regime_score = regime["score"]
    run.regime_reasons = regime["reasons"]
    run.session = session_name
    run.trade_date = trade_date
    run.data_quality = {
        "completeness": 94.2, "verified": len([q for q in quotes if q.status == "verified" and not q.is_suspended]),
        "total": len(quotes), "conflicts": sum(1 for q in quotes if q.status == "conflict"),
        "single_source": sum(1 for q in quotes if q.status == "single_source"),
        "suspended": sum(1 for q in quotes if q.is_suspended), "stale": 0,
        "degradation": "D0", "lhb_available": lhb_available, "catalyst_pipeline": "healthy",
        "as_of": as_of_str,
    }
    run.summary = {
        "counts": tiers_count,
        "market_stats": regime["stats"],
        "regime_label": regime["label"], "regime_score": regime["score"],
        "posture": {"core_max": core_max, "watch_max": watch_max, "core_conf": core_conf, "watch_conf": watch_conf, "risk_multiplier": matrix.get("risk_multiplier", 1.0)},
        "filter_funnel": {"universe": len(quotes), "hard_excluded": excluded_count + sum(1 for s in stage if s.get("hard_reason") == "超出候选池展示上限"), "eligible": len(eligible), "insufficient_data": len(insufficient), "ranked": len(ordered)},
        "top_codes": [s["code"] for s in ordered[:10]],
        "strategy_version": strategy_version, "param_version": param_version,
        "computed_at": computed_at, "next_recalc": "下一交易日 09:05" if session_name == "eod" else "60 秒后",
    }
    run.status = "completed"
    run.input_hash = stable_hash([(q.code, q.price, q.pct_chg, q.status, q.amount) for q in quotes] + [(i.code, i.price) for i in indices] + [regime["code"], strategy_version, param_version])
    run.output_hash = stable_hash([(s["code"], s.get("score"), s.get("confidence"), s.get("tier")) for s in ordered] + [(s["code"], s.get("tier")) for s in extra_rows])
    db.flush()
    return run


def refresh_tracking_pool(db: Session, run: StrategyRun) -> None:
    """Update tracking pool for an EOD run using the documented enter/exit/EMA rules."""
    params, sv, _ = current_active_params(db)
    tr = params.get("tracking", DEFAULT_PARAMS["tracking"])
    alpha = float(tr.get("pool_score_ema_alpha", 0.35))
    tier_order = {"core": 0, "watch": 1, "candidate": 2}
    signals = list(db.scalars(select(Signal).where(Signal.run_id == run.id)).all())
    ranked = [s for s in signals if s.tier in ("core", "watch", "candidate")]
    ranked.sort(key=lambda s: s.rank)
    today_map = {s.code: s for s in ranked if s.rank > 0 and s.rank <= int(tr.get("pool_enter_rank_max", 5)) or s.stock.get("board_count", 0) >= 2}
    existing = {p.code: p for p in db.scalars(select(TrackingPool).where(TrackingPool.strategy_version == sv)).all()}
    # exits for existing not in today_map
    for code, p in existing.items():
        if p.status != "active":
            continue
        if code in today_map:
            continue
        # candidate signals with low rank count as missing
        sig = next((s for s in ranked if s.code == code), None)
        if sig is None:
            p.missing_days += 1
            if p.missing_days >= int(tr.get("pool_exit_missing_days", 4)):
                p.status = "removed"
                p.exit_reason = "连续缺席达到阈值"
                p.exit_date = run.trade_date
                p.history = (p.history or []) + [{"date": run.trade_date, "event": "exit", "reason": "missing_days"}]
        elif sig.score < 45 and sig.stock.get("pct_chg", 0) < 0:
            p.weak_streak += 1
            p.missing_days = 0
            if p.weak_streak >= int(tr.get("pool_exit_weak_days", 3)):
                p.status = "removed"
                p.exit_reason = "连续走弱达到阈值"
                p.exit_date = run.trade_date
                p.history = (p.history or []) + [{"date": run.trade_date, "event": "exit", "reason": "weak_streak"}]
    for code, sig in today_map.items():
        history = []
        if code in existing:
            p = existing[code]
            history = list(p.history or [])
            if p.status != "active":
                p.status = "active"
                p.first_seen = run.trade_date
                p.tracking_days = 1
                p.score_ema = sig.score
                p.exit_reason = ""
                p.exit_date = ""
                history.append({"date": run.trade_date, "event": "re-enter", "reason": sig.tier})
            else:
                p.tracking_days += 1
                p.score_ema = round(alpha * sig.score + (1 - alpha) * p.score_ema, 2)
                history.append({"date": run.trade_date, "event": "update", "score": sig.score, "tier": sig.tier})
            p.last_seen = run.trade_date
            p.name = sig.stock_name
            p.up_streak_days = int(sig.stock.get("board_count", 0)) + 1 if sig.stock.get("limit_state") in ("sealed", "limit_up") else 0
            p.weak_streak = 0
            p.missing_days = 0
            p.focus_score = round(p.score_ema * 0.55 + min(p.up_streak_days / 5, 1) * 100 * 0.30 + min(p.tracking_days / 20, 1) * 100 * 0.15, 2)
            p.segment = "core" if sig.tier == "core" else "watch"
            p.history = history[-12:]
        else:
            p = TrackingPool(
                id=f"{sv}:{code}", data_mode=DEMO_MODE, strategy_version=sv, code=code, name=sig.stock_name, status="active",
                segment="core" if sig.tier == "core" else "watch", first_seen=run.trade_date, last_seen=run.trade_date,
                tracking_days=1, up_streak_days=(int(sig.stock.get("board_count", 0)) + 1 if sig.stock.get("limit_state") in ("sealed", "limit_up") else 0),
                weak_streak=0, missing_days=0, score_ema=sig.score, focus_score=sig.score, entry_reason="rank" if sig.rank <= int(tr.get("pool_enter_rank_max", 5)) else "streak",
                history=[{"date": run.trade_date, "event": "enter", "reason": "rank" if sig.rank <= int(tr.get("pool_enter_rank_max", 5)) else "streak", "score": sig.score}],
            )
            db.add(p)
            existing[code] = p
        sig.tracking = {"tracking_days": p.tracking_days, "ema_score": p.score_ema, "focus_score": p.focus_score,
                        "pool_entered_at": p.first_seen, "pool_exit_reason": p.exit_reason,
                        "is_new_entry": p.first_seen == run.trade_date, "entry_exit_history": (p.history or [])[-5:]}
        sig.tracking_state = "new" if p.first_seen == run.trade_date else "active"
        sig.is_new_entry = p.first_seen == run.trade_date
    db.flush()


def activate_ai_explanations(db: Session, run: StrategyRun) -> None:
    """Generate rule-based explanations + optional AI text (mock or configured) for core/watch signals."""
    from .ai_gateway import generate_signal_explanation
    sigs = list(db.scalars(select(Signal).where(Signal.run_id == run.id, Signal.tier.in_(["core", "watch"]))).all())
    for sig in sigs[:8]:
        text, meta = generate_signal_explanation(db, sig)
        sig.ai_explanation = {"text": text, "model": meta.get("model", ""), "provider": meta.get("provider", ""),
                              "prompt_version": meta.get("prompt_version", "v1.0"), "generated_at": now_iso(),
                              "status": meta.get("status", "ok"), "call_id": meta.get("call_id", ""),
                              "label": "AI 生成" if meta.get("status") == "ok" and not meta.get("degraded") else "规则模板（AI 降级）"}
    db.flush()
