from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

import pandas as pd

from .common import TushareClient


@dataclass
class CandidateFilter:
    client: TushareClient
    thresholds: Dict[str, float]

    def select(self, trade_date: str) -> pd.DataFrame:
        selected, _ = self.select_with_stats(trade_date)
        return selected

    def select_with_stats(self, trade_date: str) -> Tuple[pd.DataFrame, Dict[str, float]]:
        stats: Dict[str, float] = {
            "total_limit_pool": 0,
            "limit_up_pool": 0,
            "with_basic_pool": 0,
            "after_mv_filter": 0,
            "after_turnover_filter": 0,
            "mv_min_100m": float(self.thresholds.get("float_mv_min_100m", 20)),
            "mv_max_100m": float(self.thresholds.get("float_mv_max_100m", 80)),
            "turnover_min": float(self.thresholds.get("first_board_turnover_min", 15)),
        }
        limit_df = self.client.call("limit_list_d", trade_date=trade_date)
        stats["total_limit_pool"] = float(len(limit_df))
        if limit_df.empty:
            return pd.DataFrame(columns=["ts_code", "name"]), stats
        if "limit" in limit_df.columns:
            limit_df = limit_df[limit_df["limit"] == "U"].copy()
        stats["limit_up_pool"] = float(len(limit_df))
        if limit_df.empty:
            return pd.DataFrame(columns=["ts_code", "name"]), stats
        ts_codes = limit_df["ts_code"].dropna().astype(str).unique().tolist()
        basic_df = self.client.call("daily_basic", trade_date=trade_date)
        if basic_df.empty:
            merged = limit_df[["ts_code"]].copy()
            merged["name"] = limit_df.get("name", "")
            dedup = merged.drop_duplicates("ts_code").reset_index(drop=True)
            stats["after_turnover_filter"] = float(len(dedup))
            return dedup, stats

        keep_cols = [c for c in ["ts_code", "turnover_rate", "circ_mv", "float_mv", "total_mv"] if c in basic_df.columns]
        basic_df = basic_df[keep_cols]
        basic_df = basic_df[basic_df["ts_code"].isin(ts_codes)]
        merged = limit_df.merge(basic_df, on="ts_code", how="left", suffixes=("", "_basic"))
        stats["with_basic_pool"] = float(merged["ts_code"].nunique())

        mv_min = self.thresholds.get("float_mv_min_100m", 20) * 10000
        mv_max = self.thresholds.get("float_mv_max_100m", 80) * 10000
        turnover_min = self.thresholds.get("first_board_turnover_min", 15)

        float_mv = self._derive_float_mv_wanyuan(merged)
        if float_mv.notna().any():
            merged = merged[(float_mv >= mv_min) & (float_mv <= mv_max)]
        stats["after_mv_filter"] = float(merged["ts_code"].nunique())
        if "turnover_rate" in merged.columns:
            merged["turnover_rate"] = pd.to_numeric(merged["turnover_rate"], errors="coerce")
            merged = merged[merged["turnover_rate"] >= turnover_min]
        stats["after_turnover_filter"] = float(merged["ts_code"].nunique())

        return merged.drop_duplicates("ts_code").reset_index(drop=True), stats

    def _derive_float_mv_wanyuan(self, df: pd.DataFrame) -> pd.Series:
        preferred = ["circ_mv", "float_mv_basic", "float_mv", "total_mv"]
        for col in preferred:
            if col in df.columns:
                s = pd.to_numeric(df[col], errors="coerce")
                return self._normalize_mv_unit(s)
        return pd.Series([pd.NA] * len(df), index=df.index, dtype="float64")

    def _normalize_mv_unit(self, s: pd.Series) -> pd.Series:
        clean = pd.to_numeric(s, errors="coerce")
        if clean.notna().sum() == 0:
            return clean
        med = float(clean.dropna().median())
        if med < 2000:
            return clean * 10000
        return clean
