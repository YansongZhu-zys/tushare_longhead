from __future__ import annotations

import logging
import math
import random
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select

from ..bus import bus
from ..config import DEMO_TICK_SECONDS, SCHEDULER_ENABLED, compact_date, now_bj, now_iso, redact_text
from ..db import get_data_mode, get_setting, session_scope, set_setting, stable_hash
from ..demo_market import D1, DEMO_MODE, SECTOR_EXTRA_D1, SECTOR_MEMBERS
from ..models import AnomalyEvent, IndexQuote, JobDefinition, JobRun, News, Quote, Sector
from .jobs import execute_job, run_to_dict
from .mcp_client import MCPError
from .real_sync import connect_mcp, mcp_call, mcp_status_dict
from .strategy import detect_regime, sentiment_phase

logger = logging.getLogger("ashare.runtime")
TZ = ZoneInfo("Asia/Shanghai")


def _advance_clock(clock: str, seconds: int = 15) -> str:
    try:
        h, m, s = (int(x) for x in clock.split(":"))
        total = min(h * 3600 + m * 60 + s + seconds, 14 * 3600 + 59 * 60 + 50)
        return f"{total // 3600:02d}:{(total % 3600) // 60:02d}:{total % 60:02d}"
    except Exception:
        return "14:56:45"


class Runtime:
    def __init__(self) -> None:
        self.stop_event = threading.Event()
        self.started = False
        self.threads: list[threading.Thread] = []
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="sched")
        self.last_tick_error = ""
        self.last_scheduler_check = ""
        self.schedule_runs = 0
        self.scheduler_thread: threading.Thread | None = None
        self.ticker_thread: threading.Thread | None = None

    def start(self) -> None:
        if self.started:
            return
        self.started = True
        self.ticker_thread = threading.Thread(target=self._ticker_loop, name="demo-ticker", daemon=True)
        self.ticker_thread.start()
        self.scheduler_thread = threading.Thread(target=self._scheduler_loop, name="job-scheduler", daemon=True)
        self.scheduler_thread.start()
        threading.Thread(target=self._startup_probe, name="mcp-startup", daemon=True).start()

    def stop(self) -> None:
        self.stop_event.set()
        self.executor.shutdown(wait=False)

    # ---------------- startup MCP handshake + real market tool probe ----------------
    def _startup_probe(self) -> None:
        try:
            with session_scope() as db:
                ok, err = connect_mcp(db, force=True)
                probe: dict[str, Any] = {"at": now_iso(), "connected": ok, "tool_count": 0, "probe": None}
                if ok:
                    row = db.get(__import__("app.models", fromlist=["MCPServer"]).MCPServer, "tushareMcp")
                    probe["tool_count"] = row.tool_count if row else 0
                    today = compact_date(now_bj().strftime("%Y-%m-%d"))
                    start = compact_date((now_bj() - timedelta(days=14)).strftime("%Y-%m-%d"))
                    try:
                        rows = mcp_call(db, "index_daily", {"ts_code": "000001.SH", "start_date": start, "end_date": today}, "startup.probe")
                        rows = [r for r in (rows or []) if isinstance(r, dict)]
                        rows.sort(key=lambda r: str(r.get("trade_date")))
                        latest = rows[-1] if rows else None
                        probe["probe"] = {"ok": bool(latest), "tool": "index_daily", "arguments": {"ts_code": "000001.SH", "start_date": start, "end_date": today},
                                          "rows": len(rows), "sample": latest, "latency_ms": 0,
                                          "message": (f"真实调用 index_daily 成功：上证指数 {latest.get('trade_date')} 收盘 {latest.get('close')}，涨跌幅 {latest.get('pct_chg')}%" if latest else "index_daily 未返回数据")}
                    except Exception as exc:
                        probe["probe"] = {"ok": False, "tool": "index_daily", "message": "行情探测失败：" + redact_text(str(exc))[:160]}
                else:
                    probe["error"] = err
                set_setting(db, "mcp_startup_probe", probe, "system")
                set_setting(db, "mcp_startup_status", mcp_status_dict(db.get(__import__("app.models", fromlist=["MCPServer"]).MCPServer, "tushareMcp")), "system")
        except Exception as exc:  # pragma: no cover
            logger.warning("MCP startup probe failed: %s", redact_text(str(exc))[:200])

    # ---------------- demo ticker: deterministic increments pushed over SSE ----------------
    def _ticker_loop(self) -> None:
        while not self.stop_event.is_set():
            interval = DEMO_TICK_SECONDS
            self.stop_event.wait(max(1.5, interval))
            if self.stop_event.is_set():
                break
            try:
                with session_scope() as db:
                    interval = float(get_setting(db, "demo_tick_seconds", DEMO_TICK_SECONDS) or DEMO_TICK_SECONDS)
                    enabled = bool(get_setting(db, "demo_ticker_enabled", True))
                    if get_data_mode(db) != "demo" or not enabled:
                        continue
                    scenario = str(get_setting(db, "demo_scenario", "D0") or "D0")
                    if scenario == "D2":
                        # double-source outage drill: keep last known good snapshot, do not advance
                        continue
                    payloads = self._demo_tick(db, scenario)
                for ev_type, data in payloads:
                    bus.publish(ev_type, data, channels=["market", "ops"], source="demo_ticker", data_mode="demo")
            except Exception as exc:  # pragma: no cover
                self.last_tick_error = redact_text(f"{type(exc).__name__}: {exc}")[:200]
                logger.warning("demo ticker error: %s", self.last_tick_error)

    def _demo_tick(self, db, scenario: str = "D0") -> list[tuple[str, dict]]:
        tick = int(get_setting(db, "demo_tick", 0) or 0) + 1
        clock = _advance_clock(str(get_setting(db, "demo_clock", "14:56:30") or "14:56:30"), 15)
        set_setting(db, "demo_tick", tick, "demo_ticker")
        set_setting(db, "demo_clock", clock, "demo_ticker")
        as_of = f"2026-12-22T{clock}+08:00"
        indices = list(db.scalars(select(IndexQuote).where(IndexQuote.data_mode == DEMO_MODE, IndexQuote.trade_date == D1)).all())
        quotes = list(db.scalars(select(Quote).where(Quote.data_mode == DEMO_MODE, Quote.trade_date == D1)).all())
        sectors = list(db.scalars(select(Sector).where(Sector.data_mode == DEMO_MODE, Sector.trade_date == D1)).all())
        idx_payload = []
        for n, idx in enumerate(indices):
            wave = math.sin(tick * 0.55 + n * 1.3) * 0.00022
            pct = round((idx.price / idx.prev_close - 1) * 100 + wave * 100, 2)
            pct = max(-3.5, min(4.0, pct))
            price = round(idx.prev_close * (1 + pct / 100), 2)
            idx.price = price
            idx.pct_chg = pct
            idx.change = round(price - idx.prev_close, 2)
            idx.high = max(idx.high, price)
            idx.low = min(idx.low, price)
            idx.as_of = as_of
            idx.updated_at = now_iso()
            if idx.spark:
                idx.spark[-1] = price
            idx_payload.append({"code": idx.code, "name": idx.name, "price": price, "pct_chg": pct, "change": idx.change, "amount": idx.amount})
        # move liquid, verified, non-sealed names; keep limit-up seals intact
        movers_pool = [q for q in quotes if q.status == "verified" and not q.is_suspended and q.limit_state not in ("sealed", "limit_up")]
        movers_pool.sort(key=lambda q: q.code)
        rotation = [movers_pool[(tick * 3 + i * 5) % len(movers_pool)] for i in range(min(7, len(movers_pool)))] if movers_pool else []
        for n, q in enumerate(rotation):
            delta = math.sin(tick * 0.68 + n * 1.7 + len(q.code)) * 0.0013
            new_pct = round(max(-9.4, min(9.4 if not q.is_st else 4.4, q.pct_chg + delta * 100)), 2)
            price = round(q.prev_close * (1 + new_pct / 100), 2)
            q.price = price
            q.pct_chg = new_pct
            q.change = round(price - q.prev_close, 2)
            q.high = max(q.high, price)
            q.low = min(q.low, price)
            q.speed = round(delta * 100 + math.sin(tick + n) * 0.25, 2)
            q.amount = round(q.amount * (1 + 0.0025 + abs(delta) * 0.6), 2)
            q.volume = round(q.amount / max(price, 0.01))
            q.as_of = as_of
            q.updated_at = now_iso()
            if isinstance(q.source_a, dict) and "price" in q.source_a:
                q.source_a = {**q.source_a, "price": price, "pct_chg": new_pct, "time": as_of}
            if isinstance(q.source_b, dict) and "price" in q.source_b:
                q.source_b = {**q.source_b, "price": round(price + 0.002, 2), "pct_chg": new_pct, "time": as_of}
        for q in quotes:
            if q.limit_state in ("sealed", "limit_up") and q.status == "verified":
                q.seal_amount = round(q.seal_amount * (1 + math.sin(tick + len(q.code)) * 0.004), 2)
                q.amount = round(q.amount * 1.0012, 2)
                q.as_of = as_of
                q.updated_at = now_iso()
        qmap = {q.code: q for q in quotes}
        sec_payload = []
        for sec in sectors:
            members = [qmap[c] for c in SECTOR_MEMBERS.get(sec.code, []) if c in qmap and not qmap[c].is_suspended and qmap[c].status == "verified"]
            if members:
                weights = [max(m.amount, 1.0) for m in members]
                avg = sum(m.pct_chg * w for m, w in zip(members, weights)) / sum(weights)
                pct = round(avg * 0.72 + SECTOR_EXTRA_D1.get(sec.code, 0.0), 2)
                sec.pct_chg = pct
                sec.heat = round(max(0.0, min(100.0, 55 + pct * 7.2 + sec.limit_up_count * 4)), 1)
                leader = max(members, key=lambda m: m.pct_chg)
                sec.leader_code, sec.leader_name, sec.leader_pct = leader.code, leader.name, leader.pct_chg
                sec.up_count = sum(1 for m in members if m.pct_chg > 0)
                sec.down_count = sum(1 for m in members if m.pct_chg < 0)
                sec.amount = round(sum(m.amount for m in members), 2)
                sec.as_of = as_of
                sec.updated_at = now_iso()
            sec_payload.append({"code": sec.code, "name": sec.name, "pct_chg": sec.pct_chg, "heat": sec.heat, "leader_name": sec.leader_name})
        reg = detect_regime(indices, quotes, sectors)
        # build movers
        movers = sorted([q for q in quotes if q.status == "verified" and not q.is_suspended], key=lambda q: q.pct_chg, reverse=True)
        mover_payload = [{"code": q.code, "name": q.name, "price": q.price, "pct_chg": q.pct_chg, "amount": q.amount, "limit_state": q.limit_state, "board_count": q.board_count} for q in movers[:8]]
        tick_payload = {
            "tick": tick, "clock": clock, "as_of": as_of, "scenario": scenario,
            "indices": idx_payload, "movers": mover_payload,
            "stats": {**reg["stats"], "phase": reg["label"], "regime": reg["code"], "regime_score": reg["score"]},
            "top_sectors": sorted(sec_payload, key=lambda s: -s["pct_chg"])[:4],
            "changed_quotes": [q.code for q in rotation],
            "data_quality": {"completeness": 94.2, "conflicts": 1, "single_source": 1, "stale": 0, "degradation": "D0" if scenario == "D0" else ("D1" if scenario == "D1" else "D3")},
        }
        payloads: list[tuple[str, dict]] = [("market.tick", tick_payload)]
        # every 5 ticks: new incremental anomaly
        if tick % 5 == 0 and rotation:
            q = rotation[0]
            seq = 100 + tick
            eid = f"AE-T{seq}"
            etype = "快速拉升" if q.pct_chg >= 0 else "快速下跌"
            ev = AnomalyEvent(
                id=eid, data_mode=DEMO_MODE, rule_id="R01" if q.pct_chg >= 0 else "R02", rule_version="1.0.0", trade_date=D1,
                triggered_at=as_of, event_time=clock[:5], entity_type="stock", entity_id=q.code, code=q.code, name=q.name,
                type_label=etype, direction="拉升" if q.pct_chg >= 0 else "下跌",
                title=f"{q.name} · {etype}（盘中增量演示）", description=f"{q.name} 最新价 {q.price:.2f} 元，涨跌幅 {q.pct_chg:+.2f}%，3 分钟波动触发「{etype}」规则（演示增量）。",
                value=round(abs(q.pct_chg) * 0.6 + 1.2, 2), threshold=3.0, window="3m", severity="中", source_type="系统计算", status="verified",
                state="active", strategy_tag="盘中增量", handle_status="pending", merged_count=1,
                evidence={"rule_id": "R01/R02", "calc_process": "3 分钟窗口价格变化与成交额同步放大", "source_a": {"label": "Tushare MCP（演示）", "value": q.price, "time": as_of}, "source_b": {"label": "腾讯行情（演示）", "value": round(q.price + 0.002, 2), "time": as_of}, "incremental": True},
                as_of=as_of,
            )
            db.add(ev)
            payloads.append(("anomaly.triggered", {"event": {"id": eid, "rule_id": ev.rule_id, "type_label": etype, "severity": "中", "direction": ev.direction, "code": q.code, "name": q.name, "entity_id": q.code, "title": ev.title, "description": ev.description, "value": ev.value, "threshold": ev.threshold, "window": ev.window, "status": "verified", "state": "active", "event_time": ev.event_time, "triggered_at": as_of, "strategy_tag": "盘中增量", "handle_status": "pending", "merged_count": 1, "evidence": ev.evidence, "data_mode": DEMO_MODE}}))
        # every 7 ticks: incremental news flash
        if tick % 7 == 0:
            seq = 100 + tick
            top_sec = max(sectors, key=lambda s: s.pct_chg) if sectors else None
            nid = f"N-T{seq}"
            title = f"盘中快讯：{top_sec.name if top_sec else '市场'}板块活跃度提升，{top_sec.leader_name if top_sec else '龙头'}领涨"
            summary = f"截至 {clock[:5]}，{top_sec.name if top_sec else '市场'}板块涨跌幅 {top_sec.pct_chg:+.2f}%，板块热度 {top_sec.heat:.0f}，领涨股 {top_sec.leader_name if top_sec else '--'}。该快讯为演示增量数据，用于验证资讯实时推送与去重链路。"
            news = News(id=nid, data_mode=DEMO_MODE, trade_date=D1, published_at=as_of, title=title, summary=summary, content=summary,
                        source="演示快讯", sources=["演示快讯", "同花顺（演示）"], source_count=2, independent_sources=2, status="confirmed",
                        importance=2, category="市场", entities=[{"type": "sector", "id": top_sec.code, "name": top_sec.name}] if top_sec else [],
                        cluster_id=f"C-{nid}", is_reprint=False, reprint_count=0, sentiment="利好", url="", ai_summary="", ai_model="",
                        prompt_version="", facts=[summary[:40]], conflicts=[])
            db.add(news)
            payloads.append(("news.ingested", {"news": {"id": nid, "title": title, "summary": summary, "published_at": as_of, "source": "演示快讯", "status": "confirmed", "importance": 2, "category": "市场", "entities": news.entities, "sentiment": "利好", "data_mode": DEMO_MODE}}))
        if tick % 10 == 0:
            payloads.append(("ranking.updated", {"run_id": "run-demo-2026-12-22-eod-v1_2_0", "as_of": as_of, "note": "评分按收盘最终数据计算；盘中增量仅更新行情快照与异动"}))
        # keep last tick outside
        tick_payload["indices"] = idx_payload
        return payloads

    # ---------------- live scheduler (cron evaluated in Asia/Shanghai) ----------------
    def _scheduler_loop(self) -> None:
        while not self.stop_event.is_set():
            self.stop_event.wait(15)
            if self.stop_event.is_set():
                break
            try:
                with session_scope() as db:
                    if not SCHEDULER_ENABLED or get_data_mode(db) != "live":
                        continue
                    now = datetime.now(TZ)
                    self.last_scheduler_check = now.isoformat(timespec="seconds")
                    jobs = list(db.scalars(select(JobDefinition).where(JobDefinition.enabled == True)).all())  # noqa: E712
                    for job in jobs:
                        try:
                            trigger = CronTrigger.from_crontab(job.cron, timezone=TZ)
                            base = now.replace(second=0, microsecond=0) - timedelta(seconds=1)
                            nxt = trigger.get_next_fire_time(None, base)
                            if nxt and nxt <= now and (now - nxt).total_seconds() <= 70:
                                key = f"{job.job_key}:{now.strftime('%Y-%m-%d')}:schedule:{now.strftime('%Y%m%d%H%M')}"
                                self.executor.submit(self._scheduled_run, job.job_key, now.strftime("%Y-%m-%d"), key)
                        except Exception:
                            continue
            except Exception as exc:  # pragma: no cover
                logger.warning("scheduler loop error: %s", redact_text(str(exc))[:160])

    def _scheduled_run(self, job_key: str, trade_date: str, key: str) -> None:
        try:
            with session_scope() as db:
                execute_job(db, job_key, operator="scheduler", role="system", trade_date=trade_date, trigger_type="schedule", idempotency_key=key)
                self.schedule_runs += 1
        except Exception as exc:
            logger.warning("scheduled job %s failed: %s", job_key, redact_text(str(exc))[:160])


runtime = Runtime()


def reset_stale_job_runs() -> None:
    with session_scope() as db:
        rows = list(db.scalars(select(JobRun).where(JobRun.status.in_(["running", "queued"]))).all())
        for r in rows:
            r.status = "failed"
            r.finished_at = now_iso()
            r.error_summary = "服务重启导致任务中断，可重试"
            r.logs = (r.logs or []) + [{"ts": now_iso(), "level": "error", "msg": "服务重启，运行中断"}]


def next_run_times(db, jobs: list[JobDefinition], limit: int = 5) -> dict[str, str]:
    now = datetime.now(TZ)
    out = {}
    for job in jobs:
        if not job.enabled:
            continue
        try:
            trigger = CronTrigger.from_crontab(job.cron, timezone=TZ)
            nxt = trigger.get_next_fire_time(None, now)
            if nxt:
                out[job.job_key] = nxt.isoformat(timespec="seconds")
        except Exception:
            continue
    return out
