from __future__ import annotations

import math
import uuid
from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import now_iso
from ..db import add_audit
from ..models import Backtest, DailyBar, StrategyVersion
from .strategy import DEFAULT_PARAMS, current_active_params

DIM_LABELS = {"M": "动量强度", "B": "板块共振", "F": "资金交易", "P": "持续性", "C": "催化", "Q": "流动性"}


def _score_bar(bar: DailyBar, params: dict) -> float:
    w = params.get("weights", DEFAULT_PARAMS["weights"])
    total = sum(float(w.get(k, 0)) for k in ("M", "B", "F", "P", "C", "Q")) or 1.0
    base = {
        "M": bar.feat_momentum,
        "B": bar.feat_sector,
        "F": bar.feat_capital,
        "P": 0.55 * bar.feat_catalyst + 0.45 * bar.feat_sentiment,
        "C": 0.60 * bar.feat_catalyst + 0.40 * bar.feat_sentiment,
        "Q": 55.0,
    }
    raw = sum(float(w.get(k, 0)) * base[k] for k in base) / total
    # simple risk overlay consistent with regime matrix: high-board crowding & retreat penalty
    penalty = 0.0
    if params.get("regime_matrix"):
        mult = float(params["regime_matrix"].get(bar.regime, {}).get("risk_multiplier", 1.0))
        if bar.regime in ("retreat", "climax"):
            penalty += 1.2 * mult
    return max(0.0, min(100.0, raw - penalty))


def _rank(values: list[float]) -> list[float]:
    n = len(values)
    order = sorted(range(n), key=lambda i: values[i])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def _pearson(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n < 3:
        return 0.0
    mx, my = sum(xs) / n, sum(ys) / n
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 1e-12 or vy <= 1e-12:
        return 0.0
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return cov / math.sqrt(vx * vy)


def _spearman(xs: list[float], ys: list[float]) -> float:
    return _pearson(_rank(xs), _rank(ys))


def _max_drawdown(equity: list[float]) -> float:
    peak = equity[0] if equity else 1.0
    mdd = 0.0
    for v in equity:
        peak = max(peak, v)
        if peak > 0:
            mdd = min(mdd, v / peak - 1)
    return round(mdd * 100, 2)


def evaluate_params(db: Session, params: dict, start_date: str, end_date: str, top_k: int = 5, benchmark: str = "中证1000（等权合成）",
                    cost_bps: float = 30.0, regime_filter: bool = True, limit_up_block: bool = True, data_mode: str = "demo") -> dict:
    rows = list(db.scalars(
        select(DailyBar).where(DailyBar.data_mode == data_mode, DailyBar.trade_date >= start_date, DailyBar.trade_date <= end_date).order_by(DailyBar.trade_date, DailyBar.code)
    ).all())
    by_date: dict[str, list[DailyBar]] = defaultdict(list)
    for r in rows:
        by_date[r.trade_date].append(r)
    dates = sorted(by_date.keys())
    if len(dates) < 2:
        raise ValueError("所选区间没有足够的交易日数据（至少需要 2 个交易日）")
    # Build next-day bar lookup for limit-up buyability checks
    next_bar: dict[tuple[str, str], DailyBar] = {}
    for i, d in enumerate(dates[:-1]):
        nd = dates[i + 1]
        for r in by_date[nd]:
            next_bar[(d, r.code)] = r
    equity_s, equity_b, eq_dates, dd_series, ic_series, daily_returns = [], [], [], [], [], []
    nav_s = nav_b = 1.0
    peak = 1.0
    trades: list[dict] = []
    bucket_rows: dict[str, list[tuple[float, float, int]]] = defaultdict(list)
    regime_stats: dict[str, list[float]] = defaultdict(list)
    sector_stats: dict[str, list[float]] = defaultdict(list)
    prev_codes: set[str] = set()
    turnover_list: list[float] = []
    exposure_days = 0
    skipped_limit_up = 0
    win_days = 0
    excess_win_days = 0
    for d in dates:
        day = by_date[d]
        eligible = []
        for b in day:
            if "ST" in (b.name or ""):
                continue
            if b.fwd_ret_1 is None:
                continue
            nb = next_bar.get((d, b.code))
            if limit_up_block and nb is not None and nb.open == nb.high == nb.low and nb.pct_chg >= 9.8:
                skipped_limit_up += 1
                continue
            eligible.append(b)
        if len(eligible) < 3:
            continue
        scores = [_score_bar(b, params) for b in eligible]
        rets = [float(b.fwd_ret_1) for b in eligible]
        for b, sc, rt in zip(eligible, scores, rets):
            c = float(b.confidence or 0)
            bucket = "50-60" if c < 60 else ("60-70" if c < 70 else ("70-80" if c < 80 else ("80-90" if c < 90 else "90-100")))
            bucket_rows[bucket].append((rt, sc, b.is_leader_label or 0))
        ic = _spearman(scores, rets)
        ic_series.append({"date": d, "ic": round(ic, 4)})
        order = sorted(range(len(eligible)), key=lambda i: (-scores[i], eligible[i].code))
        regime = eligible[0].regime or "ferment"
        k = top_k
        if regime_filter:
            if regime in ("retreat", "freeze"):
                k = 0
            elif regime == "climax":
                k = max(1, top_k - 1)
        picks = order[:k] if k > 0 else []
        chosen = [eligible[i] for i in picks]
        chosen_codes = {b.code for b in chosen}
        turnover = len(chosen_codes - prev_codes) / max(len(chosen_codes), 1) if chosen_codes else (1.0 if prev_codes else 0.0)
        if chosen_codes:
            exposure_days += 1
        cost = turnover * cost_bps / 10000.0 * 100  # percent
        strategy_ret = (sum(float(b.fwd_ret_1) for b in chosen) / len(chosen) if chosen else 0.0) - cost
        bench_ret = sum(rets) / len(rets)
        excess = strategy_ret - bench_ret
        turnover_list.append(turnover)
        nav_s *= (1 + strategy_ret / 100.0)
        nav_b *= (1 + bench_ret / 100.0)
        peak = max(peak, nav_s)
        dd = (nav_s / peak - 1) * 100
        eq_dates.append(d)
        equity_s.append(round(nav_s, 4)); equity_b.append(round(nav_b, 4)); dd_series.append({"date": d, "drawdown": round(dd, 2)})
        daily_returns.append({"date": d, "strategy": round(strategy_ret, 4), "benchmark": round(bench_ret, 4), "excess": round(excess, 4), "turnover": round(turnover, 3), "positions": len(chosen)})
        if strategy_ret > 0:
            win_days += 1
        if excess > 0:
            excess_win_days += 1
        regime_stats[regime].append(strategy_ret)
        for b in chosen:
            sector_stats[b.sector_code or "未分类"].append(float(b.fwd_ret_1))
            nb = next_bar.get((d, b.code))
            trades.append({"date": d, "code": b.code, "name": b.name, "sector": b.sector_code, "score": round(scores[eligible.index(b)], 2),
                           "confidence": round(b.confidence, 1), "entry_price": nb.open if nb else None,
                           "exit_date": dates[dates.index(d) + 2] if d in dates and dates.index(d) + 2 < len(dates) else "", "return_pct": round(float(b.fwd_ret_1), 2),
                           "regime": regime, "label": int(b.is_leader_label or 0)})
        prev_codes = chosen_codes
    if not equity_s:
        raise ValueError("所选区间有效交易日不足，无法完成回测")
    n_days = len(equity_s)
    total_ret = (nav_s - 1) * 100
    bench_total = (nav_b - 1) * 100
    ann = ((nav_s ** (252 / n_days)) - 1) * 100 if n_days > 0 and nav_s > 0 else 0.0
    rets_arr = [r["strategy"] / 100 for r in daily_returns]
    mean_r = sum(rets_arr) / len(rets_arr)
    std_r = math.sqrt(sum((x - mean_r) ** 2 for x in rets_arr) / max(len(rets_arr) - 1, 1))
    sharpe = (mean_r / std_r * math.sqrt(252)) if std_r > 1e-9 else 0.0
    ics = [x["ic"] for x in ic_series if x["ic"] is not None]
    ic_mean = sum(ics) / len(ics) if ics else 0.0
    ic_std = math.sqrt(sum((x - ic_mean) ** 2 for x in ics) / max(len(ics) - 1, 1)) if len(ics) > 1 else 0.0
    ic_ir = (ic_mean / ic_std * math.sqrt(252)) if ic_std > 1e-9 else 0.0
    mdd = _max_drawdown(equity_s)
    positive_trades = [t for t in trades if t["return_pct"] > 0]
    negative_trades = [t for t in trades if t["return_pct"] < 0]
    avg_win = sum(t["return_pct"] for t in positive_trades) / len(positive_trades) if positive_trades else 0.0
    avg_loss = abs(sum(t["return_pct"] for t in negative_trades) / len(negative_trades)) if negative_trades else 0.0
    buckets = []
    for label in ("50-60", "60-70", "70-80", "80-90", "90-100"):
        vals = bucket_rows.get(label, [])
        if vals:
            buckets.append({"bucket": label, "count": len(vals), "avg_return": round(sum(v[0] for v in vals) / len(vals), 2),
                            "win_rate": round(sum(1 for v in vals if v[0] > 0) / len(vals) * 100, 1),
                            "avg_score": round(sum(v[1] for v in vals) / len(vals), 1),
                            "ic": round(_spearman([v[1] for v in vals], [v[0] for v in vals]), 4) if len(vals) >= 3 else None})
        else:
            buckets.append({"bucket": label, "count": 0, "avg_return": None, "win_rate": None, "avg_score": None, "ic": None})
    groups = {
        "by_regime": [{"regime": k, "days": len(v), "avg_return": round(sum(v) / len(v), 3), "win_rate": round(sum(1 for x in v if x > 0) / len(v) * 100, 1)} for k, v in regime_stats.items()],
        "by_sector": [{"sector": k, "trades": len(v), "avg_return": round(sum(v) / len(v), 2), "win_rate": round(sum(1 for x in v if x > 0) / len(v) * 100, 1)} for k, v in sorted(sector_stats.items(), key=lambda kv: -len(kv[1]))[:10]],
    }
    metrics = {
        "cumulative_return": round(total_ret, 2), "annualized_return": round(ann, 2), "benchmark_return": round(bench_total, 2),
        "excess_return": round(total_ret - bench_total, 2), "max_drawdown": mdd, "sharpe": round(sharpe, 2),
        "win_rate": round(win_days / n_days * 100, 1), "excess_win_rate": round(excess_win_days / n_days * 100, 1),
        "rank_ic_mean": round(ic_mean, 4), "rank_ic_ir": round(ic_ir, 2),
        "top_k": top_k, "trading_days": n_days, "exposure_days": exposure_days, "trade_count": len(trades),
        "avg_turnover": round(sum(turnover_list) / len(turnover_list) * 100, 1) if turnover_list else 0.0,
        "profit_loss_ratio": round(avg_win / avg_loss, 2) if avg_loss > 0 else None,
        "precision_at_k": round(sum(1 for t in trades if t["return_pct"] > 0) / len(trades) * 100, 1) if trades else 0.0,
        "label_hit_rate": round(sum(1 for t in trades if t["label"] == 1) / len(trades) * 100, 1) if trades else 0.0,
        "skipped_limit_up_buys": skipped_limit_up, "cost_bps_round_trip": cost_bps,
    }
    equity = [{"date": d, "strategy": s, "benchmark": b, "excess": round((s - b) * 100, 2)} for d, s, b in zip(eq_dates, equity_s, equity_b)]
    return {
        "metrics": metrics, "equity": equity, "drawdown": dd_series, "daily_ic": ic_series, "buckets": buckets,
        "trades": trades[-120:], "daily_returns": daily_returns, "groups": groups,
        "assumptions": {
            "entry": "T+1 开盘价买入（信号基于 T 日收盘/盘中可得数据）", "exit": "T+2 开盘价卖出（研究口径；不可当日卖出）",
            "fees": f"佣金 2.5bp/边（最低 5 元忽略）、印花税 5bp（卖出）、滑点 10bp/边，合计按换手约 {cost_bps}bp 扣除",
            "limit_rules": "T+1 一字涨停无法买入则跳过；跌停卖出受限仅作风险提示，演示未逐笔模拟排队",
            "universe": "演示合成 40 只股票，剔除 ST；次新与停牌按合成规则处理",
            "regime_filter": "冰点/退潮日不开新仓；高潮日 top_k 减 1（与参数矩阵一致）" if regime_filter else "关闭",
            "data_coverage": "100% 合成数据；无未来函数（标签仅用于评估，不进入打分）",
            "no_lookahead": "score 仅使用当日及历史特征；前向收益字段只用于评估",
            "disclaimer": "历史回测不代表未来收益，结果仅用于策略研究与版本对比。",
        },
    }


def _resolve_version_params(db: Session, strategy_version: str | None, param_version: str | None, override: dict | None) -> tuple[dict, str, str]:
    if override:
        return override, strategy_version or "custom", param_version or "custom"
    key = strategy_version or param_version
    if key:
        v = db.get(StrategyVersion, key)
        if v and v.resolved_params:
            return v.resolved_params, v.version, v.version
    params, sv, pv = current_active_params(db)
    return params, strategy_version or sv, param_version or pv


def run_backtest(db: Session, payload: dict, actor: str = "admin", role: str = "admin", data_mode: str = "demo") -> Backtest:
    strategy_version = payload.get("strategy_version")
    param_version = payload.get("param_version") or strategy_version
    params, sv, pv = _resolve_version_params(db, strategy_version, param_version, payload.get("params_override"))
    start = payload.get("start_date"); end = payload.get("end_date")
    if not start or not end:
        rng = db.scalars(select(DailyBar.trade_date).where(DailyBar.data_mode == "demo").distinct().order_by(DailyBar.trade_date)).all()
        if not rng:
            raise ValueError("暂无回测数据")
        start = start or str(rng[0]); end = end or str(rng[-1])
    if start > end:
        raise ValueError("开始日期不能晚于结束日期")
    top_k = max(1, min(int(payload.get("top_k", 5)), 20))
    cost_bps = float(payload.get("cost_bps", 30.0))
    benchmark = payload.get("benchmark", "中证1000（等权合成）")
    bt_id = payload.get("id") or ("bt_" + uuid.uuid4().hex[:10])
    name = payload.get("name") or f"{sv} · {start} ~ {end} · Top{top_k}"
    row = Backtest(id=bt_id, name=name, strategy_version=sv, param_version=pv, start_date=start, end_date=end, benchmark=benchmark,
                   status="running", progress=10, config={"top_k": top_k, "cost_bps": cost_bps, "benchmark": benchmark,
                   "regime_filter": bool(payload.get("regime_filter", True)), "limit_up_block": bool(payload.get("limit_up_block", True)),
                   "filters": payload.get("filters", ["exclude_st"])}, created_by=actor, created_at=now_iso(), data_mode=data_mode)
    db.add(row)
    db.flush()
    try:
        result = evaluate_params(db, params, start, end, top_k=top_k, benchmark=benchmark, cost_bps=cost_bps,
                                 regime_filter=bool(payload.get("regime_filter", True)), limit_up_block=bool(payload.get("limit_up_block", True)), data_mode=data_mode)
        row.status = "completed"
        row.progress = 100
        row.metrics = result["metrics"]
        row.equity = result["equity"]
        row.drawdown = result["drawdown"]
        row.daily_ic = result["daily_ic"]
        row.buckets = result["buckets"]
        row.trades = result["trades"]
        row.groups = result["groups"]
        row.assumptions = result["assumptions"]
        row.data_coverage = 100.0
        row.finished_at = now_iso()
        row.error = ""
        add_audit(db, actor, role, "backtest.run", "backtest", bt_id, after={"strategy_version": sv, "start": start, "end": end, "top_k": top_k})
    except Exception as exc:
        row.status = "failed"
        row.progress = 100
        row.error = str(exc)[:300]
        row.finished_at = now_iso()
    db.flush()
    return row


def backtest_to_dict(row: Backtest, detail: bool = True) -> dict:
    base = {"id": row.id, "name": row.name, "strategy_version": row.strategy_version, "param_version": row.param_version,
            "start_date": row.start_date, "end_date": row.end_date, "benchmark": row.benchmark, "status": row.status,
            "progress": row.progress, "config": row.config, "metrics": row.metrics, "data_coverage": row.data_coverage,
            "created_by": row.created_by, "created_at": row.created_at, "finished_at": row.finished_at, "error": row.error}
    if detail:
        base.update({"equity": row.equity, "drawdown": row.drawdown, "daily_ic": row.daily_ic, "buckets": row.buckets,
                     "trades": row.trades, "groups": row.groups, "assumptions": row.assumptions})
    return base
