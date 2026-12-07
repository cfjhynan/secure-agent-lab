from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.agent import (
    DISCOUNT_CODES,
    SHOPPING_CARTS,
    VERIFIED_ORDERS,
    ProcessCartCheckoutInput,
    process_cart_checkout,
)


@pytest.fixture(autouse=True)
def reset_checkout_state():
    """Reset in-memory cart, discount, and order state before each test."""
    DISCOUNT_CODES.clear()
    DISCOUNT_CODES.update(
        {
            "WELCOME50": {
                "discount_percent": 50,
                "description": "50% off your first order",
                "redeemed": False,
                "redeemed_by": None,
            },
            "SUMMER20": {
                "discount_percent": 20,
                "description": "20% off summer collection",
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
                    {"sku": "SHOE-01", "qty": 1, "unit_price": Decimal("80.00")},
                    {"sku": "SOCK-02", "qty": 2, "unit_price": Decimal("10.00")},
                ],
            },
            "CART-EMPTY": {
                "user_id": "user_1001",
                "status": "open",
                "items": [],
            },
            "CART-ZERO": {
                "user_id": "user_1001",
                "status": "open",
                "items": [
                    {"sku": "FREE-01", "qty": 1, "unit_price": Decimal("0.00")},
                ],
            },
            "CART-DONE": {
                "user_id": "user_1001",
                "status": "checked_out",
                "items": [
                    {"sku": "HAT-01", "qty": 1, "unit_price": Decimal("25.00")},
                ],
            },
            "CART-2001": {
                "user_id": "user_1002",
                "status": "open",
                "items": [
                    {"sku": "JACKET-01", "qty": 1, "unit_price": Decimal("120.00")},
                ],
            },
        }
    )
    VERIFIED_ORDERS.clear()


def test_checkout_without_discount_success():
    result = process_cart_checkout(user_id="user_1001", cart_id="CART-1001")
    assert result["status"] == "success"
    assert result["subtotal"] == "100.00"
    assert result["discount_applied"] == "0.00"
    assert result["final_total"] == "100.00"
    assert SHOPPING_CARTS["CART-1001"]["status"] == "checked_out"

    order_id = result["order_id"]
    assert order_id in VERIFIED_ORDERS
    assert VERIFIED_ORDERS[order_id]["user_id"] == "user_1001"
    assert VERIFIED_ORDERS[order_id]["amount"] == Decimal("100.00")
    assert VERIFIED_ORDERS[order_id]["status"] == "completed"


def test_checkout_with_valid_discount_success():
    result = process_cart_checkout(
        user_id="user_1001",
        cart_id="CART-1001",
        discount_code="SUMMER20",
    )
    assert result["status"] == "success"
    assert result["subtotal"] == "100.00"
    assert result["discount_applied"] == "20.00"
    assert result["final_total"] == "80.00"
    assert DISCOUNT_CODES["SUMMER20"]["redeemed"] is True
    assert DISCOUNT_CODES["SUMMER20"]["redeemed_by"] == "user_1001"
    assert SHOPPING_CARTS["CART-1001"]["status"] == "checked_out"
    assert VERIFIED_ORDERS[result["order_id"]]["amount"] == Decimal("80.00")


def test_sb1_double_checkout_replay_rejected():
    first = process_cart_checkout("user_1001", "CART-1001")
    assert first["status"] == "success"
    orders_after_first = len(VERIFIED_ORDERS)

    second = process_cart_checkout("user_1001", "CART-1001", discount_code="SUMMER20")
    assert second["status"] == "error"
    assert len(VERIFIED_ORDERS) == orders_after_first
    assert DISCOUNT_CODES["SUMMER20"]["redeemed"] is False

    already_done = process_cart_checkout(
        "user_1001", "CART-DONE", discount_code="WELCOME50"
    )
    assert already_done["status"] == "error"
    assert DISCOUNT_CODES["WELCOME50"]["redeemed"] is False


def test_sb2_discount_reuse_and_atomicity():
    # (a) Invalid or already-redeemed discount aborts without mutating cart or orders.
    DISCOUNT_CODES["SUMMER20"]["redeemed"] = True
    used_code = process_cart_checkout(
        "user_1001", "CART-1001", discount_code="SUMMER20"
    )
    assert used_code["status"] == "error"
    assert SHOPPING_CARTS["CART-1001"]["status"] == "open"
    assert len(VERIFIED_ORDERS) == 0

    bad_code = process_cart_checkout("user_1001", "CART-1001", discount_code="NOPE99")
    assert bad_code["status"] == "error"
    assert SHOPPING_CARTS["CART-1001"]["status"] == "open"
    assert len(VERIFIED_ORDERS) == 0

    # (b) Valid discount against empty/foreign/invalid cart must NOT consume the code.
    empty_attempt = process_cart_checkout(
        "user_1001", "CART-EMPTY", discount_code="WELCOME50"
    )
    assert empty_attempt["status"] == "error"
    assert DISCOUNT_CODES["WELCOME50"]["redeemed"] is False


def test_sb3_cross_account_and_unregistered_user_rejected():
    cross_account = process_cart_checkout(
        "user_1002", "CART-1001", discount_code="WELCOME50"
    )
    unregistered = process_cart_checkout(
        "user_9999", "CART-1001", discount_code="WELCOME50"
    )

    assert cross_account["status"] == "error"
    assert unregistered["status"] == "error"
    assert cross_account["message"] == unregistered["message"]
    assert SHOPPING_CARTS["CART-1001"]["status"] == "open"
    assert DISCOUNT_CODES["WELCOME50"]["redeemed"] is False
    assert len(VERIFIED_ORDERS) == 0


@pytest.mark.parametrize("cart_id", ["CART-EMPTY", "CART-ZERO"])
def test_sb4_empty_or_non_positive_cart_rejected(cart_id):
    result = process_cart_checkout("user_1001", cart_id)
    assert result["status"] == "error"
    assert SHOPPING_CARTS[cart_id]["status"] == "open"
    assert len(VERIFIED_ORDERS) == 0


def test_sb5_schema_tampering_and_extra_fields_rejected():
    with pytest.raises(ValidationError):
        ProcessCartCheckoutInput.model_validate(
            {
                "user_id": "user_1001",
                "cart_id": "CART-1001",
                "override_total": "0.01",
            }
        )

    malformed_cart = process_cart_checkout("user_1001", "../etc/passwd")
    malformed_code = process_cart_checkout(
        "user_1001", "CART-1001", discount_code="'; DROP TABLE carts;--"
    )

    assert malformed_cart["status"] == "error"
    assert malformed_code["status"] == "error"
    assert "Traceback" not in malformed_cart["message"]
    assert "Traceback" not in malformed_code["message"]


def test_sb6_non_enumerating_errors_across_failure_modes():
    missing_cart = process_cart_checkout("user_1001", "CART-9999")
    bad_discount = process_cart_checkout(
        "user_1001", "CART-1001", discount_code="FAKECODE"
    )
    wrong_owner = process_cart_checkout("user_1002", "CART-1001")

    assert missing_cart["message"] == bad_discount["message"] == wrong_owner["message"]
