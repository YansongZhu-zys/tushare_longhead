from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

import pandas as pd
import tushare as ts


def to_trade_date(date_text: str) -> str:
    digits = "".join(ch for ch in date_text if ch.isdigit())
    if len(digits) == 8:
        return digits
    raise ValueError(f"无效日期格式: {date_text}")


def ensure_trade_date(df: pd.DataFrame, trade_date: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    if "trade_date" not in df.columns:
        return df
    out = df[df["trade_date"].astype(str) == str(trade_date)].copy()
    return out.reset_index(drop=True)


def pick_first(df: pd.DataFrame, columns: Iterable[str], default: float = 0.0) -> float:
    for col in columns:
        if col in df.columns and not df.empty:
            value = df.iloc[0][col]
            if pd.notna(value):
                return float(value)
    return float(default)


def safe_count(df: pd.DataFrame) -> int:
    if df is None or df.empty:
        return 0
    return int(len(df))


def load_json(path: Path, fallback: Dict[str, Any]) -> Dict[str, Any]:
    if not path.exists():
        return fallback
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


@dataclass
class TushareClient:
    token: Optional[str] = None

    def __post_init__(self) -> None:
        real_token = self.token or os.getenv("TUSHARE_TOKEN")
        if not real_token:
            raise ValueError("缺少 TUSHARE_TOKEN 环境变量")
        self.pro = ts.pro_api(real_token)

    def call(self, api_name: str, **kwargs: Any) -> pd.DataFrame:
        api = getattr(self.pro, api_name)
        try:
            result = api(**kwargs)
            if result is None:
                return pd.DataFrame()
            if not isinstance(result, pd.DataFrame):
                return pd.DataFrame()
            if "trade_date" in kwargs:
                return ensure_trade_date(result, str(kwargs["trade_date"]))
            return result
        except Exception:
            return pd.DataFrame()
