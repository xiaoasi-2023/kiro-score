from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import get_db
from app.models import DeliveredAccount, PointAccount, RedemptionOrder, SupplierState, User, utcnow
from app.schemas import RedemptionCreateRequest
from app.security import require_user
from app.services.points import InsufficientPointsError, cancel_order_points, freeze_points


router = APIRouter(prefix="/user-api", tags=["user"])


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def serialize_order(order: RedemptionOrder, queue_position: int | None = None) -> dict:
    data = {
        "orderNo": order.order_no,
        "status": order.status,
        "requestedQuantity": order.requested_quantity,
        "deliveredQuantity": order.delivered_quantity,
        "frozenPoints": order.frozen_points,
        "chargedPoints": order.charged_points,
        "upstreamTransactionId": order.upstream_transaction_id,
        "failureCode": order.failure_code,
        "failureMessage": order.failure_message,
        "createdAt": order.created_at,
        "completedAt": order.completed_at,
        "updatedAt": order.updated_at,
    }
    if queue_position is not None:
        data["queuePosition"] = queue_position
    return data


def _queue_position(db: Session, order: RedemptionOrder) -> int | None:
    if order.status != "QUEUED":
        return None
    return 1 + (db.scalar(
        select(func.count(RedemptionOrder.id)).where(
            RedemptionOrder.status == "QUEUED",
            RedemptionOrder.queue_sequence < order.queue_sequence,
        )
    ) or 0)


@router.post("/redemptions", status_code=status.HTTP_202_ACCEPTED)
def create_redemption(
    payload: RedemptionCreateRequest,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=128),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    existing = db.scalar(
        select(RedemptionOrder).where(
            RedemptionOrder.user_id == user.id,
            RedemptionOrder.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        if existing.requested_quantity != payload.quantity:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="IDEMPOTENCY_CONFLICT")
        return {
            "code": "REDEMPTION_QUEUED" if existing.status == "QUEUED" else "OK",
            "message": "已返回原兑换订单",
            "data": serialize_order(existing, _queue_position(db, existing)),
        }

    state = db.scalar(select(SupplierState).where(SupplierState.id == 1).with_for_update())
    if state is None:
        state = SupplierState(id=1)
        db.add(state)
        db.flush()
    if state.queue_paused:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="QUEUE_PAUSED")

    if state.snapshot_at is None or state.snapshot_status != "available":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="INVENTORY_UNAVAILABLE")
    if (
        settings.inventory_snapshot_stale_seconds > 0
        and (utcnow() - _as_utc(state.snapshot_at)).total_seconds() > settings.inventory_snapshot_stale_seconds
    ):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="INVENTORY_SNAPSHOT_STALE")

    active_orders = db.scalar(
        select(func.count(RedemptionOrder.id)).where(
            RedemptionOrder.user_id == user.id,
            RedemptionOrder.status.in_(("QUEUED", "PROCESSING", "UNKNOWN")),
        )
    ) or 0
    if active_orders >= settings.user_max_queued_orders:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="USER_QUEUE_LIMIT_REACHED")

    quantity = payload.quantity
    if quantity > settings.redemption_max_quantity_per_order:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="INVALID_QUANTITY")
    available_inventory = max(0, state.max_quantity - state.reserved_quantity)
    if quantity > available_inventory:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="INVENTORY_UNAVAILABLE")

    queue_sequence = 1 + (db.scalar(select(func.max(RedemptionOrder.queue_sequence))) or 0)
    now = utcnow()
    order = RedemptionOrder(
        order_no=f"R{now:%Y%m%d%H%M%S}{secrets.token_hex(4).upper()}",
        user_id=user.id,
        idempotency_key=idempotency_key,
        requested_quantity=quantity,
        frozen_points=quantity,
        status="QUEUED",
        queue_sequence=queue_sequence,
    )
    db.add(order)
    try:
        db.flush()
        freeze_points(
            db,
            user_id=user.id,
            amount=quantity,
            order_id=order.id,
            remark=f"兑换订单 {order.order_no} 冻结 {quantity} 积分",
        )
        state.reserved_quantity += quantity
        db.commit()
    except InsufficientPointsError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="INSUFFICIENT_POINTS") from exc
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(RedemptionOrder).where(
                RedemptionOrder.user_id == user.id,
                RedemptionOrder.idempotency_key == idempotency_key,
            )
        )
        if existing is None:
            raise
        return {
            "code": "REDEMPTION_QUEUED",
            "message": "已返回原兑换订单",
            "data": serialize_order(existing, _queue_position(db, existing)),
        }

    db.refresh(order)
    return {
        "code": "REDEMPTION_QUEUED",
        "message": "兑换请求已进入队列",
        "data": serialize_order(order, _queue_position(db, order)),
    }


@router.get("/overview")
def overview(
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    account = db.get(PointAccount, user.id) or PointAccount(user_id=user.id)
    supplier = db.get(SupplierState, 1) or SupplierState(id=1)
    pending_orders = db.scalar(
        select(func.count(RedemptionOrder.id)).where(RedemptionOrder.status.in_(("QUEUED", "PROCESSING", "UNKNOWN")))
    ) or 0
    available_inventory = max(0, supplier.max_quantity - supplier.reserved_quantity)
    stale = (
        supplier.snapshot_at is None
        or (
            settings.inventory_snapshot_stale_seconds > 0
            and (utcnow() - _as_utc(supplier.snapshot_at)).total_seconds()
            > settings.inventory_snapshot_stale_seconds
        )
    )
    return {
        "code": "OK",
        "message": "success",
        "data": {
            "points": {"available": account.available_balance, "frozen": account.frozen_balance},
            "inventory": {
                "upstreamStock": supplier.available_stock,
                "upstreamRedeemable": supplier.max_quantity,
                "reserved": supplier.reserved_quantity,
                "available": available_inventory,
                "snapshotAt": supplier.snapshot_at,
                "stale": stale,
                "status": supplier.snapshot_status,
            },
            "queue": {"paused": supplier.queue_paused, "pendingOrders": pending_orders},
            "maxRedeemQuantity": min(
                account.available_balance,
                available_inventory,
                settings.redemption_max_quantity_per_order,
            ),
        },
    }


@router.get("/redemptions")
def list_redemptions(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100, alias="pageSize"),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict:
    total = db.scalar(select(func.count(RedemptionOrder.id)).where(RedemptionOrder.user_id == user.id)) or 0
    orders = db.scalars(
        select(RedemptionOrder)
        .where(RedemptionOrder.user_id == user.id)
        .order_by(RedemptionOrder.created_at.desc(), RedemptionOrder.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "code": "OK",
        "message": "success",
        "data": {"items": [serialize_order(item) for item in orders], "total": total, "page": page, "pageSize": page_size},
    }


@router.get("/redemptions/{order_no}")
def get_redemption(
    order_no: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict:
    order = db.scalar(
        select(RedemptionOrder).where(RedemptionOrder.order_no == order_no, RedemptionOrder.user_id == user.id)
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ORDER_NOT_FOUND")
    return {"code": "OK", "message": "success", "data": serialize_order(order, _queue_position(db, order))}


@router.get("/redemptions/{order_no}/queue")
def get_redemption_queue(
    order_no: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict:
    order = db.scalar(
        select(RedemptionOrder).where(
            RedemptionOrder.order_no == order_no,
            RedemptionOrder.user_id == user.id,
        )
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ORDER_NOT_FOUND")
    return {"code": "OK", "message": "success", "data": serialize_order(order, _queue_position(db, order))}


@router.post("/redemptions/{order_no}/cancel")
def cancel_redemption(
    order_no: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict:
    order = db.scalar(
        select(RedemptionOrder)
        .where(RedemptionOrder.order_no == order_no, RedemptionOrder.user_id == user.id)
        .with_for_update()
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ORDER_NOT_FOUND")
    if order.status != "QUEUED":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="ORDER_NOT_CANCELLABLE")
    cancel_order_points(db, order, remark=f"用户取消兑换订单 {order.order_no}")
    order.status = "CANCELLED"
    order.completed_at = utcnow()
    state = db.get(SupplierState, 1, with_for_update=True)
    if state is not None:
        state.reserved_quantity = max(0, state.reserved_quantity - order.requested_quantity)
    db.commit()
    return {"code": "OK", "message": "兑换订单已取消", "data": serialize_order(order)}


def _delivered_payloads(db: Session, order: RedemptionOrder, request: Request) -> list[dict]:
    cipher = getattr(request.app.state, "account_cipher", None)
    if cipher is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="ACCOUNT_DATA_UNAVAILABLE")
    rows = db.scalars(
        select(DeliveredAccount)
        .where(DeliveredAccount.order_id == order.id)
        .order_by(DeliveredAccount.account_index.asc())
    ).all()
    result: list[dict] = []
    for row in rows:
        payload = json.loads(cipher.decrypt(row.encrypted_payload).decode("utf-8"))
        result.append({"accountIndex": row.account_index, **payload})
        if row.viewed_at is None:
            row.viewed_at = utcnow()
    db.commit()
    return result


@router.get("/redemptions/{order_no}/accounts")
def get_delivered_accounts(
    order_no: str,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> dict:
    order = db.scalar(
        select(RedemptionOrder).where(
            RedemptionOrder.order_no == order_no,
            RedemptionOrder.user_id == user.id,
        )
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ORDER_NOT_FOUND")
    if order.status not in {"SUCCESS", "PARTIAL_SUCCESS"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="ORDER_NOT_DELIVERED")
    return {"code": "OK", "message": "success", "data": {"items": _delivered_payloads(db, order, request)}}


@router.get("/redemptions/{order_no}/download")
def download_delivered_accounts(
    order_no: str,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
) -> Response:
    order = db.scalar(
        select(RedemptionOrder).where(
            RedemptionOrder.order_no == order_no,
            RedemptionOrder.user_id == user.id,
        )
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ORDER_NOT_FOUND")
    if order.status not in {"SUCCESS", "PARTIAL_SUCCESS"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="ORDER_NOT_DELIVERED")
    content = json.dumps(
        {"orderNo": order.order_no, "accounts": _delivered_payloads(db, order, request)},
        ensure_ascii=False,
        indent=2,
    )
    return Response(
        content=content,
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{order.order_no}.json"'},
    )
