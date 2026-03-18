---
name: tushare_longhead
description: 基于 tushare 的短线龙头复盘与自进化 Skill，支持持续跟踪股票池、核心/观察龙头分层、动态进出池与参数优化。
---

# tushare_longhead

## 概述

该 Skill 实现短线龙头战法的闭环复盘引擎，覆盖数据采集、候选筛选、持续性特征提取、评分排序、标签生成、股票池跟踪与自进化优化。  
核心目标是从“按日独立判断”升级为“跨日持续跟踪 + 动态优化”的实战框架。

## 核心能力

- 复盘模式支持按交易日执行，自动检测日期有效性与缓存命中
- 候选筛选输出分步统计（总池、涨停池、市值过滤后、换手过滤后）
- 特征工程支持持续性因子：
  - 连续上涨天数 `feature_up_streak_days`
  - 累计跟踪天数 `feature_tracking_days`
- 自动标签支持可配置阈值：连续上涨达到设定天数可标记为“龙头”
- 跟踪股票池支持进入/退出机制与持久化：
  - 进入：当日强势排名或连续上涨达阈值
  - 退出：连续走弱或连续缺席达到阈值
- 输出“重点关注”分层：
  - `core_leaders`（核心龙头）
  - `watch_leaders`（观察龙头）
- 自进化优化支持统计/机器学习两种模式，自动升级模型版本并写回参数

## 输出结果

`--mode review` 典型输出字段包含：

- `top10`：当日评分前十
- `filter_stats`：筛选过程统计
- `pool_stats`：股票池活跃数、进出池数量、核心/观察数量
- `focus_leaders`：综合优先级排序结果
- `core_leaders`：核心龙头清单
- `watch_leaders`：观察龙头清单
- `model_version`：当前模型版本
- `cache_hit`：是否命中日期缓存

## Scripts

- `python main.py --mode review --date 20241104`
- `python main.py --mode evolve --recent 50`
- `python main.py --mode query --text "复盘2024年11月4日的龙头股"`

## 关键参数（data/model_params.json）

- 持续性与标签：
  - `reference_min_up_days`
  - `tracking_lookback_trade_days`
  - `up_streak_lookback_days`
- 自进化约束：
  - `min_up_streak_weight`
  - `min_tracking_weight`
- 股票池进出：
  - `pool_enter_rank_max`
  - `pool_enter_min_up_streak_days`
  - `pool_exit_weak_days`
  - `pool_exit_missing_days`
  - `pool_score_ema_alpha`
- 分层规则：
  - `pool_core_min_up_streak_days`
  - `pool_core_min_tracking_days`
  - `pool_core_min_focus_score`
  - `pool_watch_min_up_streak_days`
  - `pool_core_top_n`
  - `pool_watch_top_n`

## 接口验证

建议使用环境变量传入 token：

```powershell
$env:TUSHARE_TOKEN="你的token"
```

```python
import os
import tushare as ts

token = os.getenv("TUSHARE_TOKEN")
pro = ts.pro_api(token)
print(pro.trade_cal(exchange="SSE", start_date="20250101", end_date="20250110").head())
```

## 目录结构

```text
tushare_longhead/
├── SKILL.md
├── main.py
├── modules/
│   ├── market_sentiment.py
│   ├── candidate_filter.py
│   ├── feature_engine.py
│   ├── scoring_model.py
│   ├── review_logger.py
│   ├── self_evolve.py
│   └── tracking_pool.py
├── data/
│   ├── review_by_date/
│   ├── review_db.csv
│   ├── tracking_pool.json
│   └── model_params.json
└── requirements.txt
```
