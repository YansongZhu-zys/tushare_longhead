from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import AI_DAILY_BUDGET_USD, AI_ENABLED, DEMO_ALLOW_EXTERNAL_AI, decrypt_secret, now_bj, now_iso, redact_text, today_str
from ..db import get_data_mode, get_setting, stable_hash
from ..models import AICache, AICall, AIProvider, AIPrompt, AIRoute, CausalChain, News, Setting

TASKS: dict[str, dict[str, Any]] = {
    "ai.news_classify": {
        "name": "新闻去重分类与事实提取",
        "description": "对单条财经资讯生成摘要、分类、情绪、重要性、关联实体与可核验事实，不输出确定交易结论。",
        "fallback": "规则模板（标题关键词 + 状态门控）",
        "required": ["summary", "category", "sentiment", "importance", "entities", "facts", "confidence"],
        "cache_ttl_min": 120,
    },
    "ai.causal_extract": {
        "name": "因果链抽取",
        "description": "从事件簇与证据新闻中抽取事件→变量→板块→个股的因果链，必须给出反证、失效条件与缺失证据。",
        "fallback": "规则模板（板块映射 + 已确认新闻）",
        "required": ["title", "summary", "direction", "confidence", "strength", "horizon", "nodes", "edges", "evidence_news_ids", "counter_evidence", "invalidation", "missing_evidence"],
        "cache_ttl_min": 60,
    },
    "ai.strategy_explain": {
        "name": "策略证据解释",
        "description": "仅基于结构化评分、证据链、反证和失效条件生成研究解释，禁止编造数据、禁止买卖指令。",
        "fallback": "规则模板（评分拆解 + 证据摘要）",
        "required": ["summary", "bull_case", "risk_case", "watch_points", "disclaimer"],
        "cache_ttl_min": 30,
    },
    "ai.daily_brief": {
        "name": "每日复盘摘要",
        "description": "汇总市场情绪、板块、梯队、策略结果与数据质量，输出结构化复盘摘要与风险提示。",
        "fallback": "规则模板（当日统计自动摘要）",
        "required": ["headline", "market_summary", "hot_sectors", "watch_points", "risk_alerts", "strategy_note", "disclaimer"],
        "cache_ttl_min": 15,
    },
    "ai.evolve_hypothesis": {
        "name": "进化假设生成",
        "description": "在参数边界与样本约束内，对候选权重变化提出可证伪假设与风险说明；不可直接改生产策略。",
        "fallback": "规则模板（统计实验结果自动描述）",
        "required": ["hypothesis", "rationale", "expected_effect", "risks"],
        "cache_ttl_min": 360,
    },
}

PROMPT_TEMPLATES: dict[str, dict[str, Any]] = {
    "ai.news_classify": {
        "prompt_id": "news_classify", "system_prompt": "你是 A 股财经资讯核验助手。只做事实提取与分类，不编造、不给出买卖建议。输出严格 JSON。",
        "user_template": "请对以下资讯进行摘要、分类、情绪、重要性(1-5)、关联实体与可核验事实提取。标题：{{title}}\n来源：{{source}}\n状态：{{status}}\n正文：{{content}}\n只输出 JSON：{summary, category, sentiment, importance, entities:[{type,id,name}], facts:[str], confidence}",
        "variables": ["title", "source", "status", "content"],
    },
    "ai.causal_extract": {
        "prompt_id": "causal_extract", "system_prompt": "你是严谨的 A 股因果链研究助手。只能使用给定证据新闻，必须区分事实与推断，必须输出反证、失效条件、缺失证据。禁止编造新闻 ID。输出严格 JSON。",
        "user_template": "事件簇：{{cluster_title}}\n证据新闻：{{news_json}}\n已确认板块与个股映射：{{entity_map}}\n请输出 JSON：{title, summary, direction(利好/利空/中性), confidence(0-100), strength(0-100), horizon, nodes:[{id,type,label,entity_id}], edges:[{source,target,relation,direction,lag,strength,confidence,evidence_ids}], evidence_news_ids:[仅可引用输入 ID], counter_evidence:[{text,news_id,impact}], invalidation:[str], missing_evidence:[str]}",
        "variables": ["cluster_title", "news_json", "entity_map"],
    },
    "ai.strategy_explain": {
        "prompt_id": "strategy_explain", "system_prompt": "你是 A 股短线研究助手，只能引用输入中的评分、证据与反证，不得编造数据，不得输出买入/卖出指令或收益承诺。输出严格 JSON。",
        "user_template": "请基于以下结构化信号生成研究解释：{{signal_json}}\n输出 JSON：{summary, bull_case:[str], risk_case:[str], watch_points:[str], disclaimer}",
        "variables": ["signal_json"],
    },
    "ai.daily_brief": {
        "prompt_id": "daily_brief", "system_prompt": "你是 A 股复盘助手，只能基于输入统计生成摘要，不得编造行情或收益，不得给出买卖指令。输出严格 JSON。",
        "user_template": "交易日：{{trade_date}}\n市场与策略数据：{{brief_json}}\n输出 JSON：{headline, market_summary, hot_sectors:[str], watch_points:[str], risk_alerts:[str], strategy_note, disclaimer}",
        "variables": ["trade_date", "brief_json"],
    },
    "ai.evolve_hypothesis": {
        "prompt_id": "evolve_hypothesis", "system_prompt": "你是量化策略研究助手。基于样本内/样本外统计结果，提出可证伪的进化假设与风险，不得声称保证收益。输出严格 JSON。",
        "user_template": "当前版本与候选参数：{{experiment_json}}\n输出 JSON：{hypothesis, rationale, expected_effect, risks:[str]}",
        "variables": ["experiment_json"],
    },
}

SCENARIOS = [
    {"key": "normal", "label": "正常返回", "description": "Mock 正常结构化输出并通过校验"},
    {"key": "invalid_json", "label": "非法 JSON → 修复重试", "description": "首次输出非 JSON，触发修复重试后成功"},
    {"key": "invalid_evidence", "label": "证据 ID 校验失败 → 降级", "description": "输出引用了不存在的新闻 ID，重试仍失败后降级规则模板"},
    {"key": "timeout", "label": "上游超时 → 降级", "description": "模拟上游超时，直接降级且不阻塞主流程"},
    {"key": "unauthorized", "label": "401 鉴权失败 → 降级", "description": "模拟密钥无效应答，记录错误并降级"},
    {"key": "budget_exceeded", "label": "预算超限 → 降级", "description": "模拟当日预算耗尽，拒绝调用并降级"},
]

DISCLAIMER = "本内容由系统基于公开数据与规则模型生成，仅用于研究与复盘，不构成任何投资建议。市场有风险，决策需谨慎。"


def _extract_json(text: str) -> Any:
    if not text:
        return None
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped)
    try:
        return json.loads(stripped)
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", text)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            return None
    return None


def validate_output(task: str, data: Any, allowed_news_ids: set[str] | None = None) -> list[str]:
    errors: list[str] = []
    spec = TASKS.get(task)
    if spec is None:
        return [f"未知任务 {task}"]
    if not isinstance(data, dict):
        return ["输出不是 JSON 对象"]
    for key in spec["required"]:
        if key not in data:
            errors.append(f"缺少字段 {key}")
    if errors:
        return errors
    if task == "ai.news_classify":
        if not isinstance(data.get("summary"), str) or len(data["summary"]) < 4:
            errors.append("summary 必须为非空字符串")
        if data.get("category") not in ("政策", "行业", "公司", "市场", "宏观", "海外", "其他"):
            errors.append("category 取值不在允许范围")
        if data.get("sentiment") not in ("利好", "利空", "中性"):
            errors.append("sentiment 取值不在允许范围")
        if not isinstance(data.get("importance"), int) or not 1 <= data["importance"] <= 5:
            errors.append("importance 必须为 1-5 的整数")
        if not isinstance(data.get("entities"), list):
            errors.append("entities 必须为数组")
        if not isinstance(data.get("facts"), list):
            errors.append("facts 必须为数组")
        if not isinstance(data.get("confidence"), (int, float)) or not 0 <= data["confidence"] <= 100:
            errors.append("confidence 必须为 0-100")
    elif task == "ai.causal_extract":
        if data.get("direction") not in ("利好", "利空", "中性"):
            errors.append("direction 非法")
        for k in ("confidence", "strength"):
            if not isinstance(data.get(k), (int, float)) or not 0 <= data[k] <= 100:
                errors.append(f"{k} 必须为 0-100")
        for k in ("nodes", "edges", "evidence_news_ids", "counter_evidence", "invalidation", "missing_evidence"):
            if not isinstance(data.get(k), list):
                errors.append(f"{k} 必须为数组")
        node_ids = {n.get("id") for n in data.get("nodes", []) if isinstance(n, dict)}
        for e in data.get("edges", []):
            if not isinstance(e, dict):
                errors.append("edges 元素必须为对象")
                continue
            if e.get("source") not in node_ids or e.get("target") not in node_ids:
                errors.append("edges 引用了不存在的节点")
            for eid in e.get("evidence_ids", []):
                if allowed_news_ids is not None and eid not in allowed_news_ids:
                    errors.append(f"edges 引用未提供的新闻证据 {eid}")
        for eid in data.get("evidence_news_ids", []):
            if allowed_news_ids is not None and eid not in allowed_news_ids:
                errors.append(f"evidence_news_ids 引用未提供的新闻证据 {eid}")
        if allowed_news_ids is not None and not data.get("evidence_news_ids"):
            errors.append("至少需要一条证据新闻")
    elif task == "ai.strategy_explain":
        if not isinstance(data.get("summary"), str) or len(data["summary"]) < 8:
            errors.append("summary 必须为非空字符串")
        for k in ("bull_case", "risk_case", "watch_points"):
            if not isinstance(data.get(k), list):
                errors.append(f"{k} 必须为数组")
        if data.get("disclaimer") != DISCLAIMER:
            errors.append("disclaimer 必须为固定合规声明")
    elif task == "ai.daily_brief":
        if not isinstance(data.get("headline"), str):
            errors.append("headline 必须为字符串")
        if not isinstance(data.get("market_summary"), str):
            errors.append("market_summary 必须为字符串")
        for k in ("hot_sectors", "watch_points", "risk_alerts"):
            if not isinstance(data.get(k), list):
                errors.append(f"{k} 必须为数组")
        if data.get("disclaimer") != DISCLAIMER:
            errors.append("disclaimer 必须为固定合规声明")
    elif task == "ai.evolve_hypothesis":
        for k in ("hypothesis", "rationale", "expected_effect"):
            if not isinstance(data.get(k), str) or len(data[k]) < 4:
                errors.append(f"{k} 必须为非空字符串")
        if not isinstance(data.get("risks"), list):
            errors.append("risks 必须为数组")
    return errors


def _rule_fallback(task: str, payload: dict) -> dict:
    """Deterministic, schema-valid fallback that never claims AI output."""
    if task == "ai.news_classify":
        title = str(payload.get("title") or "")
        cat = "政策" if any(k in title for k in ("政策", "方案", "通知", "试点", "会议")) else ("公司" if any(k in title for k in ("公告", "公司", "股份", "业绩")) else "市场")
        sent = "利好" if any(k in title for k in ("增长", "中标", "获批", "增资", "扩产", "支持")) else ("利空" if any(k in title for k in ("减持", "问询", "下修", "风险", "下跌", "澄清")) else "中性")
        return {"summary": (str(payload.get("summary") or title)[:120] or "资讯摘要待补充"), "category": cat, "sentiment": sent,
                "importance": 3, "entities": payload.get("entities") or [], "facts": payload.get("facts") or [], "confidence": 60}
    if task == "ai.causal_extract":
        news = payload.get("news") or []
        nids = [n.get("id") for n in news if isinstance(n, dict) and n.get("id")]
        nodes = payload.get("nodes") or []
        if not nodes:
            nodes = [{"id": "e1", "type": "event", "label": payload.get("cluster_title") or "事件"},
                     {"id": "s1", "type": "sector", "label": payload.get("sector_label") or "相关板块", "entity_id": payload.get("sector_code", "")},
                     {"id": "k1", "type": "stock", "label": payload.get("stock_label") or "相关个股", "entity_id": payload.get("stock_code", "")}]
        nids_set = set(nids)
        edges = []
        for a, b, rel in ((nodes[0]["id"], nodes[1]["id"] if len(nodes) > 1 else nodes[0]["id"], "事件催化"),
                          (nodes[1]["id"] if len(nodes) > 1 else nodes[0]["id"], nodes[-1]["id"], "板块传导")):
            edges.append({"source": a, "target": b, "relation": rel, "direction": "利好", "lag": "1-3 日", "strength": 55, "confidence": 55,
                          "evidence_ids": [x for x in nids[:2] if x in nids_set]})
        return {"title": payload.get("cluster_title") or "事件催化链条（规则模板）", "summary": "基于已提供新闻的规则化因果链模板，未使用外部模型；需人工复核后确认。",
                "direction": "利好", "confidence": 55, "strength": 55, "horizon": "1-3 个交易日", "nodes": nodes, "edges": edges,
                "evidence_news_ids": nids[:3], "counter_evidence": [{"text": "证据数量有限，需关注后续公告与市场验证", "news_id": nids[0] if nids else "", "impact": "减弱"}],
                "invalidation": ["相关公告被撤回或出现事实冲突", "板块涨停家数归零"], "missing_evidence": ["尚缺少第二独立来源交叉验证"]}
    if task == "ai.strategy_explain":
        s = payload.get("signal") or {}
        reasons = s.get("key_reasons") or []
        risks = [r.get("label", "") for r in (s.get("risk_flags") or []) if r.get("points", 0) > 0]
        return {"summary": f"{s.get('stock_name', '标的')} 综合评分 {s.get('score', 0):.1f}、置信度 {s.get('confidence', 0):.1f}（{s.get('tier', 'candidate')}）。" + ("；".join(reasons[:2]) or "评分与证据详见结构化面板。"),
                "bull_case": reasons[:3] or ["多维评分为主要依据"],
                "risk_case": ([f"{x}" for x in risks[:3]] + ["高位波动与次日情绪变化可能使信号失效"])[:4],
                "watch_points": (s.get("invalidation") or ["关注主辅源校验状态与板块持续性"])[:3],
                "disclaimer": DISCLAIMER}
    if task == "ai.daily_brief":
        return {"headline": payload.get("headline") or "市场复盘摘要", "market_summary": payload.get("market_summary") or "市场数据摘要待补充。",
                "hot_sectors": payload.get("hot_sectors") or [], "watch_points": payload.get("watch_points") or [],
                "risk_alerts": payload.get("risk_alerts") or [], "strategy_note": payload.get("strategy_note") or "策略按既定参数运行。", "disclaimer": DISCLAIMER}
    if task == "ai.evolve_hypothesis":
        exp = payload.get("experiment") or {}
        return {"hypothesis": f"在样本外指标不劣化的前提下，候选参数 {exp.get('candidate_version', '')} 可小幅提升排序区分度。",
                "rationale": f"样本内/样本外 IC 与 Top-K 表现见实验报告；样本数 {exp.get('sample_count', 0)}，交易日 {exp.get('total_days', 0)}。",
                "expected_effect": "样本外 RankIC 改善幅度有限，需影子运行验证。", "risks": ["历史规律可能失效", "交易成本与涨跌停约束会侵蚀部分收益", "样本外天数不足时结论不稳健"]}
    return {}


def _mock_output(task: str, payload: dict, scenario: str = "normal", prompt_text: str = "") -> Any:
    base = _rule_fallback(task, payload)
    if task == "ai.news_classify":
        title = str(payload.get("title") or "")
        summary = str(payload.get("summary") or title)
        entities = payload.get("entities") or []
        base.update({
            "summary": f"事件要点：{summary[:96]}。该信息已被系统按“事实/推断/传闻”分层，未达到独立双源确认前不作为强证据。",
            "category": "政策" if any(k in title for k in ("政策", "方案", "试点", "会议", "行动")) else ("公司" if any(k in title for k in ("公告", "公司", "股份", "订单", "业绩")) else "市场"),
            "sentiment": payload.get("sentiment") or base["sentiment"],
            "importance": int(payload.get("importance") or 3),
            "entities": entities, "facts": payload.get("facts") or [summary[:48]], "confidence": 82,
        })
    elif task == "ai.causal_extract":
        news = payload.get("news") or []
        nids = [n.get("id") for n in news if n.get("id")]
        base["summary"] = "AI 演示推断：事件通过盈利预期与风险偏好两条路径向板块及个股传导；强证据来自已确认资讯，反证与失效条件已单列，确认前仅作候选链。"
        base["confidence"] = 68
        base["strength"] = 66
        if scenario == "invalid_evidence":
            base["evidence_news_ids"] = ["N999-NOT-EXIST"]
            base["edges"][0]["evidence_ids"] = ["N999-NOT-EXIST"]
        else:
            base["evidence_news_ids"] = nids[:3]
            for e in base["edges"]:
                e["evidence_ids"] = nids[:2]
        if scenario == "invalid_json":
            return "{not-valid-json: 这是模拟的损坏输出"
    elif task == "ai.strategy_explain":
        s = payload.get("signal") or {}
        dims = {d["label"]: d["score"] for d in (s.get("score_breakdown", {}).get("dimensions") or [])}
        top_dims = sorted(dims.items(), key=lambda x: -x[1])[:2]
        base["summary"] = f"【AI 研判摘要】{s.get('stock_name', '标的')}六维加权 {s.get('score_breakdown', {}).get('raw_weighted', 0):.1f} 分，风险扣分 {s.get('risk_deduction', 0):.1f} 分，最终 {s.get('score', 0):.1f} 分（{s.get('tier', 'candidate')}），置信度 {s.get('confidence', 0):.1f}%。优势维度为" + "、".join(f"{k}({v:.0f})" for k, v in top_dims) + "，结论仅用于研究复核。"
        if s.get("key_reasons"):
            base["bull_case"] = list(s["key_reasons"])[:3]
        risk_labels = [r["label"] for r in (s.get("risk_flags") or []) if r.get("points", 0) > 0]
        base["risk_case"] = (risk_labels[:3] + ["连板情绪退潮时高位股可能出现快速回撤"])[:4]
        base["watch_points"] = (s.get("invalidation") or [])[:3]
    elif task == "ai.daily_brief":
        base["headline"] = payload.get("headline") or "AI 每日复盘"
        base["market_summary"] = payload.get("market_summary") or ""
    return base


def _base_url_chat(base_url: str) -> str:
    u = (base_url or "").strip().rstrip("/")
    if not u:
        return ""
    if u.endswith("/chat/completions"):
        return u
    return u + "/chat/completions"


def _record_call(db: Session, **kw) -> AICall:
    row = AICall(id="call_" + uuid.uuid4().hex[:14], trace_id=kw.pop("trace_id", "tr_" + uuid.uuid4().hex[:10]), created_at=now_iso(), **kw)
    db.add(row)
    db.flush()
    return row


def _today_cost(db: Session, provider_id: str | None = None) -> float:
    q = select(func.coalesce(func.sum(AICall.cost), 0.0)).where(AICall.created_at.like(f"{today_str()}%"))
    if provider_id:
        q = q.where(AICall.provider_id == provider_id)
    return float(db.scalar(q) or 0.0)


def _price_cost(provider: AIProvider | None, prompt_tokens: int, completion_tokens: int) -> float:
    if provider is None:
        return 0.0
    return round(prompt_tokens / 1_000_000 * (provider.input_price or 0) + completion_tokens / 1_000_000 * (provider.output_price or 0), 6)


def _prompt_for(db: Session, task: str, prompt_id: str | None = None) -> AIPrompt | None:
    q = select(AIPrompt).where(AIPrompt.task == task)
    if prompt_id:
        q = q.where(AIPrompt.prompt_id == prompt_id)
    rows = list(db.scalars(q).all())
    published = [p for p in rows if p.status == "published"]
    if published:
        return sorted(published, key=lambda p: p.version, reverse=True)[0]
    explicit = select(AIPrompt).where(AIPrompt.task == task, AIPrompt.prompt_id == prompt_id) if prompt_id else None
    if explicit is not None:
        row = db.scalar(explicit)
        if row:
            return row
    return sorted(rows, key=lambda p: p.version, reverse=True)[0] if rows else None


def _real_chat(provider: AIProvider, api_key: str, model: str, prompt: AIPrompt, payload: dict, route: AIRoute | None,
               timeout_s: float, max_tokens: int, temperature: float) -> tuple[bool, Any, dict]:
    url = _base_url_chat(provider.base_url)
    if not url:
        return False, None, {"error_code": "invalid_base_url", "error_message": "Base URL 为空", "http_status": 0, "latency_ms": 0}
    template = prompt.user_template if prompt else "{{payload}}"
    user_content = template
    for var in (prompt.variables if prompt and prompt.variables else list(payload.keys())):
        val = payload.get(var, "")
        user_content = user_content.replace("{{" + var + "}}", val if isinstance(val, str) else json.dumps(val, ensure_ascii=False))
    if "{{" in user_content:
        user_content = json.dumps(payload, ensure_ascii=False)
    messages = [{"role": "system", "content": prompt.system_prompt if prompt else "只输出严格 JSON。"},
                {"role": "user", "content": user_content}]
    body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    headers.update(provider.extra_headers or {})
    started = time.perf_counter()
    try:
        with httpx.Client(timeout=timeout_s) as client:
            resp = client.post(url, json=body, headers=headers)
        latency = int((time.perf_counter() - started) * 1000)
        if resp.status_code >= 400:
            code = "unauthorized" if resp.status_code in (401, 403) else ("rate_limited" if resp.status_code == 429 else "http_error")
            return False, None, {"error_code": code, "error_message": redact_text(resp.text[:300]), "http_status": resp.status_code, "latency_ms": latency}
        data = resp.json()
        text = (((data.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        usage = data.get("usage") or {}
        usage_info = {"prompt_tokens": int(usage.get("prompt_tokens") or max(len(user_content) // 2, 1)),
                      "completion_tokens": int(usage.get("completion_tokens") or max(len(text) // 2, 1)),
                      "latency_ms": latency, "http_status": resp.status_code, "raw_text": text, "model": data.get("model") or model}
        return True, text, usage_info
    except httpx.TimeoutException:
        return False, None, {"error_code": "timeout", "error_message": "上游请求超时", "http_status": 0, "latency_ms": int((time.perf_counter() - started) * 1000)}
    except Exception as exc:
        return False, None, {"error_code": "network_error", "error_message": redact_text(f"{type(exc).__name__}: {exc}")[:300], "http_status": 0,
                             "latency_ms": int((time.perf_counter() - started) * 1000)}


def run_task(db: Session, task: str, payload: dict, related_object: str = "", operator: str = "system",
             scenario: str = "normal", prompt: AIPrompt | None = None, force_provider: AIProvider | None = None,
             use_cache: bool = True, data_mode: str | None = None) -> dict:
    """Route an AI task with schema validation, repair retry, backup route, budget guard and rule fallback."""
    spec = TASKS.get(task)
    if spec is None:
        raise ValueError(f"unknown task {task}")
    data_mode = data_mode or get_data_mode(db)
    route = db.get(AIRoute, task)
    prompt_row = prompt or _prompt_for(db, task)
    prompt_version = prompt_row.version if prompt_row else "none"
    started = time.perf_counter()
    cache_key = stable_hash({"task": task, "prompt": prompt_version, "payload": payload, "scenario": scenario})
    cacheable = bool(use_cache and scenario in ("normal", "invalid_json") and spec.get("cache_ttl_min"))
    if cacheable:
        cached = db.get(AICache, cache_key)
        if cached and cached.expires_at and cached.expires_at > now_iso():
            _record_call(db, task=task, related_object=related_object, provider_id="cache", provider_name="AI 缓存", model="cache",
                         prompt_version=prompt_version, status="ok", http_status=0, latency_ms=0, prompt_tokens=0, completion_tokens=0,
                         cost=0.0, attempt=1, degraded=False, cache_hit=True, output_preview=json.dumps(cached.result, ensure_ascii=False)[:500],
                         operator=operator, data_mode=data_mode)
            db.flush()
            return {"ok": True, "data": cached.result, "status": "ok", "degraded": False, "cache_hit": True,
                    "provider": "AI 缓存", "model": "cache", "provider_id": "cache", "prompt_version": prompt_version,
                    "call_id": "", "validation_errors": [], "attempts": 0}
    allowed_news_ids = None
    if task == "ai.causal_extract":
        allowed_news_ids = {n.get("id") for n in (payload.get("news") or []) if isinstance(n, dict) and n.get("id")}
    # provider selection
    provider = force_provider or (db.get(AIProvider, route.primary_provider_id) if route and route.primary_provider_id else None)
    backup = db.get(AIProvider, route.backup_provider_id) if route and route.backup_provider_id else None
    model = (route.primary_model if route and not force_provider else "") or (provider.default_model if provider else "")
    if force_provider:
        model = force_provider.default_model
    allow_external = DEMO_ALLOW_EXTERNAL_AI or bool(get_setting(db, "allow_external_ai_in_demo", False))
    real_allowed = AI_ENABLED and (data_mode != "demo" or allow_external) and (route.enabled if route and not force_provider else True)
    budget_route = float(route.daily_budget if route and not force_provider else (provider.daily_budget if provider else AI_DAILY_BUDGET_USD))
    used_route = _today_cost(db) if force_provider else _today_cost(db)

    def make_result(data: Any, ok: bool, status: str, degraded: bool, prov: AIProvider | None, mdl: str, call_id: str,
                    validation_errors: list[str] | None = None, attempts: int = 0, error_code: str = "", latency_ms: int = 0) -> dict:
        return {"ok": ok, "data": data, "status": status, "degraded": degraded, "cache_hit": False,
                "provider": prov.name if prov else "规则模板", "provider_id": prov.id if prov else "rule", "model": mdl or "rule-template",
                "prompt_version": prompt_version, "task": task, "call_id": call_id, "validation_errors": validation_errors or [],
                "attempts": attempts, "error_code": error_code, "latency_ms": latency_ms, "label": "AI 生成" if ok and not degraded else "规则模板（AI 降级）",
                "budget": {"route_limit": budget_route, "used_today": round(used_route, 4)}}

    # Scenario shortcuts / guards
    pre_error = ""
    if not AI_ENABLED:
        pre_error = "ai_disabled"
    elif scenario == "timeout":
        pre_error = "timeout"
    elif scenario == "unauthorized":
        pre_error = "unauthorized"
    elif scenario == "budget_exceeded" or used_route >= budget_route:
        pre_error = "budget_exceeded"
    elif provider is None or not provider.enabled:
        pre_error = "provider_unavailable"
    elif provider.key_source == "mock" or provider.provider_type == "mock" or provider.base_url.startswith("mock://"):
        pre_error = ""  # mock is a valid demo provider, handled below
    elif not provider.api_key_cipher:
        pre_error = "missing_api_key"
    elif not real_allowed:
        pre_error = "real_ai_disabled_in_demo"
    if pre_error in ("", "missing_api_key", "real_ai_disabled_in_demo", "provider_unavailable"):
        # use mock output path when the provider is mock, or no real call is permitted/possible
        if pre_error == "" and provider is not None and not (provider.key_source == "mock" or provider.provider_type == "mock" or provider.base_url.startswith("mock://")):
            pass  # proceed to real call below
        else:
            output = _mock_output(task, payload, scenario, prompt_row.user_template if prompt_row else "")
            if task == "ai.causal_extract":
                # derive from actual payload for mock so evidence IDs are valid, except invalid_evidence scenario
                fb = _rule_fallback(task, payload)
                news = payload.get("news") or []
                nids = [n.get("id") for n in news if n.get("id")]
                fb["title"] = payload.get("cluster_title") or fb["title"]
                if isinstance(output, dict):
                    fb["summary"] = output.get("summary", fb["summary"])
                    fb["confidence"] = output.get("confidence", 68)
                    fb["strength"] = output.get("strength", 66)
                    fb["horizon"] = output.get("horizon", fb["horizon"])
                if scenario == "invalid_evidence":
                    fb["evidence_news_ids"] = ["N999-NOT-EXIST"]
                    fb["edges"][0]["evidence_ids"] = ["N999-NOT-EXIST"]
                else:
                    fb["evidence_news_ids"] = nids[:3]
                    for e in fb["edges"]:
                        e["evidence_ids"] = nids[:2]
                output = fb
            errors = validate_output(task, output, allowed_news_ids)
            attempts = 1
            validation_errors: list[str] = []
            latency_ms = 0
            final_status = "ok"
            final_error = pre_error
            if pre_error == "missing_api_key":
                final_status = "degraded"
            elif pre_error == "real_ai_disabled_in_demo":
                final_status = "ok_mock"  # demo mock is the intended path in demo mode, not a fault
            elif pre_error == "provider_unavailable":
                final_status = "degraded"
            if scenario == "invalid_json" and pre_error == "":
                errors = ["attempt 1: JSON 解析失败"]
            if scenario == "invalid_json" and errors:
                # simulated first attempt returned invalid JSON; repair attempt succeeds
                validation_errors = ["attempt 1: JSON 解析失败"]
                attempts = 2
                output = _mock_output(task, payload, "normal")
                if task == "ai.causal_extract":
                    fb = _rule_fallback(task, payload)
                    nids = [n.get("id") for n in (payload.get("news") or []) if n.get("id")]
                    fb["evidence_news_ids"] = nids[:3]
                    for e in fb["edges"]:
                        e["evidence_ids"] = nids[:2]
                    output = fb
                errors = validate_output(task, output, allowed_news_ids)
                final_status = "ok" if not errors else "validation_failed"
                final_error = "" if not errors else "validation_failed"
                _record_call(db, task=task, related_object=related_object, provider_id=provider.id if provider else "mock", provider_name=provider.name if provider else "演示 Mock",
                             model=model or "mock-finance-1", prompt_version=prompt_version, status="validation_failed", http_status=200,
                             latency_ms=120, prompt_tokens=100, completion_tokens=20, cost=0.0, attempt=1, degraded=False,
                             error_code="invalid_json", error_message="首次输出不是合法 JSON（模拟）", validation_errors=["JSON 解析失败"],
                             input_preview=json.dumps(payload, ensure_ascii=False)[:240], output_preview="attempt1: {not-valid-json", operator=operator, data_mode=data_mode)
            elif scenario == "invalid_evidence" and errors:
                final_status = "validation_failed"
                final_error = "validation_failed"
            degraded = final_status in ("degraded", "validation_failed")
            if degraded:
                fallback_data = _rule_fallback(task, payload)
                # ensure fallback is valid
                safe_errors = validate_output(task, fallback_data, allowed_news_ids)
                if safe_errors:
                    fallback_data = _mock_output(task, payload, "normal")
                    if task == "ai.causal_extract":
                        fb = _rule_fallback(task, payload)
                        nids = [n.get("id") for n in (payload.get("news") or []) if n.get("id")]
                        fb["evidence_news_ids"] = nids[:3]
                        for e in fb["edges"]:
                            e["evidence_ids"] = nids[:2]
                        fallback_data = fb
                validation_errors = errors
                output = fallback_data
                status_for_call = "degraded"
            else:
                status_for_call = "ok"
            pt = max(len(json.dumps(payload, ensure_ascii=False)) // 3, 20)
            ct = max(len(json.dumps(output, ensure_ascii=False)) // 3, 20)
            mock_provider = provider if provider is not None else None
            cost = 0.0 if pre_error != "" else _price_cost(mock_provider, pt, ct) if mock_provider and mock_provider.key_source == "mock" else 0.0
            call = _record_call(db, task=task, related_object=related_object, provider_id=mock_provider.id if mock_provider and pre_error == "" else "rule",
                                provider_name=mock_provider.name if mock_provider and pre_error == "" else "规则模板（降级）",
                                model=model or (mock_provider.default_model if mock_provider else "rule-template"), prompt_version=prompt_version,
                                status=status_for_call, http_status=200 if pre_error == "" else 0, latency_ms=max(latency_ms, 14 + attempts * 11),
                                prompt_tokens=pt if pre_error == "" else 0, completion_tokens=ct if pre_error == "" else 0, cost=round(cost, 6),
                                attempt=attempts, degraded=degraded, error_code=(final_error if degraded else ("mock" if final_status == "ok_mock" else "")),
                                error_message=("演示模式使用 Mock 输出，未调用外部 AI" if final_status == "ok_mock" else ("AI 不可用，已降级为规则模板" if degraded else "")),
                                validation_errors=validation_errors, input_preview=json.dumps(payload, ensure_ascii=False)[:240],
                                output_preview=json.dumps(output, ensure_ascii=False)[:500], operator=operator, data_mode=data_mode)
            db.flush()
            res = make_result(output, not degraded, status_for_call, degraded, mock_provider if pre_error == "" else None,
                              model or (mock_provider.default_model if mock_provider else "rule-template"), call.id, validation_errors,
                              attempts, final_error, latency_ms)
            res["status"] = final_status if final_status in ("ok_mock",) else status_for_call
            res["mock"] = True
            res["degrade_reason"] = final_error if degraded else ""
            if not degraded and cacheable and pre_error == "":
                expires = datetime.fromtimestamp(time.time() + spec["cache_ttl_min"] * 60, tz=now_bj().tzinfo).isoformat(timespec="seconds")
                db.merge(AICache(cache_key=cache_key, task=task, result=output, expires_at=expires, created_at=now_iso()))
            if not degraded:
                _update_provider_health(provider, "mock" if provider and provider.key_source == "mock" else provider.health if provider else "unknown", 80)
            return res
    # ---- Real external call path ----
    api_key = decrypt_secret(provider.api_key_cipher) if provider else ""
    if not api_key:
        # key came from env-like placeholder; can't call
        output = _rule_fallback(task, payload)
        call = _record_call(db, task=task, related_object=related_object, provider_id=provider.id if provider else "rule",
                            provider_name=provider.name if provider else "规则模板", model=model or "rule", prompt_version=prompt_version,
                            status="degraded", http_status=0, latency_ms=0, prompt_tokens=0, completion_tokens=0, cost=0.0, attempt=0,
                            degraded=True, error_code="missing_api_key", error_message="未配置可用密钥", operator=operator, data_mode=data_mode,
                            output_preview=json.dumps(output, ensure_ascii=False)[:500])
        res = make_result(output, False, "degraded", True, None, "rule-template", call.id, ["missing_api_key"], 0, "missing_api_key")
        res["degrade_reason"] = "missing_api_key"
        return res
    if scenario in ("timeout", "unauthorized", "budget_exceeded"):
        # real provider with simulated failure: record + backup/degrade
        err = {"timeout": ("timeout", "模拟上游超时"), "unauthorized": ("unauthorized", "HTTP 401 鉴权失败（模拟）"), "budget_exceeded": ("budget_exceeded", "路由日预算已用尽（模拟）")}[scenario]
        call = _record_call(db, task=task, related_object=related_object, provider_id=provider.id, provider_name=provider.name, model=model,
                            prompt_version=prompt_version, status="failed", http_status=401 if scenario == "unauthorized" else 0,
                            latency_ms=3000 if scenario == "timeout" else 40, prompt_tokens=0, completion_tokens=0, cost=0.0, attempt=1,
                            degraded=True, error_code=err[0], error_message=err[1], operator=operator, data_mode=data_mode,
                            input_preview=json.dumps(payload, ensure_ascii=False)[:200], output_preview="")
        output = _rule_fallback(task, payload)
        fb_call = _record_call(db, task=task, related_object=related_object, provider_id="rule", provider_name="规则模板（降级）", model="rule-template",
                               prompt_version=prompt_version, status="degraded", http_status=0, latency_ms=1, prompt_tokens=0, completion_tokens=0,
                               cost=0.0, attempt=2, degraded=True, fallback_from=provider.name, error_code=err[0], error_message="降级规则模板",
                               validation_errors=[], operator=operator, data_mode=data_mode, output_preview=json.dumps(output, ensure_ascii=False)[:500])
        res = make_result(output, False, "degraded", True, None, "rule-template", fb_call.id, [err[0]], 2, err[0], latency_ms=40)
        res["degrade_reason"] = err[0]
        return res
    if used_route >= budget_route:
        output = _rule_fallback(task, payload)
        call = _record_call(db, task=task, related_object=related_object, provider_id="rule", provider_name="规则模板（降级）", model="rule-template",
                            prompt_version=prompt_version, status="degraded", http_status=0, latency_ms=0, cost=0.0, attempt=1, degraded=True,
                            error_code="budget_exceeded", error_message="路由日预算已用尽", output_preview=json.dumps(output, ensure_ascii=False)[:500],
                            operator=operator, data_mode=data_mode)
        res = make_result(output, False, "degraded", True, None, "rule-template", call.id, ["budget_exceeded"], 1, "budget_exceeded")
        res["degrade_reason"] = "budget_exceeded"
        return res
    timeout_s = float(route.timeout_s if route and not force_provider else provider.timeout_s)
    max_tokens = int(route.max_tokens if route and not force_provider else provider.max_tokens)
    temperature = float(prompt.test_result.get("temperature") if False else (route.temperature if route and not force_provider else provider.temperature))
    attempts = 0
    all_validation_errors: list[str] = []
    last_error = ""
    last_error_message = ""
    total_latency = 0
    final_data = None
    final_usage: dict = {}
    used_attempt = 0
    for attempt in range(1, 3):  # initial + repair retry
        attempts = attempt
        used_attempt = attempt
        ok, text_or_none, info = _real_chat(provider, api_key, model, prompt_row, payload, route, timeout_s, max_tokens, temperature)
        total_latency += int(info.get("latency_ms", 0))
        pt = int(info.get("prompt_tokens", 0))
        ct = int(info.get("completion_tokens", 0))
        if not ok:
            last_error = info.get("error_code", "error")
            last_error_message = info.get("error_message", "")
            _record_call(db, task=task, related_object=related_object, provider_id=provider.id, provider_name=provider.name, model=model,
                         prompt_version=prompt_version, status="failed", http_status=int(info.get("http_status", 0)), latency_ms=int(info.get("latency_ms", 0)),
                         prompt_tokens=pt, completion_tokens=ct, cost=0.0, attempt=attempt, degraded=False, error_code=last_error,
                         error_message=last_error_message, operator=operator, data_mode=data_mode,
                         input_preview=json.dumps(payload, ensure_ascii=False)[:240], output_preview="")
            break
        parsed = _extract_json(text_or_none)
        errors: list[str] = []
        if parsed is None:
            errors = ["JSON 解析失败"]
        else:
            errors = validate_output(task, parsed, allowed_news_ids)
        cost = _price_cost(provider, pt, ct)
        if not errors:
            _record_call(db, task=task, related_object=related_object, provider_id=provider.id, provider_name=provider.name, model=info.get("model", model),
                         prompt_version=prompt_version, status="ok", http_status=int(info.get("http_status", 200)), latency_ms=int(info.get("latency_ms", 0)),
                         prompt_tokens=pt, completion_tokens=ct, cost=cost, attempt=attempt, degraded=False,
                         error_code="repaired" if attempt > 1 else "", error_message="修复重试后通过" if attempt > 1 else "",
                         validation_errors=all_validation_errors, operator=operator, data_mode=data_mode,
                         input_preview=json.dumps(payload, ensure_ascii=False)[:240], output_preview=json.dumps(parsed, ensure_ascii=False)[:500])
            final_data = parsed
            final_usage = info
            last_error = ""
            break
        all_validation_errors = errors[:10]
        last_error = "validation_failed"
        last_error_message = "; ".join(errors[:3])[:300]
        _record_call(db, task=task, related_object=related_object, provider_id=provider.id, provider_name=provider.name, model=model,
                     prompt_version=prompt_version, status="validation_failed", http_status=int(info.get("http_status", 200)), latency_ms=int(info.get("latency_ms", 0)),
                     prompt_tokens=pt, completion_tokens=ct, cost=cost, attempt=attempt, degraded=False, error_code="validation_failed",
                     error_message=last_error_message, validation_errors=errors[:10], operator=operator, data_mode=data_mode,
                     input_preview=json.dumps(payload, ensure_ascii=False)[:240], output_preview=(text_or_none or "")[:300])
        # prepare repair retry: augment prompt with validation errors
        if prompt_row is not None:
            prompt_row = AIPrompt(id=prompt_row.id, prompt_id=prompt_row.prompt_id, task=prompt_row.task, version=prompt_row.version,
                                  status=prompt_row.status, system_prompt=prompt_row.system_prompt + "\n上一次输出未通过校验：" + last_error_message + "。请仅返回修复后的合法 JSON。",
                                  user_template=prompt_row.user_template, variables=prompt_row.variables, output_schema=prompt_row.output_schema)
    if final_data is not None:
        db.flush()
        call_id = db.scalar(select(AICall.id).where(AICall.provider_id == provider.id).order_by(AICall.created_at.desc()).limit(1)) or ""
        _update_provider_health(provider, "healthy", total_latency)
        res = make_result(final_data, True, "ok", False, provider, final_usage.get("model", model), call_id or "", all_validation_errors, attempts, "", total_latency)
        res["degrade_reason"] = ""
        if cacheable:
            expires = datetime.fromtimestamp(time.time() + spec["cache_ttl_min"] * 60, tz=now_bj().tzinfo).isoformat(timespec="seconds")
            db.merge(AICache(cache_key=cache_key, task=task, result=final_data, expires_at=expires, created_at=now_iso()))
        return res
    # Backup provider attempt
    if backup is not None and backup.enabled and backup.id != provider.id and decrypt_secret(backup.api_key_cipher):
        backup_key = decrypt_secret(backup.api_key_cipher)
        backup_model = (route.backup_model if route else "") or backup.default_model
        ok, text_or_none, info = _real_chat(backup, backup_key, backup_model, prompt_row or _prompt_for(db, task), payload, route, timeout_s, max_tokens, temperature)
        pt = int(info.get("prompt_tokens", 0))
        ct = int(info.get("completion_tokens", 0))
        total_latency += int(info.get("latency_ms", 0))
        if ok:
            parsed = _extract_json(text_or_none)
            errors = ["JSON 解析失败"] if parsed is None else validate_output(task, parsed, allowed_news_ids)
            if not errors:
                _record_call(db, task=task, related_object=related_object, provider_id=backup.id, provider_name=backup.name, model=backup_model,
                             prompt_version=prompt_version, status="ok", http_status=int(info.get("http_status", 200)), latency_ms=int(info.get("latency_ms", 0)),
                             prompt_tokens=pt, completion_tokens=ct, cost=_price_cost(backup, pt, ct), attempt=attempts + 1, degraded=False,
                             fallback_from=provider.name, error_code="backup_route", error_message=f"主路由失败：{last_error}，已切换备用路由",
                             operator=operator, data_mode=data_mode, input_preview=json.dumps(payload, ensure_ascii=False)[:240],
                             output_preview=json.dumps(parsed, ensure_ascii=False)[:500])
                _update_provider_health(backup, "healthy", int(info.get("latency_ms", 0)))
                res = make_result(parsed, True, "ok", False, backup, backup_model, "", [], attempts + 1, "", total_latency)
                res["fallback_used"] = True
                return res
    # Degrade to rule fallback
    output = _rule_fallback(task, payload)
    _update_provider_health(provider, "unavailable", total_latency, last_error_message)
    call = _record_call(db, task=task, related_object=related_object, provider_id="rule", provider_name="规则模板（降级）", model="rule-template",
                        prompt_version=prompt_version, status="degraded", http_status=0, latency_ms=0, prompt_tokens=0, completion_tokens=0,
                        cost=0.0, attempt=attempts + (1 if backup else 0), degraded=True, fallback_from=provider.name, error_code=last_error or "degraded",
                        error_message=last_error_message or "AI 调用失败，降级为规则模板", validation_errors=all_validation_errors,
                        output_preview=json.dumps(output, ensure_ascii=False)[:500], operator=operator, data_mode=data_mode)
    res = make_result(output, False, "degraded", True, None, "rule-template", call.id, all_validation_errors, attempts, last_error, total_latency)
    res["degrade_reason"] = last_error or "degraded"
    return res


def _update_provider_health(provider: AIProvider | None, health: str, latency_ms: int, error: str = "") -> None:
    if provider is None or provider.provider_type == "mock":
        return
    provider.health = health
    provider.last_test_at = now_iso()
    provider.last_latency_ms = latency_ms
    if health == "healthy":
        provider.last_error = ""
    elif error:
        provider.last_error = redact_text(error)[:300]


def generate_signal_explanation(db: Session, signal) -> tuple[str, dict]:
    payload = {
        "signal": {
            "code": signal.code, "stock_name": signal.stock_name, "tier": signal.tier, "rank": signal.rank,
            "score": signal.score, "confidence": signal.confidence, "risk_deduction": signal.risk_deduction,
            "risk_flags": signal.risk_flags, "key_reasons": signal.key_reasons, "invalidation": signal.invalidation,
            "score_breakdown": signal.score_breakdown,
        }
    }
    res = run_task(db, "ai.strategy_explain", payload, related_object=signal.code, operator="system", use_cache=False)
    data = res["data"]
    text = data.get("summary", "") + " 多头依据：" + "；".join(data.get("bull_case", [])[:2]) + "。风险提示：" + "；".join(data.get("risk_case", [])[:2]) + "。"
    meta = {"status": res["status"], "degraded": res["degraded"], "model": res["model"], "provider": res["provider"],
            "prompt_version": res["prompt_version"], "call_id": res["call_id"]}
    return text, meta


def generate_daily_brief(db: Session, operator: str = "system", save: bool = True) -> dict:
    from sqlalchemy import select as _select
    from ..models import AnomalyEvent, IndexQuote, Sector, StrategyRun, Signal
    from ..db import get_data_mode
    data_mode = get_data_mode(db)
    today = "2026-12-22" if data_mode == "demo" else today_str()
    run = db.scalar(_select(StrategyRun).where(StrategyRun.data_mode == data_mode).order_by(StrategyRun.created_at.desc()))
    trade_date = run.trade_date if run else today
    indices = list(db.scalars(_select(IndexQuote).where(IndexQuote.data_mode == data_mode, IndexQuote.trade_date == trade_date)).all())
    sectors = list(db.scalars(_select(Sector).where(Sector.data_mode == data_mode, Sector.trade_date == trade_date)).all())
    signals = list(db.scalars(_select(Signal).where(Signal.run_id == run.id).order_by(Signal.rank)).all()) if run else []
    top = [s for s in signals if s.tier in ("core", "watch", "candidate") and s.rank > 0][:6]
    news_count = db.query(News).filter(News.data_mode == data_mode, News.trade_date == trade_date).count()
    alerts_count = db.query(AnomalyEvent).filter(AnomalyEvent.data_mode == data_mode, AnomalyEvent.trade_date == trade_date, AnomalyEvent.status == "verified").count()
    idx_text = "、".join(f"{i.name} {i.pct_chg:+.2f}%" for i in indices[:4]) if indices else "暂无指数数据"
    top_secs = sorted(sectors, key=lambda s: s.pct_chg, reverse=True)[:3]
    stats = (run.summary or {}).get("market_stats", {}) if run else {}
    summary = f"{trade_date} 主要指数：{idx_text}。两市涨停 {stats.get('limit_up', '--')} 家、跌停 {stats.get('limit_down', '--')} 家，炸板率 {stats.get('broken_rate', '--')}%，最高 {stats.get('max_board', '--')} 板，情绪阶段为「{(run.regime_name if run else '待计算')}」。"
    payload = {
        "trade_date": trade_date, "headline": f"{trade_date} 复盘：{('、'.join(s.name for s in top_secs[:2]) + '领涨，') if top_secs else ''}情绪阶段「{(run.regime_name if run else '待计算')}」",
        "market_summary": summary,
        "hot_sectors": [f"{s.name} {s.pct_chg:+.2f}%（涨停 {s.limit_up_count} 家）" for s in top_secs],
        "watch_points": [f"{s.stock_name}（{s.code}）{s.tier} · 评分 {s.score:.1f} · 置信度 {s.confidence:.1f}%" for s in [x for x in signals if x.rank > 0][:5]],
        "risk_alerts": ["行情主辅源冲突标的已隔离，不进入榜单", f"今日核验有效异动 {alerts_count} 条，资讯 {news_count} 条（含待确认与已撤回）"],
        "strategy_note": f"当前策略版本 {run.strategy_version if run else '--'}，市场状态「{(run.regime_name if run else '--')}」；核心 {((run.summary or {}).get('counts', {}).get('core', 0) if run else 0)} 只，观察 {((run.summary or {}).get('counts', {}).get('watch', 0) if run else 0)} 只，仅作研究跟踪。",
        "disclaimer": DISCLAIMER,
    }
    res = run_task(db, "ai.daily_brief", payload, related_object=trade_date, operator=operator, use_cache=True)
    brief = {"data": res["data"], "meta": {k: res.get(k) for k in ("status", "degraded", "provider", "model", "prompt_version", "call_id", "label", "cache_hit", "error_code")},
             "generated_at": now_iso(), "trade_date": trade_date}
    if save:
        from ..db import set_setting
        set_setting(db, "daily_brief", brief, actor=operator)
    return brief


def test_provider(db: Session, provider: AIProvider, operator: str = "system") -> dict:
    started = time.perf_counter()
    if provider.provider_type == "mock" or provider.key_source == "mock" or provider.base_url.startswith("mock://"):
        provider.health = "healthy"
        provider.last_test_at = now_iso()
        provider.last_latency_ms = 24
        provider.last_error = ""
        db.add(AICall(id="call_" + uuid.uuid4().hex[:14], trace_id="tr_" + uuid.uuid4().hex[:10], task="ai.provider_test",
                      provider_id=provider.id, provider_name=provider.name, model=provider.default_model, prompt_version="",
                      status="ok", latency_ms=24, prompt_tokens=12, completion_tokens=8, cost=0.0, degraded=False,
                      output_preview="Mock 提供方自检通过（不访问外部网络）", operator=operator, data_mode=get_data_mode(db)))
        return {"ok": True, "mode": "mock", "latency_ms": 24, "message": "演示 Mock 提供方可用，未访问外部网络", "error": ""}
    key = decrypt_secret(provider.api_key_cipher)
    if not provider.base_url:
        provider.health = "unavailable"; provider.last_error = "Base URL 为空"; provider.last_test_at = now_iso(); db.flush()
        return {"ok": False, "mode": "real", "latency_ms": 0, "message": "连通性测试失败", "error": "Base URL 为空"}
    if not key:
        provider.health = "unconfigured"; provider.last_error = "未配置 API Key"; provider.last_test_at = now_iso(); db.flush()
        return {"ok": False, "mode": "real", "latency_ms": 0, "message": "未配置 API Key，无法进行真实连通性测试", "error": "missing_api_key"}
    url = _base_url_chat(provider.base_url)
    body = {"model": provider.default_model, "messages": [{"role": "user", "content": "请仅回复 OK"}], "max_tokens": 8, "temperature": 0}
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    headers.update(provider.extra_headers or {})
    ok = False; err = ""; http_status = 0; latency = 0; preview = ""
    try:
        with httpx.Client(timeout=min(float(provider.timeout_s), 20.0)) as client:
            r = client.post(url, json=body, headers=headers)
        latency = int((time.perf_counter() - started) * 1000)
        http_status = r.status_code
        if r.status_code < 400:
            data = r.json()
            preview = ((((data.get("choices") or [{}])[0].get("message") or {}).get("content")) or "")[:100]
            ok = True
        else:
            err = redact_text(f"HTTP {r.status_code}: {r.text[:200]}")
    except httpx.TimeoutException:
        err = "连接超时"; latency = int((time.perf_counter() - started) * 1000)
    except Exception as exc:
        err = redact_text(f"{type(exc).__name__}: {exc}")[:240]; latency = int((time.perf_counter() - started) * 1000)
    provider.health = "healthy" if ok else "unavailable"
    provider.last_test_at = now_iso()
    provider.last_latency_ms = latency
    provider.last_error = "" if ok else err
    db.add(AICall(id="call_" + uuid.uuid4().hex[:14], trace_id="tr_" + uuid.uuid4().hex[:10], task="ai.provider_test",
                  provider_id=provider.id, provider_name=provider.name, model=provider.default_model, prompt_version="",
                  status="ok" if ok else "failed", http_status=http_status, latency_ms=latency, degraded=not ok,
                  error_code="" if ok else "connection_failed", error_message="" if ok else err, output_preview=preview,
                  operator=operator, data_mode=get_data_mode(db)))
    db.flush()
    return {"ok": ok, "mode": "real", "latency_ms": latency, "message": "连通性测试成功" if ok else "连通性测试失败", "error": err, "preview": preview}


def usage_summary(db: Session) -> dict:
    today_prefix = today_str()
    rows = list(db.scalars(select(AICall).where(AICall.created_at.like(f"{today_prefix}%"))).all())
    total_today = sum(r.cost for r in rows)
    route_limits = {r.task: r for r in db.scalars(select(AIRoute)).all()}
    route_usage = []
    for task, r in route_limits.items():
        used = sum(c.cost for c in rows if c.task == task)
        route_usage.append({"task": task, "name": r.name, "used": round(used, 5), "limit": r.daily_budget, "calls": sum(1 for c in rows if c.task == task)})
    providers = []
    for p in db.scalars(select(AIProvider)).all():
        used = sum(c.cost for c in rows if c.provider_id == p.id)
        providers.append({"id": p.id, "name": p.name, "used": round(used, 5), "limit": p.daily_budget, "calls": sum(1 for c in rows if c.provider_id == p.id)})
    return {"date": today_prefix, "total_used": round(total_today, 5), "global_budget": float(get_setting(db, "ai_daily_budget_usd", AI_DAILY_BUDGET_USD)),
            "routes": route_usage, "providers": providers, "calls_today": len(rows),
            "success_today": sum(1 for r in rows if r.status == "ok"), "degraded_today": sum(1 for r in rows if r.degraded)}
