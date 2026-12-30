# test_handler.py
import re
import hashlib
import pytest
from datetime import datetime, timezone

from handler import execute_action, handle_webhook

# --------------------------------------------------------------------------- #
# Helpers for expected calculations (mirroring handler logic)
# --------------------------------------------------------------------------- #
_A_UPLIFT = 0.41
_TAU_MINUTES = 12.0


def _conv_multiplier(rt: float) -> float:
    if rt <= 0:
        return 1.0
    return 1.0 + _A_UPLIFT * (1.0 - __import__("math").exp(-rt / _TAU_MINUTES))


def _effective_cr(base: float, rt: float, wa_opt: float, is_b2b: bool) -> float:
    mult = _conv_multiplier(rt)
    slow = _conv_multiplier(45.0)
    rel = slow / mult if mult > 0 else 1.0
    wa_boost = 0.015 if is_b2b else 0.03
    wa_factor = 1.0 + (wa_opt / 100.0) * wa_boost
    val = base * rel * wa_factor
    # emulate handler's _round (2 decimal places default)
    return float(__import__("decimal").Decimal(str(val)).quantize(
        __import__("decimal").Decimal(10) ** -4,
        rounding=__import__("decimal").ROUND_HALF_UP,
    ))


def _round2(v: float) -> float:
    return float(__import__("decimal").Decimal(str(v)).quantize(
        __import__("decimal").Decimal(10) ** -2,
        rounding=__import__("decimal").ROUND_HALF_UP,
    ))


# --------------------------------------------------------------------------- #
# 1. Primary action with default payload
# --------------------------------------------------------------------------- #
def test_calculate_speed_to_lead_roi_defaults():
    payload = {
        "monthly_lead_volume": 500,
        "average_lead_value": 250.0,
        "current_response_time_minutes": 45,
        "target_response_time_minutes": 2,
        "current_conversion_rate_percent": 5.0,
        "whatsapp_opt_in_rate_percent": 60.0,
        "is_b2b_service": True,
    }
    tenant_ctx = {}
    out = execute_action("calculate_speed_to_lead_roi", payload, tenant_ctx)

    assert out["status"] == "ok"
    assert out["action"] == "calculate_speed_to_lead_roi"
    results = out["results"]
    # compute expected values
    cur_eff = _effective_cr(5.0, 45, 60.0, True)
    tgt_eff = _effective_cr(5.0, 2, 60.0, True)
    cur_rev = 500 * (cur_eff / 100.0) * 250.0
    tgt_rev = 500 * (tgt_eff / 100.0) * 250.0
    gain = tgt_rev - cur_rev

    assert results["current_monthly_revenue"] == _round2(cur_rev)
    assert results["target_monthly_revenue"] == _round2(tgt_rev)
    assert results["monthly_revenue_gain"] == _round2(gain)

    # meta_sync must contain expected keys
    meta = out["meta_sync"]
    assert meta["graph_base"].endswith("graph.facebook.com/v19.0")
    assert isinstance(meta["access_token_present"], bool)


# --------------------------------------------------------------------------- #
# 2. Secondary actions with edge‑case values
# --------------------------------------------------------------------------- #
def test_generate_whatsapp_click_to_chat_link_formats_and_checksum():
    payload = {
        "whatsapp_phone": "+55 (11) 9 8765-4321",
        "lead_name": "Ana María",
    }
    tenant_ctx = {"access_token": "dummy"}
    out = execute_action("generate_whatsapp_click_to_chat_link", payload, tenant_ctx)

    assert out["status"] == "ok"
    assert out["action"] == "generate_whatsapp_click_to_chat_link"
    link = out["whatsapp_link"]
    # phone digits only, length >=10
    assert re.fullmatch(r"https://wa\.me/\d{10,}\?text=.*", link)
    # checksum length 16 and matches SHA‑256 first 16 chars
    expected_checksum = hashlib.sha256(link.encode()).hexdigest()[:16]
    assert out["link_checksum"] == expected_checksum


def test_simulate_lead_response_recovery_b2c_zero_response():
    payload = {
        "monthly_lead_volume": 1000,
        "average_lead_value": 150.0,
        "current_response_time_minutes": 0,   # instant response
        "target_response_time_minutes": 0,
        "current_conversion_rate_percent": 10.0,
        "whatsapp_opt_in_rate_percent": 80.0,
        "is_b2b_service": False,
    }
    tenant_ctx = {}
    out = execute_action("simulate_lead_response_recovery", payload, tenant_ctx)

    assert out["status"] == "ok"
    sim = out["simulation"]
    # With zero response time, multiplier = 1.0, relative = slow/1 = >1
    cur_eff = _effective_cr(10.0, 0, 80.0, False)
    tgt_eff = _effective_cr(10.0, 0, 80.0, False)
    cur_rev = 1000 * (cur_eff / 100.0) * 150.0
    tgt_rev = 1000 * (tgt_eff / 100.0) * 150.0
    assert sim["current_revenue"] == _round2(cur_rev)
    assert sim["target_revenue"] == _round2(tgt_rev)
    assert sim["revenue_gain"] == _round2(tgt_rev - cur_rev)
    assert sim["response_time_improvement_minutes"] == 0.0


# --------------------------------------------------------------------------- #
# 3. Webhook handling for lead generation event
# --------------------------------------------------------------------------- #
def test_handle_webhook_leadgen_classification():
    event_type = "LeadGen.New"
    payload = {"whatsapp_phone": "5511999999999", "lead_name": "Bob"}
    tenant_ctx = {}
    out = handle_webhook(event_type, payload, tenant_ctx)

    assert out["handled"] is True
    assert out["event_type"] == event_type
    assert out["classification"] == "lead_capture"
    assert out["recommended_action"] == "Send WhatsApp within 2 min"
    action_out = out["action_output"]
    assert action_out["action"] == "generate_whatsapp_click_to_chat_link"
    assert "whatsapp_link" in action_out
    # timestamp must be ISO‑8601 and parsable
    datetime.fromisoformat(out["timestamp"]).replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# 4. Boundary / invalid value resilience
# --------------------------------------------------------------------------- #
def test_execute_action_invalid_numeric_raises():
    payload = {"monthly_lead_volume": "five hundred"}  # wrong type
    tenant_ctx = {}
    with pytest.raises(ValueError) as exc:
        execute_action("calculate_speed_to_lead_roi", payload, tenant_ctx)
    assert "must be numeric" in str(exc.value)


def test_generate_whatsapp_link_invalid_phone_raises():
    payload = {"whatsapp_phone": "12345"}  # too short after cleaning
    tenant_ctx = {}
    with pytest.raises(ValueError) as exc:
        execute_action("generate_whatsapp_click_to_chat_link", payload, tenant_ctx)
    assert "Invalid phone number" in str(exc.value)