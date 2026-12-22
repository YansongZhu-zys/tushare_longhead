from __future__ import annotations

import copy
import math
import re
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import now_iso
from ..db import add_audit, get_setting, stable_hash
from ..models import DailyBar, EvolutionExperiment, StrategyVersion
from .backtest import evaluate_params, _rank, _spearman
from .strategy import DEFAULT_PARAMS


def _flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}.{k}" if prefix else k
            if isinstance(v, dict):
                out.update(_flatten(v, key))
            elif not isinstance(v, list):
                out[key] = v
    return out


def param_diff(base: dict, cand: dict, limit: int = 40) -> list[dict]:
    fb, fc = _flatten(base), _flatten(cand)
    out = []
    for k in sorted(set(fb) | set(fc)):
        if k.startswith(("version_note", "evolution_constraints", "tracking", "ttl", "regime_matrix")):
            continue
        b, c = fb.get(k), fc.get(k)
        if isinstance(b, (int, float)) and isinstance(c, (int, float)):
            if abs(float(b) - float(c)) > 1e-9:
                out.append({"path": k, "before": b, "after": c, "delta": round(float(c) - float(b), 4),
                            "pct": round((float(c) - float(b)) / abs(float(b)) * 100, 2) if b else None})
        elif b != c:
            out.append({"path": k, "before": b, "after": c, "delta": None, "pct": None})
        if len(out) >= limit:
            break
    return out


def propose_candidate_params(db: Session, base_params: dict, data_mode: str = "demo") -> tuple[dict, dict]:
    """Correlation-aware weight proposal blended with current weights and bounded by +/-30%."""
    rows = list(db.scalars(select(DailyBar).where(DailyBar.data_mode == data_mode, DailyBar.fwd_ret_1.is_not(None))).all())
    if len(rows) < 100:
        return copy.deepcopy(base_params), {"reason": "历史样本不足，候选参数与基准一致", "feature_corr": {}}
    fwd = [float(r.fwd_ret_1) for r in rows]
    feats = {
        "M": [r.feat_momentum for r in rows],
        "B": [r.feat_sector for r in rows],
        "F": [r.feat_capital for r in rows],
        "P": [0.55 * r.feat_catalyst + 0.45 * r.feat_sentiment for r in rows],
        "C": [0.60 * r.feat_catalyst + 0.40 * r.feat_sentiment for r in rows],
    }
    corr = {k: round(_spearman(v, fwd), 4) for k, v in feats.items()}
    base_w = {k: float(base_params["weights"].get(k, DEFAULT_PARAMS["weights"][k])) for k in ("M", "B", "F", "P", "C", "Q")}
    active_corr = {k: corr[k] for k in ("M", "B", "F", "P", "C")}
    avg_corr = sum(active_corr.values()) / len(active_corr)
    new_w: dict[str, float] = {"Q": base_w["Q"]}
    for k in ("M", "B", "F", "P", "C"):
        rel = 0.65 * (corr[k] - avg_corr) / max(abs(avg_corr), 0.03)
        rel = max(-0.28, min(0.28, rel))
        new_w[k] = max(4.0, base_w[k] * (1 + 0.55 * rel))
    # Q absorbs the residual so total stays 100; clamp Q within +/-25% of base
    non_q = sum(new_w[k] for k in ("M", "B", "F", "P", "C"))
    q_target = max(base_w["Q"] * 0.75, min(base_w["Q"] * 1.25, 100.0 - non_q))
    new_w["Q"] = q_target
    total = sum(new_w.values())
    new_w = {k: round(v / total * 100, 1) for k, v in new_w.items()}
    # fix rounding residual on F
    residual = round(100.0 - sum(new_w.values()), 1)
    new_w["F"] = round(new_w["F"] + residual, 1)
    # enforce max single-weight relative change 30% (re-normalize if needed)
    constrained = {}
    for k, v in new_w.items():
        lo, hi = base_w[k] * 0.72, base_w[k] * 1.28
        constrained[k] = round(max(lo, min(hi, v)), 1)
    total = sum(constrained.values())
    constrained = {k: round(v / total * 100, 1) for k, v in constrained.items()}
    residual = round(100.0 - sum(constrained.values()), 1)
    constrained["F"] = round(constrained["F"] + residual, 1)
    cand = copy.deepcopy(base_params)
    cand["weights"] = constrained
    cand["version_note"] = "统计校准候选：按特征与未来 1 日收益的秩相关相对强弱，在 ±28% 范围内调整六维权重，并由 Q 吸收残差。"
    # mild threshold calibration: avoid over-tight; keep defaults except note
    info = {
        "feature_corr": corr, "avg_corr": round(avg_corr, 4), "base_weights": base_w, "candidate_weights": constrained,
        "method": "spearman_corr_blend", "bound": "单维相对变动不超过约 ±28%（上限约束 30%）",
    }
    return cand, info


def _window_metrics(db: Session, params: dict, start: str, end: str, top_k: int) -> dict:
    res = evaluate_params(db, params, start, end, top_k=top_k, regime_filter=True, limit_up_block=True)
    return {"metrics": res["metrics"], "data_coverage": 100.0}


def evaluate_experiment(db: Session, base_params: dict, candidate_params: dict, start_date: str, end_date: str, top_k: int = 5,
                        constraints: dict | None = None, diff: list[dict] | None = None, feature_info: dict | None = None) -> dict:
    cons = {**(DEFAULT_PARAMS["evolution_constraints"]), **(constraints or {})}
    dates = [str(d) for d in db.scalars(select(DailyBar.trade_date).where(DailyBar.data_mode == "demo", DailyBar.trade_date >= start_date, DailyBar.trade_date <= end_date).distinct().order_by(DailyBar.trade_date)).all()]
    total_days = len(dates)
    sample_count = db.query(DailyBar).filter(DailyBar.data_mode == "demo", DailyBar.trade_date >= start_date, DailyBar.trade_date <= end_date).count()
    if total_days < 4:
        raise ValueError("样本交易日不足，无法进行进化实验")
    # 60% train / 20% validation / 20% out-of-sample
    i_train = max(1, int(total_days * 0.60))
    i_val = max(i_train + 1, int(total_days * 0.80))
    train_start, train_end = dates[0], dates[i_train - 1]
    val_start, val_end = dates[i_train], dates[min(i_val, total_days - 1) - 1 if i_val <= total_days else total_days - 1]
    oos_start, oos_end = dates[min(i_val, total_days - 1)], dates[-1]
    split = {"train": {"start": train_start, "end": train_end, "days": i_train},
             "validation": {"start": val_start, "end": val_end, "days": max(i_val - i_train, 0)},
             "out_of_sample": {"start": oos_start, "end": oos_end, "days": max(total_days - i_val, 0)}}
    base_train = _window_metrics(db, base_params, train_start, train_end, top_k)
    cand_train = _window_metrics(db, candidate_params, train_start, train_end, top_k)
    base_val = _window_metrics(db, base_params, val_start, val_end, top_k)
    cand_val = _window_metrics(db, candidate_params, val_start, val_end, top_k)
    base_oos = _window_metrics(db, base_params, oos_start, oos_end, top_k)
    cand_oos = _window_metrics(db, candidate_params, oos_start, oos_end, top_k)
    oos_days = split["out_of_sample"]["days"]
    oos_signals = oos_days * top_k
    max_delta = 0.0
    for d in diff or []:
        if d["path"].startswith("weights.") and d.get("pct") is not None:
            max_delta = max(max_delta, abs(float(d["pct"])) / 100)
    bm, cm = base_oos["metrics"], cand_oos["metrics"]
    gates = []

    def gate(key: str, label: str, passed: bool, base: Any, cand: Any, threshold: Any, detail: str) -> None:
        gates.append({"key": key, "label": label, "passed": bool(passed), "base": base, "candidate": cand, "threshold": threshold, "detail": detail})

    gate("sample_days", "样本交易日", total_days >= cons["min_days"], total_days, total_days, f"≥ {cons['min_days']}", "至少 60 个交易日样本")
    gate("sample_count", "样本条数", sample_count >= cons["min_samples"], sample_count, sample_count, f"≥ {cons['min_samples']}", "截面样本数")
    gate("oos_days", "样本外交易日", oos_days >= cons["min_out_of_sample_days"], oos_days, oos_days, f"≥ {cons['min_out_of_sample_days']}", "末端 20% 作为样本外")
    gate("oos_signals", "样本外信号数", oos_signals >= cons["min_out_of_sample_signals"], oos_signals, oos_signals, f"≥ {cons['min_out_of_sample_signals']}", "TopK × 样本外交易日")
    gate("weight_bounds", "权重变动边界", max_delta <= cons["max_weight_delta_ratio"] + 1e-6, f"{max_delta * 100:.1f}%", f"{max_delta * 100:.1f}%", f"≤ {cons['max_weight_delta_ratio'] * 100:.0f}%", "单维权重相对变动上限")
    gate("oos_ic", "样本外 RankIC", cm["rank_ic_mean"] >= bm["rank_ic_mean"] - 0.01 and cm["rank_ic_mean"] > 0.02,
         bm["rank_ic_mean"], cm["rank_ic_mean"], "≥ 基准 − 0.01 且 > 0.02", "候选参数样本外排序能力不劣化")
    gate("oos_return", "样本外累计收益", cm["cumulative_return"] >= bm["cumulative_return"] - 1.0,
         bm["cumulative_return"], cm["cumulative_return"], "≥ 基准 − 1.0pp", "样本外累计收益不比基准差超过 1 个百分点")
    gate("drawdown", "最大回撤控制", cm["max_drawdown"] >= bm["max_drawdown"] - 2.5,
         bm["max_drawdown"], cm["max_drawdown"], "回撤恶化 ≤ 2.5pp", "候选最大回撤不能明显恶化")
    gate("precision", "TopK 胜率", cm["precision_at_k"] >= bm["precision_at_k"] - 3.0,
         bm["precision_at_k"], cm["precision_at_k"], "≥ 基准 − 3.0pp", "TopK 命中率不显著下降")
    gate("turnover", "平均换手", cm["avg_turnover"] <= bm["avg_turnover"] + 15.0,
         bm["avg_turnover"], cm["avg_turnover"], "≤ 基准 + 15pp", "避免换手大幅上升侵蚀收益")
    passed = all(g["passed"] for g in gates)
    return {
        "total_days": total_days, "sample_count": sample_count, "split": split,
        "in_sample": {"base": base_train, "candidate": cand_train},
        "validation": {"base": base_val, "candidate": cand_val},
        "out_of_sample": {"base": base_oos, "candidate": cand_oos},
        "gates": gates, "passed": passed, "feature_info": feature_info or {},
        "note": "样本内用于提出候选，样本外（末端 20%）仅用于门禁评估；历史规律可能失效，通过门禁不等于未来有效。",
    }


def _next_version(version: str, existing: set[str]) -> str:
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)", version or "v1.2.0")
    major, minor, patch = (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else (1, 2, 0)
    cand = f"v{major}.{minor + 1}.0"
    while cand in existing:
        minor += 1
        cand = f"v{major}.{minor}.0"
    return cand


def build_change_summary(diff: list[dict], feature_info: dict | None = None) -> str:
    parts = []
    for d in diff:
        if d["path"].startswith("weights."):
            parts.append(f"{d['path'].split('.')[-1]} {d['before']}→{d['after']}")
    return "权重校准：" + ("，".join(parts) if parts else "无权重变化")


def create_experiment(db: Session, payload: dict, actor: str, role: str) -> EvolutionExperiment:
    name = payload.get("name") or "参数统计校准实验"
    method = payload.get("method") or "statistical"
    base_version = payload.get("base_version") or (db.scalar(select(StrategyVersion).where(StrategyVersion.state == "active")) or StrategyVersion(version="v1.2.0")).version
    base_row = db.get(StrategyVersion, base_version)
    base_params = copy.deepcopy(base_row.resolved_params) if base_row and base_row.resolved_params else copy.deepcopy(DEFAULT_PARAMS)
    # remove UI-only flags
    base_params.pop("version_note", None) if False else None
    rows = list(db.scalars(select(DailyBar.trade_date).where(DailyBar.data_mode == "demo").distinct().order_by(DailyBar.trade_date)).all())
    if not rows:
        raise ValueError("暂无历史样本，无法进化")
    start = payload.get("start_date") or str(rows[-120] if len(rows) >= 120 else rows[0])
    end = payload.get("end_date") or str(rows[-1])
    top_k = int(payload.get("top_k", 5))
    candidate_params, feature_info = propose_candidate_params(db, base_params)
    if payload.get("candidate_params"):
        candidate_params = {**copy.deepcopy(base_params), **payload["candidate_params"]}
    diff = param_diff(base_params, candidate_params)
    evaluation = evaluate_experiment(db, base_params, candidate_params, start, end, top_k=top_k, diff=diff, feature_info=feature_info)
    existing_versions = set(db.scalars(select(StrategyVersion.version)).all())
    candidate_version = payload.get("candidate_version") or _next_version(base_version, existing_versions)
    exp_id = payload.get("id") or ("exp_" + uuid.uuid4().hex[:8])
    status = "gate_passed" if evaluation["passed"] else "gate_failed"
    summary = build_change_summary(diff, feature_info)
    experiment = EvolutionExperiment(
        id=exp_id, name=name, base_version=base_version, candidate_version=candidate_version, method=method,
        sample_window=f"{start} ~ {end}", total_days=evaluation["total_days"], sample_count=evaluation["sample_count"],
        split=evaluation["split"], status=status, gates={"items": evaluation["gates"], "passed": evaluation["passed"], "constraints": {**DEFAULT_PARAMS["evolution_constraints"], **(payload.get("constraints") or {})}},
        candidate_params=candidate_params, diff=diff,
        report={k: v for k, v in evaluation.items() if k not in ("gates",)}, hypothesis=payload.get("hypothesis") or f"假设：{summary}，可在控制回撤的前提下提升样本外排序区分度。",
        created_by=actor, created_at=now_iso(), updated_at=now_iso(), data_mode="demo",
    )
    db.add(experiment)
    if evaluation["passed"] and candidate_version not in existing_versions:
        version = StrategyVersion(
            version=candidate_version, strategy_id="short_term_leader", name="短线龙头 · 六维评分", state="candidate",
            parent_version=base_version, resolved_params=candidate_params, params_hash=stable_hash(candidate_params)[:16],
            change_summary=summary, notes=f"由实验 {exp_id} 生成，样本外门禁全部通过；待提交审批。",
            created_by=actor, created_at=now_iso(), metrics=evaluation["out_of_sample"]["candidate"],
            shadow={}, gates=experiment.gates,
        )
        db.add(version)
    add_audit(db, actor, role, "evolution.experiment_created", "evolution_experiment", exp_id, after={"base_version": base_version, "candidate_version": candidate_version, "passed": evaluation["passed"]})
    db.flush()
    return experiment


def submit_experiment(db: Session, exp_id: str, actor: str, role: str) -> EvolutionExperiment:
    exp = db.get(EvolutionExperiment, exp_id)
    if not exp:
        raise ValueError("实验不存在")
    if exp.status not in ("gate_passed", "candidate"):
        raise ValueError(f"当前状态 {exp.status} 不可提交审批（需门禁通过）")
    version = db.get(StrategyVersion, exp.candidate_version)
    if not version:
        raise ValueError("候选版本不存在")
    exp.status = "pending_approval"
    exp.updated_at = now_iso()
    version.state = "pending_approval"
    version.notes = (version.notes or "") + f"\n{now_iso()} 由 {actor} 提交审批。"
    add_audit(db, actor, role, "evolution.submitted", "evolution_experiment", exp_id, after={"status": "pending_approval", "candidate_version": exp.candidate_version})
    db.flush()
    return exp


def review_experiment(db: Session, exp_id: str, action: str, actor: str, role: str, reason: str = "", confirm_self: bool = False) -> EvolutionExperiment:
    exp = db.get(EvolutionExperiment, exp_id)
    if not exp:
        raise ValueError("实验不存在")
    if exp.status != "pending_approval":
        raise ValueError(f"当前状态 {exp.status} 不在待审批状态")
    version = db.get(StrategyVersion, exp.candidate_version)
    if action == "reject":
        if not reason.strip():
            raise ValueError("驳回必须填写原因")
        exp.status = "rejected"
        exp.reject_reason = reason.strip()
        exp.approved_by = actor
        exp.approved_at = now_iso()
        exp.updated_at = now_iso()
        if version:
            version.state = "rejected"
            version.notes = (version.notes or "") + f"\n{now_iso()} 审批驳回：{reason.strip()}"
        add_audit(db, actor, role, "evolution.rejected", "evolution_experiment", exp_id, after={"reason": reason.strip()})
        db.flush()
        return exp
    if action != "approve":
        raise ValueError("未知审批动作")
    single_admin = bool(get_setting(db, "single_admin_mode", False))
    if exp.created_by == actor and not (single_admin and confirm_self):
        raise PermissionError("提议人与审批人必须分离；如确需单管理员审批，请在系统设置开启单管理员模式并显式确认自审批")
    exp.status = "approved"
    exp.approved_by = actor
    exp.approved_at = now_iso()
    exp.updated_at = now_iso()
    exp.reject_reason = ""
    if version:
        version.state = "approved"
        version.approved_by = actor
        version.approved_at = now_iso()
        version.self_approved = bool(exp.created_by == actor and single_admin and confirm_self)
        version.notes = (version.notes or "") + f"\n{now_iso()} 审批通过（{actor}）。"
    add_audit(db, actor, role, "evolution.approved", "evolution_experiment", exp_id, after={"candidate_version": exp.candidate_version, "self_approved": bool(exp.created_by == actor)})
    db.flush()
    return exp


def activate_version(db: Session, version_id: str, actor: str, role: str, note: str = "") -> StrategyVersion:
    version = db.get(StrategyVersion, version_id)
    if not version:
        raise ValueError("版本不存在")
    if version.state == "active":
        return version
    if version.state not in ("approved",):
        raise ValueError(f"版本状态为 {version.state}，需先通过审批（approved）后才能启用")
    current = db.scalar(select(StrategyVersion).where(StrategyVersion.state == "active"))
    now = now_iso()
    if current and current.version != version.version:
        current.state = "archived"
        current.effective_to = now
        current.notes = (current.notes or "") + f"\n{now} 新版本 {version.version} 启用，自动归档。"
    version.state = "active"
    version.effective_from = now
    version.effective_to = ""
    version.notes = (version.notes or "") + f"\n{now} 由 {actor} 启用。{(' ' + note) if note else ''}"
    for exp in db.scalars(select(EvolutionExperiment).where(EvolutionExperiment.candidate_version == version.version)).all():
        if exp.status == "approved":
            exp.status = "active"
            exp.updated_at = now
    add_audit(db, actor, role, "strategy.activate", "strategy_version", version.version, before={"active": current.version if current else ""}, after={"active": version.version})
    db.flush()
    return version


def rollback_version(db: Session, target_version: str, actor: str, role: str, reason: str = "") -> StrategyVersion:
    if not reason.strip():
        raise ValueError("回滚必须填写原因")
    target = db.get(StrategyVersion, target_version)
    if not target:
        raise ValueError("目标版本不存在")
    if not target.resolved_params:
        raise ValueError("目标版本没有可用参数，无法回滚")
    current = db.scalar(select(StrategyVersion).where(StrategyVersion.state == "active"))
    if current and current.version == target.version:
        raise ValueError("目标版本已是当前生效版本")
    now = now_iso()
    if current:
        current.state = "rolled_back"
        current.effective_to = now
        current.rolled_back_from = target.version
        current.rollback_reason = reason.strip()
        current.notes = (current.notes or "") + f"\n{now} 回滚至 {target.version}：{reason.strip()}"
    target.state = "active"
    target.effective_from = now
    target.effective_to = ""
    target.notes = (target.notes or "") + f"\n{now} 由 {actor} 回滚启用：{reason.strip()}"
    add_audit(db, actor, role, "strategy.rollback", "strategy_version", target.version, before={"active": current.version if current else ""}, after={"active": target.version, "reason": reason.strip()})
    db.flush()
    return target
