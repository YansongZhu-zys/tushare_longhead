from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..config import now_iso
from ..db import get_data_mode, get_setting, get_db
from ..demo_market import D1, D2, DEMO_MODE, SECTOR_MEMBERS
from ..models import (
    Alert, AnomalyEvent, CausalChain, DailyBar, IndexQuote, LhbRecord, LhbSeat, MinuteBar, News, Quote, Sector, Signal, Stock,
    StrategyRun, TrackingPool, User, ValidationRecord, Watchlist,
)
from ..security import (
    GUEST_COOKIE, SESSION_COOKIE, get_current_user, login as do_login, user_to_dict,
)
from ..services.real_sync import mcp_status_dict
from ..services.strategy import current_active_params, sentiment_phase
from ..services.verification import verify_pair
from .common import (
    TZ, active_version, ctx, get_demo_members, get_latest_run, get_public_mcp_status, index_dict, live_phase,
    live_sector_members, quote_dict, run_dict, sector_dict, signal_dict, stock_dict, system_meta,
)

router = APIRouter()


# ---------------- auth ----------------
@router.post("/auth/login")
def auth_login(payload: dict, response: Response, request: Request, db: Session = Depends(get_db)):
    username = str(payload.get("username") or "").strip()
    password = str(payload.get("password") or "")
    if not username or not password:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "请输入用户名和密码"})
    res = do_login(db, username, password, ip=request.client.host if request.client else "127.0.0.1")
    if res is None:
        raise HTTPException(status_code=401, detail={"code": "LOGIN_FAILED", "message": "用户名或密码错误，或账号已停用"})
    user, token = res
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", max_age=8 * 3600, path="/")
    response.delete_cookie(GUEST_COOKIE, path="/")
    return {"ok": True, "user": user_to_dict(user)}


@router.post("/auth/logout")
def auth_logout(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.set_cookie(GUEST_COOKIE, "1", httponly=True, samesite="lax", max_age=30 * 24 * 3600, path="/")
    return {"ok": True}


@router.get("/auth/me")
def auth_me(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return {"user": user_to_dict(user), "meta": system_meta(db, user)}


# ---------------- meta / search ----------------
@router.get("/meta")
def meta(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return system_meta(db, user)


@router.get("/search")
def search(q: str = Query("", max_length=64), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    kw = q.strip().lower()
    if not kw:
        return {"items": [], "q": q}
    mode = get_data_mode(db)
    c = ctx(db)
    td = c["trade_date"]
    items: list[dict] = []
    for idx in db.scalars(select(IndexQuote).where(IndexQuote.data_mode == mode, IndexQuote.trade_date == td)).all():
        if kw in idx.name.lower() or kw in idx.code.lower() or kw in idx.code.replace(".SH", "").replace(".SZ", ""):
            items.append({"type": "index", "code": idx.code, "name": idx.name, "sub": f"指数 · {idx.pct_chg:+.2f}%", "link": f"/indices/{idx.code[:6]}", "pct_chg": idx.pct_chg})
    for sec in db.scalars(select(Sector).where(Sector.data_mode == mode, Sector.trade_date == td)).all():
        if kw in sec.name.lower() or kw in sec.code.lower():
            items.append({"type": "sector", "code": sec.code, "name": sec.name, "sub": f"{'行业' if sec.type == 'industry' else '概念'}板块 · {sec.pct_chg:+.2f}%", "link": f"/boards/{sec.code}", "pct_chg": sec.pct_chg})
    stocks = list(db.scalars(select(Stock).where(Stock.data_mode == mode)).all())
    quotes = {x.code: x for x in db.scalars(select(Quote).where(Quote.data_mode == mode, Quote.trade_date == td)).all()}
    stock_hits = []
    for s in stocks:
        hay = f"{s.code} {s.name} {s.pinyin or ''} {s.industry or ''} {' '.join(s.tags or [])}".lower()
        if kw in hay:
            qte = quotes.get(s.code)
            stock_hits.append({"type": "stock", "code": s.code, "name": s.name, "sub": f"{s.sector_name or s.industry} · {qte.pct_chg:+.2f}%" if qte else f"{s.sector_name or s.industry}", "link": f"/stocks/{s.code}", "pct_chg": qte.pct_chg if qte else None})
    items.extend(stock_hits[:8])
    if mode == "demo":
        news_rows = list(db.scalars(select(News).where(News.data_mode == mode).order_by(News.importance.desc(), News.published_at.desc()).limit(80)).all())
        for n in news_rows:
            if kw in n.title.lower() or kw in (n.summary or "").lower():
                items.append({"type": "news", "code": n.id, "name": n.title, "sub": f"资讯 · {n.status} · {n.source}", "link": f"/news-chains?news={n.id}"})
                if len([x for x in items if x["type"] == "news"]) >= 4:
                    break
        for ch in db.scalars(select(CausalChain).where(CausalChain.data_mode == mode)).all():
            if kw in ch.title.lower() or kw in (ch.summary or "").lower() or any(kw in str(nd.get("label", "")).lower() for nd in (ch.nodes or [])):
                items.append({"type": "chain", "code": ch.id, "name": ch.title, "sub": f"因果链 · {ch.status}", "link": f"/news-chains?chain={ch.id}"})
                if len([x for x in items if x["type"] == "chain"]) >= 3:
                    break
    return {"items": items[:16], "q": q}


# ---------------- overview ----------------
def _rankings(quotes: list[Quote], limit: int = 8) -> dict:
    valid = [q for q in quotes if not q.is_suspended and q.status == "verified"]

    def row(q: Quote) -> dict:
        return {"code": q.code, "name": q.name, "price": q.price, "pct_chg": q.pct_chg, "amount": q.amount, "turnover": q.turnover,
                "volume_ratio": q.volume_ratio, "speed": q.speed, "limit_state": q.limit_state, "board_count": q.board_count,
                "status": q.status, "sector_name": q.sector_name, "sector_code": q.sector_code}

    return {
        "gainers": [row(q) for q in sorted(valid, key=lambda q: -q.pct_chg)[:limit]],
        "losers": [row(q) for q in sorted(valid, key=lambda q: q.pct_chg)[:limit]],
        "amount": [row(q) for q in sorted(valid, key=lambda q: -q.amount)[:limit]],
        "turnover": [row(q) for q in sorted(valid, key=lambda q: -q.turnover)[:limit]],
        "volume_ratio": [row(q) for q in sorted(valid, key=lambda q: -q.volume_ratio)[:limit]],
        "speed": [row(q) for q in sorted(valid, key=lambda q: -q.speed)[:limit]],
    }


def _overview(db: Session, user: User, date: str | None = None) -> dict:
    c = ctx(db, date)
    mode = c["mode"]; td = c["trade_date"]
    indices = list(db.scalars(select(IndexQuote).where(IndexQuote.data_mode == mode, IndexQuote.trade_date == td)).all())
    sector_order = {"BK1001": 0, "BK1002": 1, "BK1003": 2, "BK1004": 3, "BK1005": 4, "BK1006": 5, "BK1007": 6, "BK1008": 7}
    sectors = list(db.scalars(select(Sector).where(Sector.data_mode == mode, Sector.trade_date == td)).all())
    if mode == "demo":
        sectors.sort(key=lambda s: sector_order.get(s.code, 99))
    else:
        sectors.sort(key=lambda s: -s.pct_chg)
    quotes = list(db.scalars(select(Quote).where(Quote.data_mode == mode, Quote.trade_date == td)).all())
    run = get_latest_run(db, mode, td) if mode == "demo" else None
    if mode == "demo":
        reg = sentiment_phase(db, td)
        dq = (run.data_quality if run else {}) or {}
        data_quality = {
            "completeness": dq.get("completeness", 94.2), "degradation": "D0",
            "verified": sum(1 for q in quotes if q.status == "verified" and not q.is_suspended),
            "conflict": sum(1 for q in quotes if q.status == "conflict"), "single_source": sum(1 for q in quotes if q.status == "single_source"),
            "suspended": sum(1 for q in quotes if q.is_suspended), "stale": sum(1 for q in quotes if q.status == "stale"),
            "total": len(quotes),
        }
        prev_amount = sum(q.amount for q in db.scalars(select(Quote).where(Quote.data_mode == mode, Quote.trade_date == (D2 if td == D1 else D1))).all())
        cur_amount = sum(q.amount for q in quotes)
        stats = {**reg["stats"], "total_amount": reg["stats"].get("total_amount"), "amount_delta_pct": round((cur_amount / prev_amount - 1) * 100, 1) if prev_amount else None}
        brief = get_setting(db, "daily_brief", None)
        if brief and brief.get("trade_date") != td:
            brief = None
        active_alerts = list(db.scalars(select(Alert).where(Alert.data_mode == mode, Alert.status == "active").order_by(Alert.created_at.desc())).all())
        alerts = [{"id": a.id, "level": a.level, "title": a.title, "message": a.message, "entity_type": a.entity_type, "entity_id": a.entity_id, "source": a.source, "status": a.status, "created_at": a.created_at, "link": a.link} for a in active_alerts]
        news_rows = list(db.scalars(select(News).where(News.data_mode == mode, News.trade_date == td, News.status == "confirmed").order_by(News.importance.desc(), News.published_at.desc()).limit(6)).all())
        news = [{"id": n.id, "title": n.title, "summary": n.summary, "published_at": n.published_at, "source": n.source, "status": n.status, "importance": n.importance, "category": n.category, "sentiment": n.sentiment, "entities": n.entities} for n in news_rows]
        news_count = db.query(News).filter(News.data_mode == mode, News.trade_date == td).count()
        lhb_count = db.query(LhbRecord).filter(LhbRecord.data_mode == mode, LhbRecord.trade_date == td).count()
        anomaly_count = db.query(AnomalyEvent).filter(AnomalyEvent.data_mode == mode, AnomalyEvent.trade_date == td, AnomalyEvent.status == "verified", AnomalyEvent.state == "active").count()
    else:
        stats_raw = c.get("live_stats") or {}
        reg = live_phase(stats_raw)
        reg["reasons"] = reg["reasons"]
        dq_status = {"verified": sum(1 for q in quotes if q.status == "verified"), "conflict": sum(1 for q in quotes if q.status == "conflict"),
                     "single_source": sum(1 for q in quotes if q.status == "single_source"), "suspended": 0, "total": len(quotes), "stale": 0}
        non_susp = max(len(quotes), 1)
        data_quality = {**dq_status, "completeness": round(dq_status["verified"] / non_susp * 100, 1), "degradation": "D1" if dq_status["single_source"] else "D0",
                        "note": "真实模式：腾讯实时源覆盖，MCP 日线交叉验证；板块/龙虎榜为单源，不升级为已验证"}
        cur_amount = sum(q.amount for q in quotes)
        stats = {**reg["stats"], "total_amount": cur_amount, "amount_delta_pct": None, "sector_up": stats_raw.get("sector_up"), "sector_down": stats_raw.get("sector_down")}
        brief = None
        alerts = []
        news = []
        news_count = 0
        lhb_count = int(stats_raw.get("lhb_count") or 0)
        anomaly_count = 0
    total_amount = stats.get("total_amount") or 0
    if mode == "demo":
        total_amount = sum(q.amount for q in quotes)
        stats["total_amount"] = total_amount
    ladder_counts: dict[int, int] = {}
    for q in quotes:
        if q.limit_state in ("sealed", "limit_up") and q.status == "verified":
            ladder_counts[q.board_count] = ladder_counts.get(q.board_count, 0) + 1
    ladder_summary = {"max_board": max(ladder_counts.keys(), default=0), "limit_up": sum(ladder_counts.values()),
                      "levels": [{"height": h, "count": c2} for h, c2 in sorted(ladder_counts.items(), reverse=True)]}
    watch_codes = [w.code for w in db.scalars(select(Watchlist).where(Watchlist.user_id == user.id)).all()]
    qmap = {q.code: q for q in quotes}
    watchlist = []
    for code in watch_codes:
        q = qmap.get(code)
        if q:
            watchlist.append({"code": q.code, "name": q.name, "price": q.price, "pct_chg": q.pct_chg, "amount": q.amount, "limit_state": q.limit_state, "status": q.status})
    if mode == "live":
        brief = {"data": {"headline": f"真实行情速览 · {td}", "market_summary": f"{reg['label']}：{'；'.join(reg['reasons'])}。样本口径：{stats_raw.get('scope_note', '')}",
                          "hot_sectors": [f"{s.name} {s.pct_chg:+.2f}%" for s in sorted(sectors, key=lambda x: -x.pct_chg)[:3]],
                          "watch_points": ["真实模式优先展示 Tushare MCP 与腾讯公开源交叉验证结果"],
                          "risk_alerts": ["板块与龙虎榜为 MCP 单源，未完成第二源核验", "真实模式策略评分暂未启用，请切回演示模式查看完整策略示例"],
                          "strategy_note": "真实模式数据采集与核验已启用；策略/回测/进化沿用演示研究数据并单独标注。", "disclaimer": get_setting(db, "risk_disclaimer", "")},
                "meta": {"label": "规则模板", "status": "degraded", "degraded": True, "provider": "规则模板", "model": "rule-template", "generated_at": now_iso()},
                "generated_at": now_iso(), "trade_date": td}
    over = {
        "meta": system_meta(db, user), "trade_date": td, "mode": mode,
        "indices": [index_dict(i) for i in sorted(indices, key=lambda i: ["000001.SH", "399001.SZ", "399006.SZ", "000688.SH", "000300.SH", "000852.SH"].index(i.code) if i.code in ["000001.SH", "399001.SZ", "399006.SZ", "000688.SH", "000300.SH", "000852.SH"] else 99)],
        "sentiment": {"phase": reg["label"], "regime": reg["code"], "score": reg["score"], "reasons": reg["reasons"], "stats": stats},
        "stats": stats, "sectors": [sector_dict(s) for s in sectors], "rankings": _rankings(quotes),
        "ladder_summary": ladder_summary, "alerts": alerts, "news": news, "brief": brief,
        "data_quality": data_quality, "watchlist": watchlist, "lhb_count": lhb_count, "news_count": news_count, "anomaly_count": anomaly_count,
        "run": run_dict(run) if run else None, "active_version": (active_version(db).version if active_version(db) else None),
    }
    return over


@router.get("/overview")
def overview(date: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _overview(db, user, date)


@router.get("/rankings")
def rankings(type: str = "gainers", date: str | None = None, limit: int = 20, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = ctx(db, date)
    quotes = list(db.scalars(select(Quote).where(Quote.data_mode == c["mode"], Quote.trade_date == c["trade_date"])).all())
    valid = [q for q in quotes if not q.is_suspended and q.status == "verified"]
    keys = {"gainers": lambda q: -q.pct_chg, "losers": lambda q: q.pct_chg, "amount": lambda q: -q.amount, "turnover": lambda q: -q.turnover,
            "speed": lambda q: -q.speed, "volume_ratio": lambda q: -q.volume_ratio}
    key = keys.get(type, keys["gainers"])
    rows = sorted(valid, key=key)[: max(1, min(limit, 50))]
    return {"type": type, "trade_date": c["trade_date"], "items": [quote_dict(q) for q in rows]}


# ---------------- validations helper ----------------
def _validations(db: Session, c: dict, dataset: str, code: str, name: str, quote: dict | None = None) -> list[dict]:
    if c["mode"] == "live":
        rows = list(db.scalars(select(ValidationRecord).where(ValidationRecord.data_mode == "live", ValidationRecord.dataset == dataset, ValidationRecord.entity_id == code).order_by(ValidationRecord.id.desc()).limit(12)).all())
        return [{"field": r.field, "source_a": r.source_a, "source_b": r.source_b, "value_a": r.value_a, "value_b": r.value_b, "value_used": r.value_used, "status": r.status, "diff": r.diff, "tolerance": r.tolerance, "rule_version": r.rule_version, "detail": r.detail, "as_of": r.as_of} for r in rows]
    if not quote:
        return []
    sa, sb = quote.get("source_a") or {}, quote.get("source_b") or {}
    out = []
    for fld, va, vb, tol in (("price", sa.get("price"), sb.get("price"), "price"), ("pct_chg", sa.get("pct_chg"), sb.get("pct_chg"), "pct_chg"), ("amount", sa.get("amount"), sb.get("amount"), "amount")):
        if va is None and vb is None:
            continue
        v = verify_pair("tushare_mcp", va, "tencent", vb, fld)
        out.append({"field": fld, "source_a": "Tushare MCP（演示）", "source_b": "腾讯行情（演示）", "value_a": v["value_a"], "value_b": v["value_b"],
                    "value_used": v["value_used"], "status": v["status"], "diff": v["diff"], "tolerance": v["tolerance"], "rule_version": "v1.0",
                    "detail": v["detail"], "as_of": quote.get("as_of")})
    return out


# ---------------- index detail ----------------
@router.get("/indices/{code}")
def index_detail(code: str, date: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = ctx(db, date)
    code_full = code.strip().upper()
    code6 = code_full.split(".")[0]
    idx = db.scalar(select(IndexQuote).where(IndexQuote.data_mode == c["mode"], IndexQuote.trade_date == c["trade_date"], IndexQuote.code.in_([code_full, code6])))
    if idx is None and "." not in code_full and len(code6) == 6 and code6.isdigit():
        idx = db.scalar(select(IndexQuote).where(IndexQuote.data_mode == c["mode"], IndexQuote.trade_date == c["trade_date"], IndexQuote.code.like(f"{code6}.%")))
    if idx is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "指数不存在或当日无数据"})
    minutes = []
    if c["mode"] == "demo":
        mins = list(db.scalars(select(MinuteBar).where(MinuteBar.data_mode == "demo", MinuteBar.trade_date == c["trade_date"], MinuteBar.entity_type == "index", MinuteBar.entity_code.in_([idx.code, code6, code_full])).order_by(MinuteBar.bar_time)).all())
        minutes = [{"time": m.bar_time, "price": m.price, "avg_price": m.avg_price, "pct_chg": m.pct_chg, "volume": m.volume, "amount": m.amount} for m in mins]
        spark = idx.spark or []
        five_day = [{"date": f"T-{4 - i}" if i < 4 else idx.trade_date, "close": v} for i, v in enumerate(spark[-5:])] if len(spark) >= 5 else [{"date": "T", "close": idx.price}]
    else:
        five_day = []
    sectors = list(db.scalars(select(Sector).where(Sector.data_mode == c["mode"], Sector.trade_date == c["trade_date"])).all())
    sectors.sort(key=lambda s: -s.pct_chg)
    related = [{"code": s.code, "name": s.name, "pct_chg": s.pct_chg, "limit_up_count": s.limit_up_count, "heat": s.heat, "leader_name": s.leader_name} for s in sectors[:4]]
    if c["mode"] == "demo":
        news_rows = list(db.scalars(select(News).where(News.data_mode == "demo", News.trade_date == c["trade_date"], News.status == "confirmed").order_by(News.importance.desc(), News.published_at.desc()).limit(5)).all())
        events = [{"id": n.id, "time": n.published_at[11:16], "title": n.title, "type": n.category, "importance": n.importance, "source": n.source, "status": n.status} for n in news_rows]
        reg = sentiment_phase(db, c["trade_date"])
        breadth = reg["stats"]
    else:
        events = []
        stats_raw = c.get("live_stats") or {}
        breadth = {"up": stats_raw.get("sector_up"), "down": stats_raw.get("sector_down"), "limit_up": stats_raw.get("limit_up"), "limit_down": stats_raw.get("limit_down")}
    return {
        "index": index_dict(idx), "minute_bars": minutes, "five_day": five_day, "daily_kline": [], "breadth": breadth,
        "related_sectors": related, "events": events, "validations": _validations(db, c, "index", code6, idx.name, index_dict(idx)),
        "data_note": "真实模式：指数来自 Tushare MCP index_daily × 腾讯实时行情交叉验证；分时与日 K 待接入。" if c["mode"] == "live" else "演示模式：分时共 241 个分钟点；5 日为采样轨迹（演示生成）。",
    }


# ---------------- sector detail ----------------
@router.get("/sectors/{code}")
def sector_detail(code: str, date: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = ctx(db, date)
    sec = db.scalar(select(Sector).where(Sector.data_mode == c["mode"], Sector.trade_date == c["trade_date"], Sector.code == code))
    if sec is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "板块不存在或当日无数据"})
    minutes = []
    if c["mode"] == "demo":
        mins = list(db.scalars(select(MinuteBar).where(MinuteBar.data_mode == "demo", MinuteBar.trade_date == c["trade_date"], MinuteBar.entity_type == "sector", MinuteBar.entity_code == code).order_by(MinuteBar.bar_time)).all())
        minutes = [{"time": m.bar_time, "price": m.price, "avg_price": m.avg_price, "pct_chg": m.pct_chg, "volume": m.volume} for m in mins]
    members = []
    qmap = {q.code: q for q in db.scalars(select(Quote).where(Quote.data_mode == c["mode"], Quote.trade_date == c["trade_date"])).all()}
    smap = {s.code: s for s in db.scalars(select(Stock).where(Stock.data_mode == c["mode"])).all()}
    if c["mode"] == "demo":
        codes = get_demo_members(code)
        items = []
        for cd in codes:
            q = qmap.get(cd); st = smap.get(cd)
            if q and st:
                items.append({"code": cd, "name": q.name, "price": q.price, "pct_chg": q.pct_chg, "amount": q.amount, "turnover": q.turnover, "volume_ratio": q.volume_ratio,
                              "limit_state": q.limit_state, "board_count": q.board_count, "status": q.status, "tags": st.tags or [], "is_leader": cd == sec.leader_code,
                              "is_suspended": q.is_suspended, "risk_notes": st.risk_notes or [], "primary_sector": st.sector_code == code, "sector_name": sec.name})
        members = sorted(items, key=lambda x: (x["status"] != "verified", -(x["pct_chg"] or -999)))
    else:
        for m in live_sector_members(db, code):
            cd = str(m.get("ts_code") or "").split(".")[0]
            q = qmap.get(cd); st = smap.get(cd)
            members.append({"code": cd, "name": m.get("name") or (q.name if q else cd), "price": q.price if q else None, "pct_chg": q.pct_chg if q else None,
                            "amount": q.amount if q else None, "turnover": q.turnover if q else None, "volume_ratio": q.volume_ratio if q else None,
                            "limit_state": q.limit_state if q else None, "board_count": q.board_count if q else 0, "status": q.status if q else "unquoted",
                            "tags": (st.tags if st else []), "is_leader": q is not None and q.code == (sec.leader_code or "").split(".")[0],
                            "is_suspended": False, "risk_notes": [], "primary_sector": True, "sector_name": sec.name})
        members.sort(key=lambda x: (x["pct_chg"] is None, -(x["pct_chg"] or 0)))
    leaders = [m for m in members if m["pct_chg"] is not None][:3]
    ladder_groups: dict[int, list[dict]] = {}
    for m in members:
        if m["limit_state"] in ("sealed", "limit_up"):
            ladder_groups.setdefault(m["board_count"] or 1, []).append(m)
    ladder = [{"height": h, "count": len(v), "stocks": v} for h, v in sorted(ladder_groups.items(), reverse=True)]
    chains = []
    news = []
    if c["mode"] == "demo":
        for ch in db.scalars(select(CausalChain).where(CausalChain.data_mode == "demo")).all():
            if any(nd.get("type") == "sector" and nd.get("entity_id") == code for nd in (ch.nodes or [])):
                chains.append({"id": ch.id, "title": ch.title, "status": ch.status, "direction": ch.direction, "confidence": ch.confidence, "strength": ch.strength,
                               "summary": ch.summary, "invalidation": ch.invalidation, "evidence_count": len(ch.evidence or []), "news_ids": ch.news_ids})
        for n in db.scalars(select(News).where(News.data_mode == "demo").order_by(News.importance.desc(), News.published_at.desc())).all():
            if any(e.get("type") == "sector" and e.get("id") == code for e in (n.entities or [])):
                news.append({"id": n.id, "title": n.title, "published_at": n.published_at, "status": n.status, "importance": n.importance, "source": n.source, "sentiment": n.sentiment, "trade_date": n.trade_date})
                if len(news) >= 6:
                    break
    return {
        "sector": sector_dict(sec), "minute_bars": minutes, "members": members, "leaders": leaders, "ladder": ladder,
        "chains": chains, "news": news, "validations": _validations(db, c, "sector", code, sec.name),
        "data_note": "真实模式：板块来自 Tushare MCP dc_index / dc_member（单源），行情仅覆盖自选与涨跌停股。" if c["mode"] == "live" else "演示模式：板块成分为多概念映射，成员可重叠；板块涨跌幅为演示合成口径。",
    }


# ---------------- stock detail ----------------
@router.get("/stocks/{code}")
def stock_detail(code: str, date: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = ctx(db, date)
    code6 = code.split(".")[0]
    stock = db.scalar(select(Stock).where(Stock.data_mode == c["mode"], Stock.code == code6))
    q = db.scalar(select(Quote).where(Quote.data_mode == c["mode"], Quote.trade_date == c["trade_date"], Quote.code == code6))
    if stock is None and q is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "个股不存在或当日无数据"})
    if stock is None:
        stock = Stock(id=f"{c['mode']}:{code6}", data_mode=c["mode"], code=code6, ts_code=q.ts_code, name=q.name, board="MAIN")
    qd = quote_dict(q) if q else None
    minutes = []
    daily_kline = []
    if c["mode"] == "demo" and q is not None:
        if not q.is_suspended:
            mins = list(db.scalars(select(MinuteBar).where(MinuteBar.data_mode == "demo", MinuteBar.trade_date == c["trade_date"], MinuteBar.entity_type == "stock", MinuteBar.entity_code == code6).order_by(MinuteBar.bar_time)).all())
            minutes = [{"time": m.bar_time, "price": m.price, "avg_price": m.avg_price, "pct_chg": m.pct_chg, "volume": m.volume, "amount": m.amount, "status": m.status} for m in mins]
        bars = list(db.scalars(select(DailyBar).where(DailyBar.data_mode == "demo", DailyBar.code == code6).order_by(DailyBar.trade_date.desc()).limit(60)).all())
        daily_kline = [{"date": b.trade_date, "open": b.open, "close": b.close, "low": b.low, "high": b.high, "volume": b.volume, "pct_chg": b.pct_chg, "is_limit_up": b.is_limit_up} for b in reversed(bars)]
    run = get_latest_run(db, c["mode"], c["trade_date"]) if c["mode"] == "demo" else None
    sig = db.scalar(select(Signal).where(Signal.run_id == run.id, Signal.code == code6)) if run else None
    lhb_rows = list(db.scalars(select(LhbRecord).where(LhbRecord.data_mode == c["mode"], LhbRecord.trade_date == c["trade_date"], LhbRecord.code == code6)).all())
    lhb = []
    for r in lhb_rows:
        seats = list(db.scalars(select(LhbSeat).where(LhbSeat.record_id == r.id).order_by(LhbSeat.side, LhbSeat.rank)).all())
        lhb.append({"id": r.id, "reason": r.reason, "reason_code": r.reason_code, "buy_amount": r.buy_amount, "sell_amount": r.sell_amount, "net_amount": r.net_amount,
                    "inst_buy": r.inst_buy, "inst_sell": r.inst_sell, "inst_net": r.inst_net, "seat_count": r.seat_count, "version": r.version, "status": r.status,
                    "notes": r.notes, "revision": r.revision,
                    "seats": [{"side": s.side, "rank": s.rank, "seat_name": s.seat_name, "buy": s.buy, "sell": s.sell, "net": s.net, "is_institution": s.is_institution} for s in seats]})
    sectors = []
    if c["mode"] == "demo":
        sec_codes = [stock.sector_code] + [sc for sc, members in SECTOR_MEMBERS.items() if code6 in members and sc != stock.sector_code]
        sec_map = {s.code: s for s in db.scalars(select(Sector).where(Sector.data_mode == "demo", Sector.trade_date == c["trade_date"])).all()}
        for sc in sec_codes:
            s = sec_map.get(sc)
            if s:
                sectors.append({"code": s.code, "name": s.name, "type": s.type, "pct_chg": s.pct_chg, "heat": s.heat, "limit_up_count": s.limit_up_count, "primary": sc == stock.sector_code})
    else:
        if stock.sector_code:
            s = db.scalar(select(Sector).where(Sector.data_mode == "live", Sector.trade_date == c["trade_date"], Sector.code == stock.sector_code))
            if s:
                sectors.append({"code": s.code, "name": s.name, "type": s.type, "pct_chg": s.pct_chg, "heat": s.heat, "limit_up_count": s.limit_up_count, "primary": True})
    news = []
    chains = []
    if c["mode"] == "demo":
        for n in db.scalars(select(News).where(News.data_mode == "demo").order_by(News.importance.desc(), News.published_at.desc())).all():
            if any(e.get("type") == "stock" and e.get("id") == code6 for e in (n.entities or [])):
                news.append({"id": n.id, "title": n.title, "published_at": n.published_at, "trade_date": n.trade_date, "status": n.status, "importance": n.importance, "source": n.source, "sentiment": n.sentiment})
                if len(news) >= 7:
                    break
        for ch in db.scalars(select(CausalChain).where(CausalChain.data_mode == "demo")).all():
            if any(nd.get("type") == "stock" and nd.get("entity_id") == code6 for nd in (ch.nodes or [])):
                chains.append({"id": ch.id, "title": ch.title, "status": ch.status, "direction": ch.direction, "confidence": ch.confidence, "strength": ch.strength, "news_ids": ch.news_ids})
    anomalies = []
    for a in db.scalars(select(AnomalyEvent).where(AnomalyEvent.data_mode == c["mode"], AnomalyEvent.trade_date == c["trade_date"], AnomalyEvent.code == code6).order_by(AnomalyEvent.event_time.desc())).all():
        anomalies.append({"id": a.id, "rule_id": a.rule_id, "type_label": a.type_label, "direction": a.direction, "event_time": a.event_time, "value": a.value, "threshold": a.threshold, "window": a.window,
                          "severity": a.severity, "status": a.status, "state": a.state, "handle_status": a.handle_status, "description": a.description, "strategy_tag": a.strategy_tag, "retracted": a.state == "retracted", "retract_reason": a.retract_reason})
    pool = None
    if c["mode"] == "demo":
        av = active_version(db)
        p = db.scalar(select(TrackingPool).where(TrackingPool.strategy_version == (av.version if av else "v1.2.0"), TrackingPool.code == code6))
        if p:
            pool = {"status": p.status, "segment": p.segment, "first_seen": p.first_seen, "last_seen": p.last_seen, "tracking_days": p.tracking_days, "up_streak_days": p.up_streak_days,
                    "weak_streak": p.weak_streak, "missing_days": p.missing_days, "score_ema": p.score_ema, "focus_score": p.focus_score, "entry_reason": p.entry_reason,
                    "exit_reason": p.exit_reason, "exit_date": p.exit_date, "history": p.history or []}
    # peers
    peers = []
    if c["mode"] == "demo" and stock.sector_code:
        peer_codes = [x for x in get_demo_members(stock.sector_code) if x != code6]
        pq = {qq.code: qq for qq in db.scalars(select(Quote).where(Quote.data_mode == "demo", Quote.trade_date == c["trade_date"], Quote.code.in_(peer_codes))).all()} if peer_codes else {}
        peers = sorted([{"code": qq.code, "name": qq.name, "price": qq.price, "pct_chg": qq.pct_chg, "limit_state": qq.limit_state, "board_count": qq.board_count, "status": qq.status} for qq in pq.values()], key=lambda x: -x["pct_chg"])[:6]
    elif c["mode"] == "live" and stock.sector_code:
        rows = list(db.scalars(select(Quote).where(Quote.data_mode == "live", Quote.trade_date == c["trade_date"], Quote.sector_code == stock.sector_code, Quote.code != code6)).all())
        peers = sorted([{"code": qq.code, "name": qq.name, "price": qq.price, "pct_chg": qq.pct_chg, "limit_state": qq.limit_state, "board_count": qq.board_count, "status": qq.status} for qq in rows], key=lambda x: -x["pct_chg"])[:6]
    return {
        "stock": stock_dict(stock), "quote": qd, "signal": signal_dict(sig) if sig else None,
        "signal_note": "" if sig else ("真实模式暂不输出正式策略信号（避免单源/覆盖不足误导）；请切回演示模式查看完整评分与证据链。" if c["mode"] == "live" else "当日暂无该标的评分记录"),
        "tracking": pool, "minute_bars": minutes, "daily_kline": daily_kline, "lhb_records": lhb, "sectors": sectors,
        "news": news, "chains": chains, "anomalies": anomalies, "validations": _validations(db, c, "stock", code6, stock.name, qd),
        "peers": peers, "data_mode": c["mode"], "trade_date": c["trade_date"],
        "data_note": "真实模式：个股行情仅覆盖自选与涨跌停股；分时、日 K、板块成分行情待扩展。" if c["mode"] == "live" else "演示模式：全部行情、分时与日 K 均由可复现种子生成，不代表真实市场。",
    }
