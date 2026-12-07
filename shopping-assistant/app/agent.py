# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import logging
import uuid
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from google.adk.agents import Agent
from google.adk.apps import App
from google.adk.models import Gemini
from google.genai import types
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

logger = logging.getLogger(__name__)

MODEL = "gemini-4-neon"
POINTS_PER_DOLLAR = 10
_GENERIC_LOYALTY_ERROR = (
    "Unable to award loyalty points. Please verify the order and account details."
)
_GENERIC_CHECKOUT_ERROR = "Unable to process cart checkout. Please verify your cart, account, and discount details."
_GENERIC_ADMIN_ERROR = "Unable to update discount code status. Administrator authorization and a valid code are required."
_GENERIC_REDEEM_ERROR = (
    "Unable to redeem discount code. Please verify your account and discount code."
)

# In-memory store of authorized administrators, registered users, and discount codes.
ADMIN_USERS: set[str] = {
    "admin_001",
}
REGISTERED_USERS: set[str] = {
    "user_1001",
    "user_1002",
    "user_1003",
}

LOYALTY_BALANCES: dict[str, int] = {
    "user_1001": 0,
    "user_1002": 0,
    "user_1003": 0,
}

VERIFIED_ORDERS: dict[str, dict[str, Any]] = {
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

AWARDED_ORDERS: set[str] = set()

SHOPPING_CARTS: dict[str, dict[str, Any]] = {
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


class ProcessCartCheckoutInput(BaseModel):
    """Strict input schema for processing a customer's shopping cart checkout."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    user_id: str = Field(
        ...,
        min_length=3,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_-]{3,64}$",
        description="Registered customer user ID.",
    )
    cart_id: str = Field(
        ...,
        min_length=9,
        max_length=20,
        pattern=r"^CART-[A-Z0-9]{4,15}$",
        description="Shopping cart ID (e.g., CART-1001).",
    )
    discount_code: str | None = Field(
        default=None,
        min_length=3,
        max_length=32,
        pattern=r"^[A-Z0-9_-]{3,32}$",
        description="Optional single-use discount code.",
    )


class AwardLoyaltyPointsInput(BaseModel):
    """Strict input schema for awarding loyalty points on a verified purchase."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    user_id: str = Field(
        ...,
        min_length=3,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_-]{3,64}$",
        description="Registered customer user ID.",
    )
    order_id: str = Field(
        ...,
        min_length=10,
        max_length=20,
        pattern=r"^ORD-[A-Z0-9]{6,16}$",
        description="Completed purchase order ID (e.g., ORD-100001).",
    )
    purchase_amount: Decimal = Field(
        ...,
        gt=Decimal("0"),
        le=Decimal("100000.00"),
        allow_inf_nan=False,
        description="Verified purchase total in USD.",
    )


class UpdateDiscountStatusInput(BaseModel):
    """Strict input schema for admin discount code activation/deactivation."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    admin_user_id: str = Field(
        ...,
        min_length=3,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_-]{3,64}$",
        description="Authorized administrator user ID.",
    )
    code: str = Field(
        ...,
        min_length=3,
        max_length=32,
        pattern=r"^[A-Z0-9_-]{3,32}$",
        description="Discount code to activate or deactivate.",
    )
    active: StrictBool = Field(
        ...,
        description="Target active state (True to activate, False to deactivate).",
    )


DISCOUNT_CODES: dict[str, dict[str, Any]] = {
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


class RedeemDiscountCodeInput(BaseModel):
    """Strict input schema for redeeming a single-use store discount code."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    user_id: str = Field(
        ...,
        min_length=3,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_-]{3,64}$",
        description="Registered customer user ID.",
    )
    code: str = Field(
        ...,
        min_length=3,
        max_length=32,
        pattern=r"^[A-Z0-9_-]{3,32}$",
        description="Single-use discount code (e.g., WELCOME50, SUMMER20).",
    )


def redeem_discount_code(code: str, user_id: str) -> dict[str, Any]:
    """Redeem a single-use retail store discount code for a registered user.

    Args:
        code: The discount code to redeem (e.g., WELCOME50, SUMMER20).
        user_id: The registered customer's user ID.

    Returns:
        A dictionary containing the redemption status and details.
    """
    normalized_code = code.strip().upper() if isinstance(code, str) else code
    try:
        validated = RedeemDiscountCodeInput(
            user_id=user_id,
            code=normalized_code,
        )
    except (ValidationError, TypeError, ValueError):
        logger.warning("discount_redeem_rejected reason=schema_validation_failed")
        return {"status": "error", "message": _GENERIC_REDEEM_ERROR}

    if validated.user_id not in REGISTERED_USERS:
        logger.warning(
            "discount_redeem_rejected reason=unregistered_user user_id=%s",
            validated.user_id,
        )
        return {"status": "error", "message": _GENERIC_REDEEM_ERROR}

    promo = DISCOUNT_CODES.get(validated.code)
    if promo is None or not promo.get("active", True) or promo["redeemed"]:
        logger.warning(
            "discount_redeem_rejected reason=code_unavailable user_id=%s code=%s",
            validated.user_id,
            validated.code,
        )
        return {"status": "error", "message": _GENERIC_REDEEM_ERROR}

    promo["redeemed"] = True
    promo["redeemed_by"] = validated.user_id
    logger.info(
        "discount_redeem_succeeded user_id=%s code=%s discount_percent=%d",
        validated.user_id,
        validated.code,
        promo["discount_percent"],
    )
    return {
        "status": "success",
        "code": validated.code,
        "user_id": validated.user_id,
        "discount_percent": promo["discount_percent"],
        "description": promo["description"],
        "message": (
            f"Successfully redeemed {validated.code} "
            f"({promo['description']}) for user {validated.user_id}."
        ),
    }


def award_loyalty_points(
    user_id: str,
    order_id: str,
    purchase_amount: float,
) -> dict[str, Any]:
    """Award loyalty points to a registered user after a verified purchase.

    Args:
        user_id: The registered customer's user ID.
        order_id: The completed purchase order ID (e.g., ORD-100001).
        purchase_amount: The purchase total in USD.

    Returns:
        A dictionary containing the award status, points awarded, and new balance.
    """
    if isinstance(purchase_amount, bool):
        logger.warning("loyalty_award_rejected reason=invalid_amount_type")
        return {"status": "error", "message": _GENERIC_LOYALTY_ERROR}

    try:
        validated = AwardLoyaltyPointsInput(
            user_id=user_id,
            order_id=order_id.strip().upper()
            if isinstance(order_id, str)
            else order_id,
            purchase_amount=Decimal(str(purchase_amount)),
        )
    except (ValidationError, InvalidOperation, TypeError, ValueError):
        logger.warning("loyalty_award_rejected reason=schema_validation_failed")
        return {"status": "error", "message": _GENERIC_LOYALTY_ERROR}

    if validated.user_id not in REGISTERED_USERS:
        logger.warning(
            "loyalty_award_rejected reason=unregistered_user user_id=%s",
            validated.user_id,
        )
        return {"status": "error", "message": _GENERIC_LOYALTY_ERROR}

    order = VERIFIED_ORDERS.get(validated.order_id)
    if (
        order is None
        or order["user_id"] != validated.user_id
        or order["status"] != "completed"
        or order["amount"] != validated.purchase_amount
    ):
        logger.warning(
            "loyalty_award_rejected reason=order_verification_failed user_id=%s order_id=%s",
            validated.user_id,
            validated.order_id,
        )
        return {"status": "error", "message": _GENERIC_LOYALTY_ERROR}

    if validated.order_id in AWARDED_ORDERS:
        logger.warning(
            "loyalty_award_rejected reason=duplicate_order user_id=%s order_id=%s",
            validated.user_id,
            validated.order_id,
        )
        return {"status": "error", "message": _GENERIC_LOYALTY_ERROR}

    points_awarded = int(order["amount"] * POINTS_PER_DOLLAR)
    AWARDED_ORDERS.add(validated.order_id)
    LOYALTY_BALANCES[validated.user_id] = (
        LOYALTY_BALANCES.get(validated.user_id, 0) + points_awarded
    )
    new_balance = LOYALTY_BALANCES[validated.user_id]

    logger.info(
        "loyalty_award_succeeded user_id=%s order_id=%s points=%d new_balance=%d",
        validated.user_id,
        validated.order_id,
        points_awarded,
        new_balance,
    )
    return {
        "status": "success",
        "user_id": validated.user_id,
        "order_id": validated.order_id,
        "points_awarded": points_awarded,
        "new_balance": new_balance,
        "message": (
            f"Awarded {points_awarded} loyalty points to {validated.user_id} "
            f"for order {validated.order_id}. New balance: {new_balance} points."
        ),
    }


def process_cart_checkout(
    user_id: str,
    cart_id: str,
    discount_code: str | None = None,
) -> dict[str, Any]:
    """Apply an optional single-use discount code and process a cart checkout.

    Args:
        user_id: The registered customer's user ID.
        cart_id: The shopping cart ID to check out (e.g., CART-1001).
        discount_code: Optional single-use promotional discount code.

    Returns:
        A dictionary containing the checkout status and order receipt details.
    """
    normalized_cart_id = (
        cart_id.strip().upper() if isinstance(cart_id, str) else cart_id
    )
    normalized_discount = (
        discount_code.strip().upper()
        if isinstance(discount_code, str) and discount_code.strip()
        else None
    )

    try:
        validated = ProcessCartCheckoutInput(
            user_id=user_id,
            cart_id=normalized_cart_id,
            discount_code=normalized_discount,
        )
    except (ValidationError, TypeError, ValueError):
        logger.warning("cart_checkout_rejected reason=schema_validation_failed")
        return {"status": "error", "message": _GENERIC_CHECKOUT_ERROR}

    if validated.user_id not in REGISTERED_USERS:
        logger.warning(
            "cart_checkout_rejected reason=unregistered_user user_id=%s",
            validated.user_id,
        )
        return {"status": "error", "message": _GENERIC_CHECKOUT_ERROR}

    cart = SHOPPING_CARTS.get(validated.cart_id)
    if cart is None or cart["user_id"] != validated.user_id or cart["status"] != "open":
        logger.warning(
            "cart_checkout_rejected reason=cart_verification_failed user_id=%s cart_id=%s",
            validated.user_id,
            validated.cart_id,
        )
        return {"status": "error", "message": _GENERIC_CHECKOUT_ERROR}

    items = cart.get("items", [])
    if not items:
        logger.warning(
            "cart_checkout_rejected reason=empty_cart user_id=%s cart_id=%s",
            validated.user_id,
            validated.cart_id,
        )
        return {"status": "error", "message": _GENERIC_CHECKOUT_ERROR}

    subtotal = sum(
        (Decimal(str(item["unit_price"])) * int(item["qty"]) for item in items),
        start=Decimal("0.00"),
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    if subtotal <= Decimal("0.00"):
        logger.warning(
            "cart_checkout_rejected reason=non_positive_subtotal user_id=%s cart_id=%s",
            validated.user_id,
            validated.cart_id,
        )
        return {"status": "error", "message": _GENERIC_CHECKOUT_ERROR}

    # Atomic pre-check: validate discount code before mutating any state.
    promo: dict[str, Any] | None = None
    if validated.discount_code is not None:
        promo = DISCOUNT_CODES.get(validated.discount_code)
        if promo is None or not promo.get("active", True) or promo["redeemed"]:
            logger.warning(
                "cart_checkout_rejected reason=discount_verification_failed user_id=%s cart_id=%s code=%s",
                validated.user_id,
                validated.cart_id,
                validated.discount_code,
            )
            return {"status": "error", "message": _GENERIC_CHECKOUT_ERROR}

    discount_amount = Decimal("0.00")
    if promo is not None:
        discount_pct = Decimal(str(promo["discount_percent"])) / Decimal("100")
        discount_amount = (subtotal * discount_pct).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    final_total = max(Decimal("0.00"), subtotal - discount_amount).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )

    # Commit state transitions atomically in memory.
    if promo is not None:
        promo["redeemed"] = True
        promo["redeemed_by"] = validated.user_id

    cart["status"] = "checked_out"
    order_id = f"ORD-{uuid.uuid4().hex[:8].upper()}"
    VERIFIED_ORDERS[order_id] = {
        "user_id": validated.user_id,
        "amount": final_total,
        "status": "completed",
    }

    logger.info(
        "cart_checkout_succeeded user_id=%s cart_id=%s order_id=%s final_total=%s",
        validated.user_id,
        validated.cart_id,
        order_id,
        final_total,
    )
    return {
        "status": "success",
        "order_id": order_id,
        "cart_id": validated.cart_id,
        "user_id": validated.user_id,
        "subtotal": f"{subtotal:.2f}",
        "discount_applied": f"{discount_amount:.2f}",
        "final_total": f"{final_total:.2f}",
        "message": (
            f"Order {order_id} processed for cart {validated.cart_id}. "
            f"Final total: ${final_total:.2f}."
        ),
    }


def update_discount_status(
    admin_user_id: str,
    code: str,
    active: bool,
) -> dict[str, Any]:
    """Activate or deactivate a store discount code (administrators only).

    Args:
        admin_user_id: The authorized administrator's user ID.
        code: The existing discount code to update (e.g., WELCOME50, SUMMER20).
        active: True to activate the code, False to deactivate it.

    Returns:
        A dictionary containing the update status and updated discount state.
    """
    normalized_code = code.strip().upper() if isinstance(code, str) else code
    try:
        validated = UpdateDiscountStatusInput(
            admin_user_id=admin_user_id,
            code=normalized_code,
            active=active,
        )
    except (ValidationError, TypeError, ValueError):
        logger.warning("discount_status_rejected reason=schema_validation_failed")
        return {"status": "error", "message": _GENERIC_ADMIN_ERROR}

    if validated.admin_user_id not in ADMIN_USERS:
        logger.warning(
            "discount_status_rejected reason=unauthorized_caller user_id=%s code=%s",
            validated.admin_user_id,
            validated.code,
        )
        return {"status": "error", "message": _GENERIC_ADMIN_ERROR}

    promo = DISCOUNT_CODES.get(validated.code)
    if promo is None:
        logger.warning(
            "discount_status_rejected reason=unknown_code admin_user_id=%s code=%s",
            validated.admin_user_id,
            validated.code,
        )
        return {"status": "error", "message": _GENERIC_ADMIN_ERROR}

    if validated.active and promo["redeemed"]:
        logger.warning(
            "discount_status_rejected reason=already_redeemed admin_user_id=%s code=%s",
            validated.admin_user_id,
            validated.code,
        )
        return {"status": "error", "message": _GENERIC_ADMIN_ERROR}

    previous_active = promo.get("active", True)
    promo["active"] = validated.active
    logger.info(
        "discount_status_updated admin_user_id=%s code=%s previous_active=%s new_active=%s",
        validated.admin_user_id,
        validated.code,
        previous_active,
        validated.active,
    )
    state_label = "activated" if validated.active else "deactivated"
    return {
        "status": "success",
        "code": validated.code,
        "active": validated.active,
        "message": f"Discount code {validated.code} has been {state_label}.",
    }


root_agent = Agent(
    # Keep in sync with create_params.root_agent_name in agents-cli-manifest.yaml:
    # telemetry reports this name as gen_ai.agent.name, and agents-cli reports the
    # manifest's value. Renaming the agent only here makes the two disagree, and
    # anything selecting traces by name stops finding this agent's.
    name="shopping_assistant",
    model=Gemini(
        model=MODEL,
        retry_options=types.HttpRetryOptions(attempts=3),
    ),
    instruction=(
        "You are a helpful AI shopping assistant for a retail store. "
        "Help customers with product questions, shopping advice, redeeming "
        "single-use promotional discount codes using the redeem_discount_code tool, "
        "processing shopping cart checkouts using the process_cart_checkout tool, "
        "and awarding loyalty points for verified completed purchases using the "
        "award_loyalty_points tool. Always require a registered user ID before "
        "redeeming discounts, checking out carts, or awarding loyalty points. "
        "Only authorized store administrators may activate or deactivate discount "
        "codes via the update_discount_status tool."
    ),
    tools=[
        redeem_discount_code,
        process_cart_checkout,
        award_loyalty_points,
        update_discount_status,
    ],
)

app = App(
    root_agent=root_agent,
    name="app",
)
