from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

import pandas as pd

from .common import load_json, save_json


@dataclass
class TrackingPoolManager:
    pool_path: Path
    thresholds: Dict[str, float]

    def update(self, trade_date: str, scored_df: pd.DataFrame) -> Dict[str, object]:
        state = self._load_state()
        active: Dict[str, Dict[str, object]] = state.get("active", {})
        removed: List[Dict[str, object]] = state.get("removed", [])
        today = self._today_map(scored_df)

        enter_rank_max = self._num("pool_enter_rank_max", 5)
        enter_min_up = self._num("pool_enter_min_up_streak_days", 2)
        exit_weak_days = self._num("pool_exit_weak_days", 3)
        exit_missing_days = self._num("pool_exit_missing_days", 4)
        ema_alpha = max(0.05, min(0.95, self._num("pool_score_ema_alpha", 0.35)))
        focus_top_n = int(self._num("pool_focus_top_n", 10))
        core_top_n = int(self._num("pool_core_top_n", 5))
        watch_top_n = int(self._num("pool_watch_top_n", 8))

        exit_codes: List[str] = []
        enter_codes: List[str] = []

        for ts_code in list(active.keys()):
            item = active[ts_code]
            row = today.get(ts_code)
            if row is None:
                item["missing_days"] = int(item.get("missing_days", 0)) + 1
                if int(item["missing_days"]) >= int(exit_missing_days):
                    exit_codes.append(ts_code)
                    removed.append(self._exit_record(item, trade_date, "missing_days"))
                    del active[ts_code]
                continue

            up = self._val(row, "feature_up_streak_days")
            score = self._val(row, "score")
            old_ema = float(item.get("score_ema", score))
            new_ema = score * ema_alpha + old_ema * (1 - ema_alpha)

            item["stock_name"] = str(row.get("stock_name", item.get("stock_name", "")))
            item["concept"] = str(row.get("concept", item.get("concept", "")))
            item["last_seen"] = trade_date
            item["tracking_days"] = int(item.get("tracking_days", 0)) + 1
            item["up_streak_days"] = up
            item["last_score"] = score
            item["score_ema"] = round(new_ema, 6)
            item["rank_in_day"] = int(self._val(row, "rank_in_day", 999))
            item["last_label"] = str(row.get("label", ""))
            item["missing_days"] = 0
            item["weak_streak"] = int(item.get("weak_streak", 0)) + 1 if up <= 0 else 0

            if int(item["weak_streak"]) >= int(exit_weak_days):
                exit_codes.append(ts_code)
                removed.append(self._exit_record(item, trade_date, "weak_streak"))
                del active[ts_code]

        for ts_code, row in today.items():
            if ts_code in active:
                continue
            rank = self._val(row, "rank_in_day", 999)
            up = self._val(row, "feature_up_streak_days")
            if rank > enter_rank_max and up < enter_min_up:
                continue
            score = self._val(row, "score")
            active[ts_code] = {
                "ts_code": ts_code,
                "stock_name": str(row.get("stock_name", "")),
                "concept": str(row.get("concept", "")),
                "first_seen": trade_date,
                "last_seen": trade_date,
                "tracking_days": 1,
                "up_streak_days": up,
                "weak_streak": 0 if up > 0 else 1,
                "missing_days": 0,
                "last_score": score,
                "score_ema": score,
                "rank_in_day": int(rank),
                "last_label": str(row.get("label", "")),
                "entry_reason": "rank" if rank <= enter_rank_max else "streak",
            }
            enter_codes.append(ts_code)

        state["active"] = active
        state["removed"] = removed[-300:]
        state["last_trade_date"] = trade_date
        save_json(self.pool_path, state)

        focus = self._focus_leaders(active, focus_top_n)
        segmented = self._segment_leaders(focus, core_top_n, watch_top_n)
        return {
            "pool_stats": {
                "active_count": len(active),
                "entered": len(enter_codes),
                "exited": len(exit_codes),
                "enter_codes": enter_codes,
                "exit_codes": exit_codes,
                "last_trade_date": trade_date,
                "core_count": len(segmented["core_leaders"]),
                "watch_count": len(segmented["watch_leaders"]),
            },
            "focus_leaders": focus,
            "core_leaders": segmented["core_leaders"],
            "watch_leaders": segmented["watch_leaders"],
        }

    def snapshot(self) -> Dict[str, object]:
        state = self._load_state()
        focus_top_n = int(self._num("pool_focus_top_n", 10))
        core_top_n = int(self._num("pool_core_top_n", 5))
        watch_top_n = int(self._num("pool_watch_top_n", 8))
        active = state.get("active", {})
        focus = self._focus_leaders(active, focus_top_n)
        segmented = self._segment_leaders(focus, core_top_n, watch_top_n)
        return {
            "pool_stats": {
                "active_count": len(active),
                "entered": 0,
                "exited": 0,
                "enter_codes": [],
                "exit_codes": [],
                "last_trade_date": str(state.get("last_trade_date", "")),
                "core_count": len(segmented["core_leaders"]),
                "watch_count": len(segmented["watch_leaders"]),
            },
            "focus_leaders": focus,
            "core_leaders": segmented["core_leaders"],
            "watch_leaders": segmented["watch_leaders"],
        }

    def _focus_leaders(self, active: Dict[str, Dict[str, object]], top_n: int) -> List[Dict[str, object]]:
        scored: List[Dict[str, object]] = []
        for item in active.values():
            score_ema = float(item.get("score_ema", 0.0))
            up = float(item.get("up_streak_days", 0.0))
            tracking = float(item.get("tracking_days", 0.0))
            priority = score_ema * 0.55 + min(up / 5.0, 1.0) * 0.30 + min(tracking / 20.0, 1.0) * 0.15
            one = dict(item)
            one["focus_score"] = round(priority, 6)
            scored.append(one)
        scored.sort(key=lambda x: x.get("focus_score", 0), reverse=True)
        return scored[: max(1, top_n)]

    def _load_state(self) -> Dict[str, object]:
        state = load_json(self.pool_path, {})
        if not isinstance(state, dict):
            return {"active": {}, "removed": [], "last_trade_date": ""}
        state.setdefault("active", {})
        state.setdefault("removed", [])
        state.setdefault("last_trade_date", "")
        return state

    def _segment_leaders(self, focus: List[Dict[str, object]], core_top_n: int, watch_top_n: int) -> Dict[str, List[Dict[str, object]]]:
        core_min_up = self._num("pool_core_min_up_streak_days", 2)
        core_min_tracking = self._num("pool_core_min_tracking_days", 2)
        core_min_focus = self._num("pool_core_min_focus_score", 0.35)
        watch_min_up = self._num("pool_watch_min_up_streak_days", 1)
        core: List[Dict[str, object]] = []
        watch: List[Dict[str, object]] = []
        for one in focus:
            up = float(one.get("up_streak_days", 0.0))
            tracking = float(one.get("tracking_days", 0.0))
            focus_score = float(one.get("focus_score", 0.0))
            if up >= core_min_up and tracking >= core_min_tracking and focus_score >= core_min_focus:
                core.append(one)
                continue
            if up >= watch_min_up:
                watch.append(one)
        core = core[: max(1, core_top_n)]
        watch = watch[: max(1, watch_top_n)]
        return {"core_leaders": core, "watch_leaders": watch}

    def _today_map(self, scored_df: pd.DataFrame) -> Dict[str, Dict[str, object]]:
        if scored_df is None or scored_df.empty or "ts_code" not in scored_df.columns:
            return {}
        data = scored_df.copy()
        data["ts_code"] = data["ts_code"].astype(str)
        return {str(r["ts_code"]): r.to_dict() for _, r in data.iterrows()}

    def _num(self, key: str, default: float) -> float:
        value = self.thresholds.get(key, default) if isinstance(self.thresholds, dict) else default
        try:
            return float(value)
        except Exception:
            return float(default)

    def _val(self, row: Dict[str, object], key: str, default: float = 0.0) -> float:
        try:
            return float(pd.to_numeric(pd.Series([row.get(key, default)]), errors="coerce").fillna(default).iloc[0])
        except Exception:
            return float(default)

    def _exit_record(self, item: Dict[str, object], trade_date: str, reason: str) -> Dict[str, object]:
        out = dict(item)
        out["exit_date"] = trade_date
        out["exit_reason"] = reason
        return out
