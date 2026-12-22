from __future__ import annotations

import math
import re
import uuid
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..bus import bus
from ..config import now_bj, now_iso
from ..db import add_audit, get_data_mode, get_db, get_setting
from ..demo_market import D1, D2, DEMO_MODE, STOCK_DEFS
from ..models import (
    Alert, AnomalyEvent, AnomalyRule, CausalChain, LhbRecord, LhbSeat, MinuteBar, News, Quote, Stock, TrackingPool, User, Watchlist,
)
from ..security import get_current_user, require_permission
from ..services.ai_gateway import run_task
from ..services.verification import verify_pair
from .common import ctx, get_latest_run, index_dict, live_phase, quote_dict, signal_dict, stock_dict

router = APIRouter()


# ================= 龙虎榜 =================
def _lhb_dict(r: LhbRecord) -> dict:
    return {
        "id": r.id, "trade_date": r.trade_date, "code": r.code, "name": r.name, "close": r.close, "pct_chg": r.pct_chg,
        "turnover": r.turnover, "amount": r.amount, "reason": r.reason, "reason_code": r.reason_code, "buy_amount": r.buy_amount,
        "sell_amount": r.sell_amount, "net_amount": r.net_amount, "inst_buy": r.inst_buy, "inst_sell": r.inst_sell,
        "inst_net": r.inst_net, "seat_count": r.seat_count, "version": r.version, "status": r.status, "notes": r.notes,
        "revision": r.revision or {}, "as_of": r.as_of, "source_a": r.source_a or {}, "source_b": r.source_b or {},
    }


@router.get("/dragon-tiger")
def dragon_tiger(date: str | None = None, q: str = "", reason: str = "", version: str = "", status: str = "",
                 min_net: float | None = None, sort: str = "net_desc", db: Session = Depends(get_db),
                 user: User = Depends(get_current_user)):
    c = ctx(db, date); mode = c["mode"]; td = c["trade_date"]
    rows = list(db.scalars(select(LhbRecord).where(LhbRecord.data_mode == mode, LhbRecord.trade_date == td)).all())
    all_rows = list(rows)
    if q:
        kw = q.strip().lower()
        rows = [r for r in rows if kw in r.code.lower() or kw in r.name.lower() or kw in (r.reason or "").lower()]
    if reason:
        rows = [r for r in rows if r.reason_code == reason or r.reason == reason]
    if version:
        rows = [r for r in rows if r.version == version]
    if status:
        rows = [r for r in rows if r.status == status]
    if min_net is not None:
        rows = [r for r in rows if r.net_amount >= min_net]
    keymap = {"net_desc": lambda r: -r.net_amount, "net_asc": lambda r: r.net_amount, "buy_desc": lambda r: -r.buy_amount,
              "pct_desc": lambda r: -r.pct_chg, "inst_desc": lambda r: -r.inst_net}
    rows.sort(key=keymap.get(sort, keymap["net_desc"]))
    summary = {
        "total_records": len(all_rows), "filtered_records": len(rows),
        "total_buy": sum(r.buy_amount for r in all_rows), "total_sell": sum(r.sell_amount for r in all_rows),
        "total_net": sum(r.net_amount for r in all_rows), "inst_net": sum(r.inst_net for r in all_rows),
        "provisional_count": sum(1 for r in all_rows if r.version == "provisional"),
        "conflict_count": sum(1 for r in all_rows if r.status == "conflict"),
        "verified_count": sum(1 for r in all_rows if r.status == "verified"),
        "single_source_count": sum(1 for r in all_rows if r.status == "single_source"),
        "revised_count": sum(1 for r in all_rows if r.revision),
        "data_status": "single_source" if all_rows and all(r.status == "single_source" for r in all_rows) else ("provisional" if any(r.version == "provisional" for r in all_rows) else ("partial" if any(r.status == "conflict" for r in all_rows) else "final")),
        "publish_time": "19:30（演示）" if mode == "demo" else (now_bp_from_rows(all_rows)),
        "reasons": sorted({r.reason_code: r.reason for r in all_rows}.items()),
    }
    return {"trade_date": td, "mode": mode, "summary": summary, "items": [_lhb_dict(r) for r in rows],
            "data_note": "真实模式：Tushare MCP top_list/top_inst 单源，暂无第二独立龙虎榜源；不升级为双源已验证。" if mode == "live" else "演示模式：含 1 条临时版、1 条冲突、1 条修订记录；席位名称为演示数据。",
            "filters": {"q": q, "reason": reason, "version": version, "status": status, "min_net": min_net, "sort": sort}}


def now_bp_from_rows(rows: list[LhbRecord]) -> str:
    return rows[0].as_of[11:16] + "（MCP 最近同步）" if rows and rows[0].as_of else "--"


@router.get("/dragon-tiger/{record_id}")
def dragon_tiger_detail(record_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    r = db.get(LhbRecord, record_id)
    if r is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "龙虎榜记录不存在"})
    seats = list(db.scalars(select(LhbSeat).where(LhbSeat.record_id == record_id).order_by(LhbSeat.side, LhbSeat.rank)).all())
    out = _lhb_dict(r)
    out["seats"] = [{"side": s.side, "rank": s.rank, "seat_name": s.seat_name, "normalized_name": s.normalized_name, "buy": s.buy, "sell": s.sell,
                     "net": s.net, "is_institution": s.is_institution} for s in seats]
    out["seats_buy"] = [s for s in out["seats"] if s["side"] == "buy"]
    out["seats_sell"] = [s for s in out["seats"] if s["side"] == "sell"]
    return out


# ================= 连板梯队 =================
def _ladder_stock(q: Quote, stock: Stock | None = None) -> dict:
    return {"code": q.code, "name": q.name, "price": q.price, "pct_chg": q.pct_chg, "limit_state": q.limit_state, "board_count": q.board_count,
            "first_limit_time": q.first_limit_time, "last_limit_time": q.last_limit_time, "open_times": q.open_times, "seal_amount": q.seal_amount,
            "turnover": q.turnover, "amount": q.amount, "volume_ratio": q.volume_ratio, "sector_name": q.sector_name, "sector_code": q.sector_code,
            "tags": (stock.tags if stock else []) or [], "status": q.status, "is_st": q.is_st, "is_new": q.is_new, "note": q.note,
            "risk_notes": (stock.risk_notes if stock else []) or [], "change": q.change, "limit_up": q.limit_up, "limit_down": q.limit_down,
            "as_of": q.as_of, "pct_chg_prev": None}


@router.get("/limit-ladder")
def limit_ladder(date: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = ctx(db, date); mode = c["mode"]; td = c["trade_date"]
    quotes = list(db.scalars(select(Quote).where(Quote.data_mode == mode, Quote.trade_date == td)).all())
    stocks = {s.code: s for s in db.scalars(select(Stock).where(Stock.data_mode == mode)).all()}
    limit_up_q = [q for q in quotes if q.limit_state in ("sealed", "limit_up") and q.status == "verified"]
    broken_q = [q for q in quotes if q.limit_state == "broken"]
    limit_down_q = [q for q in quotes if q.limit_state == "limit_down"]
    groups: dict[int, list[dict]] = {}
    for q in limit_up_q:
        groups.setdefault(q.board_count or 1, []).append(_ladder_stock(q, stocks.get(q.code)))
    ladder = []
    for h in sorted(groups.keys(), reverse=True):
        arr = sorted(groups[h], key=lambda x: (x["first_limit_time"] or "99:99", -x["seal_amount"]))
        ladder.append({"height": h, "label": f"{h} 连板" if h > 1 else "首板", "count": len(arr), "stocks": arr})
    max_board = max(groups.keys(), default=0)
    # cross-scenario prior-day limit-up performance for demo; live unavailable
    yesterday_perf = []
    yp_avg = None; yp_rate = None; yp_promote = 0; yp_total = 0
    if mode == "demo":
        other = D2 if td == D1 else D1
        other_quotes = {q.code: q for q in db.scalars(select(Quote).where(Quote.data_mode == "demo", Quote.trade_date == other)).all()}
        all_grid = {}
        for q in quotes:
            all_grid[q.code] = q
        for q in other_quotes.values():
            if q.limit_state in ("sealed", "limit_up") and q.status == "verified":
                cur = all_grid.get(q.code)
                if cur is None:
                    continue
                promoted = cur.limit_state in ("sealed", "limit_up") and cur.status == "verified"
                yp_total += 1
                if promoted:
                    yp_promote += 1
                yesterday_perf.append({"code": cur.code, "name": cur.name, "prev_board_count": q.board_count, "current_pct_chg": cur.pct_chg,
                                       "current_limit_state": cur.limit_state, "current_price": cur.price, "promoted": promoted, "status": cur.status,
                                       "amount": cur.amount, "sector_name": cur.sector_name})
        if yesterday_perf:
            yp_avg = round(sum(x["current_pct_chg"] for x in yesterday_perf) / len(yesterday_perf), 2)
            yp_rate = round(yp_promote / yp_total * 100, 1)
        yesterday_perf.sort(key=lambda x: -x["current_pct_chg"])
    continuation_ratio = round(sum(1 for q in limit_up_q if (q.board_count or 0) >= 2) / len(limit_up_q) * 100, 1) if limit_up_q else 0.0
    stats = {
        "limit_up": len(limit_up_q), "limit_down": len(limit_down_q), "broken": len(broken_q),
        "broken_rate": round(len(broken_q) / max(len(limit_up_q) + len(broken_q), 1) * 100, 1),
        "max_board": max_board, "continuation_ratio": continuation_ratio,
        "promotion_rate": yp_rate, "yesterday_avg_pct": yp_avg, "yesterday_promoted": yp_promote, "yesterday_total": yp_total,
        "seal_total": sum(q.seal_amount for q in limit_up_q), "limit_up_amount": sum(q.amount for q in limit_up_q),
        "early_seal_count": sum(1 for q in limit_up_q if (q.first_limit_time or "99:99") <= "10:00"),
        "one_word_count": sum(1 for q in limit_up_q if q.open_times == 0 and (q.first_limit_time or "99:99") <= "09:35"),
    }
    if mode == "live":
        ls = c.get("live_stats") or {}
        stats["limit_up"] = int(ls.get("limit_up", len(limit_up_q))); stats["limit_down"] = int(ls.get("limit_down", len(limit_down_q)))
        stats["broken"] = int(ls.get("broken", len(broken_q))); stats["broken_rate"] = ls.get("broken_rate", stats["broken_rate"])
        stats["max_board"] = max(max_board, int(ls.get("max_board") or 0))
    return {
        "trade_date": td, "mode": mode, "stats": stats, "ladder": ladder,
        "broken": [_ladder_stock(q, stocks.get(q.code)) for q in sorted(broken_q, key=lambda q: -q.pct_chg)],
        "limit_down": [_ladder_stock(q, stocks.get(q.code)) for q in sorted(limit_down_q, key=lambda q: q.pct_chg)],
        "yesterday_perf": yesterday_perf,
        "notes": {
            "rules": "连板高度 = 连续涨停交易日数；首板为 1 板；20cm/30cm 按对应板块涨跌幅限制识别（演示数据）。",
            "ladder": "未开板且封单充足的涨停股才进入梯队；炸板、跌停单独分组。",
            "yesterday": "演示 D1 与 D2 为独立情景日、非连续交易日；此处“上一情景日涨停股表现”仅作指标演示，不能与连续行情混用。" if mode == "demo" else "真实模式暂无上一交易日涨停池对照（需历史同步），晋级率以占位符展示。",
            "new_st": "ST 与上市不足 5 个交易日的新股不进入连板梯队；真实模式 ST 识别依赖证券主数据。",
            "actual_scope": "真实模式：涨停/炸板/跌停来自 Tushare MCP limit_list_d 全市场统计；个股快照覆盖这些标的与自选股（腾讯行情交叉验证）。",
        },
        "data_note": "真实模式：涨停梯队来自 Tushare MCP（limit_list_d / limit_step）与腾讯快照交叉验证；未匹配到实时快照的涨停股仍计入统计。" if mode == "live" else "演示模式：D1 扩散日 12 家涨停（最高 5 板），D2 退潮日 6 家涨停（最高 3 板）。",
    }


# ================= 分时联动 =================
LINKAGE_PRESETS = [
    {"id": "semi_leader", "label": "半导体龙头联动", "main": "stock:688101", "compares": ["sector:BK1001", "index:399006.SZ"], "note": "5 板龙头 vs 半导体板块 vs 创业板指"},
    {"id": "ai_ladder", "label": "AI 梯队联动", "main": "stock:300106", "compares": ["sector:BK1003", "stock:300103", "index:399006.SZ"], "note": "4 板龙头 vs AI 板块 vs 3 板跟随"},
    {"id": "low_altitude", "label": "低空经济共振", "main": "stock:688105", "compares": ["sector:BK1008", "index:000852.SH"], "note": "低空经济 2 板 vs 板块 vs 中证 1000"},
    {"id": "index_style", "label": "成长 vs 权重风格", "main": "index:399006.SZ", "compares": ["index:000300.SH", "index:000001.SH"], "note": "创业板指 vs 沪深 300 vs 上证指数"},
    {"id": "broken_risk", "label": "炸板股 vs 板块背离", "main": "stock:600119", "compares": ["sector:BK1002", "index:000001.SH"], "note": "炸板股 vs 新能源板块 vs 上证指数"},
]


def _mins(db: Session, td: str, key: str) -> list[MinuteBar]:
    etype, _, code = key.partition(":")
    if not etype or not code:
        return []
    return list(db.scalars(select(MinuteBar).where(MinuteBar.data_mode == "demo", MinuteBar.trade_date == td, MinuteBar.entity_type == etype, MinuteBar.entity_code == code).order_by(MinuteBar.bar_time)).all())


def _entity_meta(db: Session, td: str, key: str) -> dict:
    etype, _, code = key.partition(":")
    rows = _mins(db, td, key)
    name = rows[0].entity_name if rows else code
    return {"key": key, "type": etype, "code": code, "name": name, "type_label": {"index": "指数", "sector": "板块", "stock": "个股"}.get(etype, etype)}


@router.get("/intraday-linkage")
def linkage_meta(date: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = ctx(db, date); td = c["trade_date"]
    if c["mode"] == "live":
        return {"trade_date": td, "mode": "live", "entities": [], "presets": [], "available": False,
                "data_note": "真实模式分时联动待配置：MCP 提供 rt_min_daily 工具可按需接入；当前仅演示模式具备完整 241 分钟分时数据。", "coverage_note": ""}
    keys = list(db.scalars(select(MinuteBar.entity_type.concat(":").concat(MinuteBar.entity_code)).where(MinuteBar.data_mode == "demo", MinuteBar.trade_date == td).distinct()).all())
    entities = [_entity_meta(db, td, k) for k in keys]
    order = {"index": 0, "sector": 1, "stock": 2}
    entities.sort(key=lambda e: (order.get(e["type"], 9), e["code"]))
    return {"trade_date": td, "mode": "demo", "entities": entities, "presets": LINKAGE_PRESETS, "available": True,
            "data_note": "分时覆盖 241 个时点（09:30-11:30、13:01-15:00）；600116 含 2 分钟采集缺口，688105 含 2 分钟冲突点，600123 停牌无分时。",
            "coverage_note": "联动仅表示统计相关，不代表因果；缺口与冲突点不计入相关系数计算。"}


def _corr(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 5:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    vx = sum((x - mx) ** 2 for x in xs); vy = sum((y - my) ** 2 for y in ys)
    if vx <= 1e-12 or vy <= 1e-12:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / math.sqrt(vx * vy)


@router.get("/intraday-linkage/compute")
def linkage_compute(main: str = "stock:688101", compares: str = "sector:BK1001,index:399006.SZ", date: str | None = None,
                    db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = ctx(db, date); td = c["trade_date"]
    if c["mode"] == "live":
        return {"available": False, "reason": "真实模式分时联动待配置", "trade_date": td, "main": None, "compares": [], "stats": [], "divergence": [], "summary": [], "coverage": {}, "presets": []}
    comp_keys = [k.strip() for k in compares.split(",") if k.strip()][:3]
    main_key = main.strip()
    main_bars = _mins(db, td, main_key)
    if not main_bars:
        raise HTTPException(status_code=404, detail={"code": "NO_MINUTE_DATA", "message": "主标的当日无分时数据（可能停牌或代码不存在）"})
    main_meta = _entity_meta(db, td, main_key)
    times = [b.bar_time for b in main_bars]
    main_valid = {b.bar_time: b for b in main_bars if b.status == "ok"}
    main_series = [{"time": b.bar_time, "price": b.price, "pct_chg": b.pct_chg, "avg_price": b.avg_price, "volume": b.volume, "status": b.status} for b in main_bars]
    comps_out = []
    stats = []
    divergence = []
    common_missing = []
    conflict_minutes = sum(1 for b in main_bars if b.status == "conflict")
    for ck in comp_keys:
        cbars = _mins(db, td, ck)
        meta = _entity_meta(db, td, ck)
        cmap = {b.bar_time: b for b in cbars}
        comps_out.append({"key": ck, **meta, "series": [{"time": b.bar_time, "price": b.price, "pct_chg": b.pct_chg, "status": b.status} for b in cbars]})
        pairs = [(b.bar_time, b.pct_chg, cmap[b.bar_time].pct_chg) for b in main_bars if b.status == "ok" and b.bar_time in cmap and cmap[b.bar_time].status == "ok"]
        xs = [p[1] for p in pairs]; ys = [p[2] for p in pairs]
        corr = _corr(xs, ys)
        # minute-return correlation
        rets_m = [(xs[i] - xs[i - 1]) for i in range(1, len(xs))]
        rets_c = [(ys[i] - ys[i - 1]) for i in range(1, len(ys))]
        rcorr = _corr(rets_m, rets_c) if len(rets_m) >= 5 else None
        # lead-lag on pct levels
        best_lag, best_val = 0, None
        for lag in range(-8, 9):
            if lag >= 0:
                a = xs[lag:]; b2 = ys[:len(ys) - lag] if lag > 0 else ys
            else:
                a = xs[:len(xs) + lag]; b2 = ys[-lag:]
            if len(a) < 30:
                continue
            val = _corr(a, b2)
            if val is not None and (best_val is None or abs(val) > abs(best_val)):
                best_val, best_lag = val, lag
        lead_label = "同步" if best_lag == 0 else (f"主标的领先 {best_lag} 分钟" if best_lag > 0 else f"对照领先 {-best_lag} 分钟")
        strength = round(min(100.0, abs(corr or 0) * 70 + abs(rcorr or 0) * 30), 1) if corr is not None else None
        avg_spread = round(sum(a - b for a, b in zip(xs, ys)) / len(xs), 2) if xs else None
        cover = len(pairs) / 241 * 100
        stats.append({"key": ck, "name": meta["name"], "type": meta["type"], "corr": round(corr, 3) if corr is not None else None,
                      "return_corr": round(rcorr, 3) if rcorr is not None else None, "lead_lag_min": best_lag, "lead_lag_label": lead_label,
                      "lead_lag_corr": round(best_val, 3) if best_val is not None else None, "linkage_strength": strength, "avg_spread": avg_spread,
                      "coverage": round(cover, 1), "overlap_points": len(pairs),
                      "summary": (f"{meta['name']}：分时相关性 {corr:.2f}，{lead_label}，联动强度 {strength:.0f}" if corr is not None else f"{meta['name']}：重叠样本不足，无法计算相关性")})
        # divergence segments: |main pct - comp pct| >= 2.0pp for at least 10 consecutive valid minutes
        seg = []
        for t, a, b in pairs:
            if abs(a - b) >= 2.0:
                seg.append((t, a, b, a - b))
            else:
                if len(seg) >= 10:
                    divergence.append({"compare": meta["name"], "key": ck, "start": seg[0][0], "end": seg[-1][0], "minutes": len(seg),
                                       "avg_spread": round(sum(x[3] for x in seg) / len(seg), 2), "main_pct": seg[-1][1], "compare_pct": seg[-1][2],
                                       "desc": f"{meta['name']} 与主标的背离 {len(seg)} 分钟，平均偏离 {round(sum(x[3] for x in seg) / len(seg), 2):+.2f}pp"})
                seg = []
        if len(seg) >= 10:
            divergence.append({"compare": meta["name"], "key": ck, "start": seg[0][0], "end": seg[-1][0], "minutes": len(seg),
                               "avg_spread": round(sum(x[3] for x in seg) / len(seg), 2), "main_pct": seg[-1][1], "compare_pct": seg[-1][2],
                               "desc": f"{meta['name']} 与主标的背离 {len(seg)} 分钟，平均偏离 {round(sum(x[3] for x in seg) / len(seg), 2):+.2f}pp"})
        for t in times:
            if (b := main_valid.get(t)) is not None and (t not in cmap or cmap[t].status != "ok"):
                common_missing.append(t)
    # missing segments
    missing_times = [b.bar_time for b in main_bars if b.status != "ok"]
    missing_ranges = []
    if missing_times:
        start = prev = missing_times[0]
        for t in missing_times[1:]:
            if t == prev:
                continue
            try:
                from datetime import datetime as _dt
                gap = (_dt.strptime(t, "%H:%M") - _dt.strptime(prev, "%H:%M")).total_seconds()
            except Exception:
                gap = 999
            if gap <= 61:
                prev = t
            else:
                missing_ranges.append({"start": start, "end": prev, "count": 1})
                start = prev = t
        missing_ranges.append({"start": start, "end": prev, "count": len(missing_times)})
        missing_ranges = missing_ranges[:6]
    coverage = {"total_minutes": 241, "main_points": len(main_bars), "main_valid_points": len(main_valid), "missing_minutes": len(missing_times),
                "missing_ranges": missing_ranges, "conflict_minutes": conflict_minutes, "compare_missing_overlap": len(set(common_missing))}
    summary = [s["summary"] for s in stats]
    if divergence:
        summary.append("显著背离：" + "；".join(d["desc"] for d in divergence[:2]))
    else:
        summary.append("未发现持续 10 分钟以上、偏离 ≥2.0 个百分点的显著背离")
    if missing_times or conflict_minutes:
        summary.append(f"数据质量：主标的缺失 {len(missing_times)} 分钟、冲突 {conflict_minutes} 分钟，均已从相关性计算中剔除")
    return {"available": True, "trade_date": td, "main": {"key": main_key, **main_meta, "series": main_series}, "compares": comps_out,
            "stats": stats, "divergence": divergence, "summary": summary, "coverage": coverage, "presets": LINKAGE_PRESETS,
            "caveat": "分时联动为统计相关性观察，不代表因果；不可单独作为交易依据。"}


# ================= 异动 =================
def _rule_dict(r: AnomalyRule) -> dict:
    return {"id": r.id, "rule_id": r.rule_id, "version": r.version, "name": r.name, "entity_type": r.entity_type, "type_label": r.type_label,
            "category": r.category, "scope": r.scope, "enabled": r.enabled, "active": r.active, "severity": r.severity, "threshold": r.threshold,
            "threshold_unit": r.threshold_unit, "window": r.window, "cooldown_s": r.cooldown_s, "session": r.session, "source_type": r.source_type,
            "description": r.description, "params": r.params or {}, "preview": r.preview or {}, "history": r.history or [],
            "updated_by": r.updated_by, "updated_at": r.updated_at}


def _event_dict(e: AnomalyEvent) -> dict:
    return {"id": e.id, "data_mode": e.data_mode, "rule_id": e.rule_id, "rule_version": e.rule_version, "trade_date": e.trade_date,
            "triggered_at": e.triggered_at, "event_time": e.event_time, "entity_type": e.entity_type, "entity_id": e.entity_id, "code": e.code,
            "name": e.name, "type_label": e.type_label, "direction": e.direction, "title": e.title, "description": e.description, "value": e.value,
            "threshold": e.threshold, "window": e.window, "severity": e.severity, "source_type": e.source_type, "status": e.status, "state": e.state,
            "related_news_id": e.related_news_id, "strategy_tag": e.strategy_tag, "handle_status": e.handle_status, "cooldown_until": e.cooldown_until,
            "merged_count": e.merged_count, "evidence": e.evidence or {}, "retract_reason": e.retract_reason, "as_of": e.as_of}


@router.get("/anomalies")
def anomalies(date: str | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    c = ctx(db, date); mode = c["mode"]; td = c["trade_date"]
    events = list(db.scalars(select(AnomalyEvent).where(AnomalyEvent.data_mode == mode, AnomalyEvent.trade_date == td).order_by(AnomalyEvent.triggered_at.desc())).all())
    rules = list(db.scalars(select(AnomalyRule).where(AnomalyRule.active == True).order_by(AnomalyRule.rule_id)).all())  # noqa: E712
    verified = [e for e in events if e.status == "verified" and e.state == "active"]
    stats = {"total": len(events), "verified_active": len(verified), "retracted": sum(1 for e in events if e.state == "retracted"),
             "conflict": sum(1 for e in events if e.status == "conflict"), "pending_handle": sum(1 for e in events if e.handle_status == "pending"),
             "merged": sum(max(e.merged_count - 1, 0) for e in events), "rules_total": len(rules), "rules_enabled": sum(1 for r in rules if r.enabled),
             "by_severity": {sev: sum(1 for e in verified if e.severity == sev) for sev in ("高", "中", "低")},
             "by_type": sorted([{"type": t, "count": sum(1 for e in verified if e.type_label == t)} for t in {e.type_label for e in verified}], key=lambda x: -x["count"])}
    scenario = str(get_setting(db, "demo_scenario", "D0") or "D0")
    note = "真实模式暂未启用盘中异动检测（规则库已就绪，需在真实模式扩展分钟级行情后开启）。" if mode == "live" else ("演练 D2：双源中断，盘中增量暂停；以下为最后有效事件。" if scenario == "D2" else "演示模式：含 1 条冷却合并、2 条冲突撤销的异动记录；盘中每 5 个 tick 生成演示增量异动。")
    return {"trade_date": td, "mode": mode, "events": [_event_dict(e) for e in events], "rules": [_rule_dict(r) for r in rules], "stats": stats, "data_note": note}


@router.post("/anomalies/events/{event_id}/ack")
def anomaly_ack(event_id: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("alerts:ack"))):
    e = db.get(AnomalyEvent, event_id)
    if e is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "异动事件不存在"})
    action = payload.get("action") or "ack"
    if action not in ("ack", "ignore"):
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "action 仅支持 ack / ignore"})
    before = e.handle_status
    e.handle_status = "acked" if action == "ack" else "ignored"
    add_audit(db, user.username, user.role, f"anomaly.{action}", "anomaly_event", event_id, before={"handle_status": before}, after={"handle_status": e.handle_status})
    db.commit()
    bus.publish("anomaly.updated", {"event": _event_dict(e)}, channels=["market", "ops"], source="api", data_mode=e.data_mode)
    return {"ok": True, "event": _event_dict(e)}


def _preview_rule(db: Session, rule: AnomalyRule, threshold: float, window: str) -> dict:
    td = D1
    if rule.rule_id in ("R01", "R02"):
        try:
            minutes = int(window.replace("m", ""))
        except Exception:
            minutes = 3
        minutes = max(1, min(minutes, 30))
        bars = list(db.scalars(select(MinuteBar).where(MinuteBar.data_mode == "demo", MinuteBar.trade_date == td, MinuteBar.entity_type == "stock").order_by(MinuteBar.entity_code, MinuteBar.bar_time)).all())
        by_code: dict[str, list[MinuteBar]] = {}
        for b in bars:
            by_code.setdefault(b.entity_code, []).append(b)
        hits = []
        for code, arr in by_code.items():
            for i in range(minutes, len(arr)):
                if arr[i].status != "ok" or arr[i - minutes].status != "ok":
                    continue
                delta = arr[i].pct_chg - arr[i - minutes].pct_chg
                if (rule.rule_id == "R01" and delta >= threshold) or (rule.rule_id == "R02" and delta <= threshold):
                    hits.append({"code": code, "name": arr[i].entity_name, "time": arr[i].bar_time, "change": round(delta, 2), "price": arr[i].price})
                    break
        return {"estimated_triggers": len(hits) * 3 if hits else 0, "sample_window_hits": len(hits), "sample": hits[:6], "scanned_stocks": len(by_code),
                "note": f"基于 D1 演示分时回放：{len(by_code)} 只股票、{minutes} 分钟窗口；估计触发次数按 3 个典型时段外推，仅用于阈值影响预览。"}
    existing = db.query(AnomalyEvent).filter(AnomalyEvent.rule_id == rule.rule_id, AnomalyEvent.status == "verified").count()
    return {"estimated_triggers": existing * 20, "sample_window_hits": existing, "sample": [], "scanned_stocks": 40,
            "note": "该规则不适用分钟涨跌幅回放，预览按近 20 个演示交易日历史触发数外推；修改阈值后实际影响需在影子规则中验证。"}


@router.post("/anomalies/rules/{rule_id}/preview")
def anomaly_rule_preview(rule_id: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("rules:manage"))):
    rule = db.scalar(select(AnomalyRule).where(AnomalyRule.rule_id == rule_id, AnomalyRule.active == True))  # noqa: E712
    if rule is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "规则不存在"})
    threshold = float(payload.get("threshold", rule.threshold))
    window = str(payload.get("window", rule.window))
    out = _preview_rule(db, rule, threshold, window)
    out.update({"rule_id": rule_id, "threshold": threshold, "window": window})
    return out


@router.post("/anomalies/rules/{rule_id}/versions")
def anomaly_rule_version(rule_id: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("rules:manage"))):
    old = db.scalar(select(AnomalyRule).where(AnomalyRule.rule_id == rule_id, AnomalyRule.active == True))  # noqa: E712
    if old is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "规则不存在"})
    try:
        threshold = float(payload.get("threshold", old.threshold))
        cooldown = int(payload.get("cooldown_s", old.cooldown_s))
    except Exception:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "阈值/冷却时间必须为数字"})
    window = str(payload.get("window") or old.window)
    severity = str(payload.get("severity") or old.severity)
    enabled = bool(payload.get("enabled", old.enabled))
    description = str(payload.get("description") or old.description).strip()
    if window not in ("1m", "3m", "5m", "15m", "1h", "当日"):
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "窗口仅支持 1m/3m/5m/15m/1h/当日"})
    if not 0 <= cooldown <= 3600:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "冷却时间必须在 0-3600 秒之间"})
    if severity not in ("低", "中", "高"):
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "级别仅支持 低/中/高"})
    if rule_id in ("R01", "R02") and not (-20 <= threshold <= 20):
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "涨跌幅阈值超出合理范围（-20 ~ 20）"})
    if rule_id == "R01" and threshold <= 0:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "快速拉升阈值必须为正数"})
    if rule_id == "R02" and threshold >= 0:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "快速下跌阈值必须为负数"})
    parts = [int(x) for x in old.version.split(".")]
    new_version = f"{parts[0]}.{parts[1]}.{parts[2] + 1}"
    preview = _preview_rule(db, old, threshold, window)
    history = list(old.history or []) + [{"version": new_version, "date": now_iso()[:10], "by": user.username, "note": str(payload.get("note") or "阈值/参数调整")[:120]}]
    new_rule = AnomalyRule(
        id=f"{rule_id}:{new_version}", rule_id=rule_id, version=new_version, name=old.name, entity_type=old.entity_type, type_label=old.type_label,
        category=old.category, scope=old.scope, enabled=enabled, active=True, severity=severity, threshold=threshold, threshold_unit=old.threshold_unit,
        window=window, cooldown_s=cooldown, session=old.session, source_type=old.source_type, description=description,
        params={**(old.params or {}), **(payload.get("params") or {})}, preview=preview, history=history, updated_by=user.username, updated_at=now_iso(),
    )
    old.active = False
    db.add(new_rule)
    add_audit(db, user.username, user.role, "rule.new_version", "anomaly_rule", new_rule.id,
              before={"version": old.version, "threshold": old.threshold, "window": old.window, "enabled": old.enabled},
              after={"version": new_version, "threshold": threshold, "window": window, "enabled": enabled, "severity": severity})
    db.commit()
    bus.publish("rule.updated", {"rule": _rule_dict(new_rule)}, channels=["market", "ops"], source="api", data_mode="demo")
    return {"ok": True, "rule": _rule_dict(new_rule), "previous_version": old.version}


# ================= 通知中心 =================
@router.get("/notifications")
def notifications(status: str = "", db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    mode = get_data_mode(db)
    rows = list(db.scalars(select(Alert).where(Alert.data_mode == mode).order_by(Alert.created_at.desc())).all())
    counts = {"active": sum(1 for r in rows if r.status == "active"), "acked": sum(1 for r in rows if r.status == "acked"), "silenced": sum(1 for r in rows if r.status == "silenced")}
    if status:
        rows = [r for r in rows if r.status == status]
    return {"items": [{"id": a.id, "level": a.level, "title": a.title, "message": a.message, "entity_type": a.entity_type, "entity_id": a.entity_id,
                       "source": a.source, "status": a.status, "created_at": a.created_at, "acked_by": a.acked_by, "acked_at": a.acked_at,
                       "silenced_until": a.silenced_until, "silenced_reason": a.silenced_reason, "link": a.link} for a in rows], "counts": counts}


@router.post("/notifications/{alert_id}/ack")
def notification_ack(alert_id: str, db: Session = Depends(get_db), user: User = Depends(require_permission("alerts:ack"))):
    a = db.get(Alert, alert_id)
    if a is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "告警不存在"})
    a.status = "acked"; a.acked_by = user.username; a.acked_at = now_iso()
    add_audit(db, user.username, user.role, "alert.ack", "alert", alert_id, after={"status": "acked"})
    db.commit()
    bus.publish("alert.updated", {"id": a.id, "status": a.status, "acked_by": a.acked_by}, channels=["ops"], source="api", data_mode=a.data_mode)
    return {"ok": True}


@router.post("/notifications/{alert_id}/silence")
def notification_silence(alert_id: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("alerts:ack"))):
    a = db.get(Alert, alert_id)
    if a is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "告警不存在"})
    reason = str(payload.get("reason") or "").strip()
    minutes = int(payload.get("minutes") or 30)
    if not reason:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "静默必须填写原因"})
    if not 1 <= minutes <= 1440:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "静默时长需在 1-1440 分钟"})
    a.status = "silenced"; a.acked_by = user.username; a.acked_at = now_iso()
    a.silenced_until = (now_bj() + timedelta(minutes=minutes)).isoformat(timespec="seconds")
    a.silenced_reason = reason
    add_audit(db, user.username, user.role, "alert.silence", "alert", alert_id, after={"minutes": minutes, "reason": reason})
    db.commit()
    return {"ok": True, "silenced_until": a.silenced_until}


# ================= 自选 =================
@router.post("/watchlist/{code}")
def watchlist_add(code: str, db: Session = Depends(get_db), user: User = Depends(require_permission("watchlist:write"))):
    mode = get_data_mode(db)
    c = ctx(db)
    code6 = code.split(".")[0]
    q = db.scalar(select(Quote).where(Quote.data_mode == mode, Quote.trade_date == c["trade_date"], Quote.code == code6))
    st = db.scalar(select(Stock).where(Stock.data_mode == mode, Stock.code == code6))
    if q is None and st is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "当前数据模式下未找到该股票"})
    existing = db.scalar(select(Watchlist).where(Watchlist.user_id == user.id, Watchlist.code == code6))
    if existing is None:
        db.add(Watchlist(user_id=user.id, code=code6, name=(st.name if st else q.name)))
        db.commit()
    return {"ok": True, "code": code6, "name": (st.name if st else q.name)}


@router.delete("/watchlist/{code}")
def watchlist_remove(code: str, db: Session = Depends(get_db), user: User = Depends(require_permission("watchlist:write"))):
    code6 = code.split(".")[0]
    w = db.scalar(select(Watchlist).where(Watchlist.user_id == user.id, Watchlist.code == code6))
    if w is not None:
        db.delete(w)
        db.commit()
    return {"ok": True}


# ================= 资讯 =================
def _news_dict(n: News) -> dict:
    return {"id": n.id, "trade_date": n.trade_date, "published_at": n.published_at, "title": n.title, "summary": n.summary, "content": n.content,
            "source": n.source, "sources": n.sources or [], "source_count": n.source_count, "independent_sources": n.independent_sources,
            "status": n.status, "importance": n.importance, "category": n.category, "entities": n.entities or [], "cluster_id": n.cluster_id,
            "is_reprint": n.is_reprint, "reprint_count": n.reprint_count, "sentiment": n.sentiment, "url": n.url, "ai_summary": n.ai_summary,
            "ai_model": n.ai_model, "prompt_version": n.prompt_version, "facts": n.facts or [], "conflicts": n.conflicts or []}


@router.get("/news")
def news_list(date: str | None = None, status: str = "", category: str = "", q: str = "", db: Session = Depends(get_db),
              user: User = Depends(get_current_user)):
    mode = get_data_mode(db)
    if mode == "live":
        return {"mode": "live", "items": [], "stats": {"total": 0, "by_status": {}, "by_category": {}, "by_date": {}, "reprints_merged": 0, "independent_cluster_count": 0},
                "note": "真实模式资讯待配置：Tushare MCP news 工具返回权限不足（错误码 40203），需在 Tushare 侧开通资讯权限或接入其他主流财经源；当前不编造真实资讯。"}
    rows = list(db.scalars(select(News).where(News.data_mode == "demo").order_by(News.trade_date.desc(), News.published_at.desc())).all())
    all_rows = list(rows)
    if date:
        rows = [n for n in rows if n.trade_date == date]
    if status:
        rows = [n for n in rows if n.status == status]
    if category:
        rows = [n for n in rows if n.category == category]
    if q:
        kw = q.strip().lower()
        rows = [n for n in rows if kw in n.title.lower() or kw in (n.summary or "").lower() or any(kw in str(e.get("name", "")).lower() for e in (n.entities or []))]
    by_status: dict[str, int] = {}
    by_category: dict[str, int] = {}
    by_date: dict[str, int] = {}
    for n in all_rows:
        by_status[n.status] = by_status.get(n.status, 0) + 1
        by_category[n.category] = by_category.get(n.category, 0) + 1
        by_date[n.trade_date] = by_date.get(n.trade_date, 0) + 1
    stats = {"total": len(all_rows), "filtered": len(rows), "by_status": by_status, "by_category": by_category, "by_date": by_date,
             "reprints_merged": sum(n.reprint_count for n in all_rows), "reprint_items": sum(1 for n in all_rows if n.reprint_count > 0),
             "independent_cluster_count": len({n.cluster_id for n in all_rows if n.independent_sources >= 2}),
             "ai_classified": sum(1 for n in all_rows if n.ai_summary)}
    return {"mode": "demo", "items": [_news_dict(n) for n in rows], "stats": stats,
            "note": "转载只计一个来源；独立来源 ≥2 才可进入 confirmed；pending / fact_conflict / retracted 均不作为强证据。"}


@router.get("/news/{news_id}")
def news_detail(news_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    n = db.get(News, news_id)
    if n is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "资讯不存在"})
    chains = [{"id": c.id, "title": c.title, "status": c.status, "direction": c.direction, "confidence": c.confidence} for c in db.scalars(select(CausalChain).where(CausalChain.data_mode == n.data_mode)).all() if news_id in (c.news_ids or [])]
    return {"news": _news_dict(n), "chains": chains}


# ================= 因果链 =================
def _chain_dict(ch: CausalChain, news_map: dict[str, News] | None = None) -> dict:
    news_map = news_map or {}
    ev_news = []
    for nid in ch.news_ids or []:
        n = news_map.get(nid)
        if n:
            ev_news.append({"id": n.id, "title": n.title, "status": n.status, "source": n.source, "sources": n.sources or [], "independent_sources": n.independent_sources,
                            "published_at": n.published_at, "importance": n.importance, "sentiment": n.sentiment, "summary": n.summary})
    blocked_news = [n for n in ev_news if n["status"] in ("fact_conflict", "retracted")]
    return {"id": ch.id, "trade_date": ch.trade_date, "title": ch.title, "summary": ch.summary, "event_cluster_id": ch.event_cluster_id,
            "news_ids": ch.news_ids or [], "status": ch.status, "direction": ch.direction, "confidence": ch.confidence, "strength": ch.strength,
            "horizon": ch.horizon, "nodes": ch.nodes or [], "edges": ch.edges or [], "evidence": ch.evidence or [],
            "counter_evidence": ch.counter_evidence or [], "invalidation": ch.invalidation or [], "missing_evidence": ch.missing_evidence or [],
            "created_by": ch.created_by, "reviewed_by": ch.reviewed_by, "review_reason": ch.review_reason, "reviewed_at": ch.reviewed_at,
            "model": ch.model, "prompt_version": ch.prompt_version, "valid_until": ch.valid_until, "created_at": ch.created_at, "updated_at": ch.updated_at,
            "data_mode": ch.data_mode, "evidence_news": ev_news, "blocked_news": blocked_news,
            "gated": ch.status in ("system_confirmed", "manual_confirmed"), "confirmable": not blocked_news and ch.status not in ("manual_confirmed", "system_confirmed", "rejected", "expired"),
            "confirm_block_reason": ("存在未解决的事实冲突/撤回证据，禁止确认：" + "、".join(f"{n['id']}({n['status']})" for n in blocked_news)) if blocked_news else "",
            "status_label": {"ai_inference": "AI 推断", "pending": "待确认", "system_confirmed": "系统确认", "manual_confirmed": "人工确认", "rejected": "已否决", "expired": "已过期"}.get(ch.status, ch.status)}


@router.get("/chains")
def chains_list(date: str | None = None, status: str = "", q: str = "", db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    mode = get_data_mode(db)
    if mode == "live":
        return {"mode": "live", "items": [], "stats": {"total": 0, "by_status": {}}, "note": "真实模式因果链待配置：资讯源无权限，AI 抽取链路保留；演示模式提供 7 条完整示例链。"}
    rows = list(db.scalars(select(CausalChain).where(CausalChain.data_mode == "demo").order_by(CausalChain.id)).all())
    all_rows = list(rows)
    news_map = {n.id: n for n in db.scalars(select(News).where(News.data_mode == "demo")).all()}
    if status:
        rows = [c for c in rows if c.status == status]
    if q:
        kw = q.strip().lower()
        rows = [c for c in rows if kw in c.title.lower() or kw in (c.summary or "").lower() or any(kw in str(n.get("label", "")).lower() for n in (c.nodes or []))]
    by_status: dict[str, int] = {}
    for c in all_rows:
        by_status[c.status] = by_status.get(c.status, 0) + 1
    gate_count = sum(1 for c in all_rows if c.status in ("system_confirmed", "manual_confirmed"))
    return {"mode": "demo", "items": [_chain_dict(c, news_map) for c in rows], "stats": {"total": len(all_rows), "by_status": by_status, "gated": gate_count,
            "avg_confidence": round(sum(c.confidence for c in all_rows) / len(all_rows), 1) if all_rows else 0},
            "gate_note": "仅 system_confirmed / manual_confirmed 的链计入策略 C 维度催化加分；待确认、AI 推断、已否决、已过期均不计分。",
            "note": "事实冲突/已撤回/待确认证据不得用于确认；反证、失效条件、缺失证据为每条链的必填字段。"}


@router.post("/chains/{chain_id}/review")
def chain_review(chain_id: str, payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("causal:review"))):
    ch = db.get(CausalChain, chain_id)
    if ch is None:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "因果链不存在"})
    action = str(payload.get("action") or "")
    reason = str(payload.get("reason") or "").strip()
    before = ch.status
    if action not in ("confirm", "reject", "reopen"):
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "action 仅支持 confirm / reject / reopen"})
    if action in ("confirm", "reject") and len(reason) < 2:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "确认或否决必须填写复核原因（至少 2 个字）"})
    news_rows = {n.id: n for n in db.scalars(select(News).where(News.id.in_(ch.news_ids or ["__none__"]))).all()}
    blocked = [f"{nid}({n.status})" for nid, n in news_rows.items() if n.status in ("fact_conflict", "retracted")]
    if action == "confirm":
        if ch.status in ("expired",):
            raise HTTPException(status_code=409, detail={"code": "CHAIN_EXPIRED", "message": "已过期链条不可直接确认，请重新抽取生成新链"})
        if blocked:
            raise HTTPException(status_code=409, detail={"code": "EVIDENCE_CONFLICT", "message": "存在未解决的事实冲突/撤回证据，禁止确认：" + "、".join(blocked)})
        ch.status = "manual_confirmed"
    elif action == "reject":
        ch.status = "rejected"
    else:
        ch.status = "pending"
    ch.reviewed_by = user.username
    ch.reviewed_at = now_iso()
    ch.review_reason = reason or ("重新打开复核" if action == "reopen" else "")
    ch.updated_at = now_iso()
    add_audit(db, user.username, user.role, f"chain.{action}", "causal_chain", chain_id, before={"status": before}, after={"status": ch.status, "reason": reason})
    db.commit()
    bus.publish("chain.updated", {"id": ch.id, "status": ch.status, "title": ch.title}, channels=["market", "ops"], source="api", data_mode=ch.data_mode)
    chain = _chain_dict(ch, {n.id: n for n in news_rows.values()})
    return {"ok": True, "chain": chain}


@router.post("/chains/ai-extract")
def chain_ai_extract(payload: dict, db: Session = Depends(get_db), user: User = Depends(require_permission("ai:run"))):
    news_ids = [str(x) for x in (payload.get("news_ids") or [])]
    rows = list(db.scalars(select(News).where(News.id.in_(news_ids))).all()) if news_ids else list(db.scalars(select(News).where(News.id.in_(["N003", "N012"]))).all())
    if not rows:
        raise HTTPException(status_code=422, detail={"code": "INVALID_INPUT", "message": "请选择至少一条证据资讯"})
    blocked = [n.id for n in rows if n.status in ("fact_conflict", "retracted")]
    if blocked:
        raise HTTPException(status_code=409, detail={"code": "EVIDENCE_CONFLICT", "message": "所选资讯含事实冲突/撤回条目，不能直接用于抽取：" + "、".join(blocked)})
    news_payload = [{"id": n.id, "title": n.title, "summary": n.summary, "status": n.status, "source": n.source, "published_at": n.published_at, "independent_sources": n.independent_sources} for n in rows]
    sector_code = str(payload.get("sector_code") or "BK1003"); sector_label = str(payload.get("sector_label") or "人工智能")
    stock_code = str(payload.get("stock_code") or "300106"); stock_label = str(payload.get("stock_label") or "极光机器人")
    cluster_title = str(payload.get("cluster_title") or rows[0].title)
    ai_payload = {"cluster_title": cluster_title, "news": news_payload, "sector_code": sector_code, "sector_label": sector_label,
                  "stock_code": stock_code, "stock_label": stock_label, "entity_map": f"{sector_code}={sector_label}; {stock_code}={stock_label}",
                  "nodes": [{"id": "e1", "type": "event", "label": cluster_title[:30], "entity_id": rows[0].id},
                            {"id": "s1", "type": "sector", "label": sector_label, "entity_id": sector_code},
                            {"id": "k1", "type": "stock", "label": stock_label, "entity_id": stock_code}]}
    scenario = str(payload.get("scenario") or "normal")
    res = run_task(db, "ai.causal_extract", ai_payload, related_object="ai-extract", operator=user.username, scenario=scenario, use_cache=False)
    data = res["data"]
    nodes = data.get("nodes") or ai_payload["nodes"]
    if len(nodes) < 2:
        nodes = ai_payload["nodes"]
    node_ids = {n.get("id") for n in nodes}
    edges = []
    for e in data.get("edges") or []:
        if isinstance(e, dict) and e.get("source") in node_ids and e.get("target") in node_ids:
            edges.append(e)
    if not edges:
        edges = [{"source": nodes[0]["id"], "target": nodes[-1]["id"], "relation": "事件催化", "direction": "利好", "lag": "1-3 日", "strength": 55, "confidence": 55, "evidence_ids": [r.id for r in rows[:2]]}]
    valid_news_ids = {r.id for r in rows}
    ev_ids = [x for x in (data.get("evidence_news_ids") or []) if x in valid_news_ids] or [rows[0].id]
    news_map = {r.id: r for r in rows}
    evidence = []
    for nid in ev_ids:
        n = news_map[nid]
        evidence.append({"news_id": n.id, "title": n.title, "source": n.source, "sources": n.sources or [n.source], "independent_sources": n.independent_sources,
                         "published_at": n.published_at, "status": n.status, "supports": "AI 抽取证据"})
    existing_ids = [c.id for c in db.scalars(select(CausalChain)).all()]
    nums = [int(cid.replace("CC", "")) for cid in existing_ids if cid.startswith("CC") and cid.replace("CC", "").isdigit()]
    new_id = f"CC{max(nums + [0]) + 1:03d}"
    chain = CausalChain(
        id=new_id, data_mode="demo", trade_date=D1, title=str(data.get("title") or cluster_title)[:200], summary=str(data.get("summary") or ""),
        event_cluster_id=f"AI-{new_id}", news_ids=ev_ids, status="ai_inference", direction=str(data.get("direction") or "利好"),
        confidence=float(data.get("confidence") or 50), strength=float(data.get("strength") or 50), horizon=str(data.get("horizon") or "1-3 个交易日"),
        nodes=nodes, edges=edges, evidence=evidence, counter_evidence=data.get("counter_evidence") or [], invalidation=data.get("invalidation") or [],
        missing_evidence=data.get("missing_evidence") or [], created_by="AI", model=res.get("model", ""), prompt_version=res.get("prompt_version", ""),
        valid_until="2026-12-25T15:00:00+08:00", created_at=now_iso(), updated_at=now_iso(),
    )
    db.add(chain)
    add_audit(db, user.username, user.role, "chain.ai_extract", "causal_chain", new_id, after={"news_ids": ev_ids, "ai_status": res.get("status"), "degraded": res.get("degraded"), "model": res.get("model")})
    db.commit()
    bus.publish("chain.created", {"id": chain.id, "title": chain.title, "status": chain.status}, channels=["market", "ops"], source="api", data_mode="demo")
    return {"ok": True, "chain": _chain_dict(chain, news_map), "ai": {"status": res.get("status"), "degraded": res.get("degraded"), "label": res.get("label"),
            "provider": res.get("provider"), "model": res.get("model"), "call_id": res.get("call_id"), "prompt_version": res.get("prompt_version"),
            "validation_errors": res.get("validation_errors") or [], "attempts": res.get("attempts"), "degrade_reason": res.get("degrade_reason", "")}}
