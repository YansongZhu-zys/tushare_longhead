from __future__ import annotations

import hashlib
import json
import math
import random
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy.orm import Session

from .models import DailyBar, IndexQuote, MinuteBar, Quote, Sector, Stock

D1 = "2026-12-22"  # 扩散日（当前演示交易日）
D2 = "2026-12-18"  # 退潮日（独立历史演示日）
DEMO_MODE = "demo"

INDEX_DEFS = [
    {"code": "000001.SH", "name": "上证指数", "exchange": "SSE", "d1": (3428.66, 3399.42, 5620e8, 1.14), "d2": (3372.18, 3412.50, 4980e8)},
    {"code": "399001.SZ", "name": "深证成指", "exchange": "SZSE", "d1": (10842.16, 10710.36, 7340e8, 1.62), "d2": (10502.34, 10764.52, 6510e8)},
    {"code": "399006.SZ", "name": "创业板指", "exchange": "SZSE", "d1": (2236.85, 2194.72, 3260e8, 2.18), "d2": (2154.62, 2210.61, 2870e8)},
    {"code": "000688.SH", "name": "科创50", "exchange": "SSE", "d1": (1088.34, 1063.36, 1280e8, 2.76), "d2": (1042.18, 1074.02, 1150e8)},
    {"code": "000300.SH", "name": "沪深300", "exchange": "SSE", "d1": (3986.20, 3957.72, 3840e8, 1.21), "d2": (3922.46, 3961.02, 3420e8)},
    {"code": "000852.SH", "name": "中证1000", "exchange": "SSE", "d1": (6342.77, 6245.36, 2980e8, 2.02), "d2": (6188.24, 6318.11, 2670e8)},
]

SECTOR_DEFS = [
    ("BK1001", "半导体", "industry", "先进算力政策催化，设备与先进封装方向领涨；主口径：申万行业（演示），辅口径东财概念成分差异约 12%，未合并。"),
    ("BK1002", "新能源", "industry", "储能扩产与材料涨价预期升温，板块内部分化，龙头稳中有升。"),
    ("BK1003", "人工智能", "concept", "人形机器人订单与端侧大模型催化，算力、应用、机器人多点开花。"),
    ("BK1004", "医药生物", "industry", "集采预期边际缓和，创新药与医疗服务局部活跃，整体跟随修复。"),
    ("BK1005", "高端制造", "industry", "低空经济与航天装备带动，首板扩散明显。"),
    ("BK1006", "消费复苏", "concept", "服务消费政策预期发力，文旅、食品饮料低位反弹。"),
    ("BK1007", "国企改革", "concept", "改革深化提升行动推进会召开，中字头与地方国企轮动。"),
    ("BK1008", "低空经济", "concept", "试点城市扩围传闻发酵，板块高标带动，跟风股分化。"),
]

SECTOR_MEMBERS = {
    "BK1001": ["688101", "600116", "600117", "688106", "688107", "300109"],
    "BK1002": ["300101", "600110", "600119", "830102", "300108", "600119"],
    "BK1003": ["300103", "300106", "300110", "600108", "300102", "300107", "830103"],
    "BK1004": ["600112", "600109", "688103", "300105"],
    "BK1005": ["600115", "688102", "600102", "830101", "600123", "600103"],
    "BK1006": ["600111", "600113", "600118", "301101", "600122"],
    "BK1007": ["600101", "600105", "600106", "600120", "600107"],
    "BK1008": ["688105", "600115", "300102", "688102", "830103"],
}

SECTOR_EXTRA_D1 = {"BK1004": 0.3, "BK1006": 0.4, "BK1007": 0.2, "BK1005": 0.35}
SECTOR_EXTRA_D2 = {"BK1004": 0.2, "BK1007": -0.2}


def _S(code, name, py, board, industry, sector, prev, pct, **kw):
    base = {
        "code": code, "name": name, "py": py, "board": board, "industry": industry, "sector": sector,
        "prev": prev, "pct": pct, "state": "normal", "board_count": 0, "amount_yi": None, "turnover": None,
        "vol_ratio": None, "seal_yi": 0.0, "first_time": "", "last_time": "", "open_times": 0, "up_streak": 0,
        "status": "verified", "tags": [], "list_date": "2020-06-18", "float_mv": None, "total_mv": None,
        "risk_notes": [], "description": "", "d2": None, "note": "",
    }
    base.update(kw)
    return base


STOCK_DEFS = [
    _S("688101", "芯海微电", "xhwd", "STAR", "半导体", "BK1001", 78.50, None, state="sealed", board_count=5, amount_yi=42.6,
       turnover=28.5, vol_ratio=3.8, seal_yi=1.86, first_time="09:33", last_time="10:12", open_times=1, up_streak=7,
       tags=["5连板", "半导体龙头"], list_date="2021-08-16", float_mv=186.0, total_mv=248.0,
       description="专注先进封装与高带宽存储接口芯片设计，产品覆盖算力芯片与汽车电子。",
       risk_notes=["高位连板拥挤：5 连板，近 3 日累计涨幅 61.0%", "近 20 日换手率显著放大"],
       d2=(-6.40, "normal", 0)),
    _S("300106", "极光机器人", "jgjqr", "GEM", "人工智能", "BK1003", 47.00, None, state="sealed", board_count=4, amount_yi=36.8,
       turnover=32.1, vol_ratio=4.2, seal_yi=1.12, first_time="09:38", last_time="09:38", open_times=0, up_streak=6,
       tags=["4连板", "人形机器人"], list_date="2022-03-09", float_mv=142.0, total_mv=176.0,
       description="工业机器人与协作机器人本体厂商，近期发布新一代人形机器人灵巧手并获批量订单。",
       risk_notes=["高位连板拥挤：4 连板，换手率 32.1%"], d2=(-3.25, "normal", 0)),
    _S("600116", "星河科技", "xht", "MAIN", "半导体", "BK1001", 26.00, None, state="sealed", board_count=3, amount_yi=28.4,
       turnover=18.6, vol_ratio=2.9, seal_yi=0.92, first_time="09:45", last_time="13:06", open_times=1, up_streak=5,
       tags=["3连板", "先进封装"], list_date="2019-11-05", float_mv=158.0, total_mv=204.0,
       description="半导体先进封装测试服务商，三季报净利润同比增长 68%。",
       risk_notes=["高位连板拥挤：3 连板"], d2=(1.20, "normal", 0)),
    _S("300103", "灵犀软件", "lxrj", "GEM", "人工智能", "BK1003", 36.80, None, state="sealed", board_count=3, amount_yi=25.7,
       turnover=26.4, vol_ratio=3.1, seal_yi=0.66, first_time="10:02", last_time="10:02", open_times=0, up_streak=5,
       tags=["3连板", "端侧大模型"], list_date="2020-09-22", float_mv=96.0, total_mv=128.0,
       description="企业级软件与端侧大模型一体机提供商，发布面向金融行业的私有化智能体平台。",
       risk_notes=["换手率偏高"], d2=(-8.62, "broken", 0)),
    _S("600117", "启明电子", "qmdz", "MAIN", "半导体", "BK1001", 17.98, None, state="sealed", board_count=2, amount_yi=21.3,
       turnover=22.8, vol_ratio=2.6, seal_yi=0.74, first_time="09:52", last_time="10:31", open_times=1, up_streak=4,
       tags=["2连板", "车规芯片"], list_date="2018-05-10", float_mv=112.0, total_mv=146.0,
       description="车规级功率器件与传感器厂商，受益于汽车电子需求回暖。",
       risk_notes=[], d2=(-5.33, "broken", 0)),
    _S("688105", "空天信息", "ktxx", "STAR", "低空经济", "BK1008", 28.00, None, state="sealed", board_count=2, amount_yi=19.8,
       turnover=19.4, vol_ratio=2.7, seal_yi=0.58, first_time="10:14", last_time="10:14", open_times=0, up_streak=4,
       tags=["2连板", "低空经济"], list_date="2022-07-08", float_mv=84.0, total_mv=112.0,
       description="卫星导航与低空飞行服务保障系统供应商，参与多地低空经济试点。",
       risk_notes=["概念催化仅有单一来源，待确认"], d2=(-2.80, "normal", 0)),
    _S("600115", "远航装备", "yhzb", "MAIN", "高端制造", "BK1005", 15.00, None, state="sealed", board_count=2, amount_yi=17.5,
       turnover=16.2, vol_ratio=2.3, seal_yi=0.61, first_time="10:26", last_time="14:02", open_times=1, up_streak=4,
       tags=["2连板", "低空经济"], list_date="2017-04-20", float_mv=98.0, total_mv=126.0,
       description="航空地面保障装备与无人机起降系统供应商。", risk_notes=[], d2=(-1.40, "normal", 0)),
    _S("600108", "东方数科", "dfsk", "MAIN", "人工智能", "BK1003", 12.40, None, state="sealed", board_count=1, amount_yi=15.2,
       turnover=12.6, vol_ratio=2.1, seal_yi=0.43, first_time="10:41", last_time="10:41", open_times=0, up_streak=2,
       tags=["首板", "算力租赁"], list_date="2016-09-01", float_mv=118.0, total_mv=138.0,
       description="数据中心与算力服务运营商，规划新增智算中心机柜。", risk_notes=[], d2=(-9.98, "limit_down", 0)),
    _S("300101", "云帆新能", "yfxn", "GEM", "新能源", "BK1002", 21.30, None, state="sealed", board_count=1, amount_yi=18.9,
       turnover=15.8, vol_ratio=2.4, seal_yi=0.52, first_time="11:03", last_time="11:03", open_times=0, up_streak=2,
       tags=["首板", "储能"], list_date="2021-12-08", float_mv=108.0, total_mv=134.0,
       description="储能电池系统集成商，公告拟投建 20GWh 储能电池产线。", risk_notes=[], d2=(-4.10, "normal", 0)),
    _S("688102", "航天智造", "htzz", "STAR", "高端制造", "BK1005", 19.80, None, state="sealed", board_count=1, amount_yi=13.6,
       turnover=14.2, vol_ratio=2.0, seal_yi=0.39, first_time="13:16", last_time="13:16", open_times=0, up_streak=2,
       tags=["首板", "商业航天"], list_date="2020-12-28", float_mv=76.0, total_mv=99.0,
       description="航天结构件与增材制造服务商，受益于商业航天发射节奏加快。", risk_notes=[], d2=(-2.20, "normal", 0)),
    _S("600111", "盛景消费", "sjxf", "MAIN", "消费复苏", "BK1006", 18.20, None, state="sealed", board_count=1, amount_yi=11.8,
       turnover=9.4, vol_ratio=1.8, seal_yi=0.31, first_time="13:42", last_time="13:42", open_times=0, up_streak=2,
       tags=["首板", "服务消费"], list_date="2015-06-18", float_mv=104.0, total_mv=132.0,
       description="文旅与免税零售运营商，门店客流同比改善。", risk_notes=[], d2=(-1.80, "normal", 0)),
    _S("300110", "蓝鲸互动", "ljhd", "GEM", "人工智能", "BK1003", 14.00, None, state="sealed", board_count=1, amount_yi=12.9,
       turnover=23.7, vol_ratio=2.8, seal_yi=0.28, first_time="14:07", last_time="14:07", open_times=0, up_streak=2,
       tags=["首板", "AI 应用"], list_date="2023-04-12", float_mv=52.0, total_mv=68.0,
       description="互动娱乐与 AI 内容生成工具厂商，新游获批版号。", risk_notes=["尾盘封板，封单相对较小"], d2=(-19.96, "limit_down", 0)),
    _S("600119", "鼎盛资源", "dszy", "MAIN", "新能源", "BK1002", 23.40, 6.18, state="broken", amount_yi=22.6, turnover=24.2,
       vol_ratio=3.6, first_time="10:08", last_time="10:08", open_times=2, up_streak=1, tags=["炸板", "锂矿"],
       list_date="2014-08-15", float_mv=92.0, total_mv=110.0, description="锂矿与新材料资源加工企业。",
       risk_notes=["炸板：盘中触及涨停后回落，开板 2 次", "股东拟减持不超过 2% 股份"], d2=(-9.96, "limit_down", 0)),
    _S("300109", "量子智算", "ljzs", "GEM", "人工智能", "BK1001", 62.00, 8.15, state="broken", amount_yi=29.4, turnover=31.5,
       vol_ratio=3.9, first_time="10:52", last_time="10:52", open_times=1, up_streak=1, tags=["炸板", "算力"],
       list_date="2022-11-03", float_mv=78.0, total_mv=96.0, description="智算中心解决方案与液冷服务器厂商。",
       risk_notes=["炸板", "业绩预告下修传闻待核实"], d2=(-19.96, "limit_down", 0)),
    _S("600121", "*ST蓝海", "stlh", "MAIN", "化工", "BK1007", 2.46, None, state="limit_down", amount_yi=1.2, turnover=3.8,
       vol_ratio=1.4, up_streak=0, tags=["ST", "风险警示"], list_date="2010-03-18", float_mv=22.0, total_mv=27.0,
       description="化工中间体生产企业，已被实施退市风险警示。", risk_notes=["退市风险警示", "最近一期净资产为负"],
       d2=(-4.98, "limit_down", 0)),
    _S("600106", "海川物流", "hcwl", "MAIN", "国企改革", "BK1007", 7.62, -9.96, state="limit_down", amount_yi=8.9, turnover=11.2,
       vol_ratio=2.2, up_streak=0, tags=["跌停", "问询函"], list_date="2013-07-22", float_mv=64.0, total_mv=75.0,
       description="综合物流与供应链服务商，收到交易所问询函。", risk_notes=["收到交易所问询函", "跌停"],
       d2=(0.80, "normal", 0)),
    _S("600110", "北辰材料", "bcl", "MAIN", "新能源", "BK1002", 14.18, 3.4, state="normal", amount_yi=16.4, turnover=14.6,
       vol_ratio=2.5, up_streak=1, tags=["数据冲突", "正极材料"], list_date="2016-01-12", float_mv=88.0, total_mv=104.0,
       status="conflict", description="锂电池正极材料与前驱体厂商。",
       risk_notes=["主辅源行情价格超出容差，已隔离，不进入榜单与策略"],
       note="主源 14.82 / 辅源 14.55，价差 0.27 元超过 1 跳与 0.05% 容差，待收盘对账终裁。", d2=(-3.90, "normal", 0)),
    _S("688107", "新芯科技", "xxkj", "STAR", "半导体", "BK1001", 31.50, 11.35, state="normal", amount_yi=12.2, turnover=17.8,
       vol_ratio=2.2, up_streak=2, tags=["单源", "次新"], list_date="2024-06-20", float_mv=58.0, total_mv=74.0,
       status="single_source", description="半导体量测设备与关键零部件厂商。",
       risk_notes=["仅主源有效，辅源未返回数据，按单源降级展示"], note="辅源响应超时，当前仅 Tushare MCP（演示）单源有效。",
       d2=(-1.60, "normal", 0)),
    _S("600123", "海天重工", "htzg", "MAIN", "高端制造", "BK1005", 9.84, 0.0, state="suspended", amount_yi=0.0, turnover=0.0,
       vol_ratio=0.0, up_streak=0, tags=["停牌", "重组"], list_date="2012-05-28", float_mv=70.0, total_mv=84.0,
       status="missing", description="重型装备制造企业，筹划重大资产重组停牌。", risk_notes=["停牌：筹划重大资产重组"],
       note="停牌期间无行情，分时不可用，策略已硬剔除。", d2=(0.0, "suspended", 0)),
    _S("301101", "新锐科技", "xrkj", "GEM", "消费复苏", "BK1006", 22.00, 34.56, state="normal", amount_yi=14.8, turnover=58.2,
       vol_ratio=1.0, up_streak=2, tags=["次新股", "无涨跌幅限制"], list_date="2026-12-17", float_mv=28.0, total_mv=36.0,
       description="智能家居控制器厂商，上市第 4 个交易日，无涨跌幅限制。",
       risk_notes=["次新股：上市不足 5 个交易日，波动极大"], note="上市第 4 个交易日，无涨跌幅限制，按规则不纳入连板梯队。",
       d2=(-8.20, "normal", 0)),
    _S("600122", "ST宏远", "sthy", "MAIN", "消费复苏", "BK1006", 3.18, 1.24, state="normal", amount_yi=1.6, turnover=4.6,
       vol_ratio=1.2, up_streak=1, tags=["ST"], list_date="2009-11-20", float_mv=26.0, total_mv=31.0,
       description="食品加工企业，被实施其他风险警示。", risk_notes=["ST：其他风险警示"], d2=(-2.52, "normal", 0)),
    _S("300107", "天工精密", "tgjm", "GEM", "人工智能", "BK1003", 41.20, 6.42, state="normal", amount_yi=18.2, turnover=16.4,
       vol_ratio=2.1, up_streak=3, tags=["机器人零部件"], list_date="2020-08-14", float_mv=86.0, total_mv=108.0,
       description="精密减速器与丝杠厂商，进入人形机器人供应链。", risk_notes=[], d2=(-4.60, "normal", 0)),
    _S("688106", "新材科技", "xckj", "STAR", "半导体", "BK1001", 36.40, 5.51, state="normal", amount_yi=14.6, turnover=13.2,
       vol_ratio=1.9, up_streak=2, tags=["先进封装"], list_date="2021-03-25", float_mv=72.0, total_mv=92.0,
       description="先进封装载板与电子化学品供应商。", risk_notes=[], d2=(-2.70, "normal", 0)),
    _S("600105", "金穗农业", "jsny", "MAIN", "国企改革", "BK1007", 16.20, 7.38, state="normal", amount_yi=9.8, turnover=10.4,
       vol_ratio=1.8, up_streak=4, tags=["种业", "国企改革"], list_date="2011-09-06", float_mv=82.0, total_mv=98.0,
       description="种业与农业产业化龙头企业，受益于粮食安全政策。", risk_notes=[],
       d2=(None, "sealed", 3, "limit_up")),
    _S("600102", "江海重工", "jhzg", "MAIN", "高端制造", "BK1005", 11.20, 4.22, state="normal", amount_yi=7.6, turnover=7.8,
       vol_ratio=1.6, up_streak=2, tags=["船舶", "国企改革"], list_date="2008-04-16", float_mv=96.0, total_mv=118.0,
       description="船舶与海洋工程装备制造商。", risk_notes=[], d2=(None, "sealed", 1, "limit_up")),
    _S("600101", "华岳能源", "hyny", "MAIN", "国企改革", "BK1007", 6.86, 3.16, state="normal", amount_yi=5.4, turnover=5.2,
       vol_ratio=1.5, up_streak=2, tags=["煤炭", "国企改革"], list_date="2007-06-12", float_mv=128.0, total_mv=156.0,
       description="区域能源与煤化工企业。", risk_notes=[], d2=(-1.80, "normal", 0)),
    _S("600103", "云岭智造", "ylzz", "MAIN", "高端制造", "BK1005", 13.74, 2.35, state="normal", amount_yi=4.9, turnover=5.8,
       vol_ratio=1.4, up_streak=1, tags=["工业母机"], list_date="2015-12-01", float_mv=64.0, total_mv=78.0,
       description="数控机床与工业自动化生产线厂商。", risk_notes=[], d2=(-2.10, "normal", 0)),
    _S("600107", "中岳化工", "zyhg", "MAIN", "国企改革", "BK1007", 8.18, -1.24, state="normal", amount_yi=3.2, turnover=4.1,
       vol_ratio=0.9, up_streak=0, tags=["化工"], list_date="2013-02-28", float_mv=60.0, total_mv=72.0,
       description="基础化工与氟化工产品制造商。", risk_notes=[], d2=(-2.60, "normal", 0)),
    _S("600109", "瑞丰生物", "rfsw", "MAIN", "医药生物", "BK1004", 19.42, 1.86, state="normal", amount_yi=5.1, turnover=4.8,
       vol_ratio=1.3, up_streak=1, tags=["创新药"], list_date="2017-08-09", float_mv=74.0, total_mv=90.0,
       description="重组蛋白与创新药研发企业。", risk_notes=[], d2=(-1.20, "normal", 0)),
    _S("600112", "恒泰医药", "htyy", "MAIN", "医药生物", "BK1004", 15.26, 2.74, state="normal", amount_yi=6.3, turnover=5.6,
       vol_ratio=1.6, up_streak=2, tags=["中药", "无新闻"], list_date="2014-01-23", float_mv=84.0, total_mv=102.0,
       description="中药配方颗粒与品牌 OTC 企业。", risk_notes=[], d2=(-0.90, "normal", 0)),
    _S("600113", "蓝湾文旅", "lwwl", "MAIN", "消费复苏", "BK1006", 13.40, 4.63, state="normal", amount_yi=7.2, turnover=9.8,
       vol_ratio=2.0, up_streak=2, tags=["文旅"], list_date="2016-06-03", float_mv=58.0, total_mv=70.0,
       description="滨海旅游与酒店运营企业，受益于文旅消费政策。", risk_notes=[], d2=(None, "sealed", 2, "limit_up")),
    _S("600118", "嘉禾食品", "jhsp", "MAIN", "消费复苏", "BK1006", 21.60, -0.82, state="normal", amount_yi=3.6, turnover=3.2,
       vol_ratio=0.8, up_streak=0, tags=["食品饮料"], list_date="2018-03-15", float_mv=76.0, total_mv=92.0,
       description="休闲食品与调味品生产商。", risk_notes=[], d2=(-2.20, "normal", 0)),
    _S("600120", "安居建设", "ajjs", "MAIN", "国企改革", "BK1007", 8.60, 1.02, state="normal", amount_yi=4.2, turnover=4.5,
       vol_ratio=1.3, up_streak=1, tags=["地产", "国企改革"], list_date="2012-10-19", float_mv=70.0, total_mv=86.0,
       description="保障房与城市更新建设企业。", risk_notes=[], d2=(None, "sealed", 2, "limit_up")),
    _S("300102", "光启智联", "gqzl", "GEM", "低空经济", "BK1008", 23.50, 9.42, state="normal", amount_yi=15.6, turnover=19.8,
       vol_ratio=2.6, up_streak=3, tags=["低空经济", "通航"], list_date="2021-06-30", float_mv=68.0, total_mv=84.0,
       description="低空通信导航监视系统与通航运营服务商。", risk_notes=["冲高回落，量价背离"], d2=(-7.80, "broken", 0)),
    _S("300105", "辰光医疗", "cgyl", "GEM", "医药生物", "BK1004", 24.50, -2.15, state="normal", amount_yi=4.8, turnover=6.2,
       vol_ratio=1.1, up_streak=0, tags=["医疗器械"], list_date="2020-05-12", float_mv=54.0, total_mv=68.0,
       description="医学影像设备核心部件厂商。", risk_notes=[], d2=(None, "sealed", 1, "limit_up")),
    _S("300108", "绿洲环保", "lzhb", "GEM", "新能源", "BK1002", 10.84, -0.64, state="normal", amount_yi=3.1, turnover=3.9,
       vol_ratio=0.9, up_streak=0, tags=["环保"], list_date="2019-09-18", float_mv=56.0, total_mv=68.0,
       description="固废处理与资源化利用企业。", risk_notes=[], d2=(-3.20, "normal", 0)),
    _S("688103", "拓维生物", "twsw", "STAR", "医药生物", "BK1004", 42.10, 3.08, state="normal", amount_yi=6.8, turnover=8.4,
       vol_ratio=1.7, up_streak=2, tags=["创新药"], list_date="2022-04-28", float_mv=62.0, total_mv=79.0,
       description="抗体药物与 ADC 研发平台企业。", risk_notes=[], d2=(-2.40, "normal", 0)),
    _S("830101", "华信精工", "hxjg", "BSE", "高端制造", "BK1005", 18.60, 18.62, state="normal", amount_yi=5.8, turnover=24.6,
       vol_ratio=2.9, up_streak=3, tags=["北交所", "精密制造"], list_date="2022-12-06", float_mv=31.0, total_mv=42.0,
       description="精密连接器与航空零部件厂商。", risk_notes=[], d2=(-4.80, "normal", 0)),
    _S("830102", "润泽新材", "rzxc", "BSE", "新能源", "BK1002", 12.80, 4.35, state="normal", amount_yi=3.9, turnover=16.8,
       vol_ratio=2.2, up_streak=2, tags=["北交所", "锂电材料"], list_date="2023-05-22", float_mv=24.0, total_mv=32.0,
       description="锂电池电解液添加剂厂商。", risk_notes=[], d2=(None, "sealed", 1, "limit_up")),
    _S("830103", "北方数据", "bfsj", "BSE", "人工智能", "BK1003", 9.42, 7.85, state="normal", amount_yi=3.2, turnover=20.2,
       vol_ratio=2.5, up_streak=2, tags=["北交所", "数据要素"], list_date="2023-11-16", float_mv=22.0, total_mv=29.0,
       description="数据要素运营与行业数据服务商。", risk_notes=[], d2=(-6.40, "normal", 0)),
]

# fix accidental duplicate member
SECTOR_MEMBERS["BK1002"] = ["300101", "600110", "600119", "830102", "300108"]
# D2 连板梯队（6 家涨停）：金穗农业 3 板、蓝湾文旅 2 板、安居建设 2 板、辰光医疗/润泽新材/江海重工首板
D2_LIMIT_CODES = {"600105", "600113", "600120", "300105", "830102", "600102"}


def limit_band(board: str, is_st: bool) -> float:
    if is_st:
        return 0.05
    return {"MAIN": 0.10, "GEM": 0.20, "STAR": 0.20, "BSE": 0.30}.get(board, 0.10)


def _r2(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def limit_price(prev: float, band: float) -> float:
    return float((Decimal(str(prev)) * (Decimal("1") + Decimal(str(band)))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def ts_code_of(code: str) -> str:
    if code.startswith(("6", "9")):
        return f"{code}.SH"
    if code.startswith(("0", "3", "2")):
        return f"{code}.SZ"
    return f"{code}.BJ"


def _minute_times() -> list[str]:
    times: list[str] = []
    t = 9 * 60 + 30
    while t <= 11 * 60 + 30:
        times.append(f"{t // 60:02d}:{t % 60:02d}")
        t += 1
    t = 13 * 60 + 1
    while t <= 15 * 60:
        times.append(f"{t // 60:02d}:{t % 60:02d}")
        t += 1
    return times


def trading_dates(end: str, count: int) -> list[str]:
    d = date.fromisoformat(end)
    out: list[str] = []
    while len(out) < count:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return list(reversed(out))


def _spark(prev: float, price: float, pct: float, rng: random.Random, points: int = 24) -> list[float]:
    start = prev * (1 + rng.uniform(-0.15, 0.25) * pct / 100)
    out = []
    for i in range(points):
        frac = i / (points - 1)
        base = start + (price - start) * frac
        noise = (price - prev) * 0.10 * math.sin(i * 1.7 + rng.random() * 2) * (1 - frac * 0.65)
        out.append(round(base + noise, 2))
    out[-1] = round(price, 2)
    return out


def _seed_stocks(db: Session) -> dict[str, Stock]:
    out: dict[str, Stock] = {}
    sector_names = {code: name for code, name, *_ in SECTOR_DEFS}
    for s in STOCK_DEFS:
        code = s["code"]
        float_mv = (s["float_mv"] or 60.0) * 1e8
        total_mv = (s["total_mv"] or 75.0) * 1e8
        stock = Stock(
            id=f"{DEMO_MODE}:{code}", data_mode=DEMO_MODE, code=code, ts_code=ts_code_of(code), name=s["name"], pinyin=s["py"],
            exchange=ts_code_of(code).split(".")[-1], board=s["board"], industry=s["industry"], sector_code=s["sector"],
            sector_name=sector_names.get(s["sector"], ""), tags=s["tags"], list_date=s["list_date"], total_mv=total_mv,
            float_mv=float_mv, is_st="ST" in s["name"], status="suspended" if s["state"] == "suspended" else "normal",
            risk_notes=s["risk_notes"], description=s["description"],
        )
        db.add(stock)
        out[code] = stock
    return out


def _quote_common(stock_def: dict, stock: Stock, trade_date: str, price: float, prev: float, pct: float,
                  state: str, board_count: int, status: str, amount_yi: float, rng: random.Random,
                  as_of: str, mode: str = DEMO_MODE) -> dict:
    code = stock_def["code"]
    is_st = "ST" in stock_def["name"]
    band = limit_band(stock_def["board"], is_st)
    is_new = code == "301101"
    up_lim = 0.0 if is_new else limit_price(prev, band)
    down_lim = 0.0 if is_new else _r2(prev * (1 - band))
    amount = amount_yi * 1e8
    if state == "suspended":
        return dict(data_mode=mode, trade_date=trade_date, code=code, ts_code=stock.ts_code, name=stock.name,
                    sector_code=stock.sector_code, sector_name=stock.sector_name, price=prev, prev_close=prev,
                    open=prev, high=prev, low=prev, change=0.0, pct_chg=0.0, volume=0.0, amount=0.0, turnover=0.0,
                    volume_ratio=0.0, amplitude=0.0, speed=0.0, limit_up=up_lim, limit_down=down_lim,
                    limit_state="suspended", board_count=0, first_limit_time="", last_limit_time="", open_times=0,
                    seal_amount=0.0, status="missing", source_a={}, source_b={}, as_of=as_of, is_suspended=True,
                    is_st=is_st, is_new=is_new, up_streak=0, bid1=0.0, ask1=0.0,
                    note=stock_def.get("note", ""), updated_at=as_of)
    if state in ("sealed", "limit_up") and not is_new:
        price = up_lim
    elif state == "limit_down" and not is_new:
        price = down_lim
    change = _r2(price - prev)
    pct = round((price / prev - 1) * 100, 2) if prev else 0.0
    if state in ("sealed", "limit_up"):
        high = price
        low = _r2(prev * (1 + band * rng.uniform(0.15, 0.5)))
        open_p = _r2(prev * (1 + band * rng.uniform(0.3, 0.85)))
    elif state in ("broken",):
        high = up_lim
        open_p = _r2(prev * (1 + band * rng.uniform(0.1, 0.5)))
        low = _r2(prev * rng.uniform(0.985, 1.01))
    elif state == "limit_down":
        high = _r2(prev * (1 + rng.uniform(0.0, 0.02)))
        open_p = _r2(prev * (1 - band * rng.uniform(0.2, 0.6)))
        low = price
    else:
        high = _r2(max(price, prev) * (1 + rng.uniform(0.004, 0.022)))
        low = _r2(min(price, prev) * (1 - rng.uniform(0.004, 0.024)))
        open_p = _r2(prev * rng.uniform(0.985, 1.018))
    avg_price = (open_p + high + low + price) / 4 or price
    volume = amount / avg_price if avg_price else 0.0
    turnover = stock_def.get("turnover") if stock_def.get("turnover") is not None else round(rng.uniform(2.5, 12.0), 2)
    vol_ratio = stock_def.get("vol_ratio") if stock_def.get("vol_ratio") is not None else round(rng.uniform(0.7, 2.2), 2)
    seal = (stock_def.get("seal_yi", 0.0) or 0.0) * 1e8 if state in ("sealed", "limit_up") else 0.0
    amplitude = round((high - low) / prev * 100, 2) if prev else 0.0
    src_a = {"source": "tushare_mcp", "label": "Tushare MCP（演示）", "price": round(price + rng.uniform(-0.003, 0.003), 2),
             "pct_chg": round(pct + rng.uniform(-0.01, 0.01), 2), "amount": round(amount * rng.uniform(0.997, 1.003)), "time": as_of}
    src_b = {"source": "tencent", "label": "腾讯行情（演示）", "price": round(price + rng.uniform(-0.004, 0.004), 2),
             "pct_chg": round(pct + rng.uniform(-0.01, 0.01), 2), "amount": round(amount * rng.uniform(0.997, 1.003)), "time": as_of}
    note = stock_def.get("note", "")
    if status == "conflict":
        # 600110: deliberately divergent A/B raw values
        src_a.update({"price": 14.82, "pct_chg": 4.51, "amount": 16.4e8, "time": "2026-12-22T14:56:28+08:00"})
        src_b.update({"price": 14.55, "pct_chg": 2.61, "amount": 15.9e8, "time": "2026-12-22T14:56:26+08:00"})
    elif status == "single_source":
        src_b = {}
    return dict(data_mode=mode, trade_date=trade_date, code=code, ts_code=stock.ts_code, name=stock.name,
                sector_code=stock.sector_code, sector_name=stock.sector_name, price=round(price, 2), prev_close=round(prev, 2),
                open=round(open_p, 2), high=round(high, 2), low=round(low, 2), change=change, pct_chg=pct, volume=round(volume),
                amount=round(amount, 2), turnover=turnover, volume_ratio=vol_ratio, amplitude=amplitude,
                speed=round(rng.uniform(-0.6, 1.2), 2), limit_up=round(up_lim, 2), limit_down=round(down_lim, 2),
                limit_state=state, board_count=board_count, first_limit_time=stock_def.get("first_time", "") if trade_date == D1 else ("09:35" if state in ("sealed", "limit_up") else ""),
                last_limit_time=stock_def.get("last_time", "") if trade_date == D1 else ("09:35" if state in ("sealed", "limit_up") else ""),
                open_times=stock_def.get("open_times", 0) if trade_date == D1 else (0 if state in ("sealed", "limit_up") else 1),
                seal_amount=round(seal, 2), status=status, source_a=src_a, source_b=src_b, as_of=as_of,
                is_suspended=False, is_st=is_st, is_new=is_new, up_streak=stock_def.get("up_streak", 0) if trade_date == D1 else (board_count + 1 if state in ("sealed", "limit_up") else 0),
                bid1=price if state in ("sealed", "limit_up") else 0.0, ask1=0.0 if state in ("sealed", "limit_up") else _r2(price + 0.01),
                note=note, updated_at=as_of)


def _build_quotes(stocks: dict[str, Stock], trade_date: str, rng: random.Random) -> list[dict]:
    rows: list[dict] = []
    is_d1 = trade_date == D1
    as_of = "2026-12-22T14:56:30+08:00" if is_d1 else "2026-12-18T15:00:00+08:00"
    for s in STOCK_DEFS:
        stock = stocks[s["code"]]
        code = s["code"]
        prev = s["prev"]
        if is_d1:
            state = s["state"]
            board_count = s["board_count"]
            status = s["status"]
            # conflict quote keeps displayed A price 14.82
            if status == "conflict":
                rows.append(_quote_common(s, stock, trade_date, 14.82, 14.18, 4.51, state, 0, status, s["amount_yi"], rng, as_of))
                continue
            if state in ("sealed", "limit_up"):
                pct = None
            else:
                pct = s["pct"] if s["pct"] is not None else 0.0
            row = _quote_common(s, stock, trade_date, 0 if state in ("sealed", "limit_up") else _r2(prev * (1 + (pct or 0) / 100)),
                                prev, pct or 0, state, board_count, status, s["amount_yi"] if s["amount_yi"] is not None else round(rng.uniform(2.0, 22.0), 2), rng, as_of)
            rows.append(row)
        else:
            d2 = s.get("d2")
            override_pct, override_state, override_board, *rest = d2 if d2 else (None, None, 0)
            d2_prev = prev
            d2_price_base = _r2(d2_prev * (1 + (override_pct if override_pct is not None else 0) / 100))
            state = override_state or "normal"
            # For D2 limit-up rows recompute official limit price from d2_prev
            status = "verified"
            if code in ("600110", "688107"):
                status = s["status"]
            if code == "600123":
                state = "suspended"
            amount_yi = s["amount_yi"] if s["amount_yi"] is not None else round(rng.uniform(2.0, 22.0), 2)
            if state == "suspended":
                amount_yi = 0.0
            elif state in ("sealed", "limit_up"):
                amount_yi = round(amount_yi * rng.uniform(0.7, 1.0), 2)
            else:
                amount_yi = round(amount_yi * rng.uniform(0.55, 0.95), 2)
            temp_def = dict(s)
            temp_def["first_time"] = ""
            row = _quote_common(temp_def, stock, trade_date, d2_price_base, d2_prev, override_pct or 0, state, override_board or 0, status, amount_yi, rng, as_of)
            if code == "600110":
                row["status"] = "verified"
                row["source_b"] = {"source": "tencent", "label": "腾讯行情（演示）", "price": row["price"], "pct_chg": row["pct_chg"], "amount": row["amount"], "time": as_of}
            if code == "688107":
                row["status"] = "single_source"
                row["source_b"] = {}
            row["pct_chg"] = round(row["pct_chg"], 2)
            rows.append(row)
    return rows


def seed_market(db: Session) -> dict:
    rng = random.Random(20261222)
    stocks = _seed_stocks(db)
    # Quotes D1 & D2
    for d in (D2, D1):
        for row in _build_quotes(stocks, d, rng):
            db.add(Quote(**row))
    # Indices
    for idx in INDEX_DEFS:
        for d in (D1, D2):
            px, prev, amount, amp = idx["d1"] if d == D1 else (*idx["d2"], idx["d1"][3])
            change = _r2(px - prev)
            pct = round((px / prev - 1) * 100, 2)
            as_of = "2026-12-22T14:56:30+08:00" if d == D1 else "2026-12-18T15:00:00+08:00"
            high = _r2(max(px, prev) * (1 + amp / 200))
            low = _r2(min(px, prev) * (1 - amp / 200))
            source_a = {"source": "tushare_mcp", "label": "Tushare MCP（演示）", "price": round(px - 0.1 * (1 if pct >= 0 else -1), 2), "pct_chg": round(pct + rng.uniform(-0.02, 0.02), 2), "amount": round(amount * 0.999), "time": as_of}
            source_b = {"source": "tencent", "label": "腾讯行情（演示）", "price": round(px + 0.05, 2), "pct_chg": round(pct + rng.uniform(-0.02, 0.02), 2), "amount": round(amount * 1.001), "time": as_of}
            db.add(IndexQuote(
                id=f"{DEMO_MODE}:{d}:{idx['code']}", data_mode=DEMO_MODE, trade_date=d, code=idx["code"], name=idx["name"],
                price=px, prev_close=prev, open=_r2(prev * (1 + rng.uniform(-0.004, 0.006))), high=high, low=low, change=change,
                pct_chg=pct, volume=round(amount / max(px, 1) * 0.7), amount=amount, amplitude=round(amp, 2), status="verified",
                source_a=source_a, source_b=source_b, spark=_spark(prev, px, pct, rng), as_of=as_of,
                session="intraday" if d == D1 else "eod", updated_at=as_of,
            ))
    # Sectors aggregation
    quotes_by_date = {}
    for d in (D1, D2):
        quotes_by_date[d] = {q.code: q for q in db.query(Quote).filter(Quote.data_mode == DEMO_MODE, Quote.trade_date == d).all()}
    for sec_code, sec_name, sec_type, note in SECTOR_DEFS:
        for d in (D1, D2):
            members = [quotes_by_date[d][c] for c in SECTOR_MEMBERS[sec_code] if c in quotes_by_date[d]]
            usable = [q for q in members if not q.is_suspended and q.status == "verified"]
            if usable:
                weights = [max(q.amount, 1.0) for q in usable]
                avg_pct = sum(q.pct_chg * w for q, w in zip(usable, weights)) / sum(weights)
                raw = avg_pct * 0.72 + (SECTOR_EXTRA_D1.get(sec_code, 0.0) if d == D1 else SECTOR_EXTRA_D2.get(sec_code, 0.0))
            else:
                raw = 0.0
            pct = round(raw, 2)
            leaders = sorted(usable, key=lambda q: q.pct_chg, reverse=True)
            leader = leaders[0] if leaders else (members[0] if members else None)
            amount = sum(q.amount for q in members)
            # avoid inflated sums for overlapping members across sectors is fine per-sector aggregation
            up_count = sum(1 for q in usable if q.pct_chg > 0)
            down_count = sum(1 for q in usable if q.pct_chg < 0)
            limit_up_count = sum(1 for q in usable if q.limit_state in ("sealed", "limit_up"))
            spark = []
            base = 1000.0
            level = base
            for i in range(24):
                drift = pct / 24 * (i / 12 if i < 12 else 1.4)
                level = base * (1 + drift / 100 + math.sin(i * 0.9 + len(sec_code)) * 0.0018)
                spark.append(round(level, 2))
            spark[-1] = round(base * (1 + pct / 100), 2)
            as_of = "2026-12-22T14:56:30+08:00" if d == D1 else "2026-12-18T15:00:00+08:00"
            sec_note = note if d == D1 else "退潮日：高位股分歧，板块普遍回落。"
            if sec_code == "BK1001":
                sec_note = note
            db.add(Sector(
                id=f"{DEMO_MODE}:{d}:{sec_code}", data_mode=DEMO_MODE, trade_date=d, code=sec_code, name=sec_name, type=sec_type,
                pct_chg=pct, amount=round(amount, 2), turnover=round(rng.uniform(2.8, 9.5), 2), up_count=up_count,
                down_count=down_count, limit_up_count=limit_up_count, member_count=len(members),
                leader_code=leader.code if leader else "", leader_name=leader.name if leader else "",
                leader_pct=leader.pct_chg if leader else 0.0, status="verified",
                heat=round(max(0.0, min(100.0, 55 + pct * 7.2 + limit_up_count * 4)), 1), spark=spark,
                flow_net=round(pct * 3.1 + rng.uniform(-1.5, 1.5), 2), note=sec_note, as_of=as_of, updated_at=as_of,
            ))
    db.flush()
    _seed_history(db, stocks)
    _seed_minutes(db, stocks)
    db.flush()
    return {"stocks": stocks}


def _seed_history(db: Session, stocks: dict[str, Stock]) -> None:
    """120 trading days of synthetic daily bars ending on D2, with pre-computed features, scores and forward labels."""
    rng = random.Random(20260101)
    dates = trading_dates(D2, 120)
    # market regime cycle per day
    regimes = []
    for i in range(len(dates)):
        cycle = math.sin(i / 11.0)
        regimes.append("ferment" if cycle > 0.25 else ("climax" if cycle > 0.55 else ("retreat" if cycle < -0.45 else ("repair" if cycle < 0.05 else "divergence"))))
    # base close at history start so that final close == D2 quote close
    final_close = {}
    for s in STOCK_DEFS:
        code = s["code"]
        d2 = s.get("d2")
        if code in D2_LIMIT_CODES:
            band = limit_band(s["board"], "ST" in s["name"])
            final_close[code] = limit_price(s["prev"], band)
        elif d2 and d2[1] == "limit_down":
            final_close[code] = _r2(s["prev"] * (1 - limit_band(s["board"], "ST" in s["name"])))
        elif d2 and d2[1] == "suspended":
            final_close[code] = s["prev"]
        else:
            override_pct = d2[0] if d2 and d2[0] is not None else None
            final_close[code] = _r2(s["prev"] * (1 + (override_pct if override_pct is not None else 0) / 100))
    # build per-stock close paths, then rescale to end at final_close
    paths: dict[str, list[float]] = {}
    for s in STOCK_DEFS:
        code = s["code"]
        drift = rng.uniform(-0.0012, 0.0022)
        vol = rng.uniform(0.018, 0.036)
        trend = 0.0
        closes = []
        px = 30.0 * rng.uniform(0.5, 1.8)
        for i in range(len(dates)):
            trend += rng.uniform(-0.004, 0.004)
            trend *= 0.93
            ret = drift + trend + rng.gauss(0, vol)
            if regimes[i] == "retreat":
                ret -= 0.006
            if regimes[i] == "climax":
                ret += 0.004
            ret = max(-0.098, min(0.098, ret))
            px *= (1 + ret)
            closes.append(px)
        scale = final_close[code] / closes[-1]
        paths[code] = [c * scale for c in closes]
    # sector factor per day from mean returns
    sector_returns: dict[str, list[float]] = {}
    for sec_code in SECTOR_MEMBERS:
        codes = SECTOR_MEMBERS[sec_code]
        rets = []
        for i in range(len(dates)):
            if i == 0:
                rets.append(0.0)
            else:
                rs = [paths[c][i] / paths[c][i - 1] - 1 for c in codes if c in paths]
                rets.append(sum(rs) / len(rs) if rs else 0.0)
        sector_returns[sec_code] = rets
    # daily bars
    bars_by_code: dict[str, list[dict]] = {}
    for s in STOCK_DEFS:
        code = s["code"]
        closes = paths[code]
        prev = closes[0] / (1 + rng.uniform(-0.02, 0.02))
        prev = max(prev, 0.5)
        bars = []
        for i, d in enumerate(dates):
            close = closes[i]
            ret = (close / prev - 1) if prev else 0.0
            gap = rng.uniform(-0.012, 0.012)
            open_p = max(0.3, prev * (1 + gap))
            high = max(open_p, close) * (1 + rng.uniform(0.002, 0.026))
            low = min(open_p, close) * (1 - rng.uniform(0.002, 0.026))
            band = limit_band(s["board"], "ST" in s["name"])
            if "ST" in s["name"]:
                high = min(high, limit_price(prev, band))
            is_lu = (close / prev - 1) >= (0.097 if s["board"] == "MAIN" and "ST" not in s["name"] else (0.195 if s["board"] in ("GEM", "STAR") else (0.295 if s["board"] == "BSE" else 0.049)))
            is_ld = (close / prev - 1) <= (-0.097 if s["board"] == "MAIN" and "ST" not in s["name"] else (-0.195 if s["board"] in ("GEM", "STAR") else (-0.295 if s["board"] == "BSE" else -0.049)))
            amount = float(rng.uniform(3e8, 35e8) * (1 + abs(ret) * 6))
            volume = amount / max(close, 0.5)
            bars.append({"code": code, "name": s["name"], "sector": s["sector"], "trade_date": d, "open": round(open_p, 2),
                         "high": round(max(high, close, open_p), 2), "low": round(min(low, close, open_p), 2),
                         "close": round(close, 2), "prev_close": round(prev, 2), "pct_chg": round(ret * 100, 2),
                         "volume": round(volume), "amount": round(amount), "turnover": round(rng.uniform(3, 26), 2),
                         "is_limit_up": bool(is_lu), "is_limit_down": bool(is_ld), "regime": regimes[i]})
            prev = close
        bars_by_code[code] = bars
    # features & scores
    for code, bars in bars_by_code.items():
        s = next(x for x in STOCK_DEFS if x["code"] == code)
        sec = s["sector"]
        for i, bar in enumerate(bars):
            ret5 = (bar["close"] / max(bars[max(0, i - 5)]["close"], 0.01) - 1) * 100
            sec5 = sum(sector_returns[sec][max(0, j)] for j in range(max(0, i - 4), i + 1)) * 100
            feat_m = max(0.0, min(100.0, 50 + ret5 * 5.5 + rng.gauss(0, 9)))
            feat_s = max(0.0, min(100.0, 50 + sec5 * 8.0 + rng.gauss(0, 8)))
            feat_c = max(0.0, min(100.0, 50 + (bar["turnover"] - 12) * 2.0 + rng.gauss(0, 12)))
            feat_k = max(0.0, min(100.0, 45 + rng.gauss(0, 22) + (12 if bar["regime"] in ("ferment", "climax") else -8)))
            feat_sent = max(0.0, min(100.0, 62 if bar["regime"] == "ferment" else (70 if bar["regime"] == "climax" else (35 if bar["regime"] == "retreat" else 50)) + rng.gauss(0, 7)))
            # ground-truth relationship: future 1d return driven by momentum, sector, capital + noise (gives learnable signal)
            future_signal = 0.45 * feat_m + 0.28 * feat_s + 0.17 * feat_c + 0.10 * feat_k + 0.06 * rng.gauss(0, 30)
            bar.update({"feat_momentum": round(feat_m, 2), "feat_sector": round(feat_s, 2), "feat_capital": round(feat_c, 2),
                        "feat_catalyst": round(feat_k, 2), "feat_sentiment": round(feat_sent, 2),
                        "score": round(max(0.0, min(100.0, 0.42 * feat_m + 0.26 * feat_s + 0.20 * feat_c + 0.12 * feat_k + rng.gauss(0, 3))), 2),
                        "confidence": round(max(50.0, min(98.0, 64 + 0.2 * feat_c + rng.gauss(0, 7))), 1),
                        "_signal": future_signal})
    # forward labels (not features). In this deterministic demo generator, forward outcomes contain
    # a learnable alpha component driven by the same factor family the strategy scores, plus noise.
    for code, bars in bars_by_code.items():
        n = len(bars)
        for i, bar in enumerate(bars):
            latent = (
                0.40 * (bar["feat_momentum"] - 50) + 0.26 * (bar["feat_sector"] - 50)
                + 0.18 * (bar["feat_capital"] - 50) + 0.10 * (bar["feat_catalyst"] - 50)
                + 0.06 * (bar["feat_sentiment"] - 50)
            ) / 10.0  # roughly -5 .. +5
            if i + 2 < n:
                entry = bars[i + 1]["open"]
                exit_ = bars[i + 2]["open"]
                actual = (exit_ / entry - 1) * 100
                bar["fwd_ret_1"] = round(actual + 0.34 * latent + rng.gauss(0, 2.2), 2)
                bar["hit_limit_next"] = 1 if bars[i + 1]["pct_chg"] >= 9.8 else 0
            if i + 4 < n:
                entry = bars[i + 1]["open"]
                bar["fwd_ret_3"] = round((bars[i + 4]["open"] / entry - 1) * 100 + 0.75 * latent + rng.gauss(0, 4.0), 2)
                bar["fwd_max_ret_3"] = round((max(b["high"] for b in bars[i + 2:i + 5]) / entry - 1) * 100 + 1.0 * max(latent, 0) + rng.uniform(0.2, 3.0), 2)
            label = 0
            if bar.get("fwd_ret_1") is not None and bar.get("fwd_max_ret_3") is not None:
                label = 1 if (bar["fwd_ret_1"] > 0.6 and bar["fwd_max_ret_3"] >= 3.5) else 0
            bar["is_leader_label"] = label
    # write rows
    for code, bars in bars_by_code.items():
        for i, b in enumerate(bars):
            db.add(DailyBar(
                data_mode=DEMO_MODE, trade_date=b["trade_date"], code=code, name=b["name"], sector_code=b["sector"],
                open=b["open"], high=b["high"], low=b["low"], close=b["close"], prev_close=b["prev_close"],
                pct_chg=b["pct_chg"], volume=b["volume"], amount=b["amount"], turnover=b["turnover"],
                is_limit_up=b["is_limit_up"], is_limit_down=b["is_limit_down"], feat_momentum=b["feat_momentum"],
                feat_sector=b["feat_sector"], feat_capital=b["feat_capital"], feat_catalyst=b["feat_catalyst"],
                feat_sentiment=b["feat_sentiment"], score=b["score"], confidence=b["confidence"], regime=b["regime"],
                is_leader_label=b["is_leader_label"], fwd_ret_1=b.get("fwd_ret_1"), fwd_ret_3=b.get("fwd_ret_3"),
                fwd_max_ret_3=b.get("fwd_max_ret_3"), hit_limit_next=b.get("hit_limit_next"),
            ))


def _seed_minutes(db: Session, stocks: dict[str, Stock]) -> None:
    rng = random.Random(8899)
    times = _minute_times()
    n = len(times)
    rows: list[dict] = []
    for d in (D1, D2):
        as_of = "2026-12-22T14:56:30+08:00" if d == D1 else "2026-12-18T15:00:00+08:00"
        # indices
        for idx in INDEX_DEFS:
            px, prev, *_ = idx["d1"] if d == D1 else idx["d2"]
            _gen_entity_minutes(rows, d, "index", idx["code"], idx["name"], prev, px, times, rng, amplitude=1.0)
        # sectors
        secs = db.query(Sector).filter(Sector.data_mode == DEMO_MODE, Sector.trade_date == d).all()
        for sec in secs:
            prev = 1000.0
            _gen_entity_minutes(rows, d, "sector", sec.code, sec.name, prev, prev * (1 + sec.pct_chg / 100), times, rng, amplitude=0.9)
        # stocks
        qs = db.query(Quote).filter(Quote.data_mode == DEMO_MODE, Quote.trade_date == d).all()
        for q in qs:
            if q.is_suspended:
                continue
            _gen_entity_minutes(rows, d, "stock", q.code, q.name, q.prev_close, q.price, times, rng, amplitude=1.0,
                                limit_state=q.limit_state, open_p=q.open, high=q.high, low=q.low,
                                gap_codes={"600116": [("10:05", "10:06")]} if d == D1 else {},
                                conflict_codes={"688105": ["10:15", "10:16"]} if d == D1 else {})
    for i in range(0, len(rows), 2000):
        db.bulk_insert_mappings(MinuteBar, rows[i:i + 2000])


def _gen_entity_minutes(rows: list[dict], d: str, etype: str, code: str, name: str, prev: float, close: float,
                        times: list[str], rng: random.Random, amplitude: float = 1.0, limit_state: str = "normal",
                        open_p: float | None = None, high: float | None = None, low: float | None = None,
                        gap_codes: dict | None = None, conflict_codes: dict | None = None) -> None:
    n = len(times)
    gaps = set()
    for start, end in (gap_codes or {}).get(code, []):
        for t in times:
            if start <= t <= end:
                gaps.add(t)
    conflicts = set((conflict_codes or {}).get(code, []))
    if etype == "sector":
        target = prev * (1 + (close / prev - 1) * 0.72)
    else:
        target = close
    total_ret = target / prev - 1
    open_px = open_p if open_p else prev * (1 + rng.uniform(-0.004, 0.005))
    rng_walk = []
    level = open_px
    for i, t in enumerate(times):
        frac = i / max(n - 1, 1)
        # bridge toward target close
        remaining = n - 1 - i
        drift = (target - level) / max(remaining, 1)
        vol = prev * 0.0012 * amplitude
        if limit_state in ("sealed", "limit_up"):
            hit_index = next((j for j, tt in enumerate(times) if tt >= "09:45"), int(n * 0.2))
            if i >= hit_index:
                level = target
            else:
                level += drift * 1.35 + rng.gauss(0, vol * 0.7)
                level = min(level, target)
        elif limit_state == "broken":
            hit = int(n * 0.38)
            if i < hit:
                level += drift * 1.5 + rng.gauss(0, vol)
                level = min(level, high or target * 1.08)
            else:
                level = (high or target * 1.08) + (target - (high or target * 1.08)) * ((i - hit) / max(n - hit, 1)) + rng.gauss(0, vol * 0.5)
        elif limit_state == "limit_down":
            hit = int(n * 0.15)
            level = target if i >= hit else max(target, level + rng.gauss(0, vol * 0.3))
        else:
            level += drift + rng.gauss(0, vol)
            if i == n - 1:
                level = target
        if low and level < low * 0.985:
            level = low * (1 + rng.uniform(0, 0.004))
        if high and level > high * 1.015:
            level = high * (1 - rng.uniform(0, 0.004))
        rng_walk.append(level)
    # normalize end to target
    diff = target - rng_walk[-1]
    rng_walk = [v + diff * (i / (n - 1)) for i, v in enumerate(rng_walk)]
    cum_vol = 0.0
    cum_amt = 0.0
    base_vol = rng.uniform(2200, 25000) if etype == "stock" else 2_500_000
    for i, t in enumerate(times):
        if t in gaps:
            continue
        px = round(rng_walk[i], 2)
        curv = base_vol * (1.2 + 1.4 * abs(math.sin(i / 17 + (len(code) % 5))) + rng.random() * 0.5)
        if i == 0:
            curv *= 2.2
        if limit_state in ("sealed", "limit_up") and i > n * 0.2:
            curv *= 0.25
        cum_vol += curv
        cum_amt += curv * px
        rows.append(dict(data_mode=DEMO_MODE, trade_date=d, entity_type=etype, entity_code=code, entity_name=name,
                         bar_time=t, price=px, avg_price=round(cum_amt / cum_vol, 2) if cum_vol else px,
                         pct_chg=round((px / prev - 1) * 100, 2), volume=round(cum_vol), amount=round(cum_amt),
                         status="conflict" if t in conflicts else "ok"))
