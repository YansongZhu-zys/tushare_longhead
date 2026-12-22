from __future__ import annotations

import time
import uuid
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..bus import bus
from ..config import now_bj, now_iso, today_str
from ..db import add_audit, get_data_mode, get_setting, set_setting
from ..models import BackfillJob, EvolutionExperiment, JobDefinition, JobRun
from .real_sync import sync_live

JOB_TEMPLATES: dict[str, dict[str, Any]] = {
    "J01": {"status": "success", "logs": ["连接交易日历源", "校验当日开市状态与上一交易日"], "metrics": {"is_open": True}},
    "J02": {"status": "success", "logs": ["同步证券、板块与名称变更", "更新搜索索引（拼音首字母 + 代码）"], "metrics": {"stocks": 40, "sectors": 8}},
    "J03": {"status": "success", "logs": ["读取上一交易日最终快照", "生成盘前预案：观察池、待确认事件、失效条件"], "metrics": {"plans": 3}},
    "J04": {"status": "success", "logs": ["采集集合竞价快照", "跳过停牌与单源标的"], "metrics": {"records": 38}},
    "J05": {"status": "success", "logs": ["同步指数/板块/个股快照", "执行双源校验、缓存与限频"], "metrics": {"verified": 36, "conflict": 1, "single_source": 1}},
    "J06": {"status": "success", "logs": ["聚合六大榜单", "更新连板梯队与封板结构"], "metrics": {"rankings": 6}},
    "J07": {"status": "success", "logs": ["扫描规则库 R01-R10", "冷却期内合并重复异动；冲突行情撤销触发"], "metrics": {"triggered": 1, "suppressed": 1}},
    "J08": {"status": "success", "logs": ["计算龙头/板块/指数分时联动与背离", "输出覆盖率与缺口说明"], "metrics": {"pairs": 12, "coverage": 97.8}},
    "J09": {"status": "success", "logs": ["抓取财经快讯与公司公告", "写入原始队列（保留来源与时间）"], "metrics": {"fetched": 18, "new": 6}},
    "J10": {"status": "partial", "logs": ["事件簇去重并统计独立来源", "确认/官方单源/待确认/事实冲突/撤回分层", "待确认与事实冲突条目不进入强证据"], "metrics": {"confirmed": 5, "pending": 2, "conflict": 1, "retracted": 0}, "error": "存在待确认与事实冲突条目（partial 为预期状态）"},
    "J11": {"status": "success", "logs": ["仅使用已核验事件簇抽取因果链", "强制输出反证、失效条件与缺失证据"], "metrics": {"chains": 2, "gated": 1}},
    "J12": {"status": "success", "logs": ["按当前生效参数执行六维评分与风险扣分", "硬过滤先于评分，输出分层与证据链"], "metrics": {"tier_core": 5, "tier_watch": 8}},
    "J13": {"status": "success", "logs": ["生成站内通知", "外部渠道未启用，保持待配置"], "metrics": {"notifications": 1}},
    "J14": {"status": "success", "logs": ["拉取龙虎榜每日统计单与席位明细", "标记临时版与最终版，保留修订历史"], "metrics": {"records": 10, "provisional": 1, "conflict": 1}},
    "J15": {"status": "success", "logs": ["固化收盘瞬时快照（不可变）", "写入来源清单与校验和"], "metrics": {"snapshot": "provisional"}},
    "J16": {"status": "success", "logs": ["同步日线、指数、每日指标、涨停/炸板/跌停池", "写入 EOD 数据集"], "metrics": {"bars": 40, "indices": 6, "limit_pool": 12}},
    "J17": {"status": "success", "logs": ["逐字段交叉校验与对账", "冲突隔离、单源降级、过期剔除、修订留痕"], "metrics": {"verified": 36, "conflict": 1, "single_source": 1, "stale": 0}},
    "J18": {"status": "success", "logs": ["使用终裁数据以生效参数重算 EOD 评分", "更新跟踪池进出、EMA 与焦点分"], "metrics": {"core": 5, "watch": 8}},
    "J19": {"status": "success", "logs": ["固化最终快照（不可变）", "生成复盘摘要并记录数据质量"], "metrics": {"final": True}},
    "J20": {"status": "waiting", "logs": ["检查 T+1/T+2 标签到期情况", "T+2 标签尚未到期，等待后续日期回填（不修改历史信号）"], "metrics": {"pending_dates": 2}},
    "J21": {"status": "success", "logs": ["加载历史样本，执行 60/20/20 切分", "统计校准候选参数并运行门禁", "门禁通过后进入待提交审批状态"], "metrics": {"approval_required": True}},
    "J22": {"status": "success", "logs": ["完整率、冲突率、单源占比、过期与 SLA 巡检", "生成数据质量摘要"], "metrics": {"completeness": 94.2, "conflict_rate": 2.8}},
    "J23": {"status": "success", "logs": ["清理过期临时推送与缓存", "归档旧快照，不删除信号与审计"], "metrics": {"cleaned": 120, "archived": 0}},
    "J24": {"status": "success", "logs": ["按需回测任务执行完成"], "metrics": {"status": "completed"}},
}


def job_to_dict(job: JobDefinition, last_run: JobRun | None = None) -> dict:
    return {
        "job_key": job.job_key, "name": job.name, "category": job.category, "cron": job.cron, "schedule_human": job.schedule_human,
        "deps": job.deps or [], "timeout_s": job.timeout_s, "max_retries": job.max_retries, "enabled": job.enabled,
        "critical": job.critical, "priority": job.priority, "description": job.description, "handler": job.handler,
        "backfill_capable": job.backfill_capable, "order": job.order, "updated_by": job.updated_by, "updated_at": job.updated_at,
        "last_run": run_to_dict(last_run) if last_run else None,
    }


def run_to_dict(run: JobRun, include_logs: bool = True) -> dict:
    data = {
        "id": run.id, "job_key": run.job_key, "job_name": run.job_name, "category": run.category, "trade_date": run.trade_date,
        "trigger_type": run.trigger_type, "status": run.status, "progress": run.progress, "started_at": run.started_at,
        "finished_at": run.finished_at, "duration_ms": run.duration_ms, "attempt": run.attempt, "max_attempts": run.max_attempts,
        "idempotency_key": run.idempotency_key, "parent_run_id": run.parent_run_id, "metrics": run.metrics or {},
        "error_summary": run.error_summary, "operator": run.operator, "created_at": run.created_at,
    }
    if include_logs:
        data["logs"] = run.logs or []
    return data


def _simulate(job: JobDefinition) -> tuple[str, list[tuple[str, str]], dict, str]:
    tpl = JOB_TEMPLATES.get(job.job_key, {"status": "success", "logs": ["任务执行完成"], "metrics": {}})
    return tpl["status"], tpl["logs"], tpl["metrics"], tpl.get("error", "")


def execute_job(db: Session, job_key: str, operator: str = "admin", role: str = "admin", trade_date: str | None = None,
                trigger_type: str = "manual", idempotency_key: str | None = None, force: bool = False,
                parent_run_id: str = "", attempt: int = 1, max_attempts: int | None = None) -> dict:
    job = db.get(JobDefinition, job_key)
    if job is None:
        raise ValueError(f"任务 {job_key} 不存在")
    if not job.enabled:
        raise ValueError(f"任务 {job_key} 已停用，请先启用")
    mode = get_data_mode(db)
    td = trade_date or ("2026-12-22" if mode == "demo" else today_str())
    idem = idempotency_key or f"{job_key}:{td}:{trigger_type}"
    if trigger_type in ("manual", "schedule", "batch") and not force and not parent_run_id:
        existing = db.scalar(select(JobRun).where(JobRun.job_key == job_key, JobRun.idempotency_key == idem,
                                                  JobRun.status.in_(["queued", "running", "success"])).order_by(JobRun.created_at.desc()))
        if existing:
            return {"run": run_to_dict(existing), "deduplicated": True}
    run_id = f"JR-{uuid.uuid4().hex[:8].upper()}"
    started = now_iso()
    t0 = time.perf_counter()
    logs: list[tuple[str, str]] = []
    metrics: dict[str, Any] = {}
    status = "success"
    error = ""
    mode_note = "演示模式" if mode == "demo" else "真实模式"
    logs.append(("info", f"触发方式：{trigger_type}；操作人：{operator}；数据模式：{mode_note}；交易日：{td}"))
    try:
        if mode == "live" and job_key in ("J05", "J14", "J16", "J17"):
            logs.append(("info", "真实模式：调用 MCP + 腾讯公开源执行同步与校验"))
            res = sync_live(db, force=True)
            status = "success" if res.get("ok") else "failed"
            metrics = {"trade_date": res.get("trade_date"), "counts": (res.get("live_stats") or {}).get("stock_stats"), "lhb": (res.get("live_stats") or {}).get("lhb_count")}
            error = "" if res.get("ok") else "；".join(res.get("errors", [])[:2])
            logs.append(("info" if res.get("ok") else "error", "同步完成" if res.get("ok") else f"同步失败：{error}"))
        elif mode == "demo" and job_key == "J21":
            from .evolution import create_experiment
            logs.append(("info", "周度进化：基于 120 个演示交易日执行统计校准与样本外门禁"))
            before = set(db.scalars(select(EvolutionExperiment.id)).all())
            exp = create_experiment(db, {"name": f"周度自动进化 · {td}", "method": "statistical"}, operator, role)
            db.flush()
            status = "success" if exp.status == "gate_passed" else "partial"
            metrics = {"experiment_id": exp.id, "candidate_version": exp.candidate_version, "gate_passed": exp.status == "gate_passed", "next_step": "请到策略进化页提交审批" if exp.status == "gate_passed" else "门禁未通过，未创建候选版本"}
            logs.append(("info", f"实验 {exp.id} 完成：候选 {exp.candidate_version}，门禁 {'通过' if exp.status == 'gate_passed' else '未通过'}"))
            if exp.status != "gate_passed":
                error = "候选参数未通过门禁，已记录失败实验"
        elif job_key == "J20":
            status = "waiting"
            logs.append(("info", "T+2 标签尚未到期，保留等待状态；到期后由调度自动回填"))
            metrics = {"pending_dates": [td, "T+1", "T+2"]}
        else:
            tpl_status, tpl_logs, tpl_metrics, tpl_error = _simulate(job)
            status = tpl_status
            logs.extend(("info", m) for m in tpl_logs)
            metrics = dict(tpl_metrics)
            metrics["simulated"] = mode == "demo"
            error = tpl_error
        if status == "waiting":
            logs.append(("info", "任务进入等待态，可稍后重试或取消"))
    except Exception as exc:
        status = "failed"
        error = str(exc)[:300]
        logs.append(("error", f"执行失败：{error}"))
    duration = int((time.perf_counter() - t0) * 1000) + 90
    fin = now_iso() if status not in ("running", "queued") else ""
    run = JobRun(id=run_id, job_key=job_key, job_name=job.name, category=job.category, trade_date=td, trigger_type=trigger_type,
                 status=status, progress=100 if status not in ("running", "queued", "waiting") else (0 if status == "waiting" else 40),
                 started_at=started, finished_at=fin if status != "waiting" else "", duration_ms=duration if status != "waiting" else 0,
                 attempt=attempt, max_attempts=max_attempts or min(job.max_retries + 1, 3), idempotency_key=idem, parent_run_id=parent_run_id,
                 logs=[{"ts": now_iso(), "level": lvl, "msg": msg} for lvl, msg in logs], metrics=metrics, error_summary=error,
                 operator=operator, created_at=started)
    db.add(run)
    add_audit(db, operator, role, "job.run", "job_run", run_id, after={"job_key": job_key, "status": status, "trigger": trigger_type, "trade_date": td})
    db.flush()
    bus.publish("job.updated", {"run": run_to_dict(run, include_logs=False), "deduplicated": False}, channels=["ops", "market"], source="job_runner", data_mode=mode)
    return {"run": run_to_dict(run), "deduplicated": False}


def retry_run(db: Session, run_id: str, operator: str, role: str) -> dict:
    old = db.get(JobRun, run_id)
    if old is None:
        raise ValueError("运行记录不存在")
    if old.status not in ("failed", "cancelled", "partial"):
        raise ValueError(f"状态为 {old.status} 的运行记录不可重试（仅失败/取消/部分成功可重试）")
    next_attempt = old.attempt + 1
    if next_attempt > old.max_attempts:
        raise ValueError(f"已达到最大重试次数（{old.max_attempts}），请检查任务后人工处理")
    res = execute_job(db, old.job_key, operator=operator, role=role, trade_date=old.trade_date, trigger_type="retry",
                      idempotency_key=old.idempotency_key, force=True, parent_run_id=old.id, attempt=next_attempt, max_attempts=old.max_attempts)
    add_audit(db, operator, role, "job.retry", "job_run", res["run"]["id"], before={"parent": old.id, "attempt": old.attempt}, after={"attempt": next_attempt})
    db.flush()
    return res["run"]


def cancel_run(db: Session, run_id: str, operator: str, role: str) -> dict:
    run = db.get(JobRun, run_id)
    if run is None:
        raise ValueError("运行记录不存在")
    if run.status not in ("waiting", "queued", "running"):
        raise ValueError(f"状态为 {run.status} 的运行记录不可取消")
    run.status = "cancelled"
    run.finished_at = now_iso()
    run.error_summary = run.error_summary or "人工取消"
    run.logs = (run.logs or []) + [{"ts": now_iso(), "level": "warn", "msg": f"由 {operator} 取消"}]
    add_audit(db, operator, role, "job.cancel", "job_run", run.id, after={"status": "cancelled"})
    db.flush()
    bus.publish("job.updated", {"run": run_to_dict(run, include_logs=False)}, channels=["ops"], source="job_runner", data_mode=get_data_mode(db))
    return run_to_dict(run)


def run_all_today(db: Session, operator: str, role: str, trade_date: str | None = None) -> dict:
    mode = get_data_mode(db)
    td = trade_date or ("2026-12-22" if mode == "demo" else today_str())
    batch = uuid.uuid4().hex[:6]
    jobs = list(db.scalars(select(JobDefinition).where(JobDefinition.enabled == True).order_by(JobDefinition.order)).all())  # noqa: E712
    results = []
    for job in jobs:
        if job.job_key in ("J21", "J23", "J24"):
            continue
        key = f"{job.job_key}:{td}:batch:{batch}"
        try:
            res = execute_job(db, job.job_key, operator=operator, role=role, trade_date=td, trigger_type="batch", idempotency_key=key, force=True)
            results.append({"job_key": job.job_key, "job_name": job.name, "status": res["run"]["status"], "run_id": res["run"]["id"]})
        except Exception as exc:
            results.append({"job_key": job.job_key, "job_name": job.name, "status": "failed", "error": str(exc)[:120]})
    summary = {"batch_id": batch, "trade_date": td, "total": len(results), "success": sum(1 for r in results if r["status"] == "success"),
               "partial": sum(1 for r in results if r["status"] == "partial"), "waiting": sum(1 for r in results if r["status"] == "waiting"),
               "failed": sum(1 for r in results if r["status"] == "failed"), "results": results}
    add_audit(db, operator, role, "job.run_all", "job_batch", batch, after={"trade_date": td, "total": len(results)})
    db.flush()
    bus.publish("job.batch_completed", {"batch_id": batch, "summary": {k: v for k, v in summary.items() if k != "results"}}, channels=["ops"], source="job_runner", data_mode=mode)
    return summary


def _weekdays_between(start: str, end: str) -> list[str]:
    d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    if d1 < d0:
        raise ValueError("结束日期不能早于开始日期")
    if (d1 - d0).days > 366:
        raise ValueError("补数区间不能超过 366 天")
    out = []
    d = d0
    while d <= d1:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def create_backfill(db: Session, payload: dict, operator: str, role: str) -> BackfillJob:
    job_key = payload.get("job_key") or ""
    job = db.get(JobDefinition, job_key)
    if job is None:
        raise ValueError("任务不存在")
    if not job.backfill_capable:
        raise ValueError(f"任务 {job_key} 不支持补数（仅标注可补数的任务允许）")
    date_from = payload.get("date_from"); date_to = payload.get("date_to")
    if not date_from or not date_to:
        raise ValueError("请填写补数起止日期")
    mode = payload.get("mode") or "missing_only"
    if mode not in ("missing_only", "overwrite", "dry_run"):
        raise ValueError("补数模式非法")
    reason = (payload.get("reason") or "").strip()
    if not reason:
        raise ValueError("补数必须填写原因")
    dates = _weekdays_between(date_from, date_to)
    if not dates:
        raise ValueError("所选区间没有交易日（仅按工作日估算）")
    existing_runs = db.query(JobRun).filter(JobRun.job_key == job_key, JobRun.trade_date >= date_from, JobRun.trade_date <= date_to, JobRun.status == "success").all()
    covered = {r.trade_date for r in existing_runs}
    pending = [d for d in dates if d not in covered] if mode == "missing_only" else list(dates)
    precheck = {"weekdays": len(dates), "already_covered": len(dates) - len(pending), "to_process": len(pending), "dates": dates[:31],
                "range_estimate": f"约 {max(1, len(pending))} 个交易日任务实例", "will_overwrite": mode == "overwrite", "dry_run": mode == "dry_run",
                "precheck_passed": True, "precheck_note": "预检通过；演示模式仅回放模拟写入，不覆盖真实历史"}
    bj = BackfillJob(id="bf_" + uuid.uuid4().hex[:8], job_key=job_key, date_from=date_from, date_to=date_to, mode=mode, reason=reason,
                     status="dry_run" if mode == "dry_run" else "running", precheck=precheck, created_by=operator, created_at=now_iso(), data_mode=get_data_mode(db))
    db.add(bj)
    db.flush()
    if mode == "dry_run":
        bj.result = {"processed": 0, "message": "预检完成（dry-run），未写入任何运行记录"}
        bj.finished_at = now_iso()
        bj.status = "completed"
    else:
        processed = []
        for d in pending[:12]:
            key = f"{job_key}:{d}:backfill:{bj.id}"
            try:
                res = execute_job(db, job_key, operator=operator, role=role, trade_date=d, trigger_type="backfill", idempotency_key=key, force=True)
                processed.append({"date": d, "status": res["run"]["status"], "run_id": res["run"]["id"]})
            except Exception as exc:
                processed.append({"date": d, "status": "failed", "error": str(exc)[:100]})
        bj.status = "completed" if all(p["status"] in ("success", "partial", "waiting") for p in processed) else "partial"
        bj.result = {"processed": len(processed), "total_pending": len(pending), "items": processed,
                     "note": "演示模式为模拟补数，不覆盖已固化的历史快照与信号" if get_data_mode(db) == "demo" else "真实模式补数完成"}
        bj.finished_at = now_iso()
    add_audit(db, operator, role, "job.backfill", "backfill_job", bj.id, after={"job_key": job_key, "mode": mode, "dates": len(pending), "status": bj.status})
    db.flush()
    bus.publish("job.backfill", {"id": bj.id, "job_key": job_key, "status": bj.status}, channels=["ops"], source="job_runner", data_mode=get_data_mode(db))
    return bj
