from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Tuple

import pandas as pd

from .common import load_json, save_json


@dataclass
class SelfEvolver:
    db_path: Path
    params_path: Path

    def evolve(self, recent: int = 50) -> Dict[str, str]:
        if not self.db_path.exists():
            return {"status": "skip", "reason": "no_review_db"}
        df = pd.read_csv(self.db_path)
        if df.empty:
            return {"status": "skip", "reason": "empty_review_db"}
        if recent > 0 and len(df) > recent:
            df = df.tail(recent).copy()
        if "label" not in df.columns:
            return {"status": "skip", "reason": "no_label"}

        features = [c for c in df.columns if c.startswith("feature_")]
        if not features:
            return {"status": "skip", "reason": "no_features"}
        params = load_json(self.params_path, {})
        sample_size = len(df)

        if sample_size < 100:
            weights = self._statistical_weights(df, features, params)
            if not weights:
                return {"status": "skip", "reason": "invalid_weight_result"}
            new_version = self._bump_version(params.get("model_version", "v1.0.0"))
            params["weights"] = weights
            params["model_type"] = "linear"
            params["model_version"] = new_version
            save_json(self.params_path, params)
            return {"status": "ok", "mode": "statistical", "model_version": new_version}

        ml_result = self._ml_weights(df, features, params)
        if ml_result[0]:
            new_version, weights = ml_result
            params["weights"] = weights
            params["model_type"] = "random_forest"
            params["model_version"] = new_version
            save_json(self.params_path, params)
            return {"status": "ok", "mode": "ml", "model_version": new_version}
        return {"status": "skip", "reason": "ml_not_better"}

    def _statistical_weights(self, df: pd.DataFrame, features: list[str], params: Dict[str, object]) -> Dict[str, float]:
        hit = df[df["label"] == "龙头"]
        miss = df[df["label"] != "龙头"]
        if hit.empty or miss.empty:
            return {}
        raw = {}
        for col in features:
            h = pd.to_numeric(hit[col], errors="coerce").mean()
            m = pd.to_numeric(miss[col], errors="coerce").mean()
            diff = max(0.0, float(h - m))
            raw[col] = diff
        raw = self._apply_persistence_prior(raw, params)
        s = sum(raw.values())
        if s <= 0:
            n = len(raw)
            return {k: round(1 / n, 6) for k in raw}
        weights = {k: float(v / s) for k, v in raw.items()}
        weights = self._enforce_min_weight(weights, params)
        return {k: round(v, 6) for k, v in weights.items()}

    def _ml_weights(self, df: pd.DataFrame, features: list[str], params: Dict[str, object]) -> Tuple[str, Dict[str, float]] | Tuple[None, None]:
        try:
            from sklearn.ensemble import RandomForestClassifier
            from sklearn.metrics import roc_auc_score
            from sklearn.model_selection import train_test_split
        except Exception:
            return (None, None)
        x = df[features].apply(pd.to_numeric, errors="coerce").fillna(0.0)
        y = (df["label"] == "龙头").astype(int)
        if y.nunique() < 2:
            return (None, None)
        x_train, x_valid, y_train, y_valid = train_test_split(x, y, test_size=0.2, random_state=42, stratify=y)
        model = RandomForestClassifier(n_estimators=300, random_state=42, max_depth=6)
        model.fit(x_train, y_train)
        valid_prob = model.predict_proba(x_valid)[:, 1]
        new_auc = roc_auc_score(y_valid, valid_prob)

        old_score = pd.to_numeric(df.get("score", 0), errors="coerce").fillna(0.0)
        try:
            old_auc = roc_auc_score(y, old_score)
        except Exception:
            old_auc = 0.5
        if new_auc <= old_auc + 0.01:
            return (None, None)
        imp = model.feature_importances_
        total = imp.sum()
        if total <= 0:
            return (None, None)
        weights = {features[i]: round(float(imp[i] / total), 6) for i in range(len(features))}
        weights = self._apply_persistence_prior(weights, params)
        s = sum(weights.values())
        if s <= 0:
            return (None, None)
        weights = {k: float(v / s) for k, v in weights.items()}
        weights = self._enforce_min_weight(weights, params)
        weights = {k: round(v, 6) for k, v in weights.items()}
        version = self._bump_version(str(params.get("model_version", "v1.0.0")))
        return (version, weights)

    def _apply_persistence_prior(self, raw: Dict[str, float], params: Dict[str, object]) -> Dict[str, float]:
        out = dict(raw)
        thresholds = params.get("thresholds", {}) if isinstance(params, dict) else {}
        min_streak = float(thresholds.get("min_up_streak_weight", 0.12))
        min_tracking = float(thresholds.get("min_tracking_weight", 0.06))
        if "feature_up_streak_days" in out:
            out["feature_up_streak_days"] = max(float(out["feature_up_streak_days"]), min_streak)
        if "feature_tracking_days" in out:
            out["feature_tracking_days"] = max(float(out["feature_tracking_days"]), min_tracking)
        return out

    def _enforce_min_weight(self, weights: Dict[str, float], params: Dict[str, object]) -> Dict[str, float]:
        out = dict(weights)
        thresholds = params.get("thresholds", {}) if isinstance(params, dict) else {}
        floor = {
            "feature_up_streak_days": float(thresholds.get("min_up_streak_weight", 0.12)),
            "feature_tracking_days": float(thresholds.get("min_tracking_weight", 0.06)),
        }
        needed = 0.0
        for key, min_w in floor.items():
            if key in out and out[key] < min_w:
                needed += min_w - out[key]
                out[key] = min_w
        if needed > 0:
            pool_keys = [k for k in out if k not in floor and out[k] > 0]
            pool_sum = sum(out[k] for k in pool_keys)
            if pool_sum > 0:
                for key in pool_keys:
                    out[key] = max(0.0, out[key] - needed * (out[key] / pool_sum))
        total = sum(out.values())
        if total <= 0:
            return out
        return {k: float(v / total) for k, v in out.items()}

    def _bump_version(self, version: str) -> str:
        v = version.strip().lower().lstrip("v")
        parts = v.split(".")
        while len(parts) < 3:
            parts.append("0")
        major, minor, patch = [int(x) if x.isdigit() else 0 for x in parts[:3]]
        patch += 1
        return f"v{major}.{minor}.{patch}"
