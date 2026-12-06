import pytest
from datetime import datetime, timezone
from handler import execute_action, handle_webhook, validate_cnpj, compute_ce3_evidence_score


def test_calculate_net_recovery_score_default_payload():
    payload = {
        "dispute_id": "dp_1Pj2k3L4m5N6o7P8",
        "dispute_amount_cents": 25000,
        "dispute_fee_cents": 1500,
        "evidence_deadline_timestamp": 1728950400,
        "has_digital_signature": True,
        "customer_lifetime_value_cents": 125000,
        "historical_win_rate_category": 0.68,
    }
    tenant_ctx = {"access_token": "mock_token"}

    result = execute_action("calculate_net_recovery_score", payload, tenant_ctx)

    assert result["dispute_id"] == "dp_1Pj2k3L4m5N6o7P8"
    assert result["dispute_amount_cents"] == 25000
    assert result["dispute_fee_cents"] == 1500
    assert 0.0 <= result["evidence_quality_score"] <= 1.0
    assert 0.0 <= result["effective_win_rate"] <= 1.0
    assert isinstance(result["expected_recovery_cents"], int)
    assert isinstance(result["total_cost_cents"], int)
    assert isinstance(result["net_recovery_cents"], int)
    assert isinstance(result["net_recovery_score_ratio"], float)
    assert result["customer_lifetime_value_cents"] == 125000
    assert result["recommendation"] in ["AUTOMATE_REPRESENTMENT", "ACCEPT_DISPUTE_SAVE_LABOR"]
    assert "calculated_at" in result


def test_secondary_actions_and_edge_cases():
    tenant_ctx = {"access_token": "mock_token"}

    audit_payload = {
        "dispute_id": "dp_audit_test_99",
        "customer_email": "test@example.com",
        "customer_name": "Jane Doe",
        "billing_address": "123 Main St",
        "product_description": "Enterprise SaaS License",
        "access_activity_log": "IP 192.168.1.1 logged in",
        "has_digital_signature": False,
        "customer_ip_match": False,
        "avs_cvv_passed": False,
        "prior_transaction_count": 0,
        "refund_policy_accepted": False,
        "evidence_deadline_timestamp": int(datetime.now(timezone.utc).timestamp()) + 7200,
    }
    audit_res = execute_action("audit_evidence_completeness", audit_payload, tenant_ctx)
    assert audit_res["dispute_id"] == "dp_audit_test_99"
    assert audit_res["completeness_status"] == "ACTION_REQUIRED"
    assert audit_res["ce3_compliant"] is False
    assert len(audit_res["missing_fields"]) == 0

    auto_payload = {
        "dispute_id": "dp_auto_test_100",
        "dispute_amount_cents": 50000,
        "dispute_fee_cents": 1500,
        "has_digital_signature": True,
        "customer_ip_match": True,
        "avs_cvv_passed": True,
        "prior_transaction_count": 5,
        "refund_policy_accepted": True,
        "historical_win_rate_category": 0.85,
        "customer_email": "enterprise@client.com",
        "customer_name": "Acme Corp",
        "billing_address": "456 Corporate Blvd",
        "product_description": "Cloud Infrastructure",
        "access_activity_log": "Active session confirmed",
    }
    auto_res = execute_action("automate_dispute_representment", auto_payload, tenant_ctx)
    assert auto_res["dispute_id"] == "dp_auto_test_100"
    assert auto_res["status"] == "SUBMITTED"
    assert "stripe_api_response" in auto_res


def test_handle_webhook_events():
    tenant_ctx = {"access_token": "mock_token"}

    created_event_payload = {
        "id": "evt_dispute_create_1",
        "data": {
            "object": {
                "id": "dp_webhook_01",
                "amount": 35000,
                "fee": 1500,
                "evidence_details": {
                    "due_by": int(datetime.now(timezone.utc).timestamp()) + 86400
                },
                "status": "needs_response"
            }
        }
    }
    res_created = handle_webhook("charge.dispute.created", created_event_payload, tenant_ctx)
    assert res_created["handled"] is True
    assert res_created["event_type"] == "charge.dispute.created"
    assert res_created["action_taken"] == "automate_dispute"
    assert "result" in res_created

    closed_event_payload = {
        "data": {
            "object": {
                "id": "dp_webhook_02",
                "status": "won"
            }
        }
    }
    res_closed = handle_webhook("charge.dispute.closed", closed_event_payload, tenant_ctx)
    assert res_closed["handled"] is True
    assert res_closed["action_taken"] == "log_dispute_status_update"
    assert res_closed["dispute_status"] == "won"

    invoice_fail_payload = {
        "data": {
            "object": {
                "id": "in_12345",
                "attempt_count": 2
            }
        }
    }
    res_invoice = handle_webhook("invoice.payment_failed", invoice_fail_payload, tenant_ctx)
    assert res_invoice["handled"] is True
    assert res_invoice["action_taken"] == "smart_dunning_retry_scheduled"
    assert res_invoice["invoice_id"] == "in_12345"
    assert res_invoice["attempt_count"] == 2

    res_unknown = handle_webhook("customer.subscription.deleted", {"id": "sub_1"}, tenant_ctx)
    assert res_unknown["handled"] is True
    assert res_unknown["action_taken"] == "acknowledged_unmapped_event"


def test_boundary_zero_and_invalid_values():
    tenant_ctx = {"access_token": "mock_token"}

    zero_payload = {
        "dispute_id": "dp_zero",
        "dispute_amount_cents": 0,
        "dispute_fee_cents": 0,
        "historical_win_rate_category": 0.0,
        "customer_lifetime_value_cents": 0,
    }
    zero_res = execute_action("calculate_net_recovery_score", zero_payload, tenant_ctx)
    assert zero_res["dispute_amount_cents"] == 0
    assert zero_res["net_recovery_score_ratio"] == 0.0
    assert zero_res["recommendation"] == "ACCEPT_DISPUTE_SAVE_LABOR"

    with pytest.raises(ValueError, match="Payload must be a dictionary"):
        execute_action("calculate_net_recovery_score", "not_a_dict", tenant_ctx)  # type: ignore

    with pytest.raises(ValueError, match="Tenant context must be a dictionary"):
        execute_action("calculate_net_recovery_score", {}, "not_a_dict")  # type: ignore

    with pytest.raises(ValueError, match="Webhook payload must be a dictionary"):
        handle_webhook("charge.dispute.created", "not_a_dict", tenant_ctx)  # type: ignore

    assert validate_cnpj("00.000.000/0001-00") is False
    assert validate_cnpj("11.111.111/1111-11") is False
    assert validate_cnpj("12345678000195") is True