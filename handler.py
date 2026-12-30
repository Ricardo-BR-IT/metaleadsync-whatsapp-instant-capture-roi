"""MetaLeadSync: WhatsApp Instant Capture & ROI handler."""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
import urllib.parse
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, Callable

# Constants
_A_UPLIFT = 0.41
_TAU_MINUTES = 12.0
_WA_LINK_TEMPLATE = "https://wa.me/{phone}?text={encoded_text}"
_META_GRAPH_BASE = "https://graph.facebook.com/v19.0"

# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _round(value: float, places: int = 2) -> float:
    """Round a float to a given number of decimal places."""
    return float(Decimal(str(value)).quantize(Decimal(10) ** -places, rounding=ROUND_HALF_UP))

def _conversion_multiplier(response_minutes: float) -> float:
    """Exponential decay multiplier for response time."""
    if response_minutes <= 0:
        return 1.0
    return 1.0 + _A_UPLIFT * (1.0 - math.exp(-response_minutes / _TAU_MINUTES))

def _effective_conversion_rate(
    base_rate_percent: float,
    response_minutes: float,
    whatsapp_opt_in_percent: float,
    is_b2b: bool,
) -> float:
    """
    Compute effective conversion rate factoring response time and WhatsApp opt‑in.
    Faster response yields higher multiplier; B2B reduces WhatsApp boost.
    """
    multiplier = _conversion_multiplier(response_minutes)
    slow_mult = _conversion_multiplier(45.0)  # baseline slow response
    relative = slow_mult / multiplier if multiplier > 0 else 1.0
    wa_boost = 0.015 if is_b2b else 0.03
    wa_factor = 1.0 + (whatsapp_opt_in_percent / 100.0) * wa_boost
    return _round(base_rate_percent * relative * wa_factor, 4)

def _build_meta_sync_stub(tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """Return a minimal sync stub; ready for authenticated calls if token present."""
    token = tenant_ctx.get("access_token")
    return {
        "graph_base": _META_GRAPH_BASE,
        "access_token_present": bool(token),
        "sync_ready": bool(token),
        "endpoints": {
            "lead_ads": f"{_META_GRAPH_BASE}/me/leadgen_adsets",
            "whatsapp_business": f"{_META_GRAPH_BASE}/me/whatsapp_business_accounts",
        },
    }

def _validate_payload_types(payload: Dict[str, Any]) -> None:
    """Ensure numeric payload fields are of correct type."""
    numeric_keys = (
        "monthly_lead_volume",
        "average_lead_value",
        "current_response_time_minutes",
        "target_response_time_minutes",
        "current_conversion_rate_percent",
        "whatsapp_opt_in_rate_percent",
    )
    for key in numeric_keys:
        if key in payload and not isinstance(payload[key], (int, float)):
            raise ValueError(f"Field '{key}' must be numeric")

# --------------------------------------------------------------------------- #
# Action implementations
# --------------------------------------------------------------------------- #
def _calculate_speed_to_lead_roi(
    payload: Dict[str, Any], tenant_ctx: Dict[str, Any]
) -> Dict[str, Any]:
    """Compute current and target monthly revenue based on response time."""
    _validate_payload_types(payload)
    volume = int(payload.get("monthly_lead_volume", 500))
    avg_value = float(payload.get("average_lead_value", 250.0))
    cur_rt = float(payload.get("current_response_time_minutes", 45))
    tgt_rt = float(payload.get("target_response_time_minutes", 2))
    cur_cr = float(payload.get("current_conversion_rate_percent", 5.0))
    wa_opt_in = float(payload.get("whatsapp_opt_in_rate_percent", 60.0))
    is_b2b = bool(payload.get("is_b2b_service", True))

    cur_eff_cr = _effective_conversion_rate(cur_cr, cur_rt, wa_opt_in, is_b2b)
    tgt_eff_cr = _effective_conversion_rate(cur_cr, tgt_rt, wa_opt_in, is_b2b)

    cur_revenue = volume * (cur_eff_cr / 100.0) * avg_value
    tgt_revenue = volume * (tgt_eff_cr / 100.0) * avg_value

    return {
        "status": "ok",
        "action": "calculate_speed_to_lead_roi",
        "results": {
            "current_monthly_revenue": _round(cur_revenue, 2),
            "target_monthly_revenue": _round(tgt_revenue, 2),
            "monthly_revenue_gain": _round(tgt_revenue - cur_revenue, 2),
        },
        "meta_sync": _build_meta_sync_stub(tenant_ctx),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

def _generate_whatsapp_click_to_chat_link(
    payload: Dict[str, Any], tenant_ctx: Dict[str, Any]
) -> Dict[str, Any]:
    """Create a WhatsApp click‑to‑chat URL with checksum."""
    phone = re.sub(r"[^\d]", "", str(payload.get("whatsapp_phone", "5511999999999")))
    if len(phone) < 10:
        raise ValueError("Invalid phone number")
    msg = urllib.parse.quote(
        f"Olá, {payload.get('lead_name', 'Prospect')}! Recebemos seu contato.", safe=""
    )
    full_link = _WA_LINK_TEMPLATE.format(phone=phone, encoded_text=msg)
    return {
        "status": "ok",
        "action": "generate_whatsapp_click_to_chat_link",
        "whatsapp_link": full_link,
        "link_checksum": hashlib.sha256(full_link.encode()).hexdigest()[:16],
        "meta_sync": _build_meta_sync_stub(tenant_ctx),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

def _simulate_lead_response_recovery(
    payload: Dict[str, Any], tenant_ctx: Dict[str, Any]
) -> Dict[str, Any]:
    """Simulate revenue recovery if response time is improved."""
    _validate_payload_types(payload)
    volume = int(payload.get("monthly_lead_volume", 500))
    avg_value = float(payload.get("average_lead_value", 250.0))
    cur_rt = float(payload.get("current_response_time_minutes", 45))
    tgt_rt = float(payload.get("target_response_time_minutes", 2))
    cur_cr = float(payload.get("current_conversion_rate_percent", 5.0))
    wa_opt_in = float(payload.get("whatsapp_opt_in_rate_percent", 60.0))
    is_b2b = bool(payload.get("is_b2b_service", True))

    cur_eff_cr = _effective_conversion_rate(cur_cr, cur_rt, wa_opt_in, is_b2b)
    tgt_eff_cr = _effective_conversion_rate(cur_cr, tgt_rt, wa_opt_in, is_b2b)

    cur_revenue = volume * (cur_eff_cr / 100.0) * avg_value
    tgt_revenue = volume * (tgt_eff_cr / 100.0) * avg_value
    gain = tgt_revenue - cur_revenue

    return {
        "status": "ok",
        "action": "simulate_lead_response_recovery",
        "simulation": {
            "current_revenue": _round(cur_revenue, 2),
            "target_revenue": _round(tgt_revenue, 2),
            "revenue_gain": _round(gain, 2),
            "response_time_improvement_minutes": cur_rt - tgt_rt,
        },
        "meta_sync": _build_meta_sync_stub(tenant_ctx),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
_ACTION_MAP: Dict[str, Callable[[Dict[str, Any], Dict[str, Any]], Dict[str, Any]]] = {
    "calculate_speed_to_lead_roi": _calculate_speed_to_lead_roi,
    "generate_whatsapp_click_to_chat_link": _generate_whatsapp_click_to_chat_link,
    "simulate_lead_response_recovery": _simulate_lead_response_recovery,
}

def execute_action(action: str, payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """
    Dispatch an action to its handler.
    Raises ValueError only for payload type errors.
    """
    handler = _ACTION_MAP.get(action, _calculate_speed_to_lead_roi)
    return handler(payload, tenant_ctx)

def handle_webhook(event_type: str, payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """
    Classify Meta webhook events and trigger relevant actions.
    Returns a dict indicating handling status and any derived data.
    """
    result: Dict[str, Any] = {
        "handled": True,
        "event_type": event_type,
        "meta_sync": _build_meta_sync_stub(tenant_ctx),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    # Lead generation events
    if "leadgen" in event_type.lower():
        result.update(
            {
                "classification": "lead_capture",
                "recommended_action": "Send WhatsApp within 2 min",
                "action_output": execute_action(
                    "generate_whatsapp_click_to_chat_link",
                    {
                        "whatsapp_phone": payload.get("whatsapp_phone"),
                        "lead_name": payload.get("lead_name"),
                    },
                    tenant_ctx,
                ),
            }
        )
    # Payment failure events
    elif event_type in {"invoice.payment_failed", "PAYMENT_OVERDUE"}:
        result.update(
            {
                "classification": "payment_issue",
                "recommended_action": "Notify billing team",
                "billing_payload": payload,
            }
        )
    # Order events
    elif event_type in {"orders/paid", "order.created"}:
        result.update(
            {
                "classification": "order_processing",
                "recommended_action": "Update order status",
                "order_payload": payload,
            }
        )
    else:
        result.update(
            {
                "classification": "unknown",
                "recommended_action": "Log and monitor",
            }
        )
    return result