from __future__ import annotations

import csv
import io
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..bus import bus
from ..config import now_iso
from ..db import add_audit, get_data_mode, get_db, get_setting, stable_hash
from ..models import (
    Backtest, DailyBar, EvolutionExperiment, Signal, Snapshot, StrategyRun, StrategyVersion, TrackingPool, User,
)
from ..security import get_current_user, require_permission
from ..services.ai_gateway import generate_signal_explanation, run_task
from ..services.backtest import backtest_to_dict, run_backtest
from ..services.evolution import (
    activate_version, create_experiment, param_diff, review_experiment, rollback_version, submit_experiment,
)
from ..services.strategy import (
    DEFAULT_PARAMS, activate_ai_explanations, compute_signals, current_active_params, refresh_tracking_pool,
)
from ..services.verification import FIELD_RULES
from .common import active_version, ctx, get_latest_run, run_dict, signal_dict

router = APIRouter()

TIER_LABELS = {"core": "核心", "watch": "观察", "candidate": "候选", "risk_excluded": "风险剔除", "insufficient_data": "数据不足"}
VERSION_STATE_LABELS = {
    "draft": "草稿", "candidate": "候选", "pending_approval": "待审批", "approved": "已批准", "active": "生效中",
    "archived": "已归档", "rejected": "已驳回", "rolled_back": "已回滚", "shadow": "影子运行",
}
EXP_STATUS_LABELS = {
    "candidate": "候选", "gate_passed": "门禁通过", "gate_failed": "门禁未通过", "pending_approval": "待审批",
    "approved": "已批准", "rejected": "已驳回", "active": "已上线", "shadow": "影子运行",
}


def _version_dict(v: StrategyVersion | None) -> dict | None:
    if v is None:
        return None
    gates = v.gates or {}
    items = gates.get("items") or []
    return {
        "version": v.version, "strategy_id": v.strategy_id, "name": v.name, "state": v.state,
        "state_label": VERSION_STATE_LABELS.get(v.state, v.state), "parent_version": v.parent_version,
        "horizon": v.horizon, "resolved_params": v.resolved_params or {}, "params_hash": v.params_hash,
        "change_summary": v.change_summary, "notes": v.notes, "created_by": v.created_by, "created_at": v.created_at,
        "approved_by": v.approved_by, "approved_at": v.approved_at, "effective_from": v.effective_from,
        "effective_to": v.effective_to, "metrics": v.metrics or {}, "shadow": v.shadow or {},
        "gates": {"passed": gates.get("passed"), "total": len(items), "passed_count": sum(1 for g in items if g.get("passed")),
                  "failed": [g for g in items if not g.get("passed")], "items": items, "constraints": gates.get("constraints") or {}},
        "rollback_reason": v.rollback_reason, "rolled_back_from": v.rolled_back_from, "self_approved": v.self_approved,
        "can_activate": v.state == "approved", "can_rollback": bool(v.resolved_params) and v.state != "active" and v.state != "pending_approval",
    }


def _exp_dict(e: EvolutionExperiment, detail: bool = False) -> dict:
    gates = e.gates or {}
    items = gates.get("items") or []
    base = {
        "id": e.id, "name": e.name, "base_version": e.base_version, "candidate_version": e.candidate_version,
        "method": e.method, "sample_window": e.sample_window, "total_days": e.total_days, "sample_count": e.sample_count,
        "split": e.split or {}, "status": e.status, "status_label": EXP_STATUS_LABELS.get(e.status, e.status),
        "gates_passed": gates.get("passed"), "gates_total": len(items), "gates_passed_count": sum(1 for g in items if g.get("passed")),
        "failed_gates": [{"key": g.get("key"), "label": g.get("label"), "detail": g.get("detail")} for g in items if not g.get("passed")],
        "hypothesis": e.hypothesis, "ai_hypothesis": e.ai_hypothesis, "diff": e.diff or [], "shadow": e.shadow or {},
        "created_by": e.created_by, "created_at": e.created_at, "updated_at": e.updated_at,
        "approved_by": e.approved_by, "approved_at": e.approved_at, "reject_reason": e.reject_reason,
        "can_submit": e.status in ("gate_passed", "candidate"), "can_review": e.status == "pending_approval",
        "candidate_params": e.candidate_params or {},
    }
    if detail:
        report = dict(e.report or {})
        report.pop("gates", None)
        base.update({
            "gates": {"items": items, "passed": gates.get("passed"), "constraints": gates.get("constraints") or {}, "note": report.get("note", "")},
            "report": report, "candidate_params": e.candidate_params or {},
        })
    return base


def _recompute_active(db: Session, operator: str, role: str, trade_date: str, reason: str) -> StrategyRun:
    params, sv, pv = current_active_params(db)
    run = compute_signals(db, trade_date, "eod", "demo", params=params, strategy_version=sv, param_version=pv)
    refresh_tracking_pool(db, run)
    activate_ai_explanations(db, run)
    add_audit(db, operator, role, "strategy.recompute", "strategy_run", run.id,
              after={"trade_date": trade_date, "strategy_version": sv, "reason": reason})
    bus.publish("ranking.updated", {"run_id": run.id, "strategy_version": sv, "trade_date": trade_date, "reason": reason},
                channels=["market", "ops"], source="api", data_mode="demo")
    return run


# ================= 策略 / 热门个股 =================
@router.get("/strategy/overview")
def strategy_overview(date: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = ctx(db, date)
    mode, td = c["mode"], c["trade_date"]
    run = get_latest_run(db, mode, td, "eod") if mode == "demo" else None
    ver = active_version(db)
    params, sv, pv = current_active_params(db)
    tier_counts = {}
    if run:
        counts = db.execute(select(Signal.tier, func.count(Signal.id)).where(Signal.run_id == run.id).group_by(Signal.tier)).all()
        tier_counts = {t: n for t, n in counts}
    exp_rows = list(db.scalars(select(EvolutionExperiment).order_by(EvolutionExperiment.created_at.desc())).all())
    versions = list(db.scalars(select(StrategyVersion).order_by(StrategyVersion.created_at.desc())).all())
    return {
        "mode": mode, "trade_date": td, "run": run_dict(run), "active_version": _version_dict(ver), "active_strategy_version": sv, "active_param_version": pv,
        "params": params, "tiers": [{"key": k, "label": TIER_LABELS[k]} for k in ("core", "watch", "candidate", "risk_excluded", "insufficient_data")],
        "tier_counts": tier_counts,
        "tier_rules": [
            {"key": "core", "label": "核心", "rule": "评分 ≥ core_min_score、置信度 ≥ core_min_confidence、证据覆盖 ≥ core_min_coverage，且不超过市场状态对应的 core_max 上限；风险扣分后仍满足条件"},
            {"key": "watch", "label": "观察", "rule": "评分 ≥ watch_min_score、置信度 ≥ watch_min_confidence，数量受 regime_matrix.watch_max 约束"},
            {"key": "candidate", "label": "候选", "rule": "通过硬过滤与数据门槛但未进入核心/观察层，最多保留 candidate_max 只"},
            {"key": "risk_excluded", "label": "风险剔除", "rule": "停牌、ST、次新无涨跌幅、行情冲突/单源/不可用或数据过期，先于评分硬剔除"},
            {"key": "insufficient_data", "label": "数据不足", "rule": "有效证据覆盖低于 min_evidence_coverage（默认 70%）时不评分"},
        ],
        "regime_matrix": params["regime_matrix"], "confidence_weights": params["confidence_weights"],
        "pending_approvals": sum(1 for e in exp_rows if e.status == "pending_approval"),
        "active_experiments": sum(1 for e in exp_rows if e.status in ("active", "shadow")),
        "versions_count": len(versions), "experiments_count": len(exp_rows),
        "validation_rules": FIELD_RULES,
        "disclaimer": "热门个股、评分、置信度与证据链均为基于公开数据的量化与文本分析结果，仅用于研究与复盘，不构成任何投资建议。",
        "note": "" if mode == "demo" else "真实模式暂不输出正式策略信号（避免覆盖不足与单源数据误导）；演示模式提供完整评分、回测与进化示例。",
        "computed_at": now_iso(),
    }


def _filtered_signals(db: Session, run: StrategyRun, tier: str, q: str, sector: str, confidence_min: float | None, status: str) -> list[Signal]:
    rows = list(db.scalars(select(Signal).where(Signal.run_id == run.id).order_by(Signal.rank.asc(), Signal.score.desc())).all())
    if tier:
        tiers = [t.strip() for t in tier.split(",") if t.strip()]
        rows = [s for s in rows if s.tier in tiers]
    if status:
        rows = [s for s in rows if s.status == status]
    if confidence_min is not None:
        rows = [s for s in rows if s.confidence >= confidence_min]
    if sector:
        rows = [s for s in rows if (s.stock or {}).get("sector_code") == sector or (s.stock or {}).get("sector_name") == sector or sector in str((s.stock or {}).get("tags") or [])]
    if q:
        kw = q.strip().lower()
        rows = [s for s in rows if kw in s.code.lower() or kw in s.stock_name.lower() or kw in str((s.stock or {}).get("sector_name", "")).lower() or kw in " ".join(s.key_reasons or []).lower()]
    return rows


@router.get("/strategy/signals")
def strategy_signals(date: str | None = None, tier: str = "", q: str = "", sector: str = "", confidence_min: float | None = None,
                     status: str = "", db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = ctx(db, date)
    mode, td = c["mode"], c["trade_date"]
    if mode == "live":
        return {"available": False, "mode": mode, "trade_date": td, "run": None, "items": [], "tier_counts": {}, "total": 0,
                "note": "真实模式暂不输出正式策略信号（当前仅覆盖自选与涨跌停股，且龙虎榜/板块为单源）；请切回演示模式查看完整六维评分。"}
    run = get_latest_run(db, mode, td, "eod")
    if run is None:
        return {"available": True, "mode": mode, "trade_date": td, "run": None, "items": [], "tier_counts": {}, "total": 0, "note": "该交易日尚无评分运行，请点击「重新计算」。"}
    rows = _filtered_signals(db, run, tier, q, sector, confidence_min, status)
    all_rows = list(db.scalars(select(Signal).where(Signal.run_id == run.id)).all())
    tier_counts = {}
    for s in all_rows:
        tier_counts[s.tier] = tier_counts.get(s.tier, 0) + 1
    sectors = sorted({(s.stock or {}).get("sector_name", "") for s in all_rows if (s.stock or {}).get("sector_name")})
    return {"available": True, "mode": mode, "trade_date": td, "run": run_dict(run), "items": [signal_dict(s) for s in rows],
            "total": len(rows), "all_total": len(all_rows), "tier_counts": tier_counts, "sectors": sectors,
            "params": (run.summary or {}).get("posture", {}), "filter_funnel": (run.summary or {}).get("filter_funnel", {}),
            "note": "评分按收盘最终数据计算；盘中增量仅更新行情快照与异动，不改写已生成的信号。"}


@router.get("/strategy/signals/{code}")
def strategy_signal_detail(code: str, date: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = ctx(db, date)
    code6 = code.split(".")[0]
    if c["mode"] != "demo":
        raise HTTPException(status_code=404, detail={"code": "NOT_AVAILABLE", "message": "真实模式暂不输出正式策略信号"})
    run = get_latest_run(db, c["mode"], c["trade_date"], "eod")
    if run is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "当日尚无评分运行"})
    sig = db.scalar(select(Signal).where(Signal.run_id == run.id, Signal.code == code6))
    if sig is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "该标的在当日评分运行中不存在"})
    history = []
    runs = list(db.scalars(select(StrategyRun).where(StrategyRun.data_mode == "demo").order_by(StrategyRun.trade_date.desc())).all())
    for r in runs[:5]:
        s = db.scalar(select(Signal).where(Signal.run_id == r.id, Signal.code == code6))
        if s:
            history.append({"run_id": r.id, "trade_date": r.trade_date, "session": r.session, "tier": s.tier, "rank": s.rank, "score": s.score,
                            "confidence": s.confidence, "regime": r.regime, "regime_name": r.regime_name, "strategy_version": r.strategy_version})
    pool = db.scalar(select(TrackingPool).where(TrackingPool.strategy_version == run.strategy_version, TrackingPool.code == code6))
    tracking_pool = None
    if pool:
        tracking_pool = {"status": pool.status, "segment": pool.segment, "first_seen": pool.first_seen, "last_seen": pool.last_seen,
                         "tracking_days": pool.tracking_days, "up_streak_days": pool.up_streak_days, "weak_streak": pool.weak_streak,
                         "missing_days": pool.missing_days, "score_ema": pool.score_ema, "focus_score": pool.focus_score,
                         "entry_reason": pool.entry_reason, "exit_reason": pool.exit_reason, "exit_date": pool.exit_date, "history": pool.history or []}
    return {"signal": signal_dict(sig), "run": run_dict(run), "history": history, "tracking_pool": tracking_pool,
            "tier_label": TIER_LABELS.get(sig.tier, sig.tier)}


@router.post("/ai/explanations/signals/{code}")
def signal_explanation_refresh(code: str, payload: dict | None = None, db: Session = Depends(get_db), user: User = Depends(require_permission("ai:run"))):
    if get_data_mode(db) != "demo":
        raise HTTPException(status_code=409, detail={"code": "NOT_AVAILABLE", "message": "真实模式暂不输出正式策略信号与 AI 解释"})
    code6 = code.split(".")[0]
    run = get_latest_run(db, "demo", str((payload or {}).get("trade_date") or "2026-12-22"), "eod") or get_latest_run(db, "demo")
    sig = db.scalar(select(Signal).where(Signal.run_id == run.id, Signal.code == code6)) if run else None
    if sig is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "该标的在当日评分运行中不存在"})
    text, meta = generate_signal_explanation(db, sig)
    sig.ai_explanation = {"text": text, "model": meta.get("model", ""), "provider": meta.get("provider", ""), "prompt_version": meta.get("prompt_version", "v1.0"),
                          "generated_at": now_iso(), "status": meta.get("status", "ok"), "call_id": meta.get("call_id", ""),
                          "label": "AI 生成" if meta.get("status") == "ok" and not meta.get("degraded") else "规则模板（AI 降级）"}
    sig.updated_at = now_iso()
    add_audit(db, user.username, user.role, "ai.signal_explain", "signal", f"{sig.run_id}:{sig.code}", after={"status": meta.get("status"), "degraded": meta.get("degraded", False)})
    db.commit()
    return {"ok": True, "ai": {"text": text, **meta, "label": sig.ai_explanation["label"]}}


@router.get("/strategy/params")
def strategy_params(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    params, sv, pv = current_active_params(db)
    versions = list(db.scalars(select(StrategyVersion).order_by(StrategyVersion.created_at.desc())).all())
    return {"active_strategy_version": sv, "active_param_version": pv, "params": params, "defaults": DEFAULT_PARAMS,
            "versions": [_version_dict(v) for v in versions],
            "dim_labels": {"M": "动量强度", "B": "板块共振", "F": "资金与交易活跃", "P": "持续性与梯队", "C": "催化与因果链", "Q": "可交易性与流动性"},
            "note": "参数只读展示：任何权重/阈值修改都必须经过「实验 → 样本外门禁 → 审批 → 启用/影子运行」流程，不允许在线请求直接改写。"}


@router.get("/strategy/tracking")
def strategy_tracking(date: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = ctx(db, date)
    ver = active_version(db)
    sv = ver.version if ver else "v1.2.0"
    if c["mode"] != "demo":
        return {"available": False, "mode": "live", "strategy_version": sv, "items": [], "stats": {}, "note": "观察池基于演示模式策略运行维护；真实模式暂未启用。"}
    rows = list(db.scalars(select(TrackingPool).where(TrackingPool.strategy_version == sv)).all())
    items = []
    for p in rows:
        items.append({"code": p.code, "name": p.name, "status": p.status, "segment": p.segment, "first_seen": p.first_seen, "last_seen": p.last_seen,
                      "tracking_days": p.tracking_days, "up_streak_days": p.up_streak_days, "weak_streak": p.weak_streak, "missing_days": p.missing_days,
                      "score_ema": p.score_ema, "focus_score": p.focus_score, "entry_reason": p.entry_reason, "exit_reason": p.exit_reason,
                      "exit_date": p.exit_date, "history": p.history or []})
    items.sort(key=lambda x: (0 if x["status"] == "active" else 1, -x["focus_score"]))
    stats = {"total": len(items), "active": sum(1 for x in items if x["status"] == "active"),
             "removed": sum(1 for x in items if x["status"] == "removed"),
             "core": sum(1 for x in items if x["status"] == "active" and x["segment"] == "core"),
             "watch": sum(1 for x in items if x["status"] == "active" and x["segment"] == "watch")}
    return {"available": True, "mode": "demo", "strategy_version": sv, "items": items, "stats": stats,
            "rules": {"enter": "当日排名 ≤ 5 或 连板 ≥ 2 进入观察池", "update": "跟踪天数 +1，EMA 评分 α=0.35，焦点分 = EMA×0.55 + 连板×0.30 + 跟踪×0.15",
                      "exit": "连续缺席 ≥ 2 日且排名跌出前 5；或连续走弱 ≥ 3 日；或停牌/风险剔除则移出并记录原因"}}


@router.get("/strategy/export.csv")
def strategy_export(date: str | None = None, tier: str = "", q: str = "", sector: str = "", confidence_min: float | None = None,
                    db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = ctx(db, date)
    if c["mode"] != "demo":
        raise HTTPException(status_code=409, detail={"code": "NOT_AVAILABLE", "message": "真实模式暂不输出正式策略信号，无法导出"})
    run = get_latest_run(db, "demo", c["trade_date"], "eod")
    rows = _filtered_signals(db, run, tier, q, sector, confidence_min, "") if run else []
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["交易日", "排名", "代码", "名称", "分层", "评分", "置信度", "涨跌幅%", "所属板块", "连板数", "市场状态", "跟踪状态", "策略版本", "核心逻辑", "失效条件"])
    for s in rows:
        st = s.stock or {}
        writer.writerow([s.trade_date, s.rank, s.code, s.stock_name, TIER_LABELS.get(s.tier, s.tier), s.score, s.confidence, st.get("pct_chg", ""),
                         st.get("sector_name", ""), st.get("board_count", ""), s.market_regime, s.tracking_state, s.strategy_version,
                         "；".join(s.key_reasons or []), "；".join(s.invalidation or [])])
    add_audit(db, user.username, user.role, "strategy.export", "strategy_run", run.id if run else "", after={"rows": len(rows)})
    db.commit()
    data = "\ufeff" + buf.getvalue()
    fname = f"hot_stocks_{c['trade_date']}.csv"
    return Response(content=data.encode("utf-8"), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{fname}"'})


@router.post("/strategy/recompute")
def strategy_recompute(payload: dict | None = None, db: Session = Depends(get_db), user: User = Depends(require_permission("strategy:activate"))):
    payload = payload or {}
    if get_data_mode(db) != "demo":
        raise HTTPException(status_code=409, detail={"code": "NOT_AVAILABLE", "message": "真实模式暂不输出正式策略信号，重算仅在演示模式可用"})
    td = str(payload.get("trade_date") or "2026-12-22")
    if td not in ("2026-12-22", "2026-12-18"):
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "演示模式仅支持 2026-12-22 / 2026-12-18 两个情景交易日"})
    run = _recompute_active(db, user.username, user.role, td, "manual")
    db.commit()
    return {"ok": True, "run": run_dict(run), "signals": db.query(Signal).filter(Signal.run_id == run.id).count()}


# ================= 回溯 / 快照 =================
def _snapshot_brief(s: Snapshot) -> dict:
    p = s.payload or {}
    return {"id": s.id, "data_mode": s.data_mode, "trade_date": s.trade_date, "as_of": s.as_of, "session": s.session, "label": s.label,
            "is_final": s.is_final, "checksum": s.checksum, "created_at": s.created_at,
            "regime": (p.get("regime") or {}), "stats": p.get("stats") or {}, "phase": p.get("phase", ""),
            "manifest": s.manifest or {}, "source_counts": (s.manifest or {}).get("source_counts", {})}


@router.get("/research/snapshots")
def snapshots_list(date: str = "", db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    mode = get_data_mode(db)
    if mode != "demo":
        return {"mode": mode, "items": [], "dates": [], "note": "真实模式快照固化尚未启用；演示模式提供 7 个不可变情景快照。"}
    q = select(Snapshot).where(Snapshot.data_mode == "demo")
    if date:
        q = q.where(Snapshot.trade_date == date)
    rows = list(db.scalars(q.order_by(Snapshot.as_of.asc())).all())
    dates = sorted({s.trade_date for s in db.scalars(select(Snapshot).where(Snapshot.data_mode == "demo")).all()})
    return {"mode": "demo", "items": [_snapshot_brief(s) for s in rows], "dates": dates,
            "note": "快照为不可变只读回放；D1（2026-12-22 扩散日）与 D2（2026-12-18 退潮日）为两个独立情景日，并非连续交易日。"}


@router.get("/research/snapshots/{snapshot_id}")
def snapshot_detail(snapshot_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    s = db.get(Snapshot, snapshot_id)
    if s is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "快照不存在"})
    recomputed = stable_hash(s.payload or {})[:16]
    return {"snapshot": _snapshot_brief(s), "payload": s.payload or {}, "manifest": s.manifest or {},
            "integrity": {"stored": s.checksum, "recomputed": recomputed, "valid": recomputed == s.checksum,
                          "algorithm": "SHA-256(payload_json)[:16]", "note": "只读回放；校验和一致说明快照内容未被篡改。"},
            "navigation": {"prev": "", "next": ""}, "readonly": True}


# ================= 回测 =================
def _backtest_list_item(b: Backtest) -> dict:
    m = b.metrics or {}
    return {"id": b.id, "name": b.name, "strategy_version": b.strategy_version, "param_version": b.param_version,
            "start_date": b.start_date, "end_date": b.end_date, "benchmark": b.benchmark, "status": b.status, "progress": b.progress,
            "config": b.config or {}, "data_coverage": b.data_coverage, "created_by": b.created_by, "created_at": b.created_at,
            "finished_at": b.finished_at, "error": b.error, "data_mode": b.data_mode,
            "metrics": {k: m.get(k) for k in ("cumulative_return", "annualized_return", "benchmark_return", "excess_return", "max_drawdown",
                                              "sharpe", "win_rate", "rank_ic_mean", "rank_ic_ir", "top_k", "trading_days", "trade_count",
                                              "avg_turnover", "precision_at_k", "profit_loss_ratio") if k in m}}


@router.get("/research/meta")
def research_meta(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    mode = get_data_mode(db)
    dates = [str(d) for d in db.scalars(select(DailyBar.trade_date).where(DailyBar.data_mode == "demo").distinct().order_by(DailyBar.trade_date)).all()]
    versions = list(db.scalars(select(StrategyVersion).order_by(StrategyVersion.created_at.desc())).all())
    active = active_version(db)
    return {"mode": mode, "available": mode == "demo" and bool(dates), "min_date": dates[0] if dates else "", "max_date": dates[-1] if dates else "",
            "trading_days": len(dates), "dates": dates, "default_start": dates[-100] if len(dates) >= 100 else (dates[0] if dates else ""),
            "default_end": dates[-1] if dates else "", "benchmarks": ["中证1000（等权合成）", "等权全市场（演示合成）", "沪深300（演示合成）"],
            "versions": [{"version": v.version, "state": v.state, "state_label": VERSION_STATE_LABELS.get(v.state, v.state), "name": v.name} for v in versions],
            "active_version": active.version if active else "",
            "defaults": {"top_k": 5, "cost_bps": 30, "regime_filter": True, "limit_up_block": True},
            "note": "" if mode == "demo" else "真实模式暂无历史日线样本，回测仅在演示模式可用。"}


@router.get("/research/backtests")
def backtests_list(limit: int = 30, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = list(db.scalars(select(Backtest).order_by(Backtest.created_at.desc()).limit(max(1, min(limit, 100)))).all())
    return {"items": [_backtest_list_item(b) for b in rows], "total": len(rows)}


@router.post("/research/backtests")
def backtest_create(payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("backtest:create"))):
    if get_data_mode(db) != "demo":
        raise HTTPException(status_code=409, detail={"code": "NOT_AVAILABLE", "message": "真实模式暂无历史样本，回测仅在演示模式可用"})
    try:
        top_k = int(payload.get("top_k", 5))
        cost_bps = float(payload.get("cost_bps", 30))
    except Exception:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "top_k 与 cost_bps 必须为数字"})
    if not 1 <= top_k <= 20:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "top_k 需在 1–20 之间"})
    if not 0 <= cost_bps <= 200:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "cost_bps 需在 0–200 之间"})
    start = str(payload.get("start_date") or ""); end = str(payload.get("end_date") or "")
    if start and end and start > end:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "开始日期不能晚于结束日期"})
    payload = {**payload, "top_k": top_k, "cost_bps": cost_bps}
    row = run_backtest(db, payload, actor=user.username, role=user.role, data_mode="demo")
    db.commit()
    if row.status == "failed":
        raise HTTPException(status_code=422, detail={"code": "BACKTEST_FAILED", "message": f"回测失败：{row.error}"})
    bus.publish("backtest.updated", {"id": row.id, "status": row.status}, channels=["ops"], source="api", data_mode="demo")
    return {"ok": True, "backtest": backtest_to_dict(row)}


@router.get("/research/backtests/{bt_id}")
def backtest_detail(bt_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    row = db.get(Backtest, bt_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "回测记录不存在"})
    return {"backtest": backtest_to_dict(row)}


@router.get("/research/compare")
def backtest_compare(ids: str = Query("", description="逗号分隔的回测 ID"), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    id_list = [x.strip() for x in ids.split(",") if x.strip()][:4]
    rows = [db.get(Backtest, i) for i in id_list]
    rows = [r for r in rows if r is not None]
    if len(rows) < 1:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "请至少选择一个存在的回测记录"})
    keys = ["cumulative_return", "annualized_return", "benchmark_return", "excess_return", "max_drawdown", "sharpe", "win_rate",
            "rank_ic_mean", "rank_ic_ir", "trade_count", "avg_turnover", "precision_at_k", "profit_loss_ratio"]
    labels = {"cumulative_return": "累计收益%", "annualized_return": "年化收益%", "benchmark_return": "基准收益%", "excess_return": "超额收益%",
              "max_drawdown": "最大回撤%", "sharpe": "夏普比率", "win_rate": "日胜率%", "rank_ic_mean": "RankIC 均值", "rank_ic_ir": "ICIR",
              "trade_count": "交易笔数", "avg_turnover": "平均换手%", "precision_at_k": "TopK 胜率%", "profit_loss_ratio": "盈亏比"}
    items = []
    for r in rows:
        m = r.metrics or {}
        items.append({"id": r.id, "name": r.name, "strategy_version": r.strategy_version, "start_date": r.start_date, "end_date": r.end_date,
                      "config": r.config or {}, "metrics": {k: m.get(k) for k in keys}})
    metric_rows = []
    for k in keys:
        vals = [(it["id"], (it["metrics"] or {}).get(k)) for it in items]
        numeric = [(i, v) for i, v in vals if isinstance(v, (int, float))]
        best = None
        if numeric:
            worst_key = k in ("max_drawdown",) or k in ("avg_turnover",)
            best = (min if worst_key else max)(numeric, key=lambda x: x[1])[0]
        metric_rows.append({"key": k, "label": labels[k], "values": [{"id": i, "value": v} for i, v in vals], "best_id": best})
    # overlay equity curves
    curves = []
    for r in rows:
        curves.append({"id": r.id, "name": r.name, "equity": r.equity or [], "drawdown": r.drawdown or []})
    return {"items": items, "metric_rows": metric_rows, "curves": curves,
            "note": "对比仅在口径一致（同一区间、同一基准、同一费用）时才有意义；请确认配置一致。"}


# ================= 策略进化 =================
@router.get("/evolution/overview")
def evolution_overview(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    mode = get_data_mode(db)
    versions = list(db.scalars(select(StrategyVersion).order_by(StrategyVersion.created_at.desc())).all())
    exps = list(db.scalars(select(EvolutionExperiment).order_by(EvolutionExperiment.created_at.desc())).all())
    params, sv, pv = current_active_params(db)
    active = db.scalar(select(StrategyVersion).where(StrategyVersion.state == "active"))
    active_exp = db.scalar(select(EvolutionExperiment).where(EvolutionExperiment.status == "active").order_by(EvolutionExperiment.updated_at.desc()))
    shadow = [e for e in exps if e.status == "shadow"]
    pending = [e for e in exps if e.status == "pending_approval"]
    dates = [str(d) for d in db.scalars(select(DailyBar.trade_date).where(DailyBar.data_mode == "demo").distinct().order_by(DailyBar.trade_date)).all()]
    return {
        "mode": mode, "available": mode == "demo", "active_version": _version_dict(active), "active_strategy_version": sv, "active_param_version": pv,
        "current_params": params, "active_experiment": _exp_dict(active_exp, detail=True) if active_exp else None,
        "versions": [_version_dict(v) for v in versions], "experiments": [_exp_dict(e) for e in exps],
        "shadow_runs": [_exp_dict(e) for e in shadow], "pending_approvals": [_exp_dict(e) for e in pending],
        "counts": {"versions": len(versions), "experiments": len(exps), "pending": len(pending), "shadow": len(shadow),
                   "gate_failed": sum(1 for e in exps if e.status == "gate_failed")},
        "constraints": params.get("evolution_constraints", DEFAULT_PARAMS["evolution_constraints"]),
        "gates_definition": [
            {"key": "sample_days", "label": "样本交易日", "rule": "≥ 60 个交易日"},
            {"key": "sample_count", "label": "样本条数", "rule": "≥ 300 条截面样本"},
            {"key": "oos_days", "label": "样本外交易日", "rule": "末端 20% ≥ 10 日"},
            {"key": "oos_signals", "label": "样本外信号数", "rule": "TopK × 样本外交易日 ≥ 50"},
            {"key": "weight_bounds", "label": "权重变动边界", "rule": "单维权重相对变动 ≤ 30%"},
            {"key": "oos_ic", "label": "样本外 RankIC", "rule": "≥ 基准 − 0.01 且 > 0.02"},
            {"key": "oos_return", "label": "样本外累计收益", "rule": "≥ 基准 − 1.0pp"},
            {"key": "drawdown", "label": "最大回撤控制", "rule": "回撤恶化 ≤ 2.5pp"},
            {"key": "precision", "label": "TopK 胜率", "rule": "≥ 基准 − 3.0pp"},
            {"key": "turnover", "label": "平均换手", "rule": "≤ 基准 + 15pp"},
        ],
        "split_note": "样本按时间顺序 60% 训练 / 20% 验证 / 20% 样本外，不使用随机划分；样本外仅用于门禁评估。",
        "approval_note": "提议人与审批人必须分离；单管理员环境需在「系统设置」开启单管理员模式并显式确认自审批，所有操作写入审计日志。",
        "sample_range": {"min_date": dates[0] if dates else "", "max_date": dates[-1] if dates else "", "trading_days": len(dates)},
        "methods": [
            {"key": "statistical", "label": "统计校准（确定性）", "desc": "按特征与未来 1 日收益的秩相关相对强弱调整六维权重，±30% 边界内由 Q 吸收残差"},
            {"key": "ai_assisted", "label": "AI 辅助假设", "desc": "在统计候选基础上调用 ai.evolve_hypothesis 生成可证伪假设与风险说明（不直接改参数）"},
        ],
        "note": "" if mode == "demo" else "真实模式暂无历史样本，进化实验仅在演示模式可用。",
    }


@router.post("/evolution/experiments")
def evolution_create(payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("experiment:create"))):
    if get_data_mode(db) != "demo":
        raise HTTPException(status_code=409, detail={"code": "NOT_AVAILABLE", "message": "真实模式暂无历史样本，进化实验仅在演示模式可用"})
    allowed = {"name", "method", "base_version", "start_date", "end_date", "top_k", "hypothesis", "candidate_params", "constraints"}
    data = {k: v for k, v in (payload or {}).items() if k in allowed}
    method = str(data.get("method") or "statistical")
    if method not in ("statistical", "ai_assisted"):
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "method 仅支持 statistical / ai_assisted"})
    try:
        if data.get("top_k") is not None:
            data["top_k"] = max(1, min(int(data["top_k"]), 20))
    except Exception:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "top_k 必须为整数"})
    data["method"] = method
    if data.get("candidate_params") and not isinstance(data["candidate_params"], dict):
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "candidate_params 必须为对象"})
    try:
        exp = create_experiment(db, data, user.username, user.role)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": str(exc)})
    ai_meta = None
    if method == "ai_assisted":
        ai_payload = {"experiment": {"id": exp.id, "base_version": exp.base_version, "candidate_version": exp.candidate_version,
                                     "sample_count": exp.sample_count, "total_days": exp.total_days, "split": exp.split,
                                     "diff": exp.diff, "gates_passed": (exp.gates or {}).get("passed")}}
        res = run_task(db, "ai.evolve_hypothesis", ai_payload, related_object=exp.id, operator=user.username, use_cache=False)
        d = res["data"]
        exp.ai_hypothesis = f"{d.get('hypothesis', '')}\n依据：{d.get('rationale', '')}\n预期：{d.get('expected_effect', '')}\n风险：{'；'.join(d.get('risks') or [])}"
        ai_meta = {k: res.get(k) for k in ("status", "degraded", "provider", "model", "call_id", "prompt_version", "label", "attempts")}
        report = dict(exp.report or {})
        report["ai"] = ai_meta
        exp.report = report
        exp.updated_at = now_iso()
    db.commit()
    bus.publish("evolution.updated", {"id": exp.id, "status": exp.status, "candidate_version": exp.candidate_version}, channels=["ops", "market"], source="api", data_mode="demo")
    return {"ok": True, "experiment": _exp_dict(exp, detail=True), "ai": ai_meta}


@router.get("/evolution/experiments/{exp_id}")
def evolution_detail(exp_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    exp = db.get(EvolutionExperiment, exp_id)
    if exp is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "实验不存在"})
    ver = db.get(StrategyVersion, exp.candidate_version)
    return {"experiment": _exp_dict(exp, detail=True), "candidate_version": _version_dict(ver),
            "can_self_approve": bool(get_setting(db, "single_admin_mode", False))}


@router.post("/evolution/experiments/{exp_id}/submit")
def evolution_submit(exp_id: str, db: Session = Depends(get_db), user: User = Depends(require_permission("experiment:create"))):
    try:
        exp = submit_experiment(db, exp_id, user.username, user.role)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": str(exc)})
    db.commit()
    bus.publish("evolution.updated", {"id": exp.id, "status": exp.status, "candidate_version": exp.candidate_version}, channels=["ops", "market"], source="api", data_mode="demo")
    return {"ok": True, "experiment": _exp_dict(exp, detail=True)}


@router.post("/evolution/experiments/{exp_id}/review")
def evolution_review(exp_id: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("strategy:approve"))):
    action = str((payload or {}).get("action") or "")
    reason = str((payload or {}).get("reason") or "").strip()
    confirm_self = bool((payload or {}).get("confirm_self", False))
    if action not in ("approve", "reject"):
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "action 仅支持 approve / reject"})
    if action == "reject" and len(reason) < 2:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "驳回必须填写原因（至少 2 个字）"})
    try:
        exp = review_experiment(db, exp_id, action, user.username, user.role, reason=reason, confirm_self=confirm_self)
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=403, detail={"code": "SELF_APPROVAL_BLOCKED", "message": str(exc)})
    except ValueError as exc:
        db.rollback()
        msg = str(exc)
        code = "INVALID_INPUT" if "原因" in msg else "INVALID_STATE"
        raise HTTPException(status_code=422 if code == "INVALID_INPUT" else 409, detail={"code": code, "message": msg})
    db.commit()
    bus.publish("evolution.updated", {"id": exp.id, "status": exp.status, "candidate_version": exp.candidate_version, "action": action}, channels=["ops", "market"], source="api", data_mode="demo")
    return {"ok": True, "experiment": _exp_dict(exp, detail=True)}


@router.post("/evolution/versions/{version}/activate")
def evolution_activate(version: str, payload: dict | None = None, db: Session = Depends(get_db), user: User = Depends(require_permission("strategy:activate"))):
    note = str((payload or {}).get("note") or "").strip()
    try:
        ver = activate_version(db, version, user.username, user.role, note=note)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": str(exc)})
    recomputed = None
    if get_data_mode(db) == "demo":
        # switch back to the live default data mode guard is unnecessary here; compute with newly active params
        run = _recompute_active(db, user.username, user.role, "2026-12-22", f"版本 {version} 启用后重算")
        recomputed = {"run_id": run.id, "trade_date": run.trade_date, "signals": db.query(Signal).filter(Signal.run_id == run.id).count()}
    db.commit()
    bus.publish("strategy.updated", {"action": "activate", "version": version, "recomputed": recomputed}, channels=["market", "ops"], source="api", data_mode=get_data_mode(db))
    return {"ok": True, "version": _version_dict(db.get(StrategyVersion, version)), "recomputed": recomputed}


@router.post("/evolution/versions/{version}/rollback")
def evolution_rollback(version: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("strategy:rollback"))):
    reason = str((payload or {}).get("reason") or "").strip()
    if len(reason) < 2:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "回滚必须填写原因（至少 2 个字）"})
    try:
        ver = rollback_version(db, version, user.username, user.role, reason=reason)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": str(exc)})
    recomputed = None
    if get_data_mode(db) == "demo":
        run = _recompute_active(db, user.username, user.role, "2026-12-22", f"回滚至 {version} 后重算：{reason}")
        recomputed = {"run_id": run.id, "trade_date": run.trade_date, "signals": db.query(Signal).filter(Signal.run_id == run.id).count()}
    db.commit()
    bus.publish("strategy.updated", {"action": "rollback", "version": version, "recomputed": recomputed}, channels=["market", "ops"], source="api", data_mode=get_data_mode(db))
    return {"ok": True, "version": _version_dict(db.get(StrategyVersion, version)), "recomputed": recomputed}
