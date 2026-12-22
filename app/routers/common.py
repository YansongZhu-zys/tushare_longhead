from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..bus import bus
from ..config import now_bj, now_iso, today_str
from ..db import get_data_mode, get_setting, get_db
from ..demo_market import D1, D2, DEMO_MODE, INDEX_DEFS, SECTOR_DEFS, SECTOR_MEMBERS, SECTOR_EXTRA_D1, STOCK_DEFS
from ..models import Alert, AnomalyEvent, EvolutionExperiment, IndexQuote, MCPServer, Quote, Sector, Signal, StrategyRun, StrategyVersion, User, Watchlist
from ..security import get_current_user

TZ = ZoneInfo("Asia/Shanghai")


def ctx(db: Session, date: str | None = None, mode: str | None = None) -> dict:
    m = mode or get_data_mode(db)
    if m == "demo":
        td = date if date in (D1, D2) else D1
        return {"mode": "demo", "trade_date": td, "dates": [D1, D2], "second_date": D2, "is_live": False}
    stats = get_setting(db, "live_stats", {}) or {}
    td = date or stats.get("trade_date") or today_str()
    return {"mode": "live", "trade_date": td, "dates": [td], "second_date": "", "is_live": True, "live_stats": stats}


def require_mode_data(db: Session, c: dict) -> None:
    if c["mode"] == "live" and c["trade_date"] not in ((get_setting(db, "live_stats", {}) or {}).get("trade_date"),):
        raise HTTPException(status_code=404, detail={"code": "NO_LIVE_DATA", "message": "真实模式尚无该交易日数据，请先同步真实数据或切回演示模式"})


def get_latest_run(db: Session, mode: str, trade_date: str | None = None, session: str | None = "eod") -> StrategyRun | None:
    q = select(StrategyRun).where(StrategyRun.data_mode == mode)
    if trade_date:
        q = q.where(StrategyRun.trade_date == trade_date)
    if session:
        q = q.where(StrategyRun.session == session)
    q = q.order_by(StrategyRun.trade_date.desc(), StrategyRun.created_at.desc())
    row = db.scalar(q)
    if row is None and session:
        q2 = select(StrategyRun).where(StrategyRun.data_mode == mode)
        if trade_date:
            q2 = q2.where(StrategyRun.trade_date == trade_date)
        row = db.scalar(q2.order_by(StrategyRun.trade_date.desc(), StrategyRun.created_at.desc()))
    return row


def active_version(db: Session) -> StrategyVersion | None:
    return db.scalar(select(StrategyVersion).where(StrategyVersion.state == "active"))


def index_dict(i: IndexQuote) -> dict:
    return {
        "id": i.id, "code": i.code, "name": i.name, "trade_date": i.trade_date, "price": i.price, "prev_close": i.prev_close,
        "open": i.open, "high": i.high, "low": i.low, "change": i.change, "pct_chg": i.pct_chg, "volume": i.volume,
        "amount": i.amount, "amplitude": i.amplitude, "status": i.status, "source_a": i.source_a, "source_b": i.source_b,
        "spark": i.spark, "as_of": i.as_of, "session": i.session, "updated_at": i.updated_at,
    }


def sector_dict(s: Sector) -> dict:
    return {
        "id": s.id, "code": s.code, "name": s.name, "type": s.type, "trade_date": s.trade_date, "pct_chg": s.pct_chg,
        "amount": s.amount, "turnover": s.turnover, "up_count": s.up_count, "down_count": s.down_count,
        "limit_up_count": s.limit_up_count, "member_count": s.member_count, "leader_code": s.leader_code,
        "leader_name": s.leader_name, "leader_pct": s.leader_pct, "status": s.status, "heat": s.heat, "spark": s.spark,
        "flow_net": s.flow_net, "note": s.note, "as_of": s.as_of, "updated_at": s.updated_at,
    }


def quote_dict(q: Quote) -> dict:
    code = q.code
    return {
        "code": q.code, "ts_code": q.ts_code, "name": q.name, "trade_date": q.trade_date, "sector_code": q.sector_code,
        "sector_name": q.sector_name, "price": q.price, "prev_close": q.prev_close, "open": q.open, "high": q.high, "low": q.low,
        "change": q.change, "pct_chg": q.pct_chg, "volume": q.volume, "amount": q.amount, "turnover": q.turnover,
        "volume_ratio": q.volume_ratio, "amplitude": q.amplitude, "speed": q.speed, "limit_up": q.limit_up,
        "limit_down": q.limit_down, "limit_state": q.limit_state, "board_count": q.board_count,
        "first_limit_time": q.first_limit_time, "last_limit_time": q.last_limit_time, "open_times": q.open_times,
        "seal_amount": q.seal_amount, "status": q.status, "source_a": q.source_a, "source_b": q.source_b, "as_of": q.as_of,
        "is_suspended": q.is_suspended, "is_st": q.is_st, "is_new": q.is_new, "up_streak": q.up_streak, "bid1": q.bid1,
        "ask1": q.ask1, "note": q.note, "updated_at": q.updated_at,
    }


def stock_dict(s) -> dict:
    return {
        "code": s.code, "ts_code": s.ts_code, "name": s.name, "pinyin": s.pinyin, "exchange": s.exchange, "board": s.board,
        "industry": s.industry, "sector_code": s.sector_code, "sector_name": s.sector_name, "tags": s.tags or [],
        "list_date": s.list_date, "total_mv": s.total_mv, "float_mv": s.float_mv, "is_st": s.is_st, "status": s.status,
        "risk_notes": s.risk_notes or [], "description": s.description, "data_mode": s.data_mode,
    }


def signal_dict(s: Signal) -> dict:
    return {
        "id": s.id, "run_id": s.run_id, "code": s.code, "ts_code": s.ts_code, "stock_name": s.stock_name, "tier": s.tier,
        "rank": s.rank, "score": s.score, "confidence": s.confidence, "prev_rank": s.prev_rank, "prev_tier": s.prev_tier,
        "tracking_state": s.tracking_state, "is_new_entry": s.is_new_entry, "market_regime": s.market_regime, "stock": s.stock or {},
        "score_breakdown": s.score_breakdown or {}, "risk_deduction": s.risk_deduction, "risk_flags": s.risk_flags or [],
        "confidence_breakdown": s.confidence_breakdown or {}, "evidence": s.evidence or [], "counter_evidence": s.counter_evidence or [],
        "missing_data": s.missing_data or [], "key_reasons": s.key_reasons or [], "invalidation": s.invalidation or [],
        "ai_explanation": s.ai_explanation or {}, "tracking": s.tracking or {}, "signal_time": s.signal_time,
        "valid_until": s.valid_until, "status": s.status, "status_reason": s.status_reason, "trade_date": s.trade_date,
        "session": s.session, "as_of": s.as_of, "strategy_version": s.strategy_version, "param_version": s.param_version,
        "updated_at": s.updated_at, "data_mode": s.data_mode,
    }


def run_dict(run: StrategyRun | None) -> dict | None:
    if run is None:
        return None
    return {
        "id": run.id, "data_mode": run.data_mode, "trade_date": run.trade_date, "session": run.session, "as_of": run.as_of,
        "strategy_version": run.strategy_version, "param_version": run.param_version, "regime": run.regime, "regime_name": run.regime_name,
        "regime_score": run.regime_score, "regime_reasons": run.regime_reasons or [], "summary": run.summary or {},
        "data_quality": run.data_quality or {}, "input_hash": run.input_hash, "output_hash": run.output_hash,
        "status": run.status, "created_at": run.created_at,
    }


def live_phase(stats: dict) -> dict:
    limit_up = int(stats.get("limit_up", 0)); limit_down = int(stats.get("limit_down", 0)); broken = int(stats.get("broken", 0))
    max_board = int(stats.get("max_board", 0)); avg = float(stats.get("avg_index_pct", 0.0))
    broken_rate = float(stats.get("broken_rate", 0.0))
    if avg <= -0.8 or (broken_rate >= 28 and limit_up < 20):
        code, label = "retreat", "退潮"
    elif avg > 0.4 and limit_up >= 20:
        code, label = "ferment", "扩散"
    elif avg > 0.1:
        code, label = "repair", "修复"
    elif avg < -0.2:
        code, label = "freeze" if limit_up < 10 else "retreat", "冰点" if limit_up < 10 else "退潮"
    else:
        code, label = "repair", "修复"
    up = int(stats.get("sector_up", 0)); down = int(stats.get("sector_down", 0))
    score = round(max(0.0, min(100.0, 50 + avg * 8 + (limit_up - 7) * 1.2 - broken_rate * 0.25 + (max_board - 3) * 2)), 1)
    reasons = [f"主要指数平均涨跌幅 {avg:+.2f}%", f"全市场涨停 {limit_up} 家 / 跌停 {limit_down} 家 / 炸板 {broken} 家", f"最高 {max_board} 板，炸板率 {broken_rate:.1f}%"]
    return {"code": code, "label": label, "name": label, "score": score, "reasons": reasons,
            "stats": {"up": up, "down": down, "flat": 0, "limit_up": limit_up, "limit_down": limit_down, "broken": broken,
                      "broken_rate": broken_rate, "max_board": max_board, "up_ratio": round(up / max(up + down, 1), 4),
                      "avg_index_pct": avg, "total_amount": None}}


def get_public_mcp_status(db: Session) -> dict:
    row = db.get(MCPServer, "tushareMcp")
    if row is None:
        return {"status": "untested", "connected": False, "tool_count": 0}
    return {"status": row.status, "connected": row.status == "connected", "tool_count": row.tool_count, "last_call_at": row.last_call_at,
            "last_test_at": row.last_test_at, "transport": row.transport, "preferred": True}


def system_meta(db: Session, user: User | None = None) -> dict:
    mode = get_data_mode(db)
    if mode == "demo":
        c = ctx(db)
        trade_date, second_date = c["trade_date"], c["second_date"]
        as_of = f"2026-12-22T{get_setting(db, 'demo_clock', '14:56:30')}+08:00"
        session = "收盘最终 · 演示"
    else:
        stats = get_setting(db, "live_stats", {}) or {}
        trade_date = stats.get("trade_date") or today_str()
        second_date = ""
        last_sync = get_setting(db, "live_last_sync", {}) or {}
        as_of = last_sync.get("at") or now_iso()
        session = "真实行情 · 已同步"
    scenario = str(get_setting(db, "demo_scenario", "D0") or "D0")
    scenario_meta = {
        "D0": {"code": "D0", "label": "正常", "banner": "", "degradation": "D0"},
        "D1": {"code": "D1", "label": "演练：主源降级", "banner": "演练场景 D1：Tushare MCP 主源降级，辅助公开源继续，榜单标注为部分验证；不阻塞既有快照。", "degradation": "D1"},
        "D2": {"code": "D2", "label": "演练：双源中断", "banner": "演练场景 D2：双源中断，自动暂停演示增量推送，继续展示最后有效数据。", "degradation": "D2"},
        "D3": {"code": "D3", "label": "演练：口径冲突", "banner": "演练场景 D3：强调冲突隔离与修订留痕；冲突标的不会进入排名。", "degradation": "D3"},
    }.get(scenario, {"code": "D0", "label": "正常", "banner": "", "degradation": "D0"})
    return {
        "site_name": get_setting(db, "site_name", "乘极 · A 股实时研判 Agent"),
        "version": "1.0.0-mvp", "data_mode": mode, "trade_date": trade_date, "second_date": second_date, "as_of": as_of,
        "session": session, "scenario": scenario_meta, "demo_seed": get_setting(db, "demo_seed", 20261222),
        "demo_tick": int(get_setting(db, "demo_tick", 0) or 0), "risk_disclaimer": get_setting(db, "risk_disclaimer", ""),
        "mcp": get_public_mcp_status(db), "sse_clients": bus.connection_count, "last_market_event_at": bus.last_market_event_at,
        "server_time": now_iso(), "single_admin_mode": bool(get_setting(db, "single_admin_mode", False)),
        "allow_external_ai_in_demo": bool(get_setting(db, "allow_external_ai_in_demo", False)),
        "user": {"username": user.username, "display_name": user.display_name, "role": user.role} if user else None,
        "active_alerts": (db.query(Alert).filter(Alert.status == "active").count() if mode == "demo" else 0)
        + (db.query(AnomalyEvent).filter(AnomalyEvent.data_mode == mode, AnomalyEvent.trade_date == trade_date, AnomalyEvent.handle_status == "pending", AnomalyEvent.state == "active").count()),
        "pending_approvals": db.query(EvolutionExperiment).filter(EvolutionExperiment.status == "pending_approval").count() if mode == "demo" else 0,
        "watch_codes": [w.code for w in db.scalars(select(Watchlist).where(Watchlist.user_id == user.id)).all()] if user else [],
    }


def get_demo_members(sector_code: str) -> list[str]:
    return SECTOR_MEMBERS.get(sector_code, [])


def live_sector_members(db: Session, sector_code: str) -> list[dict]:
    data = get_setting(db, "live_sector_members", {}) or {}
    return data.get(sector_code, [])


def get_quotes_for_members(db: Session, c: dict, codes: list[str]) -> list[Quote]:
    return list(db.scalars(select(Quote).where(Quote.data_mode == c["mode"], Quote.trade_date == c["trade_date"], Quote.code.in_(codes))).all()) if codes else []
