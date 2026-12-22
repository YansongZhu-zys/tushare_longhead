from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import (
    EASTMONEY_ENABLED, TENCENT_ENABLED, TUSHARE_API_URL, TUSHARE_ENABLED, TUSHARE_TOKEN,
    compact_date, decrypt_secret, iso_date, mcp_effective_url, mcp_public_url, now_bj, now_iso, redact_text,
)
from ..db import add_audit, get_data_mode, get_setting, session_scope, set_setting
from ..models import (
    AIProvider, DataSource, IndexQuote, LhbRecord, LhbSeat, MCPServer, MCPCall, Quote, Sector, Setting, Stock, ValidationRecord,
)
from .mcp_client import MCPClient, MCPError
from .verification import aggregate_status, verify_pair

# MCP tool coverage mapping shared by the connector status page, configs/mcp_coverage.json and README.
MCP_COVERAGE: dict[str, dict[str, Any]] = {
    "交易日历": {"tools": ["trade_cal"], "fields": ["cal_date", "is_open"], "used_for": "确定最新交易日与补数窗口"},
    "指数": {"tools": ["index_daily", "index_basic", "index_dailybasic", "rt_idx_min_daily"], "fields": ["close", "open", "high", "low", "pre_close", "pct_chg", "vol", "amount"], "used_for": "真实模式指数行情、历史轨迹与交叉验证"},
    "板块": {"tools": ["dc_index", "dc_daily", "dc_member", "ths_index", "ths_daily", "moneyflow_ind_dc"], "fields": ["ts_code", "name", "pct_change", "up_num", "down_num", "leading", "leading_code", "turnover_rate"], "used_for": "真实模式行业/概念板块、成分股与领涨股"},
    "个股": {"tools": ["stock_basic", "daily", "daily_basic", "stk_limit", "rt_min_daily", "moneyflow"], "fields": ["close", "pct_chg", "amount", "vol", "turnover_rate", "volume_ratio", "pe", "pb", "total_mv", "circ_mv"], "used_for": "自选与涨停股日线、每日指标与实时快照"},
    "龙虎榜": {"tools": ["top_list", "top_inst", "hm_detail"], "fields": ["l_buy", "l_sell", "net_amount", "exalter", "buy", "sell", "side", "reason"], "used_for": "真实模式龙虎榜记录与买卖席位"},
    "连板梯队": {"tools": ["limit_list_d", "limit_step", "limit_list_ths", "kpl_list", "limit_cpt_list"], "fields": ["limit_times", "limit", "up_stat", "first_time", "last_time", "open_times", "fd_amount"], "used_for": "真实模式涨停/炸板/跌停与连板高度"},
    "异动与资金": {"tools": ["moneyflow_dc", "moneyflow_ths", "moneyflow_mkt_dc", "kpl_list"], "fields": ["net_amount", "buy_elg_amount", "sell_elg_amount"], "used_for": "资金流与盘中异动辅助（真实模式默认规则未启用）"},
    "新闻公告": {"tools": ["news", "major_news", "anns_d", "cctv_news", "idx_anns"], "fields": ["title", "content", "pub_time", "src"], "used_for": "真实资讯（当前 MCP 令牌无 news 权限，待配置）"},
    "停复牌": {"tools": ["suspend_d"], "fields": ["ts_code", "suspend_type", "suspend_date"], "used_for": "停复牌校验（结构已保留，真实模式暂未拉取）"},
}

REAL_WATCHLIST = [
    ("600519.SH", "贵州茅台", "食品饮料", "MAIN"),
    ("300750.SZ", "宁德时代", "电池", "GEM"),
    ("688981.SH", "中芯国际", "半导体", "STAR"),
    ("002594.SZ", "比亚迪", "汽车整车", "MAIN"),
    ("601318.SH", "中国平安", "保险", "MAIN"),
    ("000001.SZ", "平安银行", "银行", "MAIN"),
    ("600036.SH", "招商银行", "银行", "MAIN"),
    ("000858.SZ", "五粮液", "食品饮料", "MAIN"),
    ("601899.SH", "紫金矿业", "有色金属", "MAIN"),
    ("688256.SH", "寒武纪", "半导体", "STAR"),
    ("600030.SH", "中信证券", "证券", "MAIN"),
    ("002230.SZ", "科大讯飞", "软件服务", "MAIN"),
]

INDEX_CODE_TO_TS = {
    "000001": "000001.SH", "399001": "399001.SZ", "399006": "399006.SZ",
    "000688": "000688.SH", "000300": "000300.SH", "000852": "000852.SH",
}
INDEX_DISPLAY = [
    ("000001.SH", "上证指数"), ("399001.SZ", "深证成指"), ("399006.SZ", "创业板指"),
    ("000688.SH", "科创50"), ("000300.SH", "沪深300"), ("000852.SH", "中证1000"),
]

_client_lock = threading.Lock()
_mcp_client: MCPClient | None = None


def mcp_status_dict(row: MCPServer | None) -> dict:
    if row is None:
        return {"status": "untested", "tool_count": 0, "connected": False}
    return {
        "id": row.id, "name": row.name, "transport": row.transport, "base_url": row.base_url,
        "token_present": row.token_present, "token_mask": row.token_mask, "enabled": row.enabled,
        "status": row.status, "connected": row.status == "connected", "tool_count": row.tool_count,
        "capabilities": row.capabilities, "protocol_version": row.protocol_version, "server_info": row.server_info,
        "last_test_at": row.last_test_at, "last_call_at": row.last_call_at, "last_latency_ms": row.last_latency_ms,
        "last_error": row.last_error, "updated_at": row.updated_at,
    }


def _ensure_mcp_row(db: Session) -> MCPServer:
    row = db.get(MCPServer, "tushareMcp")
    if row is None:
        row = MCPServer(id="tushareMcp", name="Tushare 官方 MCP（首选数据通道）", transport="streamable_http",
                        base_url=mcp_public_url(), token_present=bool(mcp_effective_url().split("token=")[-1]) if "token=" in mcp_effective_url() else False,
                        enabled=True, is_default=True, status="untested")
        db.add(row)
    return row


def _store_mcp_state(db: Session, row: MCPServer, client: MCPClient, tools: list[dict]) -> None:
    names = [str(t.get("name")) for t in tools]
    caps: dict[str, Any] = {}
    for cat, spec in MCP_COVERAGE.items():
        present = [t for t in spec["tools"] if t in names]
        missing = [t for t in spec["tools"] if t not in names]
        caps[cat] = {"covered": bool(present), "tools": present, "missing": missing, "fields": spec["fields"], "used_for": spec["used_for"]}
    tools_brief = []
    for t in tools:
        desc = str(t.get("description") or "").strip().splitlines()[0] if t.get("description") else ""
        tools_brief.append({"name": t.get("name"), "description": desc[:140],
                            "properties": list(((t.get("inputSchema") or {}).get("properties") or {}).keys())[:12]})
    row.name = "Tushare 官方 MCP（首选数据通道）"
    row.transport = client.transport
    row.base_url = mcp_public_url()
    row.token_present = bool(client.token_mask)
    row.token_mask = client.token_mask
    row.tool_count = len(tools)
    row.tools = tools_brief
    row.capabilities = caps
    row.protocol_version = client.protocol_version
    row.server_info = client.server_info
    row.status = "connected"
    row.last_test_at = now_iso()
    row.last_latency_ms = client.last_latency_ms
    row.last_error = ""
    row.updated_at = now_iso()


def connect_mcp(db: Session, force: bool = False) -> tuple[bool, str]:
    """Initialize MCP, list tools, persist status. Never logs or returns the token."""
    global _mcp_client
    row = _ensure_mcp_row(db)
    if not row.enabled:
        row.status = "disabled"
        row.last_error = "MCP 已在配置中禁用"
        return False, row.last_error
    with _client_lock:
        if force and _mcp_client is not None:
            _mcp_client.close()
            _mcp_client = None
        try:
            started = time.perf_counter()
            if _mcp_client is None:
                _mcp_client = MCPClient(mcp_effective_url(), timeout_s=20.0, transport="auto")
                _mcp_client.initialize()
                tools = _mcp_client.list_tools()
                _store_mcp_state(db, row, _mcp_client, tools)
                db.add(MCPCall(id="mcp_" + uuid.uuid4().hex[:14], server_id="tushareMcp", tool="tools/list", arguments_preview={},
                               purpose="connect", status="ok", latency_ms=int((time.perf_counter() - started) * 1000), rows=len(tools), data_mode="live"))
                db.flush()
            else:
                row.status = "connected"
                row.last_test_at = now_iso()
                row.last_latency_ms = _mcp_client.last_latency_ms
            _update_ds_mcp(db, row)
            return True, ""
        except Exception as exc:
            msg = redact_text(f"{type(exc).__name__}: {exc}")[:300]
            if _mcp_client is not None:
                try:
                    _mcp_client.close()
                except Exception:
                    pass
                _mcp_client = None
            row.status = "unavailable"
            row.last_test_at = now_iso()
            row.last_error = msg
            row.updated_at = now_iso()
            db.add(MCPCall(id="mcp_" + uuid.uuid4().hex[:14], server_id="tushareMcp", tool="tools/list", arguments_preview={},
                           purpose="connect", status="error", latency_ms=0, rows=0, error=msg, data_mode="live"))
            _update_ds_mcp(db, row)
            db.flush()
            return False, msg


def _update_ds_mcp(db: Session, row: MCPServer) -> None:
    ds = db.get(DataSource, "tushare_mcp")
    if ds is None:
        ds = DataSource(id="tushare_mcp", name="Tushare 官方 MCP", adapter="mcp", role="primary", priority=1)
        db.add(ds)
    ds.enabled = row.enabled
    ds.status = row.status
    ds.health = "healthy" if row.status == "connected" else "unavailable"
    ds.capabilities = {k: v["covered"] for k, v in (row.capabilities or {}).items()} or {"指数": True, "板块": True, "个股": True, "龙虎榜": True, "连板梯队": True}
    ds.config = {"url": row.base_url, "transport": row.transport, "tool_count": row.tool_count, "protocol": row.protocol_version, "note": "首选数据通道；令牌仅存储于本地 .env，不写入数据库与日志"}
    ds.credential_mask = row.token_mask or "未配置"
    ds.credential_source = "env"
    ds.last_success_at = row.last_call_at or row.last_test_at
    ds.last_test_at = row.last_test_at
    ds.last_error = row.last_error
    ds.latency_ms = row.last_latency_ms
    ds.updated_at = now_iso()


def mcp_call(db: Session, tool: str, arguments: dict, purpose: str = "", data_mode: str = "live") -> Any:
    global _mcp_client
    row = _ensure_mcp_row(db)
    if not row.enabled:
        raise MCPError("MCP 已禁用")
    with _client_lock:
        started = time.perf_counter()
        try:
            if _mcp_client is None:
                _mcp_client = MCPClient(mcp_effective_url(), timeout_s=20.0, transport="auto")
                _mcp_client.initialize()
            result = _mcp_client.call_tool(tool, arguments)
            latency = int((time.perf_counter() - started) * 1000)
            rows = len(result) if isinstance(result, list) else (len(result.get("items", [])) if isinstance(result, dict) and isinstance(result.get("items"), list) else 0)
            db.add(MCPCall(id="mcp_" + uuid.uuid4().hex[:14], server_id="tushareMcp", tool=tool, arguments_preview={k: v for k, v in arguments.items() if k.lower() not in ("token", "api_key")},
                           purpose=purpose, status="ok", latency_ms=latency, rows=rows, data_mode=data_mode))
            row.status = "connected"
            row.last_call_at = now_iso()
            row.last_latency_ms = latency
            row.last_error = ""
            db.flush()
            return result
        except Exception as exc:
            latency = int((time.perf_counter() - started) * 1000)
            msg = redact_text(f"{type(exc).__name__}: {exc}")[:300]
            is_tool_permission = "工具执行失败" in msg or "API 错误" in msg or "权限" in msg
            db.add(MCPCall(id="mcp_" + uuid.uuid4().hex[:14], server_id="tushareMcp", tool=tool, arguments_preview={k: v for k, v in arguments.items() if k.lower() not in ("token", "api_key")},
                           purpose=purpose, status="permission_denied" if is_tool_permission else "error", latency_ms=latency, rows=0,
                           error=msg, data_mode=data_mode))
            row.last_call_at = now_iso()
            row.last_error = msg
            if not is_tool_permission:
                row.status = "unavailable"
                if _mcp_client is not None:
                    try:
                        _mcp_client.close()
                    except Exception:
                        pass
                    _mcp_client = None
            db.flush()
            raise MCPError(msg)


# ---------------- public source adapters ----------------

def _tencent_symbol(ts_code: str) -> str:
    code, _, ex = ts_code.partition(".")
    if ex == "SH":
        return "sh" + code
    if ex == "SZ":
        return "sz" + code
    if ex == "BJ":
        return "bj" + code
    return "sh" + code


def _parse_tencent_time(raw: str) -> tuple[str, str]:
    try:
        dt = datetime.strptime(raw, "%Y%m%d%H%M%S").replace(tzinfo=now_bj().tzinfo)
        return dt.strftime("%Y-%m-%d"), dt.isoformat(timespec="seconds")
    except Exception:
        return "", ""


def fetch_tencent_quotes(ts_codes: list[str]) -> dict[str, dict]:
    """Fetch real-time snapshots from Tencent's public quote endpoint. Returns {} on network failure."""
    if not TENCENT_ENABLED or not ts_codes:
        return {}
    out: dict[str, dict] = {}
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Referer": "https://gu.qq.com/"}
    unique = list(dict.fromkeys(ts_codes))
    for i in range(0, len(unique), 50):
        chunk = unique[i:i + 50]
        syms = ",".join(_tencent_symbol(c) for c in chunk)
        try:
            with httpx.Client(timeout=8.0) as client:
                resp = client.get("https://qt.gtimg.cn/q=" + syms, headers=headers)
            resp.encoding = "gbk"
            text = resp.text
        except Exception:
            continue
        for line in text.split(";"):
            line = line.strip()
            if not line.startswith("v_") or '="' not in line:
                continue
            body = line.split('="', 1)[1].rsplit('"', 1)[0]
            f = body.split("~")
            if len(f) < 58:
                continue
            try:
                raw_time = f[30]
                date_s, as_of = _parse_tencent_time(raw_time)
                code = f[2]
                ex = "SH" if line.startswith("v_sh") else ("SZ" if line.startswith("v_sz") else "BJ")
                ts_code = f"{code}.{ex}"
                price = float(f[3] or 0)
                prev_close = float(f[4] or 0)
                amount = float(f[57] or 0) * 10000.0 if f[57] else float(f[37] or 0) * 10000.0
                vol_lots = float(f[6] or 0)
                out[ts_code] = {
                    "ts_code": ts_code, "name": f[1].replace(" ", ""), "price": price, "prev_close": prev_close,
                    "open": float(f[5] or 0), "high": float(f[33] or 0), "low": float(f[34] or 0),
                    "change": float(f[31] or 0), "pct_chg": float(f[32] or 0), "volume": vol_lots * 100.0,
                    "amount": amount, "turnover": float(f[38] or 0), "pe": float(f[39] or 0), "pb": float(f[46] or 0),
                    "float_mv": float(f[44] or 0) * 1e8, "total_mv": float(f[45] or 0) * 1e8,
                    "limit_up": float(f[47] or 0) if float(f[47] or 0) > 0 else 0.0,
                    "limit_down": float(f[48] or 0) if float(f[48] or 0) > 0 else 0.0,
                    "volume_ratio": float(f[49] or 0), "amplitude": float(f[43] or 0),
                    "date": date_s, "as_of": as_of, "raw_time": raw_time,
                }
            except Exception:
                continue
    return out


def tushare_rest_call(api_name: str, params: dict, fields: list[str], db: Session | None = None) -> list[dict]:
    """Tushare Pro REST fallback; token comes from env or encrypted data-source credential."""
    token = TUSHARE_TOKEN
    if not token and db is not None:
        ds = db.get(DataSource, "tushare_rest")
        if ds and ds.credential_cipher:
            token = decrypt_secret(ds.credential_cipher)
    if not token:
        raise RuntimeError("Tushare REST 未配置令牌")
    payload = {"api_name": api_name, "token": token, "params": params, "fields": ",".join(fields)}
    with httpx.Client(timeout=15.0) as client:
        resp = client.post(TUSHARE_API_URL, json=payload)
    data = resp.json()
    if data.get("code") != 0:
        raise RuntimeError(redact_text(str(data.get("msg") or "Tushare REST 错误"))[:200])
    fields_out = data.get("data", {}).get("fields", [])
    items = data.get("data", {}).get("items", [])
    return [dict(zip(fields_out, row)) for row in items]


def _resolve_trade_date(db: Session) -> str:
    today = now_bj().strftime("%Y%m%d")
    start = (now_bj() - timedelta(days=18)).strftime("%Y%m%d")
    try:
        rows = mcp_call(db, "trade_cal", {"exchange": "SSE", "start_date": start, "end_date": today, "is_open": "1"}, "real.trade_cal")
        dates = sorted(str(r.get("cal_date")) for r in (rows or []) if r.get("cal_date") and str(r.get("cal_date")) <= today)
        if dates:
            return dates[-1]
    except Exception:
        pass
    return today


def _fmt_time(raw: Any) -> str:
    s = str(raw or "")
    if len(s) >= 6 and s[:6].isdigit():
        return f"{s[0:2]}:{s[2:4]}:{s[4:6]}"
    return s[:8]


def _num(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except Exception:
        return default


def _upsert_source(db: Session, sid: str, name: str, adapter: str, role: str, priority: int, status: str, health: str,
                   capabilities: dict, config: dict, mask: str = "", source: str = "none", latency: int = 0, error: str = "", success: bool = False) -> None:
    ds = db.get(DataSource, sid)
    if ds is None:
        ds = DataSource(id=sid, name=name, adapter=adapter, role=role, priority=priority)
        db.add(ds)
    ds.name = name
    ds.adapter = adapter
    ds.role = role
    ds.priority = priority
    ds.status = status
    ds.health = health
    ds.capabilities = capabilities
    ds.config = config
    ds.credential_mask = mask
    ds.credential_source = source
    ds.last_test_at = now_iso()
    ds.latency_ms = latency
    ds.last_error = error
    if success:
        ds.last_success_at = now_iso()
    ds.updated_at = now_iso()


def _spark_from_rows(rows: list[dict], current: float) -> list[float]:
    closes = [_num(r.get("close")) for r in rows if _num(r.get("close")) > 0]
    out = closes[-10:] if closes else []
    if not out:
        out = [current * (1 - 0.002 * i) for i in range(8, 0, -1)] + [current]
    return [round(x, 2) for x in out]


def sync_live(db: Session, force: bool = True) -> dict:
    """Pull real data from Tushare MCP (preferred) + Tencent public quotes, cross-validate and store under data_mode='live'."""
    started = time.perf_counter()
    errors: list[str] = []
    # ensure MCP connected (tools/list already tested)
    mcp_row = _ensure_mcp_row(db)
    if mcp_row.status != "connected":
        ok, err = connect_mcp(db)
        if not ok:
            errors.append("MCP 连接不可用：" + err)
    trade_date = iso_date(_resolve_trade_date(db))
    compact = compact_date(trade_date)
    # 1) indices from MCP (with recent history for sparkline)
    start_hist = compact_date((datetime.strptime(trade_date, "%Y-%m-%d") - timedelta(days=12)).strftime("%Y-%m-%d"))
    mcp_index_rows: dict[str, dict] = {}
    mcp_index_hist: dict[str, list[dict]] = {}
    for ts_code, name in INDEX_DISPLAY:
        try:
            rows = mcp_call(db, "index_daily", {"ts_code": ts_code, "start_date": start_hist, "end_date": compact}, "real.indices") or []
            hist = sorted([r for r in rows if isinstance(r, dict)], key=lambda r: str(r.get("trade_date")))
            mcp_index_hist[ts_code] = hist
            row = next((r for r in hist if str(r.get("trade_date")) == compact), hist[-1] if hist else None)
            if row:
                mcp_index_rows[ts_code] = row
        except Exception as exc:
            errors.append(f"index_daily {ts_code}: {redact_text(str(exc))[:120]}")
    if not mcp_index_rows:
        # Tushare REST fallback if token is configured
        for ts_code, name in INDEX_DISPLAY:
            try:
                rows = tushare_rest_call("index_daily", {"ts_code": ts_code, "start_date": start_hist, "end_date": compact},
                                         ["ts_code", "trade_date", "close", "open", "high", "low", "pre_close", "change", "pct_chg", "vol", "amount"], db)
                hist = sorted(rows, key=lambda r: str(r.get("trade_date")))
                mcp_index_hist[ts_code] = hist
                row = next((r for r in hist if str(r.get("trade_date")) == compact), hist[-1] if hist else None)
                if row:
                    mcp_index_rows[ts_code] = row
            except Exception as exc:
                errors.append(f"REST index_daily {ts_code}: {str(exc)[:100]}")
    # 2) sectors from MCP dc_index (industry + concept)
    dc_rows: list[dict] = []
    for idx_type in ("行业板块", "概念板块"):
        try:
            rows = mcp_call(db, "dc_index", {"trade_date": compact, "idx_type": idx_type}, "real.sectors") or []
            for r in rows:
                if isinstance(r, dict):
                    r = dict(r)
                    r["_query_type"] = idx_type
                    dc_rows.append(r)
        except Exception as exc:
            errors.append(f"dc_index {idx_type}: {redact_text(str(exc))[:120]}")
    # Prefer level 1/2 for readability; fall back to all
    primary = [r for r in dc_rows if "三级" not in str(r.get("level") or "") and "三级" not in str(r.get("name") or "")]
    pool = primary if len(primary) >= 16 else dc_rows
    industry = sorted([r for r in pool if r.get("_query_type") == "行业板块"], key=lambda r: _num(r.get("pct_change")), reverse=True)
    concept = sorted([r for r in pool if r.get("_query_type") == "概念板块"], key=lambda r: _num(r.get("pct_change")), reverse=True)
    selected: list[dict] = []
    seen_codes: set[str] = set()

    def add_sec(r: dict) -> None:
        code = str(r.get("ts_code") or "")
        if code and code not in seen_codes and len(selected) < 8:
            seen_codes.add(code)
            selected.append(r)

    for r in industry[:5]:
        add_sec(r)
    for r in concept[:3]:
        add_sec(r)
    for r in industry[-2:]:
        add_sec(r)
    # 3) members of selected sectors
    members_by_sector: dict[str, list[dict]] = {}
    member_to_sector: dict[str, str] = {}
    if selected:
        try:
            all_members = mcp_call(db, "dc_member", {"trade_date": compact}, "real.sector_members") or []
            wanted = {str(r.get("ts_code")) for r in selected}
            for m in all_members:
                if not isinstance(m, dict):
                    continue
                if str(m.get("ts_code")) in wanted:
                    members_by_sector.setdefault(str(m.get("ts_code")), []).append({"ts_code": m.get("con_code"), "name": m.get("name")})
                    member_to_sector.setdefault(str(m.get("con_code")), str(m.get("ts_code")))
        except Exception as exc:
            errors.append(f"dc_member: {redact_text(str(exc))[:120]}")
    # 4) limit lists
    limit_up_rows: list[dict] = []
    broken_rows: list[dict] = []
    limit_down_rows: list[dict] = []
    limit_step_rows: list[dict] = []
    for ltype, target in (("U", limit_up_rows), ("Z", broken_rows), ("D", limit_down_rows)):
        try:
            rows = mcp_call(db, "limit_list_d", {"trade_date": compact, "limit_type": ltype}, "real.limit_ladder") or []
            target.extend([r for r in rows if isinstance(r, dict)])
        except Exception as exc:
            errors.append(f"limit_list_d {ltype}: {redact_text(str(exc))[:120]}")
    try:
        limit_step_rows = [r for r in (mcp_call(db, "limit_step", {"trade_date": compact}, "real.limit_ladder") or []) if isinstance(r, dict)]
    except Exception as exc:
        errors.append(f"limit_step: {redact_text(str(exc))[:100]}")
    # 5) LHB
    top_list_rows: list[dict] = []
    top_inst_rows: list[dict] = []
    try:
        top_list_rows = [r for r in (mcp_call(db, "top_list", {"trade_date": compact}, "real.lhb") or []) if isinstance(r, dict)]
    except Exception as exc:
        errors.append(f"top_list: {redact_text(str(exc))[:120]}")
    if top_list_rows:
        try:
            top_inst_rows = [r for r in (mcp_call(db, "top_inst", {"trade_date": compact}, "real.lhb_seats") or []) if isinstance(r, dict)]
        except Exception as exc:
            errors.append(f"top_inst: {redact_text(str(exc))[:100]}")
    # 6) watchlist MCP daily + daily_basic
    watch_codes = [w[0] for w in REAL_WATCHLIST]
    mcp_stock_daily: dict[str, dict] = {}
    mcp_stock_basic: dict[str, dict] = {}
    for ts_code in watch_codes:
        try:
            rows = mcp_call(db, "daily", {"ts_code": ts_code, "trade_date": compact}, "real.stocks") or []
            row = next((r for r in rows if isinstance(r, dict) and str(r.get("trade_date")) == compact), None)
            if row:
                mcp_stock_daily[ts_code] = row
        except Exception as exc:
            errors.append(f"daily {ts_code}: {redact_text(str(exc))[:100]}")
        try:
            rows = mcp_call(db, "daily_basic", {"ts_code": ts_code, "trade_date": compact}, "real.stock_basic") or []
            row = next((r for r in rows if isinstance(r, dict) and str(r.get("trade_date")) == compact), None)
            if row:
                mcp_stock_basic[ts_code] = row
        except Exception as exc:
            errors.append(f"daily_basic {ts_code}: {redact_text(str(exc))[:80]}")
    # 7) Tencent real-time quotes for indices + watchlist + all limit/broken/down stocks
    extra_codes = [str(r.get("ts_code")) for r in (limit_up_rows + broken_rows + limit_down_rows) if r.get("ts_code")]
    tencent = fetch_tencent_quotes([c for c, _ in INDEX_DISPLAY] + watch_codes + extra_codes)
    if not tencent:
        errors.append("腾讯公开行情源不可用（qt.gtimg.cn 未返回数据）")
    # if no MCP index data and no Tencent data, fail without touching demo tables
    if not mcp_index_rows and not tencent:
        reset_live_source_status(db, connected=False, errors=errors)
        db.commit()
        return {"ok": False, "trade_date": trade_date, "errors": errors, "message": "真实数据源均不可用，已保持演示数据，不影响服务"}

    # ----- persist under live mode (never touches demo rows) -----
    db.query(Quote).filter(Quote.data_mode == "live", Quote.trade_date == trade_date).delete()
    db.query(IndexQuote).filter(IndexQuote.data_mode == "live", IndexQuote.trade_date == trade_date).delete()
    db.query(Sector).filter(Sector.data_mode == "live", Sector.trade_date == trade_date).delete()
    db.query(LhbSeat).filter(LhbSeat.record_id.like(f"live:{trade_date}:%")).delete(synchronize_session=False)
    db.query(LhbRecord).filter(LhbRecord.data_mode == "live", LhbRecord.trade_date == trade_date).delete()
    db.query(ValidationRecord).filter(ValidationRecord.data_mode == "live").delete()
    db.query(Stock).filter(Stock.data_mode == "live").delete()
    # 7a) indices
    index_stats = {"verified": 0, "single_source": 0, "conflict": 0}
    for ts_code, name in INDEX_DISPLAY:
        code = ts_code.split(".")[0]
        a = mcp_index_rows.get(ts_code)
        b = tencent.get(ts_code)
        hist = mcp_index_hist.get(ts_code, [])
        a_date = iso_date(str((a or {}).get("trade_date") or "")) if a else ""
        b_date = (b or {}).get("date") or ""
        same_day = bool(a and b and a_date == b_date and b_date == trade_date)
        if a and b and same_day:
            vp = verify_pair("tushare_mcp", _num(a.get("close")), "tencent", b["price"], "price")
            vpct = verify_pair("tushare_mcp", _num(a.get("pct_chg")), "tencent", b["pct_chg"], "pct_chg")
            vamt = verify_pair("tushare_mcp", _num(a.get("amount")) * 1000.0, "tencent", b["amount"], "amount")
            status = aggregate_status([vp["status"], vpct["status"], vamt["status"]])
            price = _num(a.get("close"))
            prev_close = _num(a.get("pre_close")) or (price / (1 + _num(a.get("pct_chg")) / 100) if price else 0)
            open_p = _num(a.get("open")); high = _num(a.get("high")); low = _num(a.get("low"))
            volume = _num(a.get("vol")) * 100.0; amount = _num(a.get("amount")) * 1000.0
            pct = _num(a.get("pct_chg")); change = _num(a.get("change"))
            src_a = {"source": "tushare_mcp", "label": "Tushare MCP", "price": _num(a.get("close")), "pct_chg": _num(a.get("pct_chg")), "amount": _num(a.get("amount")) * 1000.0, "date": a_date, "time": now_iso()}
            src_b = {"source": "tencent", "label": "腾讯行情", "price": b["price"], "pct_chg": b["pct_chg"], "amount": b["amount"], "date": b_date, "time": b["as_of"]}
            validations = [(vp, "price"), (vpct, "pct_chg"), (vamt, "amount")]
        elif b:
            status = "single_source"
            price = b["price"]; prev_close = b["prev_close"]; open_p = b["open"]; high = b["high"]; low = b["low"]
            volume = b["volume"]; amount = b["amount"]; pct = b["pct_chg"]; change = b["change"]
            src_a = {"source": "tushare_mcp", "label": "Tushare MCP", "date": a_date, "price": _num((a or {}).get("close")) if a else None}
            src_b = {"source": "tencent", "label": "腾讯行情", "price": b["price"], "pct_chg": b["pct_chg"], "amount": b["amount"], "date": b_date, "time": b["as_of"]}
            if a:
                validations = [(verify_pair("tushare_mcp", _num(a.get("close")), "tencent", b["price"], "price", stale_a=a_date != b_date, stale_reason=f"MCP 日线日期 {a_date} 与实时行情日期 {b_date} 不一致"), "price")]
            else:
                validations = []
        else:
            status = "single_source"
            price = _num(a.get("close")); prev_close = _num(a.get("pre_close")) or price; open_p = _num(a.get("open")); high = _num(a.get("high")); low = _num(a.get("low"))
            volume = _num(a.get("vol")) * 100.0; amount = _num(a.get("amount")) * 1000.0; pct = _num(a.get("pct_chg")); change = _num(a.get("change"))
            src_a = {"source": "tushare_mcp", "label": "Tushare MCP", "price": price, "pct_chg": pct, "amount": amount, "date": a_date, "time": now_iso()}
            src_b = {}
            validations = []
        index_stats[status] = index_stats.get(status, 0) + 1
        for v, fld in validations:
            db.add(ValidationRecord(data_mode="live", trade_date=trade_date, dataset="index", entity_id=code, entity_name=name, field=fld,
                                    value_a=v["value_a"], value_b=v["value_b"], value_used=v["value_used"], source_a=v["source_a"], source_b=v["source_b"],
                                    status=v["status"], diff=v["diff"], tolerance=v["tolerance"], rule_version="v1.0", as_of=now_iso(), detail=v["detail"]))
        amp = round((high - low) / prev_close * 100, 2) if prev_close else 0.0
        db.add(IndexQuote(id=f"live:{trade_date}:{ts_code}", data_mode="live", trade_date=trade_date, code=code, name=name,
                          price=round(price, 2), prev_close=round(prev_close, 2), open=round(open_p, 2), high=round(high, 2), low=round(low, 2),
                          change=round(change, 2), pct_chg=round(pct, 2), volume=round(volume), amount=round(amount, 2), amplitude=amp,
                          status=status, source_a=src_a, source_b=src_b, spark=_spark_from_rows(hist, price), as_of=now_bp(b),
                          session="eod" if (b and b_date == trade_date and str((b or {}).get("raw_time", ""))[8:12] >= "1500") else "intraday", updated_at=now_iso()))
    # 7b) sectors
    for r in selected:
        code = str(r.get("ts_code") or "")
        pct = round(_num(r.get("pct_change")), 2)
        up = int(_num(r.get("up_num"))); down = int(_num(r.get("down_num")))
        members = members_by_sector.get(code, [])
        heat = max(0.0, min(100.0, 50 + pct * 8 + (up / max(up + down, 1) - 0.5) * 40))
        db.add(Sector(id=f"live:{trade_date}:{code}", data_mode="live", trade_date=trade_date, code=code, name=str(r.get("name") or ""),
                      type="industry" if r.get("_query_type") == "行业板块" else "concept", pct_chg=pct, amount=0.0, turnover=round(_num(r.get("turnover_rate")), 2),
                      up_count=up, down_count=down, limit_up_count=0, member_count=len(members), leader_code=str(r.get("leading_code") or ""),
                      leader_name=str(r.get("leading") or "").replace(" ", ""), leader_pct=round(_num(r.get("leading_pct")), 2),
                      status="single_source", heat=round(heat, 1), spark=[round(1000 * (1 + pct * i / 100 / 24), 2) for i in range(1, 8)] + [round(1000 * (1 + pct / 100), 2)],
                      flow_net=None, note=f"Tushare MCP dc_index 单源（{r.get('level') or r.get('_query_type')}）；成交额与涨停家数未在真实模式映射", as_of=now_iso(), updated_at=now_iso()))
    set_setting(db, "live_sector_members", {code: members[:80] for code, members in members_by_sector.items()}, "real_sync")
    # 7c) stocks + quotes
    limit_by_code: dict[str, dict] = {}
    for r in limit_up_rows:
        limit_by_code[str(r.get("ts_code")).split(".")[0]] = r
    broken_by_code = {str(r.get("ts_code")).split(".")[0]: r for r in broken_rows}
    down_by_code = {str(r.get("ts_code")).split(".")[0]: r for r in limit_down_rows}
    watch_meta = {w[0]: {"name": w[1], "industry": w[2], "board": w[3]} for w in REAL_WATCHLIST}
    universe: dict[str, dict] = {}
    for ts_code, meta in watch_meta.items():
        code = ts_code.split(".")[0]
        universe[ts_code] = {"ts_code": ts_code, "code": code, "name": meta["name"], "industry": meta["industry"], "board": meta["board"], "source": "watch"}
    for r in limit_up_rows + broken_rows + limit_down_rows:
        ts_code = str(r.get("ts_code") or "")
        if not ts_code:
            continue
        code = ts_code.split(".")[0]
        ex = ts_code.split(".")[-1]
        board = "STAR" if code.startswith("688") else ("GEM" if code.startswith(("300", "301")) else ("BSE" if ex == "BJ" or code.startswith(("8", "4", "9")) else "MAIN"))
        if ts_code not in universe:
            universe[ts_code] = {"ts_code": ts_code, "code": code, "name": str(r.get("name") or code), "industry": str(r.get("industry") or ""), "board": board, "source": "limit"}
    stock_stats = {"verified": 0, "single_source": 0, "conflict": 0}
    for ts_code, meta in universe.items():
        code = meta["code"]
        a_daily = mcp_stock_daily.get(ts_code)
        a_basic = mcp_stock_basic.get(ts_code)
        lim = limit_by_code.get(code)
        brk = broken_by_code.get(code)
        dwn = down_by_code.get(code)
        b = tencent.get(ts_code)
        a_price = a_pct = a_amount = a_volume = a_turnover = a_vol_ratio = a_pe = a_pb = a_total_mv = a_float_mv = 0.0
        a_from = "tushare_mcp"
        has_a = False
        if lim:
            a_price = _num(lim.get("close")); a_pct = _num(lim.get("pct_chg")); a_amount = _num(lim.get("amount")); a_turnover = _num(lim.get("turnover_ratio"))
            a_float_mv = _num(lim.get("float_mv")); a_total_mv = _num(lim.get("total_mv")); has_a = True
        elif brk:
            a_price = _num(brk.get("close")); a_pct = _num(brk.get("pct_chg")); a_amount = _num(brk.get("amount")); a_turnover = _num(brk.get("turnover_ratio")); has_a = True
        elif dwn:
            a_price = _num(dwn.get("close")); a_pct = _num(dwn.get("pct_chg")); a_amount = _num(dwn.get("amount")); a_turnover = _num(dwn.get("turnover_ratio")); has_a = True
        if a_daily:
            a_price = _num(a_daily.get("close")); a_pct = _num(a_daily.get("pct_chg")); a_amount = _num(a_daily.get("amount")) * 1000.0
            a_volume = _num(a_daily.get("vol")) * 100.0; has_a = True
        if a_basic:
            a_turnover = _num(a_basic.get("turnover_rate"), a_turnover); a_vol_ratio = _num(a_basic.get("volume_ratio"))
            a_pe = _num(a_basic.get("pe_ttm") or a_basic.get("pe")); a_pb = _num(a_basic.get("pb"))
            if not a_total_mv:
                a_total_mv = _num(a_basic.get("total_mv")) * 10000.0
            if not a_float_mv:
                a_float_mv = _num(a_basic.get("circ_mv")) * 10000.0
        a_date = iso_date(str((a_daily or lim or brk or dwn or {}).get("trade_date") or "")) if has_a else ""
        if b and not meta.get("name"):
            meta["name"] = b.get("name") or meta["name"]
        b_date = (b or {}).get("date") or ""
        same_day = bool(has_a and b and a_date == b_date and b_date == trade_date)
        validations: list[tuple[dict, str]] = []
        if has_a and b and same_day:
            vp = verify_pair("tushare_mcp", a_price, "tencent", b["price"], "price")
            vpct = verify_pair("tushare_mcp", a_pct, "tencent", b["pct_chg"], "pct_chg")
            vamt = verify_pair("tushare_mcp", a_amount, "tencent", b["amount"], "amount")
            status = aggregate_status([vp["status"], vpct["status"], vamt["status"]])
            validations = [(vp, "price"), (vpct, "pct_chg"), (vamt, "amount")]
            price, pct, amount = a_price, a_pct, a_amount
            prev_close = (price / (1 + pct / 100)) if pct != -100 and price else _num((b or {}).get("prev_close"))
            open_p, high, low = (b or {}).get("open", price), (b or {}).get("high", price), (b or {}).get("low", price)
            volume = (b or {}).get("volume") or a_volume
            turnover = a_turnover or _num((b or {}).get("turnover")); vol_ratio = a_vol_ratio or _num((b or {}).get("volume_ratio"))
            pe, pb = a_pe or _num((b or {}).get("pe")), a_pb or _num((b or {}).get("pb"))
            total_mv, float_mv = (a_total_mv or _num((b or {}).get("total_mv"))), (a_float_mv or _num((b or {}).get("float_mv")))
            src_a = {"source": a_from, "label": "Tushare MCP", "price": round(a_price, 2), "pct_chg": round(a_pct, 2), "amount": round(a_amount, 2), "date": a_date, "time": now_iso()}
            src_b = {"source": "tencent", "label": "腾讯行情", "price": b["price"], "pct_chg": b["pct_chg"], "amount": b["amount"], "date": b_date, "time": b["as_of"]}
        elif b:
            status = "single_source"
            price, pct, amount = b["price"], b["pct_chg"], b["amount"]
            prev_close = b["prev_close"]; open_p, high, low = b["open"], b["high"], b["low"]; volume = b["volume"]
            turnover = _num(b.get("turnover")); vol_ratio = _num(b.get("volume_ratio")); pe, pb = _num(b.get("pe")), _num(b.get("pb"))
            total_mv, float_mv = _num(b.get("total_mv")), _num(b.get("float_mv"))
            src_a = {"source": "tushare_mcp", "label": "Tushare MCP", "price": a_price if has_a else None, "date": a_date, "stale": bool(has_a and a_date != b_date)}
            src_b = {"source": "tencent", "label": "腾讯行情", "price": b["price"], "pct_chg": b["pct_chg"], "amount": b["amount"], "date": b_date, "time": b["as_of"]}
            if has_a:
                vp = verify_pair("tushare_mcp", a_price, "tencent", b["price"], "price", stale_a=a_date != b_date, stale_reason=f"MCP 日线({a_date}) 非当日({b_date})，不用于盘中交叉验证")
                validations = [(vp, "price")]
        elif has_a:
            status = "single_source"
            price, pct, amount = a_price, a_pct, a_amount
            prev_close = (price / (1 + pct / 100)) if pct != -100 and price else price
            open_p = high = low = price; volume = a_volume; turnover = a_turnover; vol_ratio = a_vol_ratio
            pe, pb, total_mv, float_mv = a_pe, a_pb, a_total_mv, a_float_mv
            src_a = {"source": a_from, "label": "Tushare MCP", "price": round(price, 2), "pct_chg": round(pct, 2), "amount": round(amount, 2), "date": a_date, "time": now_iso()}
            src_b = {}
        else:
            continue
        stock_stats[status] = stock_stats.get(status, 0) + 1
        for v, fld in validations:
            db.add(ValidationRecord(data_mode="live", trade_date=trade_date, dataset="stock", entity_id=code, entity_name=meta["name"], field=fld,
                                    value_a=v["value_a"], value_b=v["value_b"], value_used=v["value_used"], source_a=v["source_a"], source_b=v["source_b"],
                                    status=v["status"], diff=v["diff"], tolerance=v["tolerance"], rule_version="v1.0", as_of=now_iso(), detail=v["detail"]))
        is_st = "ST" in meta["name"]
        is_new = False
        limit_state = "sealed" if lim else ("broken" if brk else ("limit_down" if dwn else "normal"))
        board_count = int(_num((lim or brk or {}).get("limit_times"), 1 if lim else 0)) if (lim or brk) else 0
        up_streak = board_count + 1 if lim else 0
        limit_up_price = _num((b or {}).get("limit_up")) or round(prev_close * (1 + (0.05 if is_st else (0.2 if meta["board"] in ("GEM", "STAR") else (0.3 if meta["board"] == "BSE" else 0.1)))), 2)
        limit_down_price = _num((b or {}).get("limit_down")) or round(prev_close * (1 - (0.05 if is_st else (0.2 if meta["board"] in ("GEM", "STAR") else (0.3 if meta["board"] == "BSE" else 0.1)))), 2)
        sector_code = member_to_sector.get(ts_code, "")
        sec_name = ""
        if sector_code:
            sec_match = next((s for s in selected if str(s.get("ts_code")) == sector_code), None)
            sec_name = str((sec_match or {}).get("name") or "")
        if not sec_name:
            sec_name = meta.get("industry") or "未分类"
        first_time = _fmt_time((lim or brk or {}).get("first_time")) if (lim or brk) else ""
        last_time = _fmt_time((lim or brk or {}).get("last_time")) if (lim or brk) else ""
        open_times = int(_num((lim or brk or {}).get("open_times"), 0)) if (lim or brk) else 0
        seal_amount = _num((lim or {}).get("fd_amount")) if lim else 0.0
        note = ""
        if status == "conflict":
            note = "主辅源超出容差，已隔离，不进入正式排名"
        elif status == "single_source":
            note = "仅单源可用（MCP 日线非当日或缺少第二源），按单源降级展示"
        db.add(Stock(id=f"live:{code}", data_mode="live", code=code, ts_code=ts_code, name=meta["name"], pinyin="", exchange=ts_code.split(".")[-1],
                     board=meta["board"], industry=meta.get("industry") or sec_name, sector_code=sector_code, sector_name=sec_name,
                     tags=["真实数据"] + (["涨停"] if lim else []) + (["炸板"] if brk else []) + (["ST"] if is_st else []),
                     list_date="", total_mv=total_mv, float_mv=float_mv, is_st=is_st, status="normal",
                     risk_notes=(["真实数据源单源，尚待第二源交叉验证"] if status == "single_source" else (["主辅源行情冲突，已隔离"] if status == "conflict" else [])),
                     description=f"{meta['name']}（{ts_code}），真实模式数据来自 Tushare MCP 与腾讯公开行情。", updated_at=now_iso()))
        db.add(Quote(data_mode="live", trade_date=trade_date, code=code, ts_code=ts_code, name=meta["name"], sector_code=sector_code, sector_name=sec_name,
                     price=round(price, 2), prev_close=round(prev_close, 2), open=round(open_p, 2), high=round(high, 2), low=round(low, 2),
                     change=round(price - prev_close, 2), pct_chg=round(pct, 2) if (has_a and b and same_day) else round((price / prev_close - 1) * 100, 2) if prev_close else round(pct, 2),
                     volume=round(volume), amount=round(amount, 2), turnover=round(turnover, 2), volume_ratio=round(vol_ratio, 2),
                     amplitude=round((high - low) / prev_close * 100, 2) if prev_close else 0.0, speed=0.0,
                     limit_up=round(limit_up_price, 2), limit_down=round(limit_down_price, 2), limit_state=limit_state, board_count=board_count,
                     first_limit_time=first_time.replace(":", "")[:4], last_limit_time=last_time.replace(":", "")[:4], open_times=open_times,
                     seal_amount=round(seal_amount, 2), status=status, source_a=src_a, source_b=src_b, as_of=now_bp(b), is_suspended=False,
                     is_st=is_st, is_new=is_new, up_streak=up_streak, bid1=price if limit_state == "sealed" else 0.0,
                     ask1=0.0 if limit_state == "sealed" else round(price + 0.01, 2), note=note, updated_at=now_iso()))
    # 7d) LHB records & seats (single source MCP, state honestly marked single_source)
    reason_counter: dict[tuple[str, str], int] = {}
    inst_by_key: dict[tuple[str, str], list[dict]] = {}
    for r in top_inst_rows:
        key = (str(r.get("ts_code")), str(r.get("reason") or ""))
        inst_by_key.setdefault(key, []).append(r)
    lhb_count = 0
    for r in top_list_rows:
        ts_code = str(r.get("ts_code") or "")
        if not ts_code:
            continue
        code = ts_code.split(".")[0]
        reason = str(r.get("reason") or "")
        k = (ts_code, reason)
        # reason code must be unique per stock (a stock can appear on the list for several reasons)
        reason_counter[ts_code] = reason_counter.get(ts_code, 0) + 1
        rcode = f"R{reason_counter[ts_code]}"
        rid = f"live:{trade_date}:{code}:{rcode}"
        seats = inst_by_key.get(k, [])
        inst_net = sum(_num(s.get("net_buy")) for s in seats if "机构专用" in str(s.get("exalter") or ""))
        inst_buy = sum(_num(s.get("buy")) for s in seats if "机构专用" in str(s.get("exalter") or ""))
        inst_sell = sum(_num(s.get("sell")) for s in seats if "机构专用" in str(s.get("exalter") or ""))
        buy_amt, sell_amt, net_amt = _num(r.get("l_buy")), _num(r.get("l_sell")), _num(r.get("net_amount"), _num(r.get("l_buy")) - _num(r.get("l_sell")))
        db.add(LhbRecord(id=rid, data_mode="live", trade_date=trade_date, code=code, name=str(r.get("name") or code), close=_num(r.get("close")),
                         pct_chg=round(_num(r.get("pct_change")), 2), turnover=round(_num(r.get("turnover_rate")), 2), amount=_num(r.get("amount")),
                         reason=reason, reason_code=rcode, buy_amount=buy_amt, sell_amount=sell_amt, net_amount=net_amt,
                         inst_buy=inst_buy, inst_sell=inst_sell, inst_net=inst_net, seat_count=min(len(seats), 10), version="final",
                         status="single_source", source_a={"source": "tushare_mcp", "label": "Tushare MCP top_list", "buy": buy_amt, "sell": sell_amt, "net": net_amt, "time": now_iso()},
                         source_b={}, notes="真实模式：Tushare MCP 单源，暂无第二独立龙虎榜源；不升级为双源已验证", revision={}, as_of=now_iso()))
        buys = sorted([s for s in seats if _num(s.get("buy")) >= _num(s.get("sell"))], key=lambda s: _num(s.get("buy")), reverse=True)[:5]
        sells = sorted([s for s in seats if _num(s.get("sell")) > _num(s.get("buy"))], key=lambda s: _num(s.get("sell")), reverse=True)[:5]
        for j, s in enumerate(buys):
            nm = str(s.get("exalter") or "未知席位")
            db.add(LhbSeat(record_id=rid, side="buy", rank=j + 1, seat_name=nm, normalized_name=nm, buy=_num(s.get("buy")), sell=_num(s.get("sell")), net=_num(s.get("net_buy")), is_institution="机构专用" in nm))
        for j, s in enumerate(sells):
            nm = str(s.get("exalter") or "未知席位")
            db.add(LhbSeat(record_id=rid, side="sell", rank=j + 1, seat_name=nm, normalized_name=nm, buy=_num(s.get("buy")), sell=_num(s.get("sell")), net=_num(s.get("net_buy")), is_institution="机构专用" in nm))
        lhb_count += 1
    # 8) live stats from MCP full-market aggregates (not just sample)
    up_total = sum(int(_num(r.get("up_num"))) for r in selected)
    down_total = sum(int(_num(r.get("down_num"))) for r in selected)
    max_board = max([int(_num(r.get("limit_times"), 0)) for r in limit_up_rows] + [int(_num(r.get("nums"), 0)) for r in limit_step_rows] + [0])
    avg_index_pct = sum(_num(((r or {}).get("pct_chg"))) for r in mcp_index_rows.values()) / len(mcp_index_rows) if mcp_index_rows else 0.0
    broken_rate = round(len(broken_rows) / max(len(limit_up_rows) + len(broken_rows), 1) * 100, 1)
    live_stats = {
        "trade_date": trade_date, "limit_up": len(limit_up_rows), "limit_down": len(limit_down_rows), "broken": len(broken_rows),
        "broken_rate": broken_rate, "max_board": max_board, "avg_index_pct": round(avg_index_pct, 2),
        "sector_up": up_total, "sector_down": down_total, "lhb_count": lhb_count,
        "index_status": index_stats, "stock_stats": stock_stats, "errors": errors[:12],
        "synced_at": now_iso(), "scope_note": "真实模式：涨停/跌停/炸板/最高板来自 Tushare limit_list_d/limit_step 全市场统计；板块涨跌家数来自 dc_index 样本板块合计；个股行情覆盖自选与涨跌停股。",
    }
    set_setting(db, "live_stats", live_stats, "real_sync")
    set_setting(db, "live_last_sync", {"ok": True, "trade_date": trade_date, "at": now_iso(), "duration_ms": int((time.perf_counter() - started) * 1000), "counts": {"indices": len(INDEX_DISPLAY), "sectors": len(selected), "stocks": len(universe), "limit_up": len(limit_up_rows), "lhb": lhb_count}, "errors": errors[:10]}, "real_sync")
    # 9) source registry updates
    _update_ds_mcp(db, mcp_row)
    _upsert_source(db, "tushare_rest", "Tushare Pro REST（回退通道）", "rest", "backup", 2, "configured" if (TUSHARE_TOKEN or (db.get(DataSource, "tushare_rest") or DataSource()).credential_cipher) else "unconfigured",
                   "healthy" if (TUSHARE_TOKEN or (db.get(DataSource, "tushare_rest") and db.get(DataSource, "tushare_rest").credential_cipher)) else "unconfigured",
                   {"指数": True, "个股": True, "龙虎榜": True, "连板梯队": True, "板块": False}, {"api_url": TUSHARE_API_URL, "note": "MCP 不可用时按优先级回退；令牌来自环境变量或加密凭证"},
                   mask=("••••" + TUSHARE_TOKEN[-4:]) if TUSHARE_TOKEN else ((db.get(DataSource, "tushare_rest").credential_mask if db.get(DataSource, "tushare_rest") else "") or "未配置"),
                   source="env" if TUSHARE_TOKEN else "none", error="" if TUSHARE_TOKEN else "未配置 TUSHARE_TOKEN，REST 回退不可用")
    _upsert_source(db, "tencent", "腾讯行情（公开实时源）", "public_http", "public", 3, "connected" if tencent else "unavailable", "healthy" if tencent else "unavailable",
                   {"指数": True, "个股": True, "板块": False, "龙虎榜": False, "连板梯队": False},
                   {"endpoint": "https://qt.gtimg.cn/q=", "usage": "指数与个股实时快照，与 MCP 日线交叉验证；无需凭证", "latency_ms": 0},
                   mask="无需凭证", source="none", latency=0, error="" if tencent else "qt.gtimg.cn 不可用", success=bool(tencent))
    _upsert_source(db, "eastmoney", "东方财富（公开源适配器）", "public_http", "public", 4, "unavailable" if EASTMONEY_ENABLED else "disabled", "unavailable",
                   {"指数": True, "个股": True, "板块": True, "龙虎榜": True},
                   {"endpoint": "https://push2.eastmoney.com", "probe": "本沙箱网络对 push2.eastmoney.com 的 TLS 握手被重置（curl 35/56），适配器保留配置；当前由腾讯公开源 + Tushare MCP 覆盖", "usage": "可配置启用"},
                   mask="无需凭证", source="none", error="沙箱内 push2.eastmoney.com TLS 连接失败，已标记为不可用；不影响主链路")
    add_audit(db, "system", "system", "real_sync.completed", "live_sync", trade_date, after={"indices": index_stats, "stocks": stock_stats, "lhb": lhb_count, "errors": len(errors)})
    db.commit()
    return {"ok": True, "trade_date": trade_date, "live_stats": live_stats, "errors": errors,
            "duration_ms": int((time.perf_counter() - started) * 1000)}


def now_bp(tencent_quote: dict | None) -> str:
    if tencent_quote and tencent_quote.get("as_of"):
        return tencent_quote["as_of"]
    return now_iso()


def reset_live_source_status(db: Session, connected: bool, errors: list[str]) -> None:
    _upsert_source(db, "tencent", "腾讯行情（公开实时源）", "public_http", "public", 3, "connected" if connected else "unavailable", "healthy" if connected else "unavailable",
                   {"指数": True, "个股": True, "板块": False, "龙虎榜": False, "连板梯队": False},
                   {"endpoint": "https://qt.gtimg.cn/q=", "usage": "指数与个股实时快照，与 MCP 日线交叉验证；无需凭证"},
                   mask="无需凭证", source="none", error="" if connected else "; ".join(errors)[:240])


def switch_data_mode(db: Session, target_mode: str, actor: str, role: str) -> dict:
    if target_mode not in ("demo", "live"):
        return {"ok": False, "message": "未知数据模式"}
    if target_mode == "live":
        result = sync_live(db, force=True)
        if not result.get("ok"):
            return {"ok": False, "message": "真实数据同步失败，已保持演示模式：" + "；".join(result.get("errors", [])[:3]), "errors": result.get("errors", [])}
        set_setting(db, "data_mode", "live", actor=actor)
        add_audit(db, actor, role, "mode.switch", "data_mode", "live", before={"data_mode": "demo"}, after={"data_mode": "live", "trade_date": result["trade_date"]})
        db.commit()
        return {"ok": True, "data_mode": "live", "message": f"已切换到真实模式（{result['trade_date']}），数据来自 Tushare MCP + 腾讯公开行情", "sync": result}
    set_setting(db, "data_mode", "demo", actor=actor)
    add_audit(db, actor, role, "mode.switch", "data_mode", "demo", before={"data_mode": "live"}, after={"data_mode": "demo"})
    db.commit()
    return {"ok": True, "data_mode": "demo", "message": "已切回演示数据模式（零凭证、可复现）"}


def sanitized_mcp_tools(row: MCPServer | None, keyword: str = "", limit: int = 60) -> list[dict]:
    if row is None:
        return []
    tools = row.tools or []
    if keyword:
        kw = keyword.lower()
        tools = [t for t in tools if kw in str(t.get("name", "")).lower() or kw in str(t.get("description", "")).lower()]
    return tools[:limit]


def mcp_tools_total(row: MCPServer | None) -> int:
    return len(row.tools or []) if row else 0
