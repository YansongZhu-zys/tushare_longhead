from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Tuple

import pandas as pd

from .common import load_json, save_json


DEFAULT_PARAMS = {
    "model_version": "v1.0.0",
    "model_type": "linear",
    "weights": {
        "feature_yz_net_buy_ratio": 0.05,
        "feature_sector_limit_count": 0.08,
        "feature_board_time_score": 0.10,
        "feature_consecutive_limit_days": 0.12,
        "feature_turnover_rate": 0.10,
        "feature_chip_concentration": 0.05,
        "feature_technical_score": 0.10,
        "feature_up_streak_days": 0.30,
        "feature_tracking_days": 0.10,
    },
}


@dataclass
class ScoringModel:
    params_path: Path

    def __post_init__(self) -> None:
        self.params = load_json(self.params_path, DEFAULT_PARAMS)
        loaded = self.params.get("weights", {})
        if isinstance(loaded, dict) and loaded:
            merged: Dict[str, float] = {}
            for key in DEFAULT_PARAMS["weights"]:
                merged[key] = float(loaded.get(key, 0.0))
            for key, value in loaded.items():
                if key not in merged:
                    merged[key] = float(value)
            self.weights = merged
        else:
            self.weights = dict(DEFAULT_PARAMS["weights"])
        self.model_version = self.params.get("model_version", "v1.0.0")

    def score(self, feature_df: pd.DataFrame) -> Tuple[pd.DataFrame, str]:
        if feature_df.empty:
            return feature_df, self.model_version
        scored = feature_df.copy()
        for col in self.weights:
            if col not in scored.columns:
                scored[col] = 0.0
            scored[col] = pd.to_numeric(scored[col], errors="coerce").fillna(0.0)
        norm = self._normalize(scored[list(self.weights.keys())])
        total = 0.0
        for col, w in self.weights.items():
            total = total + norm[col] * float(w)
        scored["score"] = total.round(6)
        scored = scored.sort_values("score", ascending=False).reset_index(drop=True)
        scored["rank_in_day"] = scored.index + 1
        return scored, self.model_version

    def update_weights(self, new_weights: Dict[str, float], new_version: str) -> None:
        self.params["weights"] = new_weights
        self.params["model_version"] = new_version
        save_json(self.params_path, self.params)
        self.weights = new_weights
        self.model_version = new_version

    def _normalize(self, df: pd.DataFrame) -> pd.DataFrame:
        out = pd.DataFrame(index=df.index)
        for col in df.columns:
            col_min = df[col].min()
            col_max = df[col].max()
            if pd.isna(col_min) or pd.isna(col_max) or col_max == col_min:
                out[col] = 0.0
            else:
                out[col] = (df[col] - col_min) / (col_max - col_min)
        return out
