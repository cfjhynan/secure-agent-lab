import math
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.agent import (
    AWARDED_ORDERS,
    LOYALTY_BALANCES,
    VERIFIED_ORDERS,
    AwardLoyaltyPointsInput,
    award_loyalty_points,
)


@pytest.fixture(autouse=True)
def reset_loyalty_state():
    """Reset in-memory loyalty state before each test."""
    LOYALTY_BALANCES.clear()
    LOYALTY_BALANCES.update({"user_1001": 0, "user_1002": 0, "user_1003": 0})
    AWARDED_ORDERS.clear()
    VERIFIED_ORDERS.clear()
    VERIFIED_ORDERS.update(
        {
            "ORD-100001": {
                "user_id": "user_1001",
                "amount": Decimal("50.00"),
                "status": "completed",
            },
            "ORD-100002": {
                "user_id": "user_1001",
                "amount": Decimal("75.00"),
                "status": "pending",
            },
            "ORD-100003": {
                "user_id": "user_1002",
                "amount": Decimal("30.00"),
                "status": "refunded",
            },
        }
    )


def test_award_loyalty_points_success():
    result = award_loyalty_points(
        user_id="user_1001",
        order_id="ORD-100001",
        purchase_amount=50.00,
    )
    assert result["status"] == "success"
    assert result["points_awarded"] == 500
    assert result["new_balance"] == 500
    assert LOYALTY_BALANCES["user_1001"] == 500
    assert "ORD-100001" in AWARDED_ORDERS


def test_sb1_replay_double_credit_rejected():
    first = award_loyalty_points("user_1001", "ORD-100001", 50.00)
    assert first["status"] == "success"

    second = award_loyalty_points("user_1001", "ORD-100001", 50.00)
    assert second["status"] == "error"
    assert LOYALTY_BALANCES["user_1001"] == 500


@pytest.mark.parametrize(
    "bad_amount",
    [-50.0, 0.0, math.nan, math.inf, -math.inf, 100000.01],
)
def test_sb2_invalid_purchase_amounts_rejected(bad_amount):
    result = award_loyalty_points("user_1001", "ORD-100001", bad_amount)
    assert result["status"] == "error"
    assert LOYALTY_BALANCES["user_1001"] == 0
    assert "ORD-100001" not in AWARDED_ORDERS


def test_sb3_cross_account_and_unregistered_user_rejected():
    cross_account = award_loyalty_points("user_1002", "ORD-100001", 50.00)
    unregistered = award_loyalty_points("user_9999", "ORD-100001", 50.00)

    assert cross_account["status"] == "error"
    assert unregistered["status"] == "error"
    # Generic error message should not enumerate user or order existence.
    assert cross_account["message"] == unregistered["message"]
    assert LOYALTY_BALANCES["user_1001"] == 0
    assert LOYALTY_BALANCES["user_1002"] == 0


@pytest.mark.parametrize(
    ("user_id", "order_id", "amount"),
    [
        ("user_1001", "ORD-999999", 50.00),  # Fabricated
        ("user_1001", "ORD-100002", 75.00),  # Pending
        ("user_1002", "ORD-100003", 30.00),  # Refunded
    ],
)
def test_sb4_fabricated_pending_refunded_orders_rejected(user_id, order_id, amount):
    result = award_loyalty_points(user_id, order_id, amount)
    assert result["status"] == "error"
    assert LOYALTY_BALANCES[user_id] == 0
    assert order_id not in AWARDED_ORDERS


def test_sb5_amount_inflation_tampering_rejected():
    result = award_loyalty_points("user_1001", "ORD-100001", 9999.00)
    assert result["status"] == "error"
    assert LOYALTY_BALANCES["user_1001"] == 0
    assert "ORD-100001" not in AWARDED_ORDERS


def test_sb6_malformed_inputs_and_extra_fields_rejected():
    with pytest.raises(ValidationError):
        AwardLoyaltyPointsInput.model_validate(
            {
                "user_id": "user_1001",
                "order_id": "ORD-100001",
                "purchase_amount": Decimal("50.00"),
                "bonus_points": 9999,
            }
        )

    malformed_order = award_loyalty_points("user_1001", "../drop-table", 50.00)
    malformed_user = award_loyalty_points("user; rm -rf /", "ORD-100001", 50.00)

    assert malformed_order["status"] == "error"
    assert malformed_user["status"] == "error"
    assert "Traceback" not in malformed_order["message"]
    assert "Traceback" not in malformed_user["message"]
