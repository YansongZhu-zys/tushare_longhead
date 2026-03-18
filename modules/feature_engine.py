from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List

import pandas as pd

from .common import TushareClient, pick_first, safe_count


@dataclass
class FeatureEngine:
    client: TushareClient
    review_db_path: Path | None = None
    thresholds: Dict[str, float] | None = None

    def extract(self, trade_date: str, candidates: pd.DataFrame) -> pd.DataFrame:
        if candidates.empty:
            return pd.DataFrame()
        limit_df = self.client.call("limit_list_d", trade_date=trade_date)
        step_df = self.client.call("limit_step", trade_date=trade_date)
        cpt_df = self.client.call("limit_cpt_list", trade_date=trade_date)
        hm_df = self.client.call("hm_detail", trade_date=trade_date)
        daily_basic_df = self.client.call("daily_basic", trade_date=trade_date)
        cyq_df = self.client.call("cyq_chips", trade_date=trade_date)
        tech_df = self.client.call("stk_factor_pro", trade_date=trade_date)
        history_df = self._load_history(trade_date)

        records: List[dict] = []
        for _, row in candidates.iterrows():
            ts_code = str(row["ts_code"])
            rec = {
                "ts_code": ts_code,
                "stock_name": row.get("name", ""),
                "concept": row.get("concept", ""),
                "feature_yz_net_buy_ratio": self._yz_signal(hm_df, ts_code),
                "feature_sector_limit_count": self._sector_count(cpt_df, row),
                "feature_board_time_score": self._board_time(limit_df, ts_code),
                "feature_consecutive_limit_days": self._limit_days(step_df, ts_code),
                "feature_turnover_rate": self._turnover(daily_basic_df, ts_code),
                "feature_chip_concentration": self._chip(cyq_df, ts_code),
                "feature_technical_score": self._tech(tech_df, ts_code),
                "feature_up_streak_days": self._up_streak_days(trade_date, ts_code),
                "feature_tracking_days": self._tracking_days(history_df, ts_code),
            }
            records.append(rec)
        return pd.DataFrame(records)

    def _load_history(self, trade_date: str) -> pd.DataFrame:
        if self.review_db_path is None or not self.review_db_path.exists():
            return pd.DataFrame(columns=["date", "ts_code"])
        history = pd.read_csv(self.review_db_path)
        if history.empty or "date" not in history.columns or "ts_code" not in history.columns:
            return pd.DataFrame(columns=["date", "ts_code"])
        history["date"] = history["date"].astype(str)
        history["ts_code"] = history["ts_code"].astype(str)
        history = history[history["date"] < trade_date].copy()
        lookback = self._threshold_int("tracking_lookback_trade_days", 120)
        if lookback > 0 and not history.empty:
            all_dates = sorted(history["date"].dropna().unique().tolist())
            keep_dates = set(all_dates[-lookback:])
            history = history[history["date"].isin(keep_dates)].copy()
        return history[["date", "ts_code"]]

    def _tracking_days(self, history_df: pd.DataFrame, ts_code: str) -> float:
        if history_df.empty:
            return 0.0
        one = history_df[history_df["ts_code"] == ts_code]
        if one.empty:
            return 0.0
        return float(one["date"].nunique())

    def _up_streak_days(self, trade_date: str, ts_code: str) -> float:
        lookback_days = max(20, self._threshold_int("up_streak_lookback_days", 40))
        start_date = (datetime.strptime(trade_date, "%Y%m%d") - timedelta(days=lookback_days)).strftime("%Y%m%d")
        daily_df = self.client.call("daily", ts_code=ts_code, start_date=start_date, end_date=trade_date)
        if daily_df.empty:
            return 0.0
        daily_df = daily_df.sort_values("trade_date", ascending=True).reset_index(drop=True)
        if "pct_chg" in daily_df.columns:
            series = pd.to_numeric(daily_df["pct_chg"], errors="coerce").fillna(0.0)
            count = 0
            for value in reversed(series.tolist()):
                if value > 0:
                    count += 1
                else:
                    break
            return float(count)
        if "close" in daily_df.columns:
            close = pd.to_numeric(daily_df["close"], errors="coerce").fillna(0.0).tolist()
            count = 0
            for i in range(len(close) - 1, 0, -1):
                if close[i] > close[i - 1]:
                    count += 1
                else:
                    break
            return float(count)
        return 0.0

    def _threshold_int(self, key: str, default: int) -> int:
        cfg = self.thresholds or {}
        value = cfg.get(key, default)
        try:
            return max(0, int(float(value)))
        except Exception:
            return default

    def _yz_signal(self, hm_df: pd.DataFrame, ts_code: str) -> float:
        if hm_df.empty or "ts_code" not in hm_df.columns:
            return 0.0
        hit = hm_df[hm_df["ts_code"] == ts_code]
        if hit.empty:
            return 0.0
        buy = pick_first(hit, ["buy_amount", "buy", "buy_amt"], 0.0)
        sell = pick_first(hit, ["sell_amount", "sell", "sell_amt"], 0.0)
        base = abs(buy) + abs(sell)
        return float((buy - sell) / base) if base > 0 else 0.0

    def _sector_count(self, cpt_df: pd.DataFrame, row: pd.Series) -> float:
        if cpt_df.empty:
            return 0.0
        if "concept" in row and pd.notna(row["concept"]) and "name" in cpt_df.columns:
            matched = cpt_df[cpt_df["name"].astype(str).str.contains(str(row["concept"]), na=False)]
            if not matched.empty:
                return float(safe_count(matched))
        return float(min(10, safe_count(cpt_df)))

    def _board_time(self, limit_df: pd.DataFrame, ts_code: str) -> float:
        if limit_df.empty or "ts_code" not in limit_df.columns:
            return 0.0
        one = limit_df[limit_df["ts_code"] == ts_code]
        if one.empty:
            return 0.0
        if "first_time" in one.columns:
            txt = str(one.iloc[0]["first_time"])
            digits = "".join(ch for ch in txt if ch.isdigit())
            if len(digits) >= 4:
                hhmm = int(digits[:4])
                return float(max(0.0, 1 - (hhmm - 930) / 300))
        return 0.5

    def _limit_days(self, step_df: pd.DataFrame, ts_code: str) -> float:
        if step_df.empty or "ts_code" not in step_df.columns:
            return 0.0
        one = step_df[step_df["ts_code"] == ts_code]
        if one.empty:
            return 0.0
        return pick_first(one, ["height", "high_days", "ct", "step"], default=1.0)

    def _turnover(self, daily_basic_df: pd.DataFrame, ts_code: str) -> float:
        if daily_basic_df.empty or "ts_code" not in daily_basic_df.columns:
            return 0.0
        one = daily_basic_df[daily_basic_df["ts_code"] == ts_code]
        return pick_first(one, ["turnover_rate"], default=0.0)

    def _chip(self, cyq_df: pd.DataFrame, ts_code: str) -> float:
        if cyq_df.empty or "ts_code" not in cyq_df.columns:
            return 0.0
        one = cyq_df[cyq_df["ts_code"] == ts_code]
        return pick_first(one, ["concentration", "winner_rate", "cost_15pct"], default=0.0)

    def _tech(self, tech_df: pd.DataFrame, ts_code: str) -> float:
        if tech_df.empty or "ts_code" not in tech_df.columns:
            return 0.0
        one = tech_df[tech_df["ts_code"] == ts_code]
        macd = pick_first(one, ["macd"], default=0.0)
        kdj_k = pick_first(one, ["kdj_k"], default=50.0)
        rsi = pick_first(one, ["rsi_6"], default=50.0)
        return float(max(0.0, min(1.0, (macd > 0) * 0.4 + (kdj_k > 50) * 0.3 + (rsi > 50) * 0.3)))
