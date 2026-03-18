from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import List

import pandas as pd

from .common import TushareClient


BASE_COLUMNS = [
    "date",
    "ts_code",
    "stock_name",
    "concept",
    "score",
    "rank_in_day",
    "next_1d_return",
    "next_3d_return",
    "next_5d_return",
    "hit_limit_next_day",
    "label",
    "model_version",
    "feature_yz_net_buy_ratio",
    "feature_sector_limit_count",
    "feature_board_time_score",
    "feature_consecutive_limit_days",
    "feature_turnover_rate",
    "feature_chip_concentration",
    "feature_technical_score",
    "feature_up_streak_days",
    "feature_tracking_days",
]


@dataclass
class ReviewLogger:
    db_path: Path
    client: TushareClient
    reference_min_up_days: int = 2

    def ensure(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        (self.db_path.parent / "review_by_date").mkdir(parents=True, exist_ok=True)
        if not self.db_path.exists():
            pd.DataFrame(columns=BASE_COLUMNS).to_csv(self.db_path, index=False, encoding="utf-8-sig")

    def date_file(self, trade_date: str) -> Path:
        return self.db_path.parent / "review_by_date" / f"{trade_date}.csv"

    def write(self, trade_date: str, scored_df: pd.DataFrame, model_version: str) -> pd.DataFrame:
        self.ensure()
        if scored_df.empty:
            return pd.DataFrame(columns=BASE_COLUMNS)
        enriched = self._enrich_future_returns(trade_date, scored_df.copy())
        enriched["date"] = trade_date
        enriched["model_version"] = model_version
        enriched["label"] = enriched.apply(self._auto_label, axis=1)
        for col in BASE_COLUMNS:
            if col not in enriched.columns:
                enriched[col] = None
        out = enriched[BASE_COLUMNS]
        out.to_csv(self.date_file(trade_date), index=False, encoding="utf-8-sig")
        hist = pd.read_csv(self.db_path) if self.db_path.exists() else pd.DataFrame(columns=BASE_COLUMNS)
        for col in BASE_COLUMNS:
            if col not in hist.columns:
                hist[col] = None
        hist = hist[BASE_COLUMNS]
        if "date" in hist.columns:
            hist = hist[hist["date"].astype(str) != str(trade_date)].copy()
        if hist.empty:
            hist = out.copy()
        else:
            hist = pd.concat([hist, out], ignore_index=True)
        hist.to_csv(self.db_path, index=False, encoding="utf-8-sig")
        return out

    def _enrich_future_returns(self, trade_date: str, df: pd.DataFrame) -> pd.DataFrame:
        n1: List[float] = []
        n3: List[float] = []
        n5: List[float] = []
        hit_next: List[int] = []
        for _, row in df.iterrows():
            ts_code = row["ts_code"]
            qfq = self.client.call("daily", ts_code=ts_code, start_date=trade_date, end_date="20991231", adj="qfq")
            if qfq.empty or "trade_date" not in qfq.columns:
                n1.append(0.0)
                n3.append(0.0)
                n5.append(0.0)
                hit_next.append(0)
                continue
            qfq = qfq.sort_values("trade_date", ascending=True).reset_index(drop=True)
            if "close" not in qfq.columns or len(qfq) < 2:
                n1.append(0.0)
                n3.append(0.0)
                n5.append(0.0)
                hit_next.append(0)
                continue
            close0 = float(qfq.iloc[0]["close"])
            n1.append(self._future_ret(qfq, close0, 1))
            n3.append(self._future_ret(qfq, close0, 3))
            n5.append(self._future_ret(qfq, close0, 5))
            pct_col = "pct_chg" if "pct_chg" in qfq.columns else None
            hit_next.append(int(pct_col is not None and len(qfq) > 1 and float(qfq.iloc[1][pct_col]) >= 9.5))
        df["next_1d_return"] = n1
        df["next_3d_return"] = n3
        df["next_5d_return"] = n5
        df["hit_limit_next_day"] = hit_next
        return df

    def _future_ret(self, qfq: pd.DataFrame, close0: float, idx: int) -> float:
        if len(qfq) <= idx or close0 <= 0:
            return 0.0
        close_t = float(qfq.iloc[idx]["close"])
        return round((close_t - close0) / close0, 6)

    def _auto_label(self, row: pd.Series) -> str:
        up_streak = pd.to_numeric(pd.Series([row.get("feature_up_streak_days", 0)]), errors="coerce").fillna(0.0).iloc[0]
        min_up_days = max(1, int(self.reference_min_up_days))
        if up_streak >= min_up_days:
            return "龙头"
        if int(row.get("rank_in_day", 999)) <= 3 and int(row.get("hit_limit_next_day", 0)) == 1:
            return "龙头"
        return "非龙头"
