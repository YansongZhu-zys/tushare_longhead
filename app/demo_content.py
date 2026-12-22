from __future__ import annotations

import random

from sqlalchemy.orm import Session

from .demo_market import D1, D2, DEMO_MODE, SECTOR_DEFS, STOCK_DEFS, _r2
from .models import AnomalyEvent, AnomalyRule, CausalChain, LhbRecord, LhbSeat, News

STOCK_NAMES = {s["code"]: s["name"] for s in STOCK_DEFS}
SECTOR_NAMES = {c: n for c, n, *_ in SECTOR_DEFS}


def _news(nid, date, time, title, summary, source, sources, status, importance, category, entities, sentiment="中性",
          cluster=None, reprints=0, content=None, facts=None, conflicts=None, ai=True):
    published = f"{date}T{time}:00+08:00"
    indep = len({s for s in sources if s not in ("转载",)}) if sources else 1
    if cluster and reprints:
        indep = max(1, len(sources) - reprints)
    return dict(
        id=nid, data_mode=DEMO_MODE, trade_date=date, published_at=published, title=title,
        summary=summary, content=content or summary, source=source, sources=sources or [source],
        source_count=len(sources or [source]), independent_sources=indep, status=status, importance=importance,
        category=category, entities=entities, cluster_id=cluster or f"C-{nid}", is_reprint=False,
        reprint_count=reprints, sentiment=sentiment, url=f"https://demo.local/news/{nid}",
        ai_summary=(f"【AI 摘要·演示】{summary}" if ai else ""), ai_model="mock-finance-1" if ai else "",
        prompt_version="v1.0" if ai else "", facts=facts or [], conflicts=conflicts or [],
    )


def news_defs() -> list[dict]:
    e = lambda *pairs: [{"type": t, "id": i, "name": n} for t, i, n in pairs]
    return [
        _news("N001", D1, "08:32", "工信部发布算力基础设施高质量发展行动方案，提升先进算力芯片供给能力",
              "行动方案提出到 2027 年算力规模与能效显著提升，重点支持先进封装、高带宽存储与国产算力芯片产业化。",
              "新华社", ["新华社", "证券时报", "东方财富", "同花顺"], "confirmed", 5, "政策",
              e(("sector", "BK1001", "半导体"), ("sector", "BK1003", "人工智能"), ("stock", "688101", "芯海微电"), ("stock", "600116", "星河科技"), ("theme", "算力", "算力基础设施")),
              "利好", cluster="C001", reprints=2,
              facts=["到 2027 年算力规模与能效显著提升", "重点支持先进封装、高带宽存储与国产算力芯片"],
              content="工业和信息化部等五部门联合印发《算力基础设施高质量发展行动方案》。方案提出，到 2027 年，全国算力基础设施在规模、能效与互联能力方面显著提升；加强先进封装、高带宽存储、高速互连等关键技术攻关，提升国产算力芯片有效供给。多地已同步启动智算中心扩容项目申报。"),
        _news("N002", D1, "08:46", "多家券商上调半导体设备与先进封装行业景气预期",
              "多家券商研报认为，算力资本开支上行叠加国产替代，先进封装与高带宽存储产业链订单能见度提升。",
              "证券时报", ["证券时报", "上海证券报"], "confirmed", 4, "行业",
              e(("sector", "BK1001", "半导体"), ("stock", "688101", "芯海微电"), ("stock", "688106", "新材科技")), "利好"),
        _news("N003", D1, "09:06", "极光机器人发布新一代人形机器人灵巧手，获头部厂商批量订单",
              "公司发布 22 自由度灵巧手，已获两家头部整机厂批量订单，预计明年一季度开始交付。",
              "公司公告", ["公司公告", "财联社", "证券时报"], "confirmed", 5, "公司",
              e(("stock", "300106", "极光机器人"), ("sector", "BK1003", "人工智能"), ("sector", "BK1005", "高端制造"), ("stock", "300107", "天工精密")), "利好",
              content="极光机器人今日发布新一代仿生灵巧手，单手指具备 22 个自由度与触觉反馈模块。公司在互动平台表示，已获得两家头部人形机器人整机厂商的批量订单，预计 2027 年一季度起分批交付。"),
        _news("N004", D1, "09:18", "低空经济试点城市名单有望扩围，多地出台配套保障方案",
              "据地方发改委披露，多地正申报低空经济试点，空域管理与地面保障设施建设有望提速。",
              "财联社", ["财联社", "第一财经"], "confirmed", 4, "政策",
              e(("sector", "BK1008", "低空经济"), ("stock", "688105", "空天信息"), ("stock", "600115", "远航装备"), ("stock", "300102", "光启智联")), "利好"),
        _news("N005", D1, "09:25", "央行开展 MLF 操作，市场流动性保持合理充裕",
              "央行开展中期借贷便利操作，中标利率维持不变，市场资金面平稳。",
              "央行官网", ["央行官网", "金融时报"], "confirmed", 3, "市场", e(("theme", "宏观", "流动性")), "中性"),
        _news("N006", D1, "09:42", "云帆新能公告：拟投建 20GWh 储能电池产线",
              "公司拟在华东基地投资建设 20GWh 储能电池系统产线，项目分两期实施。",
              "公司公告", ["公司公告"], "official_single", 4, "公司",
              e(("stock", "300101", "云帆新能"), ("sector", "BK1002", "新能源"), ("stock", "600110", "北辰材料")), "利好",
              content="云帆新能公告，公司董事会审议通过《关于投资建设 20GWh 储能电池系统产线的议案》，项目总投资预计 36 亿元，分两期建设。"),
        _news("N007", D1, "10:02", "灵犀软件发布端侧大模型一体机，面向金融行业私有化部署",
              "公司发布软硬一体端侧大模型产品，支持金融、政务等行业私有化部署。",
              "公司官网", ["公司官网", "财联社", "证券时报"], "confirmed", 4, "公司",
              e(("stock", "300103", "灵犀软件"), ("sector", "BK1003", "人工智能")), "利好"),
        _news("N008", D1, "10:12", "星河科技三季报净利润同比增长 68%，先进封装产能利用率维持高位",
              "公司先进封装业务收入占比提升，产能利用率维持高位。",
              "上海证券报", ["上海证券报", "证券时报"], "confirmed", 4, "公司",
              e(("stock", "600116", "星河科技"), ("sector", "BK1001", "半导体")), "利好"),
        _news("N009", D1, "10:20", "商务部：将扩大服务消费与文旅消费支持力度",
              "商务部表示将围绕文旅、餐饮、免税等场景出台促消费举措。",
              "商务部官网", ["商务部官网", "新华社", "第一财经"], "confirmed", 4, "政策",
              e(("sector", "BK1006", "消费复苏"), ("stock", "600111", "盛景消费"), ("stock", "600113", "蓝湾文旅")), "利好"),
        _news("N010", D1, "10:34", "启明电子获大基金二期战略投资，加码车规级功率器件",
              "启明电子公告引入大基金二期作为战略投资者，募资用于车规级功率器件扩产。",
              "证券时报", ["证券时报", "财联社"], "confirmed", 4, "公司",
              e(("stock", "600117", "启明电子"), ("sector", "BK1001", "半导体")), "利好"),
        _news("N011", D1, "10:45", "半导体板块午后放量拉升，多股涨停",
              "半导体板块成交额居两市首位，先进封装、存储接口方向领涨。",
              "东方财富", ["东方财富", "同花顺"], "confirmed", 3, "市场",
              e(("sector", "BK1001", "半导体"), ("stock", "688101", "芯海微电")), "利好"),
        _news("N012", D1, "11:04", "人工智能板块成交额创年内新高，机器人方向领涨",
              "受灵巧手订单催化，人形机器人产业链放量走强。",
              "同花顺", ["同花顺", "证券时报"], "confirmed", 3, "市场",
              e(("sector", "BK1003", "人工智能"), ("stock", "300106", "极光机器人")), "利好"),
        _news("N013", D1, "11:20", "芯海微电澄清：未签署市场传闻所称百亿订单",
              "公司在互动平台表示，市场关于百亿订单的传闻不属实，具体订单以公告为准。",
              "公司互动平台", ["公司互动平台", "财联社"], "confirmed", 4, "公司",
              e(("stock", "688101", "芯海微电")), "利空",
              facts=["公司未签署市场传闻所称百亿订单"], content="芯海微电在互动平台回复投资者称，公司未签署市场传闻所称的百亿元订单，相关经营情况请以指定信息披露媒体公告为准。"),
        _news("N014", D1, "11:36", "鼎盛资源：股东拟减持不超过 2% 股份",
              "公司持股 5% 以上股东计划未来三个月内减持不超过总股本 2% 的股份。",
              "公司公告", ["公司公告", "证券时报"], "confirmed", 4, "公司",
              e(("stock", "600119", "鼎盛资源")), "利空"),
        _news("N015", D1, "12:05", "海川物流收到交易所问询函，要求说明应收账款大幅增长原因",
              "交易所要求公司说明报告期末应收账款大幅增长的原因及合理性。",
              "交易所官网", ["交易所官网"], "official_single", 4, "公司",
              e(("stock", "600106", "海川物流")), "利空",
              content="交易所向海川物流下发问询函，要求公司结合业务模式、信用政策与主要客户情况，说明报告期末应收账款大幅增长的原因及合理性，并请年审会计师发表核查意见。"),
        _news("N016", D1, "13:12", "国企改革深化提升行动推进会召开，强调提高央企控股上市公司质量",
              "会议强调推动国有资本向重点行业和关键领域集中，提升上市公司经营质量。",
              "国资委官网", ["国资委官网", "新华社"], "confirmed", 4, "政策",
              e(("sector", "BK1007", "国企改革"), ("stock", "600101", "华岳能源"), ("stock", "600105", "金穗农业")), "利好"),
        _news("N017", D1, "13:30", "北向资金今日净流入 86 亿元，连续三个交易日净买入",
              "北向资金重点净买入电子、电力设备与非银金融行业。",
              "东方财富", ["东方财富", "第一财经"], "confirmed", 3, "市场", e(("theme", "资金", "北向资金")), "利好"),
        _news("N018", D1, "13:52", "创业板指收涨 1.92%，成长风格占优",
              "创业板指全天单边上行，半导体、机器人与储能方向领涨。",
              "证券时报", ["证券时报", "同花顺"], "confirmed", 3, "市场",
              e(("index", "399006.SZ", "创业板指")), "利好"),
        _news("N019", D1, "14:18", "新锐科技上市首日大涨，公司提示炒作风险",
              "新锐科技上市首日涨幅较大，公司提醒投资者注意二级市场交易风险。",
              "公司公告", ["公司公告", "证券时报"], "confirmed", 2, "公司",
              e(("stock", "301101", "新锐科技")), "中性"),
        _news("N020", D1, "14:36", "财联社快讯：多只高位股尾盘集合竞价出现大额卖单",
              "尾盘多只连板股出现大额卖单，市场分歧有所加大。",
              "财联社", ["财联社", "证券时报"], "confirmed", 3, "市场",
              e(("theme", "情绪", "高标分歧"), ("stock", "688101", "芯海微电")), "利空"),
        _news("N023", D1, "09:55", "传闻：某半导体龙头将获百亿订单，仅自媒体单一来源",
              "网络自媒体称某半导体龙头获百亿级订单，暂无公司公告或权威媒体证实。",
              "自媒体", ["自媒体"], "pending", 2, "公司",
              e(("stock", "688101", "芯海微电"), ("sector", "BK1001", "半导体")), "利好", ai=False),
        _news("N024", D1, "10:50", "量子智算被曝业绩预告下修，公司尚未回应",
              "有投资者在社交平台称量子智算业绩预告将下修，公司暂未回应。",
              "投资者社区", ["投资者社区"], "pending", 2, "公司",
              e(("stock", "300109", "量子智算")), "利空", ai=False),
        _news("N025", D1, "11:15", "网传“央行将大幅降准”截图，来源不明",
              "社交平台流传一张所谓央行降准截图，暂无官方来源佐证。",
              "社交平台", ["社交平台"], "pending", 1, "政策", e(("theme", "宏观", "流动性")), "利好", ai=False),
        _news("N026", D1, "12:20", "低空经济试点城市扩围名单待官方确认",
              "市场传闻新一批低空经济试点城市名单将于本周公布，尚未获官方确认。",
              "行业自媒体", ["行业自媒体"], "pending", 3, "政策",
              e(("sector", "BK1008", "低空经济"), ("stock", "688105", "空天信息")), "利好", ai=False),
        _news("N027", D1, "13:05", "传闻启明电子获大基金二期 20 亿元增资，公司未予确认",
              "市场传闻启明电子将获大基金二期 20 亿元增资，公司公告未提及相关事项。",
              "财经自媒体", ["财经自媒体"], "pending", 3, "公司",
              e(("stock", "600117", "启明电子"), ("sector", "BK1001", "半导体")), "利好", ai=False),
        _news("N028", D1, "10:28", "极光机器人在手订单被指达 50 亿元，公司公告仅披露“批量订单”",
              "有媒体报道极光机器人在手订单达 50 亿元，公司公告仅称获得批量订单，未披露金额。",
              "每日经济新闻", ["每日经济新闻", "公司公告"], "fact_conflict", 4, "公司",
              e(("stock", "300106", "极光机器人")), "中性", ai=False,
              conflicts=[{"source": "每日经济新闻", "claim": "在手订单 50 亿元"}, {"source": "公司公告", "claim": "仅披露批量订单，未披露金额"}]),
        _news("N031", D1, "11:52", "北辰材料产能数据媒体口径与公司公告不一致",
              "媒体报道北辰材料新产线产能为 12 万吨，公司公告披露为 8 万吨，关键数据存在冲突。",
              "第一财经", ["第一财经", "公司公告"], "fact_conflict", 4, "公司",
              e(("stock", "600110", "北辰材料"), ("sector", "BK1002", "新能源")), "中性", ai=False,
              conflicts=[{"source": "第一财经", "claim": "新产线产能 12 万吨"}, {"source": "公司公告", "claim": "新产线产能 8 万吨"}]),
        _news("N032", D1, "13:38", "启明电子获大基金二期增资 20 亿元？公司公告未予确认",
              "部分媒体报道启明电子获大基金二期 20 亿元增资，公司同日公告未包含该事项，事实存在冲突。",
              "界面新闻", ["界面新闻", "公司公告"], "fact_conflict", 3, "公司",
              e(("stock", "600117", "启明电子")), "中性", ai=False,
              conflicts=[{"source": "界面新闻", "claim": "获大基金二期 20 亿元增资"}, {"source": "公司公告", "claim": "公告未提及增资事项"}]),
        _news("N033", D1, "14:02", "某媒体误报“某上市公司被立案调查”，随后撤稿",
              "相关媒体已撤稿并发布更正说明，公司称经营正常。",
              "财联社", ["财联社"], "retracted", 2, "公司", e(("theme", "风险", "不实信息")), "中性", ai=False),
        _news("N034", D1, "14:22", "“交易所将调整印花税”截图被证实为不实信息，原帖已删除",
              "经核查，相关截图系伪造，交易所未发布相关调整通知。",
              "上海证券报", ["上海证券报"], "retracted", 2, "政策", e(("theme", "政策", "印花税")), "中性", ai=False),
        _news("N029", D2, "14:36", "高标股尾盘分歧，炸板率明显上升",
              "退潮日高位连板股集体开板，市场炸板率升至 38%，短线情绪转弱。",
              "证券时报", ["证券时报", "财联社"], "confirmed", 4, "市场",
              e(("theme", "情绪", "退潮"), ("sector", "BK1001", "半导体")), "利空"),
        _news("N030", D2, "15:12", "昨日涨停股今日平均下跌 3.6%，晋级率降至 22%",
              "昨日涨停个股今日多数走弱，连板晋级率明显回落，市场进入退潮阶段。",
              "同花顺", ["同花顺", "东方财富"], "confirmed", 3, "市场", e(("theme", "情绪", "退潮")), "利空"),
    ]


def seed_news(db: Session) -> None:
    for row in news_defs():
        db.add(News(**row))


def _evidence(nid: str, supports: str, n: dict) -> dict:
    return {"news_id": nid, "title": n["title"], "source": n["source"], "sources": n["sources"],
            "independent_sources": n["independent_sources"], "published_at": n["published_at"],
            "status": n["status"], "supports": supports}


def chain_defs() -> list[dict]:
    news = {n["id"]: n for n in news_defs()}

    def mk(cid, title, summary, status, direction, confidence, strength, horizon, news_ids, nodes, edges,
           evidence, counter, invalidation, missing, cluster, created_by, reviewed_by="", review_reason="",
           valid_until="2026-12-25T15:00:00+08:00", model="mock-finance-1"):
        return dict(id=cid, data_mode=DEMO_MODE, trade_date=D1, title=title, summary=summary, event_cluster_id=cluster,
                    news_ids=news_ids, status=status, direction=direction, confidence=confidence, strength=strength,
                    horizon=horizon, nodes=nodes, edges=edges, evidence=evidence, counter_evidence=counter,
                    invalidation=invalidation, missing_evidence=missing, created_by=created_by, reviewed_by=reviewed_by,
                    review_reason=review_reason, reviewed_at="2026-12-22T09:10:00+08:00" if reviewed_by else "",
                    model=model, prompt_version="v1.0" if created_by == "AI" else "",
                    valid_until=valid_until, created_at="2026-12-22T08:40:00+08:00", updated_at="2026-12-22T09:10:00+08:00")

    return [
        mk("CC001", "算力政策加码 → 先进封装与国产算力芯片需求提升 → 半导体",
           "五部门算力行动方案明确支持先进封装、高带宽存储与国产算力芯片，叠加券商上调景气预期，半导体先进封装方向形成“政策+景气”双确认强链。",
           "manual_confirmed", "利好", 86, 84, "3-10 个交易日", ["N001", "N002", "N008", "N011"],
           [{"id": "e1", "type": "event", "label": "算力基础设施行动方案发布", "entity_id": "N001"},
            {"id": "v1", "type": "variable", "label": "先进封装 / HBM 需求提升"},
            {"id": "s1", "type": "sector", "label": "半导体", "entity_id": "BK1001"},
            {"id": "k1", "type": "stock", "label": "芯海微电", "entity_id": "688101"},
            {"id": "k2", "type": "stock", "label": "星河科技", "entity_id": "600116"},
            {"id": "k3", "type": "stock", "label": "启明电子", "entity_id": "600117"}],
           [{"source": "e1", "target": "v1", "relation": "政策推动", "direction": "利好", "lag": "0-2 周", "strength": 86, "confidence": 84, "evidence_ids": ["N001", "N002"]},
            {"source": "v1", "target": "s1", "relation": "需求传导", "direction": "利好", "lag": "1-4 周", "strength": 82, "confidence": 80, "evidence_ids": ["N001", "N002", "N011"]},
            {"source": "s1", "target": "k1", "relation": "核心受益", "direction": "利好", "lag": "即时-3 日", "strength": 88, "confidence": 85, "evidence_ids": ["N001", "N008"]},
            {"source": "s1", "target": "k2", "relation": "产能受益", "direction": "利好", "lag": "即时-5 日", "strength": 80, "confidence": 80, "evidence_ids": ["N008"]},
            {"source": "s1", "target": "k3", "relation": "主题联动", "direction": "利好", "lag": "1-3 日", "strength": 68, "confidence": 70, "evidence_ids": ["N010"]}],
           [_evidence("N001", "政策原文：支持先进封装、高带宽存储与国产算力芯片", news["N001"]),
            _evidence("N002", "独立券商研报：上调先进封装景气预期", news["N002"]),
            _evidence("N008", "公司三季报验证先进封装产能利用率高位", news["N008"]),
            _evidence("N011", "市场确认：半导体板块放量，多股涨停", news["N011"])],
           [{"text": "芯海微电澄清市场传闻的百亿订单不属实，短期情绪可能降温", "news_id": "N013", "impact": "减弱"}],
           ["半导体板块涨停家数由 ≥3 降至 0", "芯海微电跌破分时均价且 30 分钟未收回", "政策落地细则明确低于市场预期"],
           ["启明电子增资传闻存在事实冲突，未计入强证据"], "C001", "AI", "research", "证据链完整，人工复核确认政策与景气共振"),
        mk("CC002", "人形机器人灵巧手批量订单 → 核心零部件放量 → 人工智能 / 高端制造",
           "极光机器人发布 22 自由度灵巧手并获头部整机厂批量订单，带动减速器、丝杠等核心零部件预期，产业链形成“产品+订单+市场”三重验证。",
           "system_confirmed", "利好", 82, 80, "2-5 个交易日", ["N003", "N012"],
           [{"id": "e2", "type": "event", "label": "灵巧手发布并获批量订单", "entity_id": "N003"},
            {"id": "v2", "type": "variable", "label": "核心零部件单机价值量提升"},
            {"id": "s2", "type": "sector", "label": "人工智能", "entity_id": "BK1003"},
            {"id": "k4", "type": "stock", "label": "极光机器人", "entity_id": "300106"},
            {"id": "k5", "type": "stock", "label": "天工精密", "entity_id": "300107"}],
           [{"source": "e2", "target": "v2", "relation": "订单拉动", "direction": "利好", "lag": "0-1 周", "strength": 84, "confidence": 82, "evidence_ids": ["N003"]},
            {"source": "v2", "target": "s2", "relation": "产业链传导", "direction": "利好", "lag": "1-2 周", "strength": 78, "confidence": 80, "evidence_ids": ["N003", "N012"]},
            {"source": "s2", "target": "k4", "relation": "整机龙头", "direction": "利好", "lag": "即时", "strength": 88, "confidence": 84, "evidence_ids": ["N003", "N012"]},
            {"source": "s2", "target": "k5", "relation": "核心零部件", "direction": "利好", "lag": "1-3 日", "strength": 72, "confidence": 74, "evidence_ids": ["N003"]}],
           [_evidence("N003", "公司发布灵巧手并获批量订单", news["N003"]),
            _evidence("N012", "市场确认：机器人方向放量领涨，板块成交额新高", news["N012"])],
           [{"text": "媒体称在手订单 50 亿元，但公司公告未披露金额，订单规模存在事实冲突", "news_id": "N028", "impact": "减弱"}],
           ["极光机器人开板且板块涨停家数由 ≥4 降至 ≤1", "灵巧手订单交付延期或遭客户取消", "板块成交额较前一日萎缩 30% 以上"],
           [], "C002", "system", "", "", valid_until="2026-12-24T15:00:00+08:00"),
        mk("CC003", "低空经济试点城市扩围（待确认） → 空域保障与通航运营 → 低空经济",
           "试点扩围传闻仅有单一行业自媒体来源，虽与当日板块行情方向一致，但未达到独立双源确认门槛，列为待确认弱链。",
           "pending", "利好", 48, 56, "1-3 个交易日", ["N004", "N026"],
           [{"id": "e3", "type": "event", "label": "试点城市扩围传闻", "entity_id": "N026"},
            {"id": "s3", "type": "sector", "label": "低空经济", "entity_id": "BK1008"},
            {"id": "k6", "type": "stock", "label": "空天信息", "entity_id": "688105"},
            {"id": "k7", "type": "stock", "label": "光启智联", "entity_id": "300102"}],
           [{"source": "e3", "target": "s3", "relation": "政策预期", "direction": "利好", "lag": "1-4 周", "strength": 58, "confidence": 46, "evidence_ids": ["N026"]},
            {"source": "s3", "target": "k6", "relation": "主题受益", "direction": "利好", "lag": "1-3 日", "strength": 62, "confidence": 50, "evidence_ids": ["N004"]}],
           [_evidence("N004", "地方申报与配套方案", news["N004"]), _evidence("N026", "试点名单传闻（单一来源，待确认）", news["N026"])],
           [{"text": "正式名单尚未发布，传闻可能落空", "news_id": "N026", "impact": "减弱"}],
           ["官方未发布试点扩围名单或名单低于预期", "光启智联冲高回落且板块涨停数归零"],
           ["缺少官方原文或第二个独立直接证据，不能进入策略催化加分"], "C003", "AI"),
        mk("CC004", "储能电池扩产 → 设备与材料需求 → 新能源",
           "云帆新能公告 20GWh 储能产线投资，属于官方单源事实；向材料端传导仍为 AI 推断，缺少第二独立证据。",
           "ai_inference", "利好", 57, 58, "2-5 个交易日", ["N006"],
           [{"id": "e4", "type": "event", "label": "20GWh 储能产线投资", "entity_id": "N006"},
            {"id": "v4", "type": "variable", "label": "锂电材料需求增量"},
            {"id": "s4", "type": "sector", "label": "新能源", "entity_id": "BK1002"},
            {"id": "k8", "type": "stock", "label": "云帆新能", "entity_id": "300101"},
            {"id": "k9", "type": "stock", "label": "北辰材料", "entity_id": "600110"}],
           [{"source": "e4", "target": "s4", "relation": "产能扩张", "direction": "利好", "lag": "0-2 周", "strength": 64, "confidence": 58, "evidence_ids": ["N006"]},
            {"source": "s4", "target": "k8", "relation": "直接受益", "direction": "利好", "lag": "即时", "strength": 70, "confidence": 62, "evidence_ids": ["N006"]}],
           [_evidence("N006", "公司公告拟投建 20GWh 储能产线", news["N006"])],
           [{"text": "北辰材料产能数据媒体与公告冲突，材料端受益逻辑不能确认", "news_id": "N031", "impact": "减弱"}],
           ["公司公告项目进度延期", "北辰材料事实冲突未解决"], ["缺少第二独立来源验证扩产对材料端的实际拉动"], "C004", "AI"),
        mk("CC005", "启明电子获大基金二期增资（已否决） → 半导体",
           "传闻称启明电子获大基金二期 20 亿元增资，但与公司公告披露内容冲突，经人工复核后否决该传导链。",
           "rejected", "利好", 28, 40, "已失效", ["N027", "N032", "N010"],
           [{"id": "e5", "type": "event", "label": "大基金增资传闻", "entity_id": "N027"},
            {"id": "s5", "type": "sector", "label": "半导体", "entity_id": "BK1001"},
            {"id": "k10", "type": "stock", "label": "启明电子", "entity_id": "600117"}],
           [{"source": "e5", "target": "k10", "relation": "资本运作", "direction": "利好", "lag": "即时", "strength": 45, "confidence": 28, "evidence_ids": ["N027"]}],
           [_evidence("N027", "增资传闻（单一自媒体）", news["N027"]), _evidence("N032", "事实冲突：公司公告未确认", news["N032"])],
           [{"text": "公司公告未提及增资事项，媒体口径与公告冲突", "news_id": "N032", "impact": "否决"}],
           ["事实冲突未解决即永久不进入策略加分"], ["缺少公司公告或交易所文件直接证据"], "C005", "AI", "research", "传闻与公司公告冲突，且无官方来源，人工否决"),
        mk("CC006", "国企改革深化提升行动 → 国企改革主题（已过期）",
           "国企改革推进会催化国企改革主题，但该链条有效期已届满，自动转为已失效，不再进入评分。",
           "expired", "利好", 62, 60, "已过期", ["N016"],
           [{"id": "e6", "type": "event", "label": "国企改革推进会", "entity_id": "N016"},
            {"id": "s6", "type": "sector", "label": "国企改革", "entity_id": "BK1007"},
            {"id": "k11", "type": "stock", "label": "华岳能源", "entity_id": "600101"}],
           [{"source": "e6", "target": "s6", "relation": "政策催化", "direction": "利好", "lag": "1-2 周", "strength": 64, "confidence": 62, "evidence_ids": ["N016"]}],
           [_evidence("N016", "国资委推进会强调提升央企控股上市公司质量", news["N016"])],
           [{"text": "主题持续性弱，板块内部分化", "news_id": "N016", "impact": "减弱"}],
           ["有效期届满自动失效"], [], "C006", "rule", "", "", valid_until="2026-12-20T15:00:00+08:00"),
        mk("CC007", "北辰材料产能扩张 → 新能源材料（依据冲突，不可确认）",
           "媒体与公司公告对北辰材料新产线产能口径不一致（12 万吨 vs 8 万吨），关键事实冲突未解决，禁止确认与计分。",
           "pending", "利好", 35, 46, "待核实", ["N031"],
           [{"id": "e7", "type": "event", "label": "北辰材料产能数据冲突", "entity_id": "N031"},
            {"id": "s7", "type": "sector", "label": "新能源", "entity_id": "BK1002"},
            {"id": "k12", "type": "stock", "label": "北辰材料", "entity_id": "600110"}],
           [{"source": "e7", "target": "k12", "relation": "产能扩张", "direction": "利好", "lag": "待核实", "strength": 42, "confidence": 30, "evidence_ids": ["N031"]}],
           [_evidence("N031", "事实冲突：媒体 12 万吨 vs 公告 8 万吨", news["N031"])],
           [{"text": "关键事实冲突未解决", "news_id": "N031", "impact": "否决确认"}],
           ["事实冲突解决前禁止确认", "以公司公告为准后重算"], ["关键数字无法从原文一致核实"], "C007", "AI"),
    ]


def seed_chains(db: Session) -> None:
    for row in chain_defs():
        db.add(CausalChain(**row))


def seed_lhb(db: Session) -> None:
    rng = random.Random(7788)
    seat_pool = [
        "机构专用", "深股通专用", "沪股通专用", "华鑫证券上海分公司", "国泰君安证券南京太平南路证券营业部",
        "东方财富证券拉萨东环路第二证券营业部", "中信证券上海溧阳路证券营业部", "招商证券深圳蛇口工业七路证券营业部",
        "银河证券北京中关村大街证券营业部", "中信建投证券北京东直门南大街证券营业部", "国盛证券宁波桑田路证券营业部",
        "申万宏源证券上海闵行区东川路证券营业部",
    ]
    recs = [
        ("688101", "日涨幅达到 15% 的前 5 只证券", 8.62, 5.20, 2.86, 1.60, "final", "verified", ""),
        ("300106", "日换手率达到 30% 的前 5 只证券", 7.15, 5.00, 2.10, 1.68, "provisional", "verified", "发布中临时版，待交易所最终披露"),
        ("600116", "连续三个交易日内，涨幅偏离值累计达到 20% 的证券", 7.05, 5.00, 2.36, 1.68, "final", "verified", "最终版已修订：买入总额由 6.92 亿元修订为 7.05 亿元"),
        ("300103", "日涨幅达到 15% 的前 5 只证券", 5.86, 4.88, 1.76, 1.52, "final", "verified", ""),
        ("600117", "日涨幅偏离值达到 7% 的前 5 只证券", 4.23, 3.47, 1.28, 1.10, "final", "verified", ""),
        ("688105", "日涨幅达到 15% 的前 5 只证券", 3.62, 3.08, 1.12, 1.01, "final", "verified", ""),
        ("600108", "日涨幅偏离值达到 7% 的前 5 只证券", 3.10, 2.22, 0.98, 0.82, "final", "verified", ""),
        ("600119", "日振幅值达到 15% 的前 5 只证券", 3.52, 3.84, 0.92, 1.00, "final", "verified", ""),
        ("300109", "日换手率达到 30% 的前 5 只证券", 4.10, 4.51, 1.08, 1.20, "final", "verified", ""),
        ("600106", "连续三个交易日内，跌幅偏离值累计达到 12% 的证券", 2.90, 4.20, 0.80, 0.98, "final", "conflict", "主辅源净买入金额超出容差，不进入最终评分"),
    ]
    for idx, (code, reason, buy_yi, sell_yi, inst_buy_yi, inst_sell_yi, version, status, notes) in enumerate(recs):
        name = STOCK_NAMES[code]
        reason_code = "R" + str(["PCT15", "TURN30", "3D20", "PCT15", "PCT7", "PCT15", "PCT7", "AMP15", "TURN30", "3D12"].index(["PCT15", "TURN30", "3D20", "PCT15", "PCT7", "PCT15", "PCT7", "AMP15", "TURN30", "3D12"][idx]) + 1)
        buy = round(buy_yi * 1e8, 2)
        sell = round(sell_yi * 1e8, 2)
        net = round(buy - sell, 2)
        inst_buy = round(inst_buy_yi * 1e8, 2)
        inst_sell = round(inst_sell_yi * 1e8, 2)
        inst_net = round(inst_buy - inst_sell, 2)
        rid = f"{DEMO_MODE}:{D1}:{code}:{reason_code}"
        as_of = "2026-12-22T19:30:00+08:00"
        source_a = {"source": "tushare_mcp", "label": "Tushare MCP top_list（演示）", "buy": buy, "sell": sell, "net": net,
                    "inst_net": inst_net, "time": "2026-12-22T19:12:00+08:00"}
        source_b = {"source": "eastmoney", "label": "东方财富龙虎榜（演示）", "buy": round(buy * 0.999, 2), "sell": round(sell * 1.001, 2),
                    "net": round(net * 0.997, 2), "inst_net": round(inst_net * 0.995, 2), "time": "2026-12-22T19:15:00+08:00"}
        revision = {}
        if code == "600116":
            revision = {"from_version": "provisional", "to_version": "final", "changes": [
                {"field": "buy_amount", "before": 6.92e8, "after": buy, "delta": round(buy - 6.92e8, 2)},
                {"field": "net_amount", "before": 1.92e8, "after": net, "delta": round(net - 1.92e8, 2)},
            ], "note": "交易所最终披露修订，旧版本保留"}
        if status == "conflict":
            source_b.update({"buy": round(buy * 1.06, 2), "sell": round(sell * 1.02, 2), "net": -0.72e8, "buy_diff": "绝对差 1740 万元，相对差 6.0%，超过 1% 容差"})
        # override quote-based close/pct from D1 quote
        rec = LhbRecord(
            id=rid, data_mode=DEMO_MODE, trade_date=D1, code=code, name=name, close=0, pct_chg=0, turnover=0, amount=buy + sell + 5e8,
            reason=reason, reason_code=reason_code, buy_amount=buy, sell_amount=sell, net_amount=net, inst_buy=inst_buy,
            inst_sell=inst_sell, inst_net=inst_net, seat_count=10, version=version, status=status, source_a=source_a,
            source_b=source_b, notes=notes, revision=revision, as_of=as_of,
        )
        db.add(rec)
        # seats: 5 buy + 5 sell
        buy_weights = [0.30, 0.24, 0.19, 0.15, 0.12]
        sell_weights = [0.29, 0.23, 0.20, 0.16, 0.12]
        buy_names = ["机构专用", "深股通专用" if code.startswith("3") else "沪股通专用", "华鑫证券上海分公司",
                     "国泰君安证券南京太平南路证券营业部", "东方财富证券拉萨东环路第二证券营业部"]
        sell_names = ["机构专用", "中信证券上海溧阳路证券营业部", "招商证券深圳蛇口工业七路证券营业部",
                      "银河证券北京中关村大街证券营业部", "东方财富证券拉萨东环路第二证券营业部"]
        if idx == 0:
            buy_names[0] = "机构专用"
        for j, (sname, w) in enumerate(zip(buy_names, buy_weights)):
            amt = round(inst_buy if j == 0 and inst_buy > 0 else (buy - inst_buy) * [0.40, 0.26, 0.19, 0.15][min(max(j - 1, 0), 3)], 2)
            if idx == 0:
                amt = round(buy * w, 2)
            db.add(LhbSeat(record_id=rid, side="buy", rank=j + 1, seat_name=sname, normalized_name=sname, buy=amt, sell=0, net=amt, is_institution="机构专用" in sname or "股通" in sname))
        for j, (sname, w) in enumerate(zip(sell_names, sell_weights)):
            amt = round(inst_sell if j == 0 and inst_sell > 0 else (sell - inst_sell) * [0.40, 0.27, 0.19, 0.14][min(max(j - 1, 0), 3)], 2)
            db.add(LhbSeat(record_id=rid, side="sell", rank=j + 1, seat_name=sname, normalized_name=sname, buy=0, sell=amt, net=-amt, is_institution="机构专用" in sname or "股通" in sname))


def rule_defs() -> list[dict]:
    defs = [
        ("R01", "快速拉升", "价格异动", "stock", "3 分钟涨幅达到阈值", 3.0, "%", "3m", 300, "中", "P2", "连续竞价", "重点池", "涨幅 ≥ 阈值且成交额同步放大，双源已验证。", {"amount_min_yi": 0.5, "min_samples": 3}),
        ("R02", "快速下跌", "价格异动", "stock", "3 分钟跌幅达到阈值", -3.0, "%", "3m", 300, "中", "P2", "连续竞价", "重点池", "跌幅 ≤ 阈值且双源已验证。", {"amount_min_yi": 0.5}),
        ("R03", "封住涨停", "涨跌停", "stock", "最新价封住涨停且买一仍有封单", 0.0, "状态", "1m", 600, "高", "P1", "连续竞价、收盘集合竞价", "涨停池", "结合官方涨停价与封单额判定，盘中为暂定。", {"require_seal": True}),
        ("R04", "涨停开板/炸板", "涨跌停", "stock", "曾封涨停后打开，开板次数增加", 1.0, "次", "1m", 120, "高", "P0", "连续竞价、收盘集合竞价", "涨停池", "封板状态由 sealed 转为 broken。", {"hysteresis": 0.5}),
        ("R05", "跌停/打开跌停", "涨跌停", "stock", "触及或封住跌停 / 跌停打开", 0.0, "状态", "1m", 180, "高", "P1", "连续竞价", "全市场", "与涨跌停价口径联动。", {}),
        ("R06", "成交量突增", "量能异动", "stock", "5 分钟成交额 ≥ 过去 5 个交易日同时段均值的 N 倍", 3.0, "倍", "5m", 300, "中", "P2", "连续竞价", "重点池", "与历史同时段均值比较，排除新股与停牌。", {"lookback_days": 5}),
        ("R07", "换手/量比突破", "量能异动", "stock", "换手率或量比突破阈值", 15.0, "%", "当日", 600, "低", "P3", "连续竞价", "重点池", "换手率 ≥ 阈值或量比 ≥ 3。", {"volume_ratio_gte": 3.0}),
        ("R08", "板块共振", "板块联动", "sector", "板块内 ≥3 只个股 3 分钟同步走强且板块指数上行", 3.0, "只", "3m", 600, "中", "P2", "连续竞价", "活跃板块", "多股同时触发时聚合为板块级事件，抑制重复个股提醒。", {"code": "sector_resonance", "min_stocks": 3}),
        ("R09", "龙头联动", "板块联动", "stock", "核心/观察个股异动后，同板块跟风或背离", 2.0, "%", "5m", 600, "中", "P2", "连续竞价", "策略池", "龙头异动时检查同板块跟随或背离。", {"code": "leader_linkage"}),
        ("R10", "事件联动", "信息催化", "stock", "已确认新闻发布后，相关个股在时间窗内量价异动", 3.0, "%", "15m", 900, "高", "P1", "连续竞价", "事件关联池", "必须关联已确认事件簇，且行情同步双源验证。", {"code": "event_linkage", "require_confirmed_news": True}),
    ]
    out = []
    for rule_id, name, cat, etype, desc, threshold, unit, window, cooldown, severity, prio, session, scope, detail, params in defs:
        out.append(dict(
            id=f"{rule_id}:1.0.0", rule_id=rule_id, version="1.0.0", name=name, entity_type=etype, type_label=name,
            category=cat, scope=scope, enabled=True, active=True, severity=severity, threshold=threshold,
            threshold_unit=unit, window=window, cooldown_s=cooldown, session=session, source_type="系统计算",
            description=detail, params=params,
            preview={"trading_days": 20, "trigger_count": 8 + (hash(rule_id) % 17), "top_window": "10:00-10:30",
                     "sample_note": "基于近 20 个演示交易日回放估算，仅作影响预览"},
            history=[{"version": "1.0.0", "date": "2026-12-01", "by": "admin", "note": "初始规则版本"}],
            updated_by="admin", updated_at="2026-12-01T09:00:00+08:00",
        ))
    return out


def seed_rules(db: Session) -> None:
    for row in rule_defs():
        db.add(AnomalyRule(**row))


def seed_anomalies(db: Session) -> None:
    quotes = {s["code"]: s for s in STOCK_DEFS}

    def mk(eid, rule_id, time, code, etype, type_label, direction, value, threshold, window, severity, status="verified",
           state="active", desc="", related_news="", strategy_tag="核心关注", a_price=None, b_price=None, retract="",
           handle="pending", merged=1, source_type="系统计算"):
        name = STOCK_NAMES.get(code, SECTOR_NAMES.get(code, code))
        is_sector = etype == "sector"
        ev = {
            "rule_id": rule_id, "rule_version": "1.0.0", "calc_process": f"{window} 窗口内 {type_label}：触发值 {value}，阈值 {threshold}",
            "source_a": {"label": "Tushare MCP（演示）", "value": a_price if a_price is not None else value, "time": f"2026-12-22T{time}:28+08:00"},
            "source_b": ({"label": "腾讯行情（演示）", "value": b_price if b_price is not None else value, "time": f"2026-12-22T{time}:26+08:00"} if status != "single_source" else None),
            "snapshot_window": [f"2026-12-22T{time}:00+08:00", f"2026-12-22T{time}:30+08:00"],
        }
        db.add(AnomalyEvent(
            id=eid, data_mode=DEMO_MODE, rule_id=rule_id, rule_version="1.0.0", trade_date=D1,
            triggered_at=f"2026-12-22T{time}:30+08:00", event_time=time, entity_type=etype, entity_id=code, code=code,
            name=name, type_label=type_label, direction=direction,
            title=f"{name} · {type_label}", description=desc or f"{name} 在 {window} 窗口内触发「{type_label}」规则。",
            value=value, threshold=threshold, window=window, severity=severity, source_type=source_type, status=status,
            state=state, related_news_id=related_news, strategy_tag=strategy_tag, handle_status=handle,
            cooldown_until=f"2026-12-22T{time}:30+08:00", merged_count=merged, evidence=ev, retract_reason=retract,
            as_of="2026-12-22T14:56:30+08:00",
        ))

    mk("AE001", "R03", "09:34", "688101", "stock", "封住涨停", "拉升", 20.00, 0.0, "1m", "高", desc="芯海微电 5 连板封板，封单 1.86 亿元，双源价格一致。", strategy_tag="核心关注", a_price=94.20, b_price=94.20)
    mk("AE002", "R01", "09:49", "300106", "stock", "快速拉升", "拉升", 4.82, 3.0, "3m", "中", desc="极光机器人 3 分钟上涨 4.82%，成交额放大至 3.2 亿元。", strategy_tag="核心关注")
    mk("AE003", "R06", "10:04", "600117", "stock", "成交量突增", "拉升", 4.36, 3.0, "5m", "中", desc="启明电子 5 分钟成交额为近 5 日同时段均值 4.36 倍。", strategy_tag="观察池")
    mk("AE004", "R03", "10:16", "600116", "stock", "封住涨停", "拉升", 10.00, 0.0, "1m", "高", desc="星河科技 3 连板，首次封板后回封，当前封单 0.92 亿元。", strategy_tag="核心关注", merged=2, handle="acked")
    mk("AE005", "R07", "10:27", "300103", "stock", "换手/量比突破", "中性", 26.4, 15.0, "当日", "低", desc="灵犀软件换手率 26.4%，量比 3.1。", strategy_tag="观察池")
    mk("AE006", "R04", "10:36", "600119", "stock", "涨停开板/炸板", "下跌", 2.0, 1.0, "1m", "高", desc="鼎盛资源盘中触及涨停后打开，开板 2 次，收盘回落至 +6.18%。", strategy_tag="风险剔除", handle="acked")
    mk("AE007", "R08", "10:48", "BK1008", "sector", "板块共振", "拉升", 4.0, 3.0, "3m", "中", desc="低空经济板块内 4 只个股 3 分钟同步走强，板块指数上行 1.8%。", strategy_tag="板块共振")
    mk("AE008", "R10", "11:03", "300101", "stock", "事件联动", "拉升", 5.12, 3.0, "15m", "高", desc="云帆新能公告 20GWh 储能产线后，15 分钟内上涨 5.12% 并封板。", related_news="N006", strategy_tag="观察池")
    mk("AE009", "R01", "13:19", "300102", "stock", "快速拉升", "拉升", 3.64, 3.0, "3m", "中", desc="光启智联午后快速拉升 3.64%，但尾盘回落。", strategy_tag="观察池")
    mk("AE010", "R02", "13:46", "600106", "stock", "快速下跌", "下跌", -4.20, -3.0, "3m", "中", status="conflict", state="retracted", desc="海川物流快速下跌，但主辅源行情存在冲突，告警已撤销。", strategy_tag="风险剔除", retract="主辅源价格冲突，按规则撤销并保留记录", handle="acked")
    mk("AE011", "R07", "14:13", "300109", "stock", "换手/量比突破", "中性", 31.5, 15.0, "当日", "低", desc="量子智算换手率 31.5%，量比 3.9，盘中炸板。", strategy_tag="风险剔除")
    mk("AE012", "R01", "14:37", "600110", "stock", "快速拉升", "拉升", 3.88, 3.0, "3m", "中", status="conflict", state="retracted", desc="北辰材料快速拉升，但主辅源价格差 0.27 元超出容差，不触发提醒并撤销。", strategy_tag="风险剔除", a_price=14.82, b_price=14.55, retract="主辅源价格超出容差，触发后撤销", handle="pending")


def seed_alerts(db: Session) -> None:
    from .models import Alert

    alerts = [
        ("AL001", "P2", "数据源冲突率接近阈值", "北辰材料（600110）行情主辅源价格超容差，已隔离并停止该股新信号；冲突率 2.8%（阈值 5%）。", "data", "600110", "data_quality", "active", "2026-12-22T14:56:40+08:00", ""),
        ("AL002", "P3", "AI 网关演示计量已开启", "演示模式默认使用 Mock 推理，不访问外部网络；配置真实密钥并开启“演示模式允许真实 AI 联调”后才会产生外部费用。", "system", "ai_gateway", "ai_gateway", "active", "2026-12-22T14:20:00+08:00", ""),
        ("AL003", "P3", "策略版本 v1.2.0 已生效", "策略版本 v1.2.0（参数 v1.2.0）于 2026-12-22 09:05 生效，观察期 20 个交易日。", "strategy", "v1.2.0", "strategy_engine", "acked", "2026-12-22T09:05:10+08:00", "admin"),
        ("AL004", "P2", "龙虎榜发布中：1 条临时版待最终确认", "300106 极光机器人龙虎榜为临时版，预计 20:30 前完成对账。", "job", "J14", "job_runner", "active", "2026-12-22T19:30:00+08:00", ""),
    ]
    for aid, level, title, msg, etype, eid, source, status, ts, acked in alerts:
        db.add(Alert(id=aid, data_mode=DEMO_MODE, level=level, title=title, message=msg, entity_type=etype,
                     entity_id=eid, source=source, status=status, created_at=ts, acked_by=acked,
                     acked_at=ts if acked else "", link="/ops/jobs" if source == "job_runner" else ("/ops/ai" if source == "ai_gateway" else "/strategies/hot-stocks")))
