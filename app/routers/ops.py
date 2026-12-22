from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx
from apscheduler.triggers.cron import CronTrigger
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..bus import bus
from ..config import (
    AI_DAILY_BUDGET_USD, AI_ENABLED, DEMO_ALLOW_EXTERNAL_AI, DEMO_TICK_SECONDS, SCHEDULER_ENABLED, TENCENT_ENABLED, TUSHARE_MCP_ENABLED,
    TUSHARE_TOKEN, decrypt_secret, encrypt_secret, now_iso, redact_text, redact_url,
)
from ..db import add_audit, get_data_mode, get_db, get_setting, set_setting
from ..models import (
    AICall, AIPrompt, AIProvider, AIRoute, AuditLog, BackfillJob, DataSource, EvolutionExperiment, JobDefinition, JobRun, MCPServer, MCPCall,
    News, Signal, StrategyRun, User,
)
from ..security import PERMISSIONS, ROLE_LABELS, hash_password, require_permission, get_current_user, user_to_dict
from ..services.ai_gateway import DISCLAIMER, SCENARIOS, TASKS, generate_daily_brief, run_task, test_provider, usage_summary
from ..services.jobs import (
    cancel_run, create_backfill, execute_job, job_to_dict, retry_run, run_all_today, run_to_dict,
)
from ..services.mcp_client import MCPError
from ..services.real_sync import (
    MCP_COVERAGE, connect_mcp, fetch_tencent_quotes, mcp_call, mcp_status_dict, mcp_tools_total, sanitized_mcp_tools, sync_live,
    switch_data_mode, tushare_rest_call,
)
from ..services.runtime import next_run_times, runtime

router = APIRouter()


def get_user_or_ai_manage(user: User = Depends(get_current_user)) -> User:
    if "ai:manage" not in PERMISSIONS.get(user.role, []):
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": f"当前角色（{ROLE_LABELS.get(user.role, user.role)}）无权访问 AI 提示词配置"})
    return user


# ================= 定时任务 =================
@router.get("/jobs")
def jobs_overview(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    jobs = list(db.scalars(select(JobDefinition).order_by(JobDefinition.order)).all())
    nexts = next_run_times(db, jobs)
    runs = list(db.scalars(select(JobRun).order_by(JobRun.created_at.desc()).limit(400)).all())
    last_by_job: dict[str, JobRun] = {}
    for r in runs:
        last_by_job.setdefault(r.job_key, r)
    mode = get_data_mode(db)
    items = []
    for j in jobs:
        d = job_to_dict(j, last_by_job.get(j.job_key))
        d["next_run"] = nexts.get(j.job_key, "")
        d["running"] = bool(d["last_run"] and d["last_run"]["status"] in ("running", "queued"))
        items.append(d)
    status_counts: dict[str, int] = {}
    for r in runs:
        status_counts[r.status] = status_counts.get(r.status, 0) + 1
    dag = [{"from": dep, "to": j.job_key} for j in jobs for dep in (j.deps or [])]
    return {
        "mode": mode, "jobs": items, "total": len(items), "enabled": sum(1 for j in jobs if j.enabled),
        "scheduler": {"enabled": SCHEDULER_ENABLED, "auto_run_in_mode": "live" if mode == "live" else "demo(仅手动触发)",
                      "last_check": runtime.last_scheduler_check, "scheduled_runs": runtime.schedule_runs, "timezone": "Asia/Shanghai",
                      "note": "演示模式调度器不自动执行，支持手动触发与一键模拟今日全流程；真实模式按 Cron（Asia/Shanghai）自动调度。"},
        "summary": {"runs_total": len(runs), "by_status": status_counts, "recent_failed": status_counts.get("failed", 0),
                    "last_run_at": runs[0].created_at if runs else ""},
        "dag": dag, "categories": [{"key": "preopen", "label": "盘前"}, {"key": "intraday", "label": "盘中"}, {"key": "eod", "label": "收盘"},
                                   {"key": "weekly", "label": "周度进化"}, {"key": "maintenance", "label": "维护"}],
        "idempotency_note": "同一任务 + 交易日 + 触发方式默认幂等：若已有成功/运行中记录，直接返回既有运行而不重复执行；重试或强制重跑会生成新运行记录。",
    }


@router.get("/jobs/runs")
def jobs_runs(job_key: str = "", status: str = "", date: str = "", q: str = "", limit: int = 30, offset: int = 0,
              db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    cond = []
    if job_key:
        cond.append(JobRun.job_key == job_key)
    if status:
        cond.append(JobRun.status == status)
    if date:
        cond.append(JobRun.trade_date == date)
    if q:
        kw = f"%{q.strip()}%"
        cond.append(or_(JobRun.id.like(kw), JobRun.job_name.like(kw), JobRun.error_summary.like(kw), JobRun.operator.like(kw)))
    base = select(JobRun).where(*cond) if cond else select(JobRun)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(db.scalars(base.order_by(JobRun.created_at.desc()).limit(max(1, min(limit, 100))).offset(max(0, offset))).all())
    return {"items": [run_to_dict(r, include_logs=False) for r in rows], "total": total, "limit": limit, "offset": offset}


@router.get("/jobs/runs/{run_id}")
def job_run_detail(run_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    r = db.get(JobRun, run_id)
    if r is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "运行记录不存在"})
    parent = db.get(JobRun, r.parent_run_id) if r.parent_run_id else None
    children = list(db.scalars(select(JobRun).where(JobRun.parent_run_id == r.id).order_by(JobRun.created_at.asc())).all())
    job = db.get(JobDefinition, r.job_key)
    return {"run": run_to_dict(r), "job": job_to_dict(job) if job else None,
            "parent": run_to_dict(parent, include_logs=False) if parent else None,
            "children": [run_to_dict(c, include_logs=False) for c in children]}


@router.post("/jobs/run-all")
def jobs_run_all(payload: dict | None = None, db: Session = Depends(get_db), user: User = Depends(require_permission("jobs:manage"))):
    try:
        summary = run_all_today(db, user.username, user.role, (payload or {}).get("trade_date"))
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": str(exc)})
    db.commit()
    return {"ok": True, "summary": summary}


@router.post("/jobs/backfill")
def jobs_backfill_create(payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("backfill:manage"))):
    try:
        bj = create_backfill(db, payload or {}, user.username, user.role)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": str(exc)})
    db.commit()
    return {"ok": True, "backfill": _backfill_dict(bj)}


@router.get("/jobs/backfills")
def jobs_backfill_list(limit: int = 20, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = list(db.scalars(select(BackfillJob).order_by(BackfillJob.created_at.desc()).limit(max(1, min(limit, 50)))).all())
    return {"items": [_backfill_dict(b) for b in rows]}


def _backfill_dict(b: BackfillJob) -> dict:
    return {"id": b.id, "job_key": b.job_key, "date_from": b.date_from, "date_to": b.date_to, "mode": b.mode, "reason": b.reason,
            "status": b.status, "precheck": b.precheck or {}, "result": b.result or {}, "created_by": b.created_by,
            "created_at": b.created_at, "finished_at": b.finished_at, "data_mode": b.data_mode}


@router.post("/jobs/{job_key}/run")
def job_run(job_key: str, payload: dict | None = None, db: Session = Depends(get_db), user: User = Depends(require_permission("jobs:manage"))):
    payload = payload or {}
    try:
        res = execute_job(db, job_key, operator=user.username, role=user.role, trade_date=payload.get("trade_date"),
                          trigger_type="manual", idempotency_key=payload.get("idempotency_key"), force=bool(payload.get("force", False)))
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": str(exc)})
    db.commit()
    return {"ok": True, "run": res["run"], "deduplicated": res["deduplicated"]}


@router.post("/jobs/runs/{run_id}/retry")
def job_retry(run_id: str, db: Session = Depends(get_db), user: User = Depends(require_permission("jobs:manage"))):
    try:
        run = retry_run(db, run_id, user.username, user.role)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": str(exc)})
    db.commit()
    return {"ok": True, "run": run}


@router.post("/jobs/runs/{run_id}/cancel")
def job_cancel(run_id: str, db: Session = Depends(get_db), user: User = Depends(require_permission("jobs:manage"))):
    try:
        run = cancel_run(db, run_id, user.username, user.role)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": str(exc)})
    db.commit()
    return {"ok": True, "run": run}


@router.put("/jobs/{job_key}")
def job_update(job_key: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("jobs:manage"))):
    job = db.get(JobDefinition, job_key)
    if job is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "任务不存在"})
    before = {"cron": job.cron, "timeout_s": job.timeout_s, "max_retries": job.max_retries, "enabled": job.enabled}
    data = payload or {}
    if "cron" in data:
        cron = str(data["cron"] or "").strip()
        if len(cron.split()) != 5:
            raise HTTPException(status_code=422, detail={"code": "INVALID_CRON", "message": "Cron 需为标准 5 段格式（分 时 日 月 周）"})
        try:
            CronTrigger.from_crontab(cron, timezone="Asia/Shanghai")
        except Exception as exc:
            raise HTTPException(status_code=422, detail={"code": "INVALID_CRON", "message": f"Cron 表达式非法：{exc}"})
        job.cron = cron
    if "timeout_s" in data:
        try:
            t = int(data["timeout_s"])
        except Exception:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "超时时间必须为整数秒"})
        if not 10 <= t <= 3600:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "超时时间需在 10–3600 秒之间"})
        job.timeout_s = t
    if "max_retries" in data:
        try:
            r = int(data["max_retries"])
        except Exception:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "最大重试次数必须为整数"})
        if not 0 <= r <= 5:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "最大重试次数需在 0–5 之间"})
        job.max_retries = r
    if "enabled" in data:
        job.enabled = bool(data["enabled"])
    job.updated_by = user.username
    job.updated_at = now_iso()
    after = {"cron": job.cron, "timeout_s": job.timeout_s, "max_retries": job.max_retries, "enabled": job.enabled}
    add_audit(db, user.username, user.role, "job.update", "job_definition", job_key, before=before, after=after)
    db.commit()
    bus.publish("job.updated", {"job_key": job_key, "cron": job.cron, "enabled": job.enabled}, channels=["ops"], source="api", data_mode=get_data_mode(db))
    return {"ok": True, "job": job_to_dict(job), "next_run": next_run_times(db, [job]).get(job_key, "")}


# ================= AI 接口配置 =================
def _provider_dict(p: AIProvider) -> dict:
    configured = bool(p.api_key_cipher) or p.key_source == "mock"
    return {
        "id": p.id, "name": p.name, "provider_type": p.provider_type, "base_url": p.base_url if p.key_source != "mock" else "mock://local",
        "default_model": p.default_model, "models": p.models or [], "timeout_s": p.timeout_s, "max_tokens": p.max_tokens,
        "temperature": p.temperature, "enabled": p.enabled, "health": p.health, "last_test_at": p.last_test_at,
        "last_latency_ms": p.last_latency_ms, "last_error": p.last_error, "priority": p.priority, "daily_budget": p.daily_budget,
        "currency": p.currency, "input_price": p.input_price, "output_price": p.output_price, "data_policy": p.data_policy,
        "key_source": p.key_source, "key_configured": configured, "key_last4": p.key_last4,
        "key_mask": ("••••••••" + p.key_last4) if p.api_key_cipher and p.key_last4 else ("无需密钥（Mock）" if p.key_source == "mock" else "未配置"),
        "created_at": p.created_at, "updated_at": p.updated_at,
    }


def _route_dict(r: AIRoute) -> dict:
    return {"task": r.task, "name": r.name, "description": r.description, "primary_provider_id": r.primary_provider_id,
            "primary_model": r.primary_model, "backup_provider_id": r.backup_provider_id, "backup_model": r.backup_model,
            "timeout_s": r.timeout_s, "max_tokens": r.max_tokens, "temperature": r.temperature, "enabled": r.enabled,
            "version": r.version, "daily_budget": r.daily_budget, "fallback": r.fallback, "priority": r.priority,
            "updated_at": r.updated_at, "required": (TASKS.get(r.task) or {}).get("required", []),
            "task_description": (TASKS.get(r.task) or {}).get("description", "")}


def _prompt_dict(p: AIPrompt) -> dict:
    return {"id": p.id, "prompt_id": p.prompt_id, "task": p.task, "version": p.version, "status": p.status,
            "system_prompt": p.system_prompt, "user_template": p.user_template, "variables": p.variables or [],
            "output_schema": p.output_schema or {}, "changelog": p.changelog, "test_result": p.test_result or {},
            "created_by": p.created_by, "created_at": p.created_at, "updated_by": p.updated_by, "updated_at": p.updated_at,
            "required": (TASKS.get(p.task) or {}).get("required", [])}


def _call_dict(c: AICall) -> dict:
    return {"id": c.id, "trace_id": c.trace_id, "task": c.task, "related_object": c.related_object, "provider_id": c.provider_id,
            "provider_name": c.provider_name, "model": c.model, "prompt_version": c.prompt_version, "status": c.status,
            "http_status": c.http_status, "latency_ms": c.latency_ms, "prompt_tokens": c.prompt_tokens, "completion_tokens": c.completion_tokens,
            "cost": c.cost, "attempt": c.attempt, "degraded": c.degraded, "fallback_from": c.fallback_from, "error_code": c.error_code,
            "error_message": c.error_message, "validation_errors": c.validation_errors or [], "input_preview": c.input_preview,
            "output_preview": c.output_preview, "cache_hit": c.cache_hit, "operator": c.operator, "created_at": c.created_at, "data_mode": c.data_mode}


def _mcp_call_dict(c: MCPCall) -> dict:
    return {"id": c.id, "server_id": c.server_id, "tool": c.tool, "arguments_preview": c.arguments_preview or {}, "purpose": c.purpose,
            "status": c.status, "latency_ms": c.latency_ms, "rows": c.rows, "error": c.error, "data_mode": c.data_mode, "created_at": c.created_at}


def _mcp_full_status(db: Session) -> dict:
    row = db.get(MCPServer, "tushareMcp")
    base = mcp_status_dict(row)
    base["tools_total"] = mcp_tools_total(row)
    base["token_masked"] = "••••••••" + row.token_mask if row and row.token_mask else ""
    base["env_enabled"] = TUSHARE_MCP_ENABLED
    base["preferred"] = True
    return base


@router.get("/ai/overview")
def ai_overview(db: Session = Depends(get_db), user: User = Depends(require_permission("ai:manage"))):
    providers = list(db.scalars(select(AIProvider).order_by(AIProvider.priority)).all())
    routes = list(db.scalars(select(AIRoute).order_by(AIRoute.priority, AIRoute.task)).all())
    prompts = list(db.scalars(select(AIPrompt).order_by(AIPrompt.task, AIPrompt.created_at.desc())).all())
    calls = list(db.scalars(select(AICall).order_by(AICall.created_at.desc()).limit(15)).all())
    mcp_row = db.get(MCPServer, "tushareMcp")
    probe = get_setting(db, "mcp_startup_probe", {}) or {}
    usage = usage_summary(db)
    return {
        "providers": [_provider_dict(p) for p in providers], "routes": [_route_dict(r) for r in routes],
        "tasks": [{"key": k, **{kk: vv for kk, vv in v.items() if kk in ("name", "description", "fallback", "required", "cache_ttl_min")}} for k, v in TASKS.items()],
        "prompts": [_prompt_dict(p) for p in prompts],
        "prompt_groups": [{"task": k, "name": v["name"], "items": [_prompt_dict(p) for p in prompts if p.task == k]} for k, v in TASKS.items()],
        "scenarios": SCENARIOS, "usage": usage, "recent_calls": [_call_dict(c) for c in calls],
        "mcp": _mcp_full_status(db), "mcp_startup_probe": probe, "mcp_whitelist": sorted(MCP_MANUAL_WHITELIST),
        "mcp_coverage": (mcp_row.capabilities if mcp_row and mcp_row.capabilities else MCP_COVERAGE), "mcp_tools": sanitized_mcp_tools(mcp_row, limit=300),
        "mcp_recent_calls": [_mcp_call_dict(c) for c in db.scalars(select(MCPCall).order_by(MCPCall.created_at.desc()).limit(15)).all()],
        "settings": {
            "ai_enabled": AI_ENABLED, "allow_external_ai_in_demo": bool(get_setting(db, "allow_external_ai_in_demo", False)),
            "env_allow_external": DEMO_ALLOW_EXTERNAL_AI, "ai_daily_budget_usd": float(get_setting(db, "ai_daily_budget_usd", AI_DAILY_BUDGET_USD)),
            "data_mode": get_data_mode(db), "cache_enabled": bool(get_setting(db, "ai_cache_enabled", True)),
        },
        "disclaimer": DISCLAIMER,
        "security_note": "API Key 与 MCP 令牌仅写入时提交，加密存储或仅存本地 .env；本接口及所有前端页面只返回掩码/末四位，绝不回显密钥明文或密文。",
    }


def _validate_provider_payload(data: dict, creating: bool) -> dict:
    out: dict[str, Any] = {}
    if creating:
        pid = str(data.get("id") or "").strip().lower()
        if not pid or not all(c.isalnum() or c in "_-" for c in pid) or len(pid) > 40:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "提供方 ID 需为 1–40 位字母/数字/下划线/短横线"})
        out["id"] = pid
        out["name"] = str(data.get("name") or pid).strip()[:96]
        out["provider_type"] = str(data.get("provider_type") or "openai_compatible")
        out["default_model"] = str(data.get("default_model") or "gpt-4o-mini").strip()[:96]
    if "name" in data:
        n = str(data["name"] or "").strip()
        if not n:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "名称不能为空"})
        out["name"] = n[:96]
    if "base_url" in data:
        u = str(data["base_url"] or "").strip()
        if not (u.startswith("http://") or u.startswith("https://") or u.startswith("mock://")):
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "Base URL 需以 http://、https:// 或 mock:// 开头"})
        if any(s in u.lower() for s in ("token=", "api_key=", "key=")):
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "Base URL 中不得包含密钥或 token 参数"})
        out["base_url"] = u[:256]
    if "default_model" in data:
        m = str(data["default_model"] or "").strip()
        if not m:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "默认模型不能为空"})
        out["default_model"] = m[:96]
    if "models" in data:
        v = data["models"]
        if isinstance(v, str):
            v = [x.strip() for x in v.split(",") if x.strip()]
        if not isinstance(v, list):
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "models 必须为数组或逗号分隔字符串"})
        out["models"] = [str(x)[:96] for x in v][:20]
    for key, lo, hi, is_int in (("timeout_s", 2, 120, True), ("max_tokens", 64, 8192, True), ("temperature", 0, 1.5, False),
                                ("daily_budget", 0, 1000, False), ("input_price", 0, 1000, False), ("output_price", 0, 1000, False), ("priority", 1, 99, True)):
        if key in data:
            try:
                val = int(data[key]) if is_int else float(data[key])
            except Exception:
                raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": f"{key} 必须为数字"})
            if not lo <= val <= hi:
                raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": f"{key} 超出允许范围 [{lo}, {hi}]"})
            out[key] = val
    if "enabled" in data:
        out["enabled"] = bool(data["enabled"])
    if "data_policy" in data:
        out["data_policy"] = str(data["data_policy"])[:32]
    return out


@router.post("/ai/providers")
def ai_provider_create(payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("ai:manage"))):
    data = payload or {}
    out = _validate_provider_payload(data, creating=True)
    if db.get(AIProvider, out["id"]) is not None:
        raise HTTPException(status_code=409, detail={"code": "ALREADY_EXISTS", "message": "提供方 ID 已存在"})
    api_key = str(data.get("api_key") or "").strip()
    is_mock = out.get("base_url", "").startswith("mock://") or out.get("provider_type") == "mock"
    p = AIProvider(
        id=out.pop("id"), name=out.pop("name"), provider_type="mock" if is_mock else out.pop("provider_type", "openai_compatible"),
        base_url=out.pop("base_url", "mock://local" if is_mock else "https://api.openai.com/v1"), default_model=out.pop("default_model", "mock-finance-1"),
        models=out.pop("models", []), timeout_s=out.pop("timeout_s", 20), max_tokens=out.pop("max_tokens", 1000), temperature=out.pop("temperature", 0.2),
        daily_budget=out.pop("daily_budget", 5.0), input_price=out.pop("input_price", 0.0), output_price=out.pop("output_price", 0.0),
        priority=out.pop("priority", 10), enabled=out.pop("enabled", True), data_policy=out.pop("data_policy", "external"),
        key_source="mock" if is_mock else ("db" if api_key else "none"), health="healthy" if is_mock else ("untested" if api_key else "unconfigured"),
        api_key_cipher="" if is_mock or not api_key else encrypt_secret(api_key), key_last4="" if is_mock or not api_key else api_key[-4:],
        created_at=now_iso(), updated_at=now_iso(),
    )
    db.add(p)
    add_audit(db, user.username, user.role, "ai.provider_created", "ai_provider", p.id,
              after={"name": p.name, "base_url": p.base_url, "model": p.default_model, "key_configured": bool(p.api_key_cipher), "key_last4": p.key_last4})
    db.commit()
    return {"ok": True, "provider": _provider_dict(p)}


@router.put("/ai/providers/{pid}")
def ai_provider_update(pid: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("ai:manage"))):
    p = db.get(AIProvider, pid)
    if p is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "AI 提供方不存在"})
    data = payload or {}
    before = {"name": p.name, "base_url": p.base_url, "default_model": p.default_model, "enabled": p.enabled, "clear_key": False}
    out = _validate_provider_payload({k: v for k, v in data.items() if k not in ("id", "provider_type")}, creating=False)
    if p.key_source == "mock":
        # mock provider only allows display name / enabled / priority / budget tweaks
        out.pop("base_url", None)
    for k, v in out.items():
        setattr(p, k, v)
    api_key = str(data.get("api_key") or "").strip()
    if api_key:
        if p.key_source == "mock":
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "演示 Mock 提供方无需 API Key"})
        if len(api_key) < 8:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "API Key 长度过短（至少 8 位）"})
        p.api_key_cipher = encrypt_secret(api_key)
        p.key_last4 = api_key[-4:]
        p.key_source = "db"
        p.health = "untested"
        p.last_error = ""
    elif data.get("clear_key") and p.key_source != "mock":
        p.api_key_cipher = ""
        p.key_last4 = ""
        p.key_source = "none"
        p.health = "unconfigured"
        before["clear_key"] = True
    p.updated_at = now_iso()
    add_audit(db, user.username, user.role, "ai.provider_updated", "ai_provider", pid, before=before,
              after={"name": p.name, "base_url": p.base_url, "default_model": p.default_model, "enabled": p.enabled,
                     "key_updated": bool(api_key), "key_cleared": bool(data.get("clear_key")), "key_last4": p.key_last4})
    db.commit()
    return {"ok": True, "provider": _provider_dict(p)}


@router.post("/ai/providers/{pid}/test")
def ai_provider_test(pid: str, db: Session = Depends(get_db), user: User = Depends(require_permission("ai:manage"))):
    p = db.get(AIProvider, pid)
    if p is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "AI 提供方不存在"})
    res = test_provider(db, p, operator=user.username)
    add_audit(db, user.username, user.role, "ai.provider_test", "ai_provider", pid, after={"ok": res["ok"], "mode": res["mode"], "latency_ms": res.get("latency_ms", 0)},
              result="ok" if res["ok"] else "failed")
    db.commit()
    return {"ok": res["ok"], "result": res, "provider": _provider_dict(p)}


@router.put("/ai/routes/{task}")
def ai_route_update(task: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("ai:manage"))):
    if task not in TASKS:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "未知 AI 任务"})
    r = db.get(AIRoute, task)
    if r is None:
        r = AIRoute(task=task, name=TASKS[task]["name"], description=TASKS[task]["description"], fallback=TASKS[task]["fallback"])
        db.add(r)
    data = payload or {}
    before = {"primary_provider_id": r.primary_provider_id, "primary_model": r.primary_model, "backup_provider_id": r.backup_provider_id,
              "backup_model": r.backup_model, "enabled": r.enabled, "timeout_s": r.timeout_s, "max_tokens": r.max_tokens,
              "temperature": r.temperature, "daily_budget": r.daily_budget, "version": r.version}
    if "primary_provider_id" in data:
        pid = str(data["primary_provider_id"] or "")
        if pid and db.get(AIProvider, pid) is None:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "主提供方不存在"})
        r.primary_provider_id = pid
    if "backup_provider_id" in data:
        bid = str(data["backup_provider_id"] or "")
        if bid and db.get(AIProvider, bid) is None:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "备用提供方不存在"})
        if bid and bid == r.primary_provider_id:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "备用提供方不能与主提供方相同"})
        r.backup_provider_id = bid
    for key in ("primary_model", "backup_model"):
        if key in data:
            setattr(r, key, str(data[key] or "").strip()[:96])
    if "enabled" in data:
        r.enabled = bool(data["enabled"])
    for key, lo, hi, is_int in (("timeout_s", 2, 120, True), ("max_tokens", 64, 8192, True), ("temperature", 0, 1.5, False), ("daily_budget", 0, 1000, False)):
        if key in data:
            try:
                val = int(data[key]) if is_int else float(data[key])
            except Exception:
                raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": f"{key} 必须为数字"})
            if not lo <= val <= hi:
                raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": f"{key} 超出允许范围 [{lo}, {hi}]"})
            setattr(r, key, val)
    r.version = (r.version or 1) + 1
    r.updated_at = now_iso()
    after = {"primary_provider_id": r.primary_provider_id, "primary_model": r.primary_model, "backup_provider_id": r.backup_provider_id,
             "backup_model": r.backup_model, "enabled": r.enabled, "timeout_s": r.timeout_s, "max_tokens": r.max_tokens,
             "temperature": r.temperature, "daily_budget": r.daily_budget, "version": r.version}
    add_audit(db, user.username, user.role, "ai.route_updated", "ai_route", task, before=before, after=after)
    db.commit()
    return {"ok": True, "route": _route_dict(r)}


def _prompt_test_payload(db: Session, task: str) -> dict:
    if task == "ai.news_classify":
        n = db.get(News, "N003") or db.scalar(select(News).where(News.status == "confirmed").order_by(News.published_at.desc()))
        if n is None:
            raise HTTPException(status_code=422, detail={"code": "NO_SAMPLE", "message": "暂无可用于测试的资讯样本"})
        return {"title": n.title, "source": n.source, "status": n.status, "content": n.content or n.summary, "summary": n.summary,
                "entities": n.entities or [], "facts": n.facts or [], "sentiment": n.sentiment, "importance": n.importance}
    if task == "ai.causal_extract":
        rows = list(db.scalars(select(News).where(News.id.in_(["N003", "N012"])).order_by(News.id)).all())
        if not rows:
            rows = list(db.scalars(select(News).where(News.status.in_(["confirmed", "official_single"])).order_by(News.published_at.desc()).limit(2)).all())
        if not rows:
            raise HTTPException(status_code=422, detail={"code": "NO_SAMPLE", "message": "暂无可用于测试的已核验资讯样本"})
        news = [{"id": n.id, "title": n.title, "summary": n.summary, "status": n.status, "source": n.source, "published_at": n.published_at,
                 "independent_sources": n.independent_sources} for n in rows]
        title = rows[0].title
        return {"cluster_title": title, "news": news, "entity_map": "BK1003=人工智能; 300106=极光机器人", "sector_code": "BK1003", "sector_label": "人工智能",
                "stock_code": "300106", "stock_label": "极光机器人",
                "nodes": [{"id": "e1", "type": "event", "label": title[:30], "entity_id": rows[0].id},
                          {"id": "s1", "type": "sector", "label": "人工智能", "entity_id": "BK1003"},
                          {"id": "k1", "type": "stock", "label": "极光机器人", "entity_id": "300106"}]}
    if task == "ai.strategy_explain":
        run = db.scalar(select(StrategyRun).where(StrategyRun.data_mode == "demo").order_by(StrategyRun.trade_date.desc(), StrategyRun.created_at.desc()))
        sig = db.scalar(select(Signal).where(Signal.run_id == run.id, Signal.rank > 0).order_by(Signal.rank.asc())) if run else None
        if sig is None:
            raise HTTPException(status_code=422, detail={"code": "NO_SAMPLE", "message": "暂无策略信号样本，请先计算评分"})
        return {"signal": {"code": sig.code, "stock_name": sig.stock_name, "tier": sig.tier, "rank": sig.rank, "score": sig.score,
                           "confidence": sig.confidence, "risk_deduction": sig.risk_deduction, "risk_flags": sig.risk_flags or [],
                           "key_reasons": sig.key_reasons or [], "invalidation": sig.invalidation or [], "score_breakdown": sig.score_breakdown or {}}}
    if task == "ai.daily_brief":
        return {"trade_date": "2026-12-22", "headline": "2026-12-22 复盘：人工智能板块领涨，情绪阶段「扩散」",
                "market_summary": "主要指数分化，涨停家数维持高位，连板梯队完整，炸板率可控。",
                "hot_sectors": ["人工智能 +3.5%（涨停 4 家）", "人形机器人 +2.8%（涨停 3 家）"], "watch_points": ["极光机器人（300106）核心 · 评分 78.5 · 置信度 82%"],
                "risk_alerts": ["行情主辅源冲突标的已隔离，不进入榜单", "高位股在退潮阶段可能快速回撤"], "strategy_note": "策略按当前生效版本运行，仅作研究跟踪。",
                "disclaimer": DISCLAIMER}
    if task == "ai.evolve_hypothesis":
        exp = db.scalar(select(EvolutionExperiment).order_by(EvolutionExperiment.created_at.desc()))
        return {"experiment": {"id": exp.id if exp else "EXP-DEMO", "base_version": exp.base_version if exp else "v1.2.0",
                               "candidate_version": exp.candidate_version if exp else "v1.3.0", "sample_count": exp.sample_count if exp else 3200,
                               "total_days": exp.total_days if exp else 100, "split": exp.split if exp else {}, "diff": exp.diff if exp else [],
                               "gates_passed": (exp.gates or {}).get("passed") if exp else True}}
    raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "未知任务"})


@router.get("/ai/prompts")
def ai_prompts(task: str = "", db: Session = Depends(get_db), user: User = Depends(get_user_or_ai_manage)):
    q = select(AIPrompt).order_by(AIPrompt.task, AIPrompt.created_at.desc())
    if task:
        q = q.where(AIPrompt.task == task)
    rows = list(db.scalars(q).all())
    return {"items": [_prompt_dict(p) for p in rows], "total": len(rows),
            "templates_note": "提示词修改只能通过新建草稿 → 测试通过 → 发布生效，旧发布版本自动标记 retired；支持回滚到上一发布版本。"}


@router.get("/ai/prompts/{prompt_row_id}")
def ai_prompt_detail(prompt_row_id: str, db: Session = Depends(get_db), user: User = Depends(get_user_or_ai_manage)):
    p = db.get(AIPrompt, prompt_row_id)
    if p is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "提示词不存在"})
    return {"prompt": _prompt_dict(p), "task_spec": TASKS.get(p.task, {})}


@router.post("/ai/prompts")
def ai_prompt_create(payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("ai:manage"))):
    data = payload or {}
    task = str(data.get("task") or "")
    if task not in TASKS:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "未知任务"})
    system_prompt = str(data.get("system_prompt") or "").strip()
    user_template = str(data.get("user_template") or "").strip()
    if len(system_prompt) < 10 or len(user_template) < 10:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "系统提示词与用户模板均不能少于 10 个字符"})
    n = db.query(AIPrompt).filter(AIPrompt.task == task).count()
    prompt_id = str(data.get("prompt_id") or task.split(".", 1)[-1])[:48]
    version = str(data.get("version") or f"v1.{n}-draft")[:16]
    rid = f"{prompt_id}:{version}"
    if db.get(AIPrompt, rid) is not None:
        raise HTTPException(status_code=409, detail={"code": "ALREADY_EXISTS", "message": "同名同版本提示词已存在"})
    variables = data.get("variables") or list(TASKS[task].get("required", []))
    p = AIPrompt(id=rid, prompt_id=prompt_id, task=task, version=version, status="draft", system_prompt=system_prompt, user_template=user_template,
                 variables=variables, output_schema={"required": TASKS[task]["required"]}, changelog=str(data.get("changelog") or "新建草稿")[:300],
                 test_result={}, created_by=user.username, created_at=now_iso(), updated_by=user.username, updated_at=now_iso())
    db.add(p)
    add_audit(db, user.username, user.role, "ai.prompt_created", "ai_prompt", rid, after={"task": task, "version": version})
    db.commit()
    return {"ok": True, "prompt": _prompt_dict(p)}


@router.put("/ai/prompts/{prompt_row_id}")
def ai_prompt_update(prompt_row_id: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("ai:manage"))):
    p = db.get(AIPrompt, prompt_row_id)
    if p is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "提示词不存在"})
    if p.status == "published":
        raise HTTPException(status_code=409, detail={"code": "PUBLISHED_READONLY", "message": "已发布提示词不可直接修改，请新建草稿版本"})
    data = payload or {}
    before = {"system_prompt": p.system_prompt[:80], "user_template": p.user_template[:80], "changelog": p.changelog}
    if "system_prompt" in data:
        v = str(data["system_prompt"] or "").strip()
        if len(v) < 10:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "系统提示词不能少于 10 个字符"})
        p.system_prompt = v
    if "user_template" in data:
        v = str(data["user_template"] or "").strip()
        if len(v) < 10:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "用户模板不能少于 10 个字符"})
        p.user_template = v
    if "changelog" in data:
        p.changelog = str(data["changelog"] or "")[:300]
    if "variables" in data and isinstance(data["variables"], list):
        p.variables = [str(x) for x in data["variables"]][:20]
    p.test_result = {}
    p.updated_by = user.username
    p.updated_at = now_iso()
    add_audit(db, user.username, user.role, "ai.prompt_updated", "ai_prompt", prompt_row_id, before=before,
              after={"system_prompt": p.system_prompt[:80], "user_template": p.user_template[:80], "changelog": p.changelog})
    db.commit()
    return {"ok": True, "prompt": _prompt_dict(p), "note": "内容已更新，需重新测试通过后才能发布。"}


@router.post("/ai/prompts/{prompt_row_id}/test")
def ai_prompt_test(prompt_row_id: str, payload: dict | None = None, db: Session = Depends(get_db), user: User = Depends(require_permission("ai:manage"))):
    p = db.get(AIPrompt, prompt_row_id)
    if p is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "提示词不存在"})
    data = payload or {}
    scenario = str(data.get("scenario") or "normal")
    if scenario not in [s["key"] for s in SCENARIOS]:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "未知测试场景"})
    task_payload = _prompt_test_payload(db, p.task)
    res = run_task(db, p.task, task_payload, related_object=f"prompt:{p.id}", operator=user.username, scenario=scenario, prompt=p, use_cache=False)
    passed = bool(res.get("data") is not None and not res.get("validation_errors"))
    p.test_result = {"passed": passed, "tested_at": now_iso(), "scenario": scenario, "status": res.get("status"), "degraded": res.get("degraded"),
                     "model": res.get("model"), "provider": res.get("provider"), "prompt_version": res.get("prompt_version"),
                     "validation_errors": res.get("validation_errors") or [], "attempts": res.get("attempts"), "call_id": res.get("call_id"),
                     "degrade_reason": res.get("degrade_reason", ""), "output": res.get("data"), "operator": user.username}
    p.updated_by = user.username
    p.updated_at = now_iso()
    add_audit(db, user.username, user.role, "ai.prompt_tested", "ai_prompt", prompt_row_id, after={"passed": passed, "scenario": scenario, "status": res.get("status")})
    db.commit()
    return {"ok": True, "passed": passed, "test_result": p.test_result, "prompt": _prompt_dict(p),
            "ai": {k: res.get(k) for k in ("status", "degraded", "provider", "model", "label", "attempts", "validation_errors", "degrade_reason", "call_id")}}


@router.post("/ai/prompts/{prompt_row_id}/publish")
def ai_prompt_publish(prompt_row_id: str, db: Session = Depends(get_db), user: User = Depends(require_permission("ai:manage"))):
    p = db.get(AIPrompt, prompt_row_id)
    if p is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "提示词不存在"})
    if p.status == "published":
        return {"ok": True, "prompt": _prompt_dict(p), "note": "已是发布版本"}
    tr = p.test_result or {}
    if not tr.get("passed"):
        raise HTTPException(status_code=409, detail={"code": "TEST_REQUIRED", "message": "发布前必须先测试通过（结构化输出校验无错误）"})
    old = list(db.scalars(select(AIPrompt).where(AIPrompt.task == p.task, AIPrompt.status == "published")).all())
    retired = []
    for o in old:
        if o.id != p.id:
            o.status = "retired"
            o.updated_at = now_iso()
            retired.append(o.id)
    p.status = "published"
    p.updated_by = user.username
    p.updated_at = now_iso()
    add_audit(db, user.username, user.role, "ai.prompt_published", "ai_prompt", prompt_row_id, before={"published": [o.id for o in old]},
              after={"published": p.id, "retired": retired, "test_scenario": tr.get("scenario")})
    db.commit()
    bus.publish("ai.prompt_published", {"task": p.task, "prompt_id": p.id, "version": p.version}, channels=["ops"], source="api", data_mode=get_data_mode(db))
    return {"ok": True, "prompt": _prompt_dict(p), "retired": retired}


@router.post("/ai/prompts/{prompt_row_id}/rollback")
def ai_prompt_rollback(prompt_row_id: str, db: Session = Depends(get_db), user: User = Depends(require_permission("ai:manage"))):
    target = db.get(AIPrompt, prompt_row_id)
    if target is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "提示词不存在"})
    if target.status == "published":
        raise HTTPException(status_code=409, detail={"code": "INVALID_STATE", "message": "目标版本已是当前发布版本"})
    if not (target.test_result or {}).get("passed"):
        raise HTTPException(status_code=409, detail={"code": "TEST_REQUIRED", "message": "目标版本没有通过的测试记录，不能发布"})
    old = list(db.scalars(select(AIPrompt).where(AIPrompt.task == target.task, AIPrompt.status == "published")).all())
    for o in old:
        o.status = "retired"
        o.updated_at = now_iso()
    target.status = "published"
    target.updated_by = user.username
    target.updated_at = now_iso()
    add_audit(db, user.username, user.role, "ai.prompt_rollback", "ai_prompt", prompt_row_id,
              before={"published": [o.id for o in old]}, after={"published": target.id})
    db.commit()
    return {"ok": True, "prompt": _prompt_dict(target), "retired": [o.id for o in old if o.id != target.id]}


@router.get("/ai/calls")
def ai_calls(task: str = "", status: str = "", degraded: str = "", q: str = "", limit: int = 30, offset: int = 0,
             db: Session = Depends(get_db), user: User = Depends(require_permission("ai:manage"))):
    cond = []
    if task:
        cond.append(AICall.task == task)
    if status:
        cond.append(AICall.status == status)
    if degraded in ("true", "false"):
        cond.append(AICall.degraded == (degraded == "true"))
    if q:
        kw = f"%{q.strip()}%"
        cond.append(or_(AICall.related_object.like(kw), AICall.model.like(kw), AICall.provider_name.like(kw), AICall.id.like(kw)))
    base = select(AICall).where(*cond) if cond else select(AICall)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(db.scalars(base.order_by(AICall.created_at.desc()).limit(max(1, min(limit, 100))).offset(max(0, offset))).all())
    return {"items": [_call_dict(c) for c in rows], "total": total, "limit": limit, "offset": offset}


@router.get("/ai/usage")
def ai_usage(db: Session = Depends(get_db), user: User = Depends(require_permission("ai:manage"))):
    u = usage_summary(db)
    all_total = db.query(AICall).count()
    u["all_time_calls"] = all_total
    u["global_budget"] = float(get_setting(db, "ai_daily_budget_usd", AI_DAILY_BUDGET_USD))
    u["budget_used_pct"] = round(u["total_used"] / max(u["global_budget"], 0.0001) * 100, 1)
    u["by_status"] = {s: n for s, n in db.query(AICall.status, func.count(AICall.id)).group_by(AICall.status).all()}
    u["data_mode"] = get_data_mode(db)
    return u


@router.get("/ai/mcp")
def ai_mcp_status(q: str = "", limit: int = 60, db: Session = Depends(get_db), user: User = Depends(require_permission("ai:manage"))):
    row = db.get(MCPServer, "tushareMcp")
    status = _mcp_full_status(db)
    tools = sanitized_mcp_tools(row, keyword=q, limit=max(1, min(limit, 300)))
    return {
        "status": status, "capabilities": row.capabilities if row and row.capabilities else MCP_COVERAGE,
        "coverage": MCP_COVERAGE, "tools": tools, "tools_total": mcp_tools_total(row), "filtered": len(tools),
        "tools_note": "工具清单来自启动时 initialize + tools/list 的真实返回并持久化；可按名称/描述筛选。",
        "startup_probe": get_setting(db, "mcp_startup_probe", {}) or {},
        "recent_calls": [_mcp_call_dict(c) for c in db.scalars(select(MCPCall).order_by(MCPCall.created_at.desc()).limit(15)).all()],
        "call_stats": {s: n for s, n in db.query(MCPCall.status, func.count(MCPCall.id)).group_by(MCPCall.status).all()},
        "whitelist": sorted(MCP_MANUAL_WHITELIST),
        "security": {"token_source": "本地 .env（TUSHARE_MCP_URL / TUSHARE_MCP_TOKEN），不入库、不入日志、不回显", "token_mask": status.get("token_masked", "")},
        "catalog_file": "configs/mcp_tools_catalog.json",
    }


MCP_MANUAL_WHITELIST = {
    "index_daily", "daily", "daily_basic", "limit_list_d", "limit_step", "top_list", "top_inst", "dc_index", "dc_member",
    "trade_cal", "stock_basic", "stk_limit", "index_basic", "moneyflow",
}


@router.post("/ai/mcp/test")
def ai_mcp_test(db: Session = Depends(get_db), user: User = Depends(require_permission("mcp:manage"))):
    ok, err = connect_mcp(db, force=True)
    row = db.get(MCPServer, "tushareMcp")
    status = _mcp_full_status(db)
    add_audit(db, user.username, user.role, "mcp.test", "mcp_server", "tushareMcp", after={"ok": ok, "tool_count": status.get("tool_count", 0),
                                                                                              "status": status.get("status")}, result="ok" if ok else "failed")
    db.commit()
    bus.publish("mcp.updated", {"connected": ok, "tool_count": status.get("tool_count", 0), "status": status.get("status")}, channels=["ops"], source="api", data_mode=get_data_mode(db))
    return {"ok": ok, "connected": ok, "error": "" if ok else redact_text(str(err))[:300], "status": status,
            "capabilities": row.capabilities if row else {}, "message": "MCP 连接成功，已完成 initialize 与 tools/list" if ok else "MCP 不可用，真实数据不可用时会自动降级到演示数据"}


@router.post("/ai/mcp/call")
def ai_mcp_call(payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("mcp:manage"))):
    data = payload or {}
    tool = str(data.get("tool") or "").strip()
    args = data.get("arguments") or {}
    if tool not in MCP_MANUAL_WHITELIST:
        raise HTTPException(status_code=403, detail={"code": "TOOL_NOT_ALLOWED", "message": f"工具 {tool} 不在手动测试白名单中，仅允许只读行情类工具"})
    if not isinstance(args, dict):
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "arguments 必须为对象"})
    if any(k.lower() in ("token", "api_key", "secret", "password") for k in args):
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "arguments 不得包含凭证字段"})
    started = time.perf_counter()
    try:
        result = mcp_call(db, tool, args, purpose="manual.test", data_mode="live")
        rows = result if isinstance(result, list) else (result.get("items") if isinstance(result, dict) and isinstance(result.get("items"), list) else ([result] if result is not None else []))
        rows = [r for r in rows if isinstance(r, dict)]
        total = len(rows)
        cols: list[str] = []
        for r in rows[:5]:
            for k in r.keys():
                if k not in cols:
                    cols.append(k)
        latency = int((time.perf_counter() - started) * 1000)
        add_audit(db, user.username, user.role, "mcp.call", "mcp_server", "tushareMcp", after={"tool": tool, "arguments": args, "rows": total, "latency_ms": latency})
        db.commit()
        status = _mcp_full_status(db)
        return {"ok": True, "tool": tool, "arguments": args, "total": total, "columns": cols[:24], "preview": rows[:20], "latency_ms": latency,
                "at": now_iso(), "status": status, "truncated": total > 20}
    except MCPError as exc:
        msg = redact_text(str(exc))[:300]
        add_audit(db, user.username, user.role, "mcp.call", "mcp_server", "tushareMcp", after={"tool": tool, "arguments": args, "error": msg}, result="failed")
        db.commit()
        return {"ok": False, "tool": tool, "arguments": args, "error": msg, "total": 0, "preview": [], "columns": [], "status": _mcp_full_status(db),
                "message": "工具调用失败（可能无该接口权限或网络不可用）；不影响系统其他功能"}


@router.post("/ai/mock/run")
def ai_mock_run(payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("ai:manage"))):
    data = payload or {}
    task = str(data.get("task") or "ai.causal_extract")
    scenario = str(data.get("scenario") or "normal")
    if task not in TASKS:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "未知任务"})
    if scenario not in [s["key"] for s in SCENARIOS]:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "未知场景"})
    mock = db.get(AIProvider, "mock")
    if mock is None:
        mock = db.scalar(select(AIProvider).where(AIProvider.key_source == "mock"))
    task_payload = _prompt_test_payload(db, task)
    res = run_task(db, task, task_payload, related_object=f"mock:{scenario}", operator=user.username, scenario=scenario, force_provider=mock, use_cache=False)
    add_audit(db, user.username, user.role, "ai.mock_run", "ai_task", f"{task}:{scenario}", after={"status": res.get("status"), "degraded": res.get("degraded"), "label": res.get("label")})
    db.commit()
    return {"ok": True, "task": task, "scenario": scenario, "result": {k: res.get(k) for k in ("status", "degraded", "label", "provider", "model", "prompt_version", "call_id", "attempts", "validation_errors", "degrade_reason", "error_code", "cache_hit", "data")}}


@router.post("/ai/daily-brief")
def ai_daily_brief(db: Session = Depends(get_db), user: User = Depends(require_permission("ai:run"))):
    brief = generate_daily_brief(db, operator=user.username)
    add_audit(db, user.username, user.role, "ai.daily_brief", "daily_brief", brief.get("trade_date", ""), after={"status": brief["meta"].get("status"), "degraded": brief["meta"].get("degraded")})
    db.commit()
    bus.publish("brief.updated", {"trade_date": brief.get("trade_date"), "headline": (brief.get("data") or {}).get("headline", "")}, channels=["market", "ops"], source="api", data_mode=get_data_mode(db))
    return {"ok": True, "brief": brief}


# ================= 系统设置 / 数据源 / 用户 / 审计 =================
def _ds_dict(ds: DataSource) -> dict:
    return {"id": ds.id, "name": ds.name, "adapter": ds.adapter, "role": ds.role, "priority": ds.priority, "enabled": ds.enabled,
            "status": ds.status, "health": ds.health, "capabilities": ds.capabilities or {}, "config": ds.config or {},
            "credential_mask": ds.credential_mask, "credential_source": ds.credential_source, "credential_configured": bool(ds.credential_cipher),
            "last_success_at": ds.last_success_at, "last_test_at": ds.last_test_at, "last_error": ds.last_error,
            "latency_ms": ds.latency_ms, "updated_at": ds.updated_at}


def _settings_payload(db: Session) -> dict:
    mode = get_data_mode(db)
    mcp_row = db.get(MCPServer, "tushareMcp")
    return {
        "general": {
            "site_name": get_setting(db, "site_name", "乘极 · A 股实时研判 Agent"),
            "risk_disclaimer": get_setting(db, "risk_disclaimer", DISCLAIMER),
            "single_admin_mode": bool(get_setting(db, "single_admin_mode", False)),
            "allow_external_ai_in_demo": bool(get_setting(db, "allow_external_ai_in_demo", False)),
            "ai_daily_budget_usd": float(get_setting(db, "ai_daily_budget_usd", AI_DAILY_BUDGET_USD)),
            "ai_cache_enabled": bool(get_setting(db, "ai_cache_enabled", True)),
        },
        "validation": {**get_setting(db, "validation_rules", {}), "field_rules": {"price": "max(0.01 元, 0.05%)", "pct_chg": "max(0.2pp, 5%)", "amount": "max(1 元, 1%)", "authority": "主源 A 权威，冲突不取平均、不静默覆盖"}},
        "alert_thresholds": get_setting(db, "alert_thresholds", {}),
        "retention": get_setting(db, "retention", {}),
        "notify_channels": get_setting(db, "notify_channels", []),
        "data": {"data_mode": mode, "demo_scenario": get_setting(db, "demo_scenario", "D0"), "demo_tick_seconds": float(get_setting(db, "demo_tick_seconds", DEMO_TICK_SECONDS)),
                 "demo_ticker_enabled": bool(get_setting(db, "demo_ticker_enabled", True)), "demo_seed": get_setting(db, "demo_seed", 20261222),
                 "demo_tick": get_setting(db, "demo_tick", 0), "demo_clock": get_setting(db, "demo_clock", "14:56:30")},
        "datasources": [_ds_dict(d) for d in db.scalars(select(DataSource).order_by(DataSource.priority)).all()],
        "mcp": _mcp_full_status(db),
        "users": [user_to_dict(u) | {"created_at": u.created_at} for u in db.scalars(select(User).order_by(User.id)).all()],
        "roles": [{"key": k, "label": ROLE_LABELS.get(k, k), "permissions": v} for k, v in PERMISSIONS.items()],
        "system": {"version": "1.0.0-mvp", "environment": "sandbox-mvp", "timezone": "Asia/Shanghai",
                   "database": "SQLite（DATABASE_URL 可切换 PostgreSQL，模型层使用 SQLAlchemy 通用类型）",
                   "scheduler_enabled": SCHEDULER_ENABLED, "scheduler_last_check": runtime.last_scheduler_check, "scheduler_runs": runtime.schedule_runs,
                   "ai_enabled": AI_ENABLED, "env_allow_external_ai": DEMO_ALLOW_EXTERNAL_AI, "tencent_enabled": TENCENT_ENABLED,
                   "mcp_enabled": TUSHARE_MCP_ENABLED, "started_at": get_setting(db, "service_started_at", ""),
                   "live_stats": get_setting(db, "live_stats", {}) or {}, "live_last_sync": get_setting(db, "live_last_sync", {}) or {},
                   "demo_tick_seconds": DEMO_TICK_SECONDS},
        "about": {"name": "乘极 · A 股实时研判 Agent", "description": "基于 Tushare 官方 MCP（首选）+ 腾讯公开行情 + 内置可复现演示数据的 A 股短线龙头复盘与策略进化系统。",
                  "boundary": "仅用于投研决策支持与复盘，不接入券商、不下单、不做自动交易，不承诺任何收益。",
                  "disclaimer": get_setting(db, "risk_disclaimer", DISCLAIMER)},
        "mcp_note": "MCP 连接令牌仅从本地 .env 读取，不能通过界面写入；界面仅展示脱敏后的连接状态、工具数量与最近调用时间。",
        "mcp_token_masked": ("••••••••" + mcp_row.token_mask) if mcp_row and mcp_row.token_mask else "",
    }


@router.get("/settings")
def settings_get(db: Session = Depends(get_db), user: User = Depends(require_permission("settings:manage"))):
    return _settings_payload(db)


@router.put("/settings/{section}")
def settings_update(section: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("settings:manage"))):
    data = payload or {}
    before: dict[str, Any] = {}
    after: dict[str, Any] = {}
    if section == "general":
        if "site_name" in data:
            v = str(data["site_name"] or "").strip()
            if not 2 <= len(v) <= 60:
                raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "站点名称需为 2–60 个字符"})
            before["site_name"] = get_setting(db, "site_name", ""); after["site_name"] = v; set_setting(db, "site_name", v, user.username)
        if "risk_disclaimer" in data:
            v = str(data["risk_disclaimer"] or "").strip()
            if len(v) < 10:
                raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "风险提示语不能少于 10 个字符"})
            before["risk_disclaimer"] = get_setting(db, "risk_disclaimer", ""); after["risk_disclaimer"] = v; set_setting(db, "risk_disclaimer", v, user.username)
        for key in ("single_admin_mode", "allow_external_ai_in_demo", "ai_cache_enabled"):
            if key in data:
                before[key] = bool(get_setting(db, key, False)); after[key] = bool(data[key]); set_setting(db, key, bool(data[key]), user.username)
        if "ai_daily_budget_usd" in data:
            try:
                v = float(data["ai_daily_budget_usd"])
            except Exception:
                raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "AI 日预算必须为数字"})
            if not 0 <= v <= 1000:
                raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "AI 日预算需在 0–1000 之间"})
            before["ai_daily_budget_usd"] = get_setting(db, "ai_daily_budget_usd", AI_DAILY_BUDGET_USD); after["ai_daily_budget_usd"] = v
            set_setting(db, "ai_daily_budget_usd", v, user.username)
    elif section == "validation":
        cur = dict(get_setting(db, "validation_rules", {}) or {})
        before = dict(cur)
        for key, lo, hi in (("price_abs_tol", 0.001, 1), ("price_rel_tol_pct", 0.01, 5), ("pct_abs_tol", 0.01, 5), ("amount_rel_tol_pct", 0.1, 10), ("freshness_s", 10, 3600)):
            if key in data:
                try:
                    v = float(data[key])
                except Exception:
                    raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": f"{key} 必须为数字"})
                if not lo <= v <= hi:
                    raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": f"{key} 超出允许范围"})
                cur[key] = v
        cur["rule_version"] = "v1.0"
        set_setting(db, "validation_rules", cur, user.username)
        after = dict(cur)
    elif section == "alert_thresholds":
        cur = dict(get_setting(db, "alert_thresholds", {}) or {})
        before = dict(cur)
        for key, lo, hi in (("conflict_rate_pct", 0, 100), ("degraded_duration_min", 1, 1440), ("stale_s", 10, 3600), ("job_failure_count", 1, 50), ("ai_budget_pct", 1, 100)):
            if key in data:
                try:
                    v = float(data[key])
                except Exception:
                    raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": f"{key} 必须为数字"})
                if not lo <= v <= hi:
                    raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": f"{key} 超出允许范围"})
                cur[key] = int(v) if key in ("degraded_duration_min", "stale_s", "job_failure_count") else v
        set_setting(db, "alert_thresholds", cur, user.username)
        after = dict(cur)
    elif section == "retention":
        cur = dict(get_setting(db, "retention", {}) or {})
        before = dict(cur)
        for key in ("tick_retention_days", "snapshot_retention_days", "audit_retention_days", "ai_call_retention_days"):
            if key in data:
                try:
                    v = int(data[key])
                except Exception:
                    raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": f"{key} 必须为整数"})
                if not 1 <= v <= 3650:
                    raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": f"{key} 需在 1–3650 天之间"})
                cur[key] = v
        for key in ("cleanup_enabled", "archive_before_delete", "dry_run"):
            if key in data:
                cur[key] = bool(data[key])
        set_setting(db, "retention", cur, user.username)
        after = dict(cur)
    elif section == "notify":
        cur = list(get_setting(db, "notify_channels", []) or [])
        before = [{"id": c.get("id"), "enabled": c.get("enabled")} for c in cur]
        incoming = data.get("channels") if isinstance(data.get("channels"), list) else []
        by_id = {c.get("id"): c for c in cur}
        for item in incoming:
            cid = item.get("id")
            if cid not in by_id:
                continue
            ch = by_id[cid]
            if "enabled" in item:
                ch["enabled"] = bool(item["enabled"]) and cid == "inapp" if cid == "inapp" else bool(item["enabled"])
            cfg = item.get("config") if isinstance(item.get("config"), dict) else {}
            if cid == "webhook":
                url = str(cfg.get("url") or "").strip()
                if url:
                    if not (url.startswith("http://") or url.startswith("https://")):
                        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "Webhook 地址需以 http(s):// 开头"})
                    ch["config"] = {"url_masked": redact_url(url), "configured": True}
                    ch["mask"] = "已配置（脱敏）"
                    ch["enabled"] = bool(item.get("enabled", ch.get("enabled", False)))
                elif item.get("enabled"):
                    raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "启用 Webhook 前请先填写地址"})
            elif cid == "email":
                smtp = str(cfg.get("smtp_host") or "").strip()[:120]
                to = str(cfg.get("to") or "").strip()[:120]
                if smtp or to:
                    ch["config"] = {"smtp_host": smtp, "to": to, "configured": bool(smtp and to)}
                    ch["mask"] = "已配置（待真实发送）" if (smtp and to) else "未配置"
                elif item.get("enabled"):
                    raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "启用邮件通知前请先填写 SMTP 与收件人"})
        # 站内通知始终可用；外部渠道在 MVP 中仅保存配置，真实发送标注待配置
        for c in cur:
            if c.get("id") != "inapp":
                c["delivery_note"] = "MVP 仅保存配置并生成站内通知，外部投递通道待配置"
        set_setting(db, "notify_channels", cur, user.username)
        after = [{"id": c.get("id"), "enabled": c.get("enabled")} for c in cur]
    else:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "未知设置分区"})
    add_audit(db, user.username, user.role, f"settings.update.{section}", "settings", section, before=before, after=after)
    db.commit()
    bus.publish("settings.updated", {"section": section}, channels=["ops", "market"], source="api", data_mode=get_data_mode(db))
    return {"ok": True, "section": section, "settings": _settings_payload(db)}


@router.post("/system/data-mode")
def system_data_mode(payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("mode:switch"))):
    target = str((payload or {}).get("mode") or "")
    if target not in ("demo", "live"):
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "mode 仅支持 demo / live"})
    try:
        result = switch_data_mode(db, target, user.username, user.role)
    except Exception as exc:
        db.rollback()
        return {"ok": False, "data_mode": get_data_mode(db), "message": "切换失败，已保持原数据模式：" + redact_text(f"{type(exc).__name__}: {exc}")[:200], "errors": []}
    if result.get("ok"):
        bus.publish("mode.changed", {"data_mode": result.get("data_mode"), "by": user.username}, channels=["market", "ops"], source="api", data_mode=result.get("data_mode", "demo"))
    return {**result, "meta": _settings_payload(db)["data"]}


@router.post("/system/live-sync")
def system_live_sync(db: Session = Depends(get_db), user: User = Depends(require_permission("datasource:manage"))):
    res = sync_live(db, force=True)
    add_audit(db, user.username, user.role, "live_sync.manual", "live_sync", str(res.get("trade_date", "")), after={"ok": res.get("ok"), "errors": len(res.get("errors", []))},
              result="ok" if res.get("ok") else "failed")
    db.commit()
    if res.get("ok"):
        bus.publish("live.synced", {"trade_date": res.get("trade_date"), "live_stats": res.get("live_stats")}, channels=["market", "ops"], source="api", data_mode="live")
    live = get_setting(db, "live_stats", {}) or {}
    return {"ok": res.get("ok"), "trade_date": res.get("trade_date"), "errors": res.get("errors", []), "live_stats": live,
            "duration_ms": res.get("duration_ms", 0), "message": res.get("message") or ("真实数据同步成功，已写入隔离的 live 数据集" if res.get("ok") else "同步失败"),
            "data_mode": get_data_mode(db)}


@router.put("/datasources/{ds_id}")
def datasource_update(ds_id: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("datasource:manage"))):
    ds = db.get(DataSource, ds_id)
    if ds is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "数据源不存在"})
    data = payload or {}
    before = {"enabled": ds.enabled, "priority": ds.priority, "config": ds.config or {}, "credential_mask": ds.credential_mask}
    if "enabled" in data:
        ds.enabled = bool(data["enabled"])
        if ds_id == "tushare_mcp":
            row = db.get(MCPServer, "tushareMcp")
            if row:
                row.enabled = ds.enabled
                row.updated_at = now_iso()
    if "priority" in data:
        try:
            p = int(data["priority"])
        except Exception:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "priority 必须为整数"})
        if not 1 <= p <= 99:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "priority 需在 1–99 之间"})
        ds.priority = p
    if "config" in data and isinstance(data["config"], dict):
        cfg = dict(ds.config or {})
        for k, v in data["config"].items():
            if k in ("url", "token", "api_key", "secret", "credential"):
                continue
            cfg[str(k)[:48]] = v if isinstance(v, (int, float, bool)) else str(v)[:300]
        ds.config = cfg
    secret = str(data.get("token") or data.get("api_key") or "").strip()
    if secret:
        if ds_id == "tushare_mcp":
            raise HTTPException(status_code=422, detail={"code": "MCP_TOKEN_ENV_ONLY", "message": "MCP 令牌仅从本地 .env（TUSHARE_MCP_URL / TUSHARE_MCP_TOKEN）读取，禁止通过界面写入"})
        if ds.adapter != "rest":
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "该数据源不需要凭证"})
        if len(secret) < 12:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "令牌长度过短"})
        ds.credential_cipher = encrypt_secret(secret)
        ds.credential_mask = "••••" + secret[-4:]
        ds.credential_source = "db"
        ds.status = "configured"
        ds.health = "unknown"
        ds.last_error = ""
    elif data.get("clear_credential"):
        if ds_id == "tushare_mcp":
            raise HTTPException(status_code=422, detail={"code": "MCP_TOKEN_ENV_ONLY", "message": "MCP 令牌仅从本地 .env 管理"})
        ds.credential_cipher = ""
        ds.credential_mask = "未配置"
        ds.credential_source = "none"
        ds.status = "unconfigured"
        ds.health = "unconfigured"
    ds.updated_at = now_iso()
    after = {"enabled": ds.enabled, "priority": ds.priority, "config": ds.config or {}, "credential_mask": ds.credential_mask,
             "credential_updated": bool(secret), "credential_cleared": bool(data.get("clear_credential"))}
    add_audit(db, user.username, user.role, "datasource.updated", "datasource", ds_id, before=before, after=after)
    db.commit()
    return {"ok": True, "datasource": _ds_dict(ds)}


@router.post("/datasources/{ds_id}/test")
def datasource_test(ds_id: str, db: Session = Depends(get_db), user: User = Depends(require_permission("datasource:manage"))):
    ds = db.get(DataSource, ds_id)
    if ds is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "数据源不存在"})
    started = time.perf_counter()
    ok = False
    message = ""
    detail: dict[str, Any] = {}
    if ds_id == "tushare_mcp":
        ok, err = connect_mcp(db, force=True)
        message = "MCP 连接成功（initialize + tools/list）" if ok else "MCP 不可用：" + redact_text(err)[:200]
        detail = {"tool_count": (db.get(MCPServer, "tushareMcp").tool_count if db.get(MCPServer, "tushareMcp") else 0)}
        ds = db.get(DataSource, ds_id)
    elif ds_id == "tencent":
        quotes = fetch_tencent_quotes(["000001.SH", "600519.SH", "300750.SZ"])
        ok = bool(quotes)
        message = f"腾讯公开行情可用，返回 {len(quotes)} 条快照（无需凭证）" if ok else "qt.gtimg.cn 不可用或无返回"
        first = next(iter(quotes.values()), None)
        detail = {"sample": {k: first.get(k) for k in ("ts_code", "name", "price", "pct_chg", "date", "as_of")} if first else None}
        ds.status = "connected" if ok else "unavailable"
        ds.health = "healthy" if ok else "unavailable"
        ds.last_success_at = now_iso() if ok else ds.last_success_at
        ds.last_error = "" if ok else message
    elif ds_id == "eastmoney":
        err = ""
        try:
            with httpx.Client(timeout=6.0, follow_redirects=True) as client:
                resp = client.get("https://push2.eastmoney.com/api/qt/ulist.np/get",
                                  params={"fltt": 2, "invt": 2, "fields": "f12,f14,f2,f3", "secids": "1.000001"},
                                  headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Referer": "https://quote.eastmoney.com/"})
            if resp.status_code == 200 and resp.json().get("data"):
                ok = True
                message = "东方财富 push2 公开接口可用"
                detail = {"sample": (resp.json().get("data") or {}).get("diff")}
                ds.status = "connected"; ds.health = "healthy"; ds.last_error = ""; ds.last_success_at = now_iso()
            else:
                err = f"HTTP {resp.status_code} 或返回无数据"
        except Exception as exc:
            err = redact_text(f"{type(exc).__name__}: {exc}")[:240]
        if not ok:
            message = "东方财富 push2 在当前网络不可用，已保持适配器配置并标记为不可用：" + err
            ds.status = "unavailable"; ds.health = "unavailable"; ds.last_error = message
    elif ds_id == "demo_engine":
        ok = True
        message = "内置演示数据引擎可用（零凭证、离线可复现）"
        detail = {"trade_dates": [get_setting(db, "demo_trade_date", "2026-12-22"), get_setting(db, "demo_second_date", "2026-12-18")], "seed": get_setting(db, "demo_seed", 20261222)}
        ds.status = "connected"; ds.health = "healthy"; ds.last_error = ""; ds.last_success_at = now_iso()
    elif ds_id == "tushare_rest":
        token = TUSHARE_TOKEN or (decrypt_secret(ds.credential_cipher) if ds.credential_cipher else "")
        if not token:
            ok = False
            message = "Tushare REST 回退通道未配置令牌（待配置）：MCP 不可用时可在本页保存 token（加密存储、写后不回显）"
            ds.status = "unconfigured"; ds.health = "unconfigured"; ds.last_error = message
        else:
            try:
                rows = tushare_rest_call("trade_cal", {"exchange": "SSE", "start_date": "20261201", "end_date": "20261222"}, ["exchange", "cal_date", "is_open"], db)
                ok = True
                message = f"Tushare REST 可用，trade_cal 返回 {len(rows)} 行"
                detail = {"rows": len(rows)}
                ds.status = "connected"; ds.health = "healthy"; ds.last_error = ""; ds.last_success_at = now_iso()
            except Exception as exc:
                ok = False
                message = "Tushare REST 调用失败：" + redact_text(str(exc))[:200]
                ds.status = "unavailable"; ds.health = "unavailable"; ds.last_error = message
    else:
        message = "未知数据源类型"
    latency = int((time.perf_counter() - started) * 1000)
    ds.last_test_at = now_iso()
    ds.latency_ms = latency
    ds.updated_at = now_iso()
    add_audit(db, user.username, user.role, "datasource.test", "datasource", ds_id, after={"ok": ok, "latency_ms": latency, "message": message[:160]}, result="ok" if ok else "failed")
    db.commit()
    return {"ok": ok, "datasource": _ds_dict(ds), "message": message, "detail": detail, "latency_ms": latency}


def _get_user_or_admin(db: Session, uid: int) -> User:
    u = db.get(User, uid)
    if u is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "用户不存在"})
    return u


@router.get("/users")
def users_list(db: Session = Depends(get_db), user: User = Depends(require_permission("users:manage"))):
    rows = list(db.scalars(select(User).order_by(User.id)).all())
    return {"items": [user_to_dict(u) | {"created_at": u.created_at} for u in rows], "roles": [{"key": k, "label": ROLE_LABELS.get(k, k)} for k in ROLE_LABELS]}


@router.post("/users")
def user_create(payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("users:manage"))):
    data = payload or {}
    username = str(data.get("username") or "").strip().lower()
    password = str(data.get("password") or "")
    role = str(data.get("role") or "viewer")
    if not (3 <= len(username) <= 24) or not all(c.isalnum() or c in "_-" for c in username):
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "用户名需为 3–24 位字母/数字/下划线"})
    if len(password) < 6:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "密码至少 6 位"})
    if role not in ROLE_LABELS:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "角色非法"})
    if db.scalar(select(User).where(User.username == username)):
        raise HTTPException(status_code=409, detail={"code": "ALREADY_EXISTS", "message": "用户名已存在"})
    u = User(username=username, password_hash=hash_password(password), display_name=str(data.get("display_name") or username)[:64], role=role,
             enabled=True, created_at=now_iso())
    db.add(u)
    db.flush()
    add_audit(db, user.username, user.role, "user.created", "user", username, after={"role": role, "display_name": u.display_name})
    db.commit()
    return {"ok": True, "user": user_to_dict(u)}


@router.put("/users/{uid}")
def user_update(uid: int, payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("users:manage"))):
    u = _get_user_or_admin(db, uid)
    data = payload or {}
    before = {"display_name": u.display_name, "role": u.role, "enabled": u.enabled}
    new_role = str(data.get("role", u.role))
    new_enabled = bool(data.get("enabled", u.enabled))
    if new_role not in ROLE_LABELS:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "角色非法"})
    if u.id == user.id and not new_enabled:
        raise HTTPException(status_code=409, detail={"code": "SELF_DISABLE", "message": "不能停用当前登录账号"})
    if u.role == "admin" and (new_role != "admin" or not new_enabled):
        others = db.query(User).filter(User.role == "admin", User.enabled == True, User.id != u.id).count()  # noqa: E712
        if others == 0:
            raise HTTPException(status_code=409, detail={"code": "LAST_ADMIN", "message": "系统至少需要保留一个启用中的管理员账号"})
    if "display_name" in data:
        dn = str(data["display_name"] or "").strip()
        if dn:
            u.display_name = dn[:64]
    u.role = new_role
    u.enabled = new_enabled
    pwd = str(data.get("password") or "")
    if pwd:
        if len(pwd) < 6:
            raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "密码至少 6 位"})
        u.password_hash = hash_password(pwd)
    add_audit(db, user.username, user.role, "user.updated", "user", u.username, before=before,
              after={"display_name": u.display_name, "role": u.role, "enabled": u.enabled, "password_reset": bool(pwd)})
    db.commit()
    return {"ok": True, "user": user_to_dict(u)}


@router.get("/audit-logs")
def audit_logs(action: str = "", actor: str = "", q: str = "", result: str = "", date_from: str = "", date_to: str = "",
               limit: int = 40, offset: int = 0, db: Session = Depends(get_db), user: User = Depends(require_permission("settings:manage"))):
    cond = []
    if action:
        cond.append(AuditLog.action.like(f"{action}%"))
    if actor:
        cond.append(AuditLog.actor == actor)
    if result:
        cond.append(AuditLog.result == result)
    if q:
        kw = f"%{q.strip()}%"
        cond.append(or_(AuditLog.action.like(kw), AuditLog.target_id.like(kw), AuditLog.actor.like(kw), AuditLog.target_type.like(kw)))
    if date_from:
        cond.append(AuditLog.ts >= date_from)
    if date_to:
        cond.append(AuditLog.ts <= date_to + "T23:59:59+08:00")
    base = select(AuditLog).where(*cond) if cond else select(AuditLog)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(db.scalars(base.order_by(AuditLog.ts.desc(), AuditLog.id.desc()).limit(max(1, min(limit, 100))).offset(max(0, offset))).all())
    items = [{"id": a.id, "ts": a.ts, "actor": a.actor, "role": a.role, "action": a.action, "target_type": a.target_type, "target_id": a.target_id,
              "before": a.before or {}, "after": a.after or {}, "ip": a.ip, "result": a.result, "trace_id": a.trace_id} for a in rows]
    actions = [a for (a,) in db.query(AuditLog.action).distinct().order_by(AuditLog.action).all()]
    return {"items": items, "total": total, "limit": limit, "offset": offset, "actions": actions}


@router.post("/demo/scenario")
def demo_scenario(payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("demo:manage"))):
    sc = str((payload or {}).get("scenario") or "D0")
    if sc not in ("D0", "D1", "D2", "D3"):
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "scenario 仅支持 D0–D3"})
    before = str(get_setting(db, "demo_scenario", "D0") or "D0")
    set_setting(db, "demo_scenario", sc, user.username)
    if sc == "D2":
        set_setting(db, "demo_ticker_enabled", False, user.username)
    elif sc in ("D0", "D1", "D3"):
        set_setting(db, "demo_ticker_enabled", True, user.username)
    add_audit(db, user.username, user.role, "demo.scenario", "demo", sc, before={"scenario": before}, after={"scenario": sc})
    db.commit()
    bus.publish("scenario.changed", {"scenario": sc, "by": user.username}, channels=["market", "ops"], source="api", data_mode="demo")
    return {"ok": True, "scenario": sc, "message": {"D0": "已恢复正常演示增量推送", "D1": "演练 D1：主源降级（标注部分验证，不阻塞快照）", "D2": "演练 D2：双源中断，已暂停演示增量推送", "D3": "演练 D3：强调冲突隔离与修订留痕"}[sc]}


# ================= SSE =================
def _sse_format(env: dict) -> str:
    return f"id: {env.get('id')}\ndata: {json.dumps(env, ensure_ascii=False, separators=(',', ':'))}\n\n"


@router.get("/stream")
async def sse_stream(request: Request, channels: str = "market,ops", lastEventId: str = "", user: User = Depends(get_current_user)):
    chans = [c.strip() for c in channels.split(",") if c.strip()] or ["market", "ops"]
    last_id = (request.headers.get("last-event-id") or lastEventId or "").strip()
    queue = bus.subscribe(chans)

    def match(env: dict) -> bool:
        if "*" in chans:
            return True
        ev_ch = env.get("channels") or [env.get("channel", "")]
        return bool(set(ev_ch) & set(chans))

    async def gen():
        try:
            yield "retry: 3000\n\n"
            ready = {"type": "stream.ready", "schema_version": 1, "occurred_at": now_iso(), "channels": chans, "data": {"channels": chans, "note": "SSE 已连接；演示模式每若干秒推送增量"}}
            yield f"data: {json.dumps(ready, ensure_ascii=False, separators=(',', ':'))}\n\n"
            if last_id:
                since = None
                recent = bus.recent(limit=400)
                for e in recent:
                    if e.get("id") == last_id:
                        since = e.get("seq")
                        break
                if since is None and last_id.isdigit():
                    since = int(last_id) - 1
                if since is not None:
                    for e in bus.recent(since_seq=since, limit=60):
                        if match(e):
                            yield _sse_format(e)
            heartbeat = 0
            while True:
                if await request.is_disconnected():
                    break
                try:
                    env = await asyncio.wait_for(queue.get(), timeout=5.0)
                except asyncio.TimeoutError:
                    heartbeat += 1
                    if heartbeat % 3 == 0:
                        yield ": heartbeat\n\n"
                    continue
                if not match(env):
                    continue
                yield _sse_format(env)
        except asyncio.CancelledError:
            pass
        finally:
            bus.unsubscribe(chans, queue)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache, no-transform", "Connection": "keep-alive", "X-Accel-Buffering": "no"})
