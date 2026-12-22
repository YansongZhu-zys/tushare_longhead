from __future__ import annotations

from typing import Any

# Source-priority fields are never averaged or silently overwritten on conflict.
FIELD_RULES = {
    "price": {"abs_tol": 0.01, "rel_tol": 0.0005, "unit": "元"},
    "pct_chg": {"abs_tol": 0.2, "rel_tol": 0.05, "unit": "百分点"},
    "amount": {"abs_tol": 1.0, "rel_tol": 0.01, "unit": "元"},
    "volume": {"abs_tol": 100.0, "rel_tol": 0.01, "unit": "股"},
    "turnover": {"abs_tol": 0.3, "rel_tol": 0.05, "unit": "%"},
    "net_amount": {"abs_tol": 10000.0, "rel_tol": 0.01, "unit": "元"},
    "buy_amount": {"abs_tol": 10000.0, "rel_tol": 0.01, "unit": "元"},
    "sell_amount": {"abs_tol": 10000.0, "rel_tol": 0.01, "unit": "元"},
    "close": {"abs_tol": 0.01, "rel_tol": 0.0005, "unit": "元"},
}


def tolerance_for(field: str, value_a: float | None = None, value_b: float | None = None) -> tuple[float, str]:
    rule = FIELD_RULES.get(field, {"abs_tol": 0.01, "rel_tol": 0.0005, "unit": ""})
    ref = max(abs(value_a or 0.0), abs(value_b or 0.0))
    tol = max(rule["abs_tol"], ref * rule["rel_tol"])
    return tol, f"|Δ| ≤ max({rule['abs_tol']}{rule['unit']}, {rule['rel_tol'] * 100:.2f}% × 值) = {tol:.4f}"


def verify_pair(source_a: str, a: Any, source_b: str, b: Any, field: str = "price", *, stale_a: bool = False,
                stale_b: bool = False, a_authoritative: bool = True, stale_reason: str = "", corrected: bool = False) -> dict:
    """Dual-source cross-validation state machine.

    States:
      verified      both sources present, fresh, and |a-b| within tolerance
      conflict      both present but differ beyond tolerance -> isolate, keep A authoritative, never average
      single_source only one source present -> D1 downgrade, not promoted to verified
      stale         source timestamp outside freshness window
      missing       neither source usable
      corrected     corrected by a later reconciliation / official revision
    """
    va = None if a is None else float(a)
    vb = None if b is None else float(b)
    tol, tol_desc = tolerance_for(field, va, vb)
    diff = None if (va is None or vb is None) else round(va - vb, 6)
    base = {
        "field": field, "source_a": source_a, "source_b": source_b, "value_a": va, "value_b": vb,
        "diff": diff, "tolerance": tol_desc, "rule_version": "v1.0",
    }
    if corrected:
        return {**base, "status": "corrected", "value_used": va if a_authoritative else vb, "value_used_source": source_a if a_authoritative else source_b,
                "detail": {"reason": "已按最终披露/对账结果修订"}}
    if va is None and vb is None:
        return {**base, "status": "missing", "value_used": None, "value_used_source": "", "detail": {"reason": "双源均无有效值"}}
    if va is None:
        if stale_b:
            return {**base, "status": "stale", "value_used": None, "value_used_source": "", "detail": {"reason": stale_reason or "辅源数据过期"}}
        return {**base, "status": "single_source", "value_used": vb, "value_used_source": source_b, "detail": {"reason": "主源缺失，仅辅源可用，不升级为已验证", "missing": "a"}}
    if vb is None:
        if stale_a:
            return {**base, "status": "stale", "value_used": None, "value_used_source": "", "detail": {"reason": stale_reason or "主源数据过期"}}
        return {**base, "status": "single_source", "value_used": va, "value_used_source": source_a, "detail": {"reason": "辅源缺失，仅主源可用，不升级为已验证", "missing": "b"}}
    if stale_a and stale_b:
        return {**base, "status": "stale", "value_used": None, "value_used_source": "", "detail": {"reason": stale_reason or "双源均过期"}}
    if stale_a:
        return {**base, "status": "stale", "value_used": None, "value_used_source": "", "detail": {"reason": stale_reason or "主源数据过期"}}
    if stale_b:
        return {**base, "status": "single_source", "value_used": va, "value_used_source": source_a, "detail": {"reason": "辅源过期已丢弃，仅主源有效", "expired": "b"}}
    if abs(diff) <= tol:
        return {**base, "status": "verified", "value_used": va if a_authoritative else vb,
                "value_used_source": source_a if a_authoritative else source_b, "detail": {"within_tolerance": True}}
    return {**base, "status": "conflict", "value_used": va if a_authoritative else vb,
            "value_used_source": source_a if a_authoritative else source_b,
            "detail": {"reason": f"绝对差 {abs(diff):.4f} 超出容差 {tol:.4f}，已隔离，不进入正式排名", "within_tolerance": False,
                       "preferred_source": source_a if a_authoritative else source_b}}


def aggregate_status(statuses: list[str]) -> str:
    """Combine field-level states into an entity-level state using worst-case precedence."""
    order = ["missing", "conflict", "stale", "single_source", "corrected", "verified"]
    if not statuses:
        return "missing"
    for st in order:
        if st in statuses:
            return st
    return "verified"
