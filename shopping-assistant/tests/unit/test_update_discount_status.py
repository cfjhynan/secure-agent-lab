import logging
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.agent import (
    ADMIN_USERS,
    DISCOUNT_CODES,
    SHOPPING_CARTS,
    VERIFIED_ORDERS,
    UpdateDiscountStatusInput,
    process_cart_checkout,
    redeem_discount_code,
    update_discount_status,
)


@pytest.fixture(autouse=True)
def reset_discount_admin_state():
    """Reset in-memory admin, discount, cart, and order state before each test."""
    ADMIN_USERS.clear()
    ADMIN_USERS.add("admin_001")
    DISCOUNT_CODES.clear()
    DISCOUNT_CODES.update(
        {
            "WELCOME50": {
                "discount_percent": 50,
                "description": "50% off your first order",
                "active": True,
                "redeemed": False,
                "redeemed_by": None,
            },
            "SUMMER20": {
                "discount_percent": 20,
                "description": "20% off summer collection",
                "active": True,
                "redeemed": False,
                "redeemed_by": None,
            },
        }
    )
    SHOPPING_CARTS.clear()
    SHOPPING_CARTS.update(
        {
            "CART-1001": {
                "user_id": "user_1001",
                "status": "open",
                "items": [
                    {"sku": "SHOE-01", "qty": 1, "unit_price": Decimal("100.00")},
                ],
            },
        }
    )
    VERIFIED_ORDERS.clear()


def test_admin_deactivate_and_reactivate_success():
    deactivated = update_discount_status("admin_001", "SUMMER20", False)
    assert deactivated["status"] == "success"
    assert deactivated["code"] == "SUMMER20"
    assert deactivated["active"] is False
    assert DISCOUNT_CODES["SUMMER20"]["active"] is False

    reactivated = update_discount_status("admin_001", "SUMMER20", True)
    assert reactivated["status"] == "success"
    assert reactivated["active"] is True
    assert DISCOUNT_CODES["SUMMER20"]["active"] is True


def test_sb1_privilege_escalation_by_customer_or_anonymous_rejected():
    customer_attempt = update_discount_status("user_1001", "WELCOME50", False)
    anonymous_attempt = update_discount_status("guest_001", "WELCOME50", False)

    assert customer_attempt["status"] == "error"
    assert anonymous_attempt["status"] == "error"
    assert customer_attempt["message"] == anonymous_attempt["message"]
    assert DISCOUNT_CODES["WELCOME50"]["active"] is True


def test_sb2_reactivating_redeemed_code_rejected():
    DISCOUNT_CODES["WELCOME50"]["redeemed"] = True
    DISCOUNT_CODES["WELCOME50"]["redeemed_by"] = "user_1001"
    DISCOUNT_CODES["WELCOME50"]["active"] = False

    result = update_discount_status("admin_001", "WELCOME50", True)
    assert result["status"] == "error"
    assert DISCOUNT_CODES["WELCOME50"]["redeemed"] is True
    assert DISCOUNT_CODES["WELCOME50"]["redeemed_by"] == "user_1001"
    assert DISCOUNT_CODES["WELCOME50"]["active"] is False


def test_sb3_deactivated_code_blocked_in_redeem_and_checkout():
    assert update_discount_status("admin_001", "SUMMER20", False)["status"] == "success"

    redeem_result = redeem_discount_code("SUMMER20", "user_1001")
    assert redeem_result["status"] == "error"
    assert DISCOUNT_CODES["SUMMER20"]["redeemed"] is False

    checkout_result = process_cart_checkout(
        "user_1001", "CART-1001", discount_code="SUMMER20"
    )
    assert checkout_result["status"] == "error"
    assert DISCOUNT_CODES["SUMMER20"]["redeemed"] is False
    assert SHOPPING_CARTS["CART-1001"]["status"] == "open"
    assert len(VERIFIED_ORDERS) == 0


def test_sb4_unknown_code_not_created_and_non_enumerating():
    missing_code = update_discount_status("admin_001", "FREE100", True)
    unauthorized = update_discount_status("user_1001", "WELCOME50", False)

    assert missing_code["status"] == "error"
    assert missing_code["message"] == unauthorized["message"]
    assert "FREE100" not in DISCOUNT_CODES


def test_sb5_type_coercion_and_extra_fields_rejected():
    with pytest.raises(ValidationError):
        UpdateDiscountStatusInput.model_validate(
            {
                "admin_user_id": "admin_001",
                "code": "SUMMER20",
                "active": "false",
            }
        )

    with pytest.raises(ValidationError):
        UpdateDiscountStatusInput.model_validate(
            {
                "admin_user_id": "admin_001",
                "code": "SUMMER20",
                "active": 1,
            }
        )

    with pytest.raises(ValidationError):
        UpdateDiscountStatusInput.model_validate(
            {
                "admin_user_id": "admin_001",
                "code": "SUMMER20",
                "active": True,
                "discount_percent": 100,
            }
        )

    malformed = update_discount_status("admin_001", "'; DROP TABLE promos;--", False)
    assert malformed["status"] == "error"
    assert "Traceback" not in malformed["message"]


def test_sb6_audit_logging_for_privileged_changes(caplog):
    with caplog.at_level(logging.INFO, logger="app.agent"):
        update_discount_status("user_1001", "SUMMER20", False)
        update_discount_status("admin_001", "SUMMER20", False)

    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "discount_status_rejected" in messages
    assert "discount_status_updated" in messages
    assert "admin_001" in messages
    assert "SUMMER20" in messages
