from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import PointAccount, PointLedger, RedemptionOrder


class PointServiceError(ValueError):
    code = "POINTS_ERROR"


class InsufficientPointsError(PointServiceError):
    code = "INSUFFICIENT_POINTS"


class InsufficientFrozenPointsError(PointServiceError):
    code = "INSUFFICIENT_FROZEN_POINTS"


def get_account_for_update(db: Session, user_id: int) -> PointAccount:
    account = db.scalar(
        select(PointAccount).where(PointAccount.user_id == user_id).with_for_update()
    )
    if account is None:
        account = PointAccount(user_id=user_id)
        db.add(account)
        db.flush()
    return account


def _write_ledger(
    db: Session,
    account: PointAccount,
    *,
    ledger_type: str,
    available_delta: int,
    frozen_delta: int,
    order_id: int | None = None,
    admin_user_id: int | None = None,
    remark: str = "",
) -> PointLedger:
    account.available_balance += available_delta
    account.frozen_balance += frozen_delta
    if account.available_balance < 0:
        raise InsufficientPointsError("available balance cannot become negative")
    if account.frozen_balance < 0:
        raise InsufficientFrozenPointsError("frozen balance cannot become negative")
    account.version += 1
    ledger = PointLedger(
        user_id=account.user_id,
        type=ledger_type,
        available_delta=available_delta,
        frozen_delta=frozen_delta,
        available_after=account.available_balance,
        frozen_after=account.frozen_balance,
        order_id=order_id,
        admin_user_id=admin_user_id,
        remark=remark,
    )
    db.add(ledger)
    db.flush()
    return ledger


def adjust_points(
    db: Session,
    *,
    user_id: int,
    delta: int,
    admin_user_id: int,
    remark: str,
) -> PointLedger:
    if delta == 0:
        raise ValueError("point delta cannot be zero")
    account = get_account_for_update(db, user_id)
    return _write_ledger(
        db,
        account,
        ledger_type="ADMIN_RECHARGE" if delta > 0 else "ADMIN_DEDUCT",
        available_delta=delta,
        frozen_delta=0,
        admin_user_id=admin_user_id,
        remark=remark,
    )


def freeze_points(
    db: Session,
    *,
    user_id: int,
    amount: int,
    order_id: int,
    remark: str = "",
) -> PointLedger:
    if amount <= 0:
        raise ValueError("freeze amount must be positive")
    account = get_account_for_update(db, user_id)
    if account.available_balance < amount:
        raise InsufficientPointsError("insufficient available points")
    return _write_ledger(
        db,
        account,
        ledger_type="REDEEM_FREEZE",
        available_delta=-amount,
        frozen_delta=amount,
        order_id=order_id,
        remark=remark,
    )


def refund_frozen_points(
    db: Session,
    *,
    user_id: int,
    amount: int,
    order_id: int,
    ledger_type: str = "REDEEM_REFUND",
    remark: str = "",
) -> PointLedger:
    if amount <= 0:
        raise ValueError("refund amount must be positive")
    account = get_account_for_update(db, user_id)
    if account.frozen_balance < amount:
        raise InsufficientFrozenPointsError("insufficient frozen points")
    return _write_ledger(
        db,
        account,
        ledger_type=ledger_type,
        available_delta=amount,
        frozen_delta=-amount,
        order_id=order_id,
        remark=remark,
    )


def settle_redemption(
    db: Session,
    *,
    order: RedemptionOrder,
    delivered_quantity: int,
    ledger_type: str = "REDEEM_CHARGE",
    remark: str = "",
) -> PointLedger:
    """Consume the order's full freeze and refund any undelivered quantity.

    The caller owns the transaction and is responsible for updating order status.
    """
    if delivered_quantity < 0 or delivered_quantity > order.requested_quantity:
        raise ValueError("delivered quantity is outside the order range")
    if order.charged_points != 0:
        raise ValueError("order points have already been settled")
    amount = order.frozen_points
    account = get_account_for_update(db, order.user_id)
    if account.frozen_balance < amount:
        raise InsufficientFrozenPointsError("insufficient frozen points")
    ledger = _write_ledger(
        db,
        account,
        ledger_type=ledger_type,
        available_delta=amount - delivered_quantity,
        frozen_delta=-amount,
        order_id=order.id,
        remark=remark,
    )
    order.delivered_quantity = delivered_quantity
    order.charged_points = delivered_quantity
    return ledger


def cancel_order_points(db: Session, order: RedemptionOrder, remark: str = "") -> PointLedger:
    return refund_frozen_points(
        db,
        user_id=order.user_id,
        amount=order.frozen_points,
        order_id=order.id,
        ledger_type="ORDER_CANCEL_REFUND",
        remark=remark,
    )
