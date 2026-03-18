from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Dict

import pandas as pd

from modules.candidate_filter import CandidateFilter
from modules.common import TushareClient, load_json, to_trade_date
from modules.feature_engine import FeatureEngine
from modules.market_sentiment import MarketSentimentAnalyzer
from modules.review_logger import ReviewLogger
from modules.scoring_model import ScoringModel
from modules.self_evolve import SelfEvolver
from modules.tracking_pool import TrackingPoolManager


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
PARAMS_PATH = DATA_DIR / "model_params.json"
REVIEW_DB_PATH = DATA_DIR / "review_db.csv"
TRACKING_POOL_PATH = DATA_DIR / "tracking_pool.json"


def _meta_file(trade_date: str) -> Path:
    return DATA_DIR / "review_by_date" / f"{trade_date}.meta.json"


def _load_cached_review(trade_date: str, date_path: Path, thresholds: Dict[str, float]) -> Dict[str, object]:
    cached_df = pd.read_csv(date_path)
    if "date" in cached_df.columns:
        cached_df["date"] = cached_df["date"].astype(str)
    if not cached_df.empty:
        top_df = cached_df.sort_values("score", ascending=False).head(10)
        top = json.loads(top_df.to_json(orient="records", force_ascii=False))
    else:
        top = []
    result: Dict[str, object] = {
        "trade_date": trade_date,
        "candidate_count": int(len(cached_df)),
        "review_count": int(len(cached_df)),
        "top10": top,
        "cache_hit": True,
    }
    meta_path = _meta_file(trade_date)
    if meta_path.exists():
        meta = load_json(meta_path, {})
        for k in ["sentiment", "filter_stats", "model_version", "pool_stats", "focus_leaders", "core_leaders", "watch_leaders"]:
            if k in meta:
                result[k] = meta[k]
    if "pool_stats" not in result or "focus_leaders" not in result or "core_leaders" not in result or "watch_leaders" not in result:
        snap = TrackingPoolManager(TRACKING_POOL_PATH, thresholds).snapshot()
        result["pool_stats"] = snap["pool_stats"]
        result["focus_leaders"] = snap["focus_leaders"]
        result["core_leaders"] = snap["core_leaders"]
        result["watch_leaders"] = snap["watch_leaders"]
    return result


def _save_meta(trade_date: str, payload: Dict[str, object]) -> None:
    path = _meta_file(trade_date)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _validate_date_data(client: TushareClient, trade_date: str) -> Dict[str, object]:
    cal_df = client.call("trade_cal", exchange="SSE", start_date=trade_date, end_date=trade_date)
    if cal_df.empty:
        return {"ok": False, "message": f"{trade_date} 无交易日历数据"}
    if "is_open" in cal_df.columns and int(cal_df.iloc[0]["is_open"]) != 1:
        return {"ok": False, "message": f"{trade_date} 不是交易日"}
    probe_df = client.call("limit_list_d", trade_date=trade_date)
    if probe_df.empty:
        return {"ok": False, "message": f"{trade_date} 无涨跌停数据或数据尚未发布"}
    return {"ok": True, "message": ""}


def run_review(date_text: str, force: bool = False) -> Dict[str, object]:
    trade_date = to_trade_date(date_text)
    params = load_json(PARAMS_PATH, {})
    thresholds = params.get("thresholds", {})
    client = TushareClient()
    check = _validate_date_data(client, trade_date)
    if not bool(check["ok"]):
        return {
            "status": "no_data",
            "trade_date": trade_date,
            "message": str(check["message"]),
        }
    reference_min_up_days = int(float(thresholds.get("reference_min_up_days", 2)))
    logger = ReviewLogger(REVIEW_DB_PATH, client, reference_min_up_days=reference_min_up_days)
    pool_manager = TrackingPoolManager(TRACKING_POOL_PATH, thresholds)
    logger.ensure()
    date_path = logger.date_file(trade_date)
    if date_path.exists() and not force:
        return _load_cached_review(trade_date, date_path, thresholds)
    sentiment = MarketSentimentAnalyzer(client, params.get("sentiment_weights", {})).analyze(trade_date)
    candidate_filter = CandidateFilter(client, thresholds)
    candidates, filter_stats = candidate_filter.select_with_stats(trade_date)
    if candidates.empty:
        return {
            "status": "no_data",
            "trade_date": trade_date,
            "message": f"{trade_date} 无满足条件的候选股",
            "filter_stats": filter_stats,
        }
    feature_df = FeatureEngine(client, REVIEW_DB_PATH, thresholds).extract(trade_date, candidates)
    if feature_df.empty:
        return {
            "status": "no_data",
            "trade_date": trade_date,
            "message": f"{trade_date} 特征数据不足，无法完成评分",
            "filter_stats": filter_stats,
        }
    scored_df, model_version = ScoringModel(PARAMS_PATH).score(feature_df)
    logged = logger.write(trade_date, scored_df, model_version)
    pool_payload = pool_manager.update(trade_date, logged)
    top = logged.sort_values("score", ascending=False).head(10).to_dict(orient="records") if not logged.empty else []
    result = {
        "trade_date": trade_date,
        "sentiment": sentiment,
        "candidate_count": int(len(candidates)),
        "filter_stats": filter_stats,
        "review_count": int(len(logged)),
        "model_version": model_version,
        "top10": top,
        "cache_hit": False,
        "pool_stats": pool_payload["pool_stats"],
        "focus_leaders": pool_payload["focus_leaders"],
        "core_leaders": pool_payload["core_leaders"],
        "watch_leaders": pool_payload["watch_leaders"],
    }
    _save_meta(
        trade_date,
        {
            "sentiment": sentiment,
            "filter_stats": filter_stats,
            "model_version": model_version,
            "pool_stats": pool_payload["pool_stats"],
            "focus_leaders": pool_payload["focus_leaders"],
            "core_leaders": pool_payload["core_leaders"],
            "watch_leaders": pool_payload["watch_leaders"],
        },
    )
    return result


def run_evolve(recent: int) -> Dict[str, str]:
    evolver = SelfEvolver(REVIEW_DB_PATH, PARAMS_PATH)
    return evolver.evolve(recent=recent)


def run_query(text: str) -> Dict[str, object]:
    if "优化" in text or "重新计算" in text or "重训练" in text:
        m = re.search(r"(\d+)\s*条", text)
        recent = int(m.group(1)) if m else 50
        return {"mode": "evolve", "result": run_evolve(recent)}
    date_match = re.search(r"(20\d{2})[年/-]?(\d{1,2})[月/-]?(\d{1,2})", text)
    if date_match:
        y, mth, d = date_match.groups()
        trade_date = f"{y}{int(mth):02d}{int(d):02d}"
        force = bool(re.search(r"强制更新|强制刷新|重新复盘|忽略缓存", text))
        return {"mode": "review", "result": run_review(trade_date, force=force)}
    digits = re.search(r"(20\d{6})", text)
    if digits:
        force = bool(re.search(r"强制更新|强制刷新|重新复盘|忽略缓存", text))
        return {"mode": "review", "result": run_review(digits.group(1), force=force)}
    raise ValueError("无法从自然语言中解析日期或任务类型")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="短线龙头战法复盘 Skill")
    parser.add_argument("--mode", choices=["review", "evolve", "query"], required=True)
    parser.add_argument("--date", help="复盘日期，格式 YYYYMMDD")
    parser.add_argument("--force", action="store_true", help="强制更新复盘结果（忽略日期缓存）")
    parser.add_argument("--recent", type=int, default=50, help="用于进化优化的最近样本量")
    parser.add_argument("--text", help="自然语言任务")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.mode == "review":
        if not args.date:
            raise ValueError("review 模式必须传入 --date")
        result = run_review(args.date, force=args.force)
    elif args.mode == "evolve":
        result = run_evolve(args.recent)
    else:
        if not args.text:
            raise ValueError("query 模式必须传入 --text")
        result = run_query(args.text)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
