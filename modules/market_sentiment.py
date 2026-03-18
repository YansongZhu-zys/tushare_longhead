from __future__ import annotations

from dataclasses import dataclass
from typing import Dict

import pandas as pd

from .common import TushareClient, pick_first, safe_count


@dataclass
class MarketSentimentAnalyzer:
    client: TushareClient
    sentiment_weights: Dict[str, float]

    def analyze(self, trade_date: str) -> Dict[str, float]:
        step_df = self.client.call("limit_step", trade_date=trade_date)
        limit_df = self.client.call("limit_list_d", trade_date=trade_date)
        cpt_df = self.client.call("limit_cpt_list", trade_date=trade_date)
        idx_df = self.client.call("index_dailybasic", trade_date=trade_date)
        daily_info_df = self.client.call("daily_info", trade_date=trade_date)

        highest_board = self._highest_board(step_df)
        limit_up_count = self._limit_up_count(limit_df)
        broken_count = self._broken_count(limit_df)
        total_board_events = limit_up_count + broken_count
        board_success_rate = (limit_up_count / total_board_events) if total_board_events else 0.0
        market_up_count = int(pick_first(daily_info_df, ["up_num", "up"], default=0))
        market_down_count = int(pick_first(daily_info_df, ["down_num", "down"], default=1))
        limit_up_ratio = min(1.0, limit_up_count / max(1, market_up_count + market_down_count))
        lead_sector_strength = float(safe_count(cpt_df))
        volume_factor = self._volume_factor(idx_df)

        w = self.sentiment_weights
        raw = (
            w.get("highest_board", 0.4) * min(1.0, highest_board / 8.0)
            + w.get("board_success_rate", 0.35) * board_success_rate
            + w.get("limit_up_ratio", 0.25) * limit_up_ratio
        )
        score = max(0.0, min(100.0, raw * 100.0 * volume_factor))

        return {
            "trade_date": trade_date,
            "sentiment_score": round(score, 2),
            "highest_board": float(highest_board),
            "limit_up_count": float(limit_up_count),
            "broken_count": float(broken_count),
            "board_success_rate": round(board_success_rate, 4),
            "limit_up_ratio": round(limit_up_ratio, 4),
            "lead_sector_strength": lead_sector_strength,
            "volume_factor": round(volume_factor, 4),
        }

    def _highest_board(self, step_df: pd.DataFrame) -> int:
        if step_df.empty:
            return 0
        for col in ["height", "high_days", "ct", "step", "up_stat"]:
            if col in step_df.columns:
                series = pd.to_numeric(step_df[col], errors="coerce")
                if series.notna().any():
                    return int(series.max())
        return 0

    def _limit_up_count(self, limit_df: pd.DataFrame) -> int:
        if limit_df.empty:
            return 0
        if "limit" in limit_df.columns:
            return int((limit_df["limit"] == "U").sum())
        if "status" in limit_df.columns:
            status = limit_df["status"].astype(str)
            return int(status.str.contains("涨停|封板").sum())
        return safe_count(limit_df)

    def _broken_count(self, limit_df: pd.DataFrame) -> int:
        if limit_df.empty:
            return 0
        if "status" in limit_df.columns:
            status = limit_df["status"].astype(str)
            return int(status.str.contains("炸板|开板").sum())
        if "is_broken" in limit_df.columns:
            return int(pd.to_numeric(limit_df["is_broken"], errors="coerce").fillna(0).sum())
        return 0

    def _volume_factor(self, idx_df: pd.DataFrame) -> float:
        if idx_df.empty:
            return 1.0
        amount = pick_first(idx_df, ["total_mv", "amount", "vol"], default=0.0)
        if amount <= 0:
            return 1.0
        return 1.05
