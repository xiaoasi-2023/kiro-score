from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import get_db
from app.models import (
    AdminAuditLog,
    PointAccount,
    PointLedger,
    RedemptionOrder,
    SupplierState,
    User,
    utcnow,
)
from app.schemas import (
    AdminPointAdjustmentRequest,
    LoginRequest,
    QueuePauseRequest,
    QueueResumeRequest,
    UnknownResolutionRequest,
    UserStatusRequest,
)
from app.security import (
    clear_session_cookie,
    create_session,
    delete_session,
    require_admin,
    set_session_cookie,
    verify_password,
)
from app.services.points import InsufficientPointsError, adjust_points, settle_redemption


router = APIRouter(prefix="/admin-api", tags=["admin"])


def _request_id(request: Request) -> str:
    return (request.headers.get("X-Request-ID") or str(uuid.uuid4()))[:64]


def _audit(
    db: Session,
    request: Request,
    admin: User,
    *,
    action: str,
    target_type: str,
    target_id: str,
    detail: dict,
) -> None:
    db.add(
        AdminAuditLog(
            admin_user_id=admin.id,
            action=action,
            target_type=target_type,
            target_id=target_id,
            request_id=_request_id(request),
            detail_json=detail,
            ip_address=request.client.host if request.client else None,
        )
    )


def _user_data(user: User, account: PointAccount | None = None) -> dict:
    data = {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "role": user.role,
        "status": user.status,
        "lastLoginAt": user.last_login_at,
        "createdAt": user.created_at,
        "updatedAt": user.updated_at,
    }
    if account is not None:
        data["points"] = {
            "available": account.available_balance,
            "frozen": account.frozen_balance,
            "version": account.version,
        }
    return data


def _order_data(order: RedemptionOrder) -> dict:
    return {
        "orderNo": order.order_no,
        "userId": order.user_id,
        "status": order.status,
        "queueSequence": order.queue_sequence,
        "requestedQuantity": order.requested_quantity,
        "deliveredQuantity": order.delivered_quantity,
        "frozenPoints": order.frozen_points,
        "chargedPoints": order.charged_points,
        "upstreamTransactionId": order.upstream_transaction_id,
        "upstreamCustomerId": order.upstream_customer_id,
        "workerId": order.worker_id,
        "failureCode": order.failure_code,
        "failureMessage": order.failure_message,
        "processingStartedAt": order.processing_started_at,
        "leaseExpiresAt": order.lease_expires_at,
        "createdAt": order.created_at,
        "completedAt": order.completed_at,
    }


@router.post("/auth/login")
def admin_login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)) -> dict:
    username = payload.username.strip().lower()
    admin = db.scalar(select(User).where(User.username == username, User.role == "admin"))
    if admin is None or not verify_password(payload.password, admin.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="INVALID_CREDENTIALS")
    if admin.status != "active":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="USER_DISABLED")
    admin.last_login_at = utcnow()
    token = create_session(db, admin)
    db.commit()
    set_session_cookie(response, token, admin=True)
    return {"code": "OK", "message": "登录成功", "data": {"user": _user_data(admin)}}


@router.post("/auth/logout")
def admin_logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict:
    delete_session(db, request.cookies.get(settings.admin_session_cookie_name))
    db.commit()
    clear_session_cookie(response, admin=True)
    return {"code": "OK", "message": "已退出登录", "data": {}}


@router.get("/auth/session")
def admin_session(admin: User = Depends(require_admin)) -> dict:
    return {"code": "OK", "message": "success", "data": {"user": _user_data(admin)}}


@router.get("/overview")
def admin_overview(admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    del admin
    state = db.get(SupplierState, 1) or SupplierState(id=1)
    counts = dict(
        db.execute(
            select(RedemptionOrder.status, func.count(RedemptionOrder.id)).group_by(RedemptionOrder.status)
        ).all()
    )
    user_count = db.scalar(select(func.count(User.id)).where(User.role == "user")) or 0
    return {
        "code": "OK",
        "message": "success",
        "data": {
            "users": user_count,
            "orders": counts,
            "queue": {
                "paused": state.queue_paused,
                "pauseReason": state.pause_reason,
                "reserved": state.reserved_quantity,
            },
            "supplier": {
                "customerId": state.customer_id,
                "balance": state.upstream_balance,
                "availableStock": state.available_stock,
                "maxQuantity": state.max_quantity,
                "snapshotStatus": state.snapshot_status,
                "snapshotAt": state.snapshot_at,
            },
        },
    }


@router.get("/users")
def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100, alias="pageSize"),
    keyword: str | None = Query(None, max_length=64, alias="q"),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    del admin
    conditions = [User.role == "user"]
    if keyword:
        conditions.append(User.username.ilike(f"%{keyword.strip()}%"))
    total = db.scalar(select(func.count(User.id)).where(*conditions)) or 0
    rows = db.execute(
        select(User, PointAccount)
        .join(PointAccount, PointAccount.user_id == User.id)
        .where(*conditions)
        .order_by(User.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "code": "OK",
        "message": "success",
        "data": {"items": [_user_data(user, account) for user, account in rows], "total": total, "page": page, "pageSize": page_size},
    }


@router.get("/users/{user_id}")
def get_user(user_id: int, admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    del admin
    user = db.get(User, user_id)
    if user is None or user.role != "user":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="USER_NOT_FOUND")
    return {"code": "OK", "message": "success", "data": _user_data(user, db.get(PointAccount, user.id))}


@router.post("/users/{user_id}/points")
def update_user_points(
    user_id: int,
    payload: AdminPointAdjustmentRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    user = db.get(User, user_id)
    if user is None or user.role != "user":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="USER_NOT_FOUND")
    delta = payload.points if payload.operation == "add" else -payload.points
    try:
        ledger = adjust_points(
            db,
            user_id=user.id,
            delta=delta,
            admin_user_id=admin.id,
            remark=payload.remark,
        )
    except InsufficientPointsError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="INSUFFICIENT_POINTS") from exc
    _audit(
        db,
        request,
        admin,
        action="POINTS_ADJUSTED",
        target_type="user",
        target_id=str(user.id),
        detail={"operation": payload.operation, "points": payload.points, "remark": payload.remark},
    )
    db.commit()
    return {
        "code": "OK",
        "message": "积分调整成功",
        "data": {"available": ledger.available_after, "frozen": ledger.frozen_after, "ledgerId": ledger.id},
    }


@router.post("/users/{user_id}/status")
def update_user_status(
    user_id: int,
    payload: UserStatusRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    user = db.get(User, user_id)
    if user is None or user.role != "user":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="USER_NOT_FOUND")
    old_status = user.status
    user.status = payload.status
    _audit(
        db,
        request,
        admin,
        action="USER_STATUS_CHANGED",
        target_type="user",
        target_id=str(user.id),
        detail={"from": old_status, "to": payload.status, "remark": payload.remark},
    )
    db.commit()
    return {"code": "OK", "message": "用户状态已更新", "data": _user_data(user)}


@router.get("/point-ledger")
def list_point_ledger(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200, alias="pageSize"),
    user_id: int | None = Query(None, alias="userId"),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    del admin
    conditions = [PointLedger.user_id == user_id] if user_id is not None else []
    total = db.scalar(select(func.count(PointLedger.id)).where(*conditions)) or 0
    items = db.scalars(
        select(PointLedger)
        .where(*conditions)
        .order_by(PointLedger.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "code": "OK",
        "message": "success",
        "data": {
            "items": [
                {
                    "id": item.id,
                    "userId": item.user_id,
                    "type": item.type,
                    "availableDelta": item.available_delta,
                    "frozenDelta": item.frozen_delta,
                    "availableAfter": item.available_after,
                    "frozenAfter": item.frozen_after,
                    "orderId": item.order_id,
                    "adminUserId": item.admin_user_id,
                    "remark": item.remark,
                    "createdAt": item.created_at,
                }
                for item in items
            ],
            "total": total,
            "page": page,
            "pageSize": page_size,
        },
    }


@router.get("/redemptions")
def list_orders(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100, alias="pageSize"),
    order_status: str | None = Query(None, alias="status"),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    del admin
    conditions = [RedemptionOrder.status == order_status] if order_status else []
    total = db.scalar(select(func.count(RedemptionOrder.id)).where(*conditions)) or 0
    items = db.scalars(
        select(RedemptionOrder)
        .where(*conditions)
        .order_by(RedemptionOrder.queue_sequence.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "code": "OK",
        "message": "success",
        "data": {"items": [_order_data(item) for item in items], "total": total, "page": page, "pageSize": page_size},
    }


@router.get("/redemptions/{order_no}")
def get_order(order_no: str, admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    del admin
    order = db.scalar(select(RedemptionOrder).where(RedemptionOrder.order_no == order_no))
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ORDER_NOT_FOUND")
    return {"code": "OK", "message": "success", "data": _order_data(order)}


@router.post("/redemptions/{order_no}/resolve")
def resolve_unknown_order(
    order_no: str,
    payload: UnknownResolutionRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    order = db.scalar(
        select(RedemptionOrder).where(RedemptionOrder.order_no == order_no).with_for_update()
    )
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ORDER_NOT_FOUND")
    if order.status != "UNKNOWN":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="ORDER_NOT_UNKNOWN")
    delivered = payload.delivered_quantity
    if payload.outcome == "failed" and delivered != 0:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="INVALID_DELIVERED_QUANTITY")
    if payload.outcome == "success" and delivered != order.requested_quantity:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="INVALID_DELIVERED_QUANTITY")
    if payload.outcome == "partial_success" and not 0 < delivered < order.requested_quantity:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="INVALID_DELIVERED_QUANTITY")
    if delivered > 0 and not payload.upstream_transaction_id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="UPSTREAM_TRANSACTION_ID_REQUIRED")

    settle_redemption(
        db,
        order=order,
        delivered_quantity=delivered,
        ledger_type="UNKNOWN_MANUAL_SETTLEMENT",
        remark=payload.remark,
    )
    order.status = {
        "success": "SUCCESS",
        "partial_success": "PARTIAL_SUCCESS",
        "failed": "FAILED",
    }[payload.outcome]
    order.upstream_transaction_id = payload.upstream_transaction_id
    order.upstream_customer_id = payload.upstream_customer_id
    order.completed_at = utcnow()
    order.lease_expires_at = None
    if payload.outcome == "failed":
        order.failure_code = "MANUALLY_CONFIRMED_FAILED"
        order.failure_message = payload.remark
    else:
        order.failure_code = None
        order.failure_message = None
    state = db.get(SupplierState, 1, with_for_update=True)
    if state is None:
        state = SupplierState(id=1)
        db.add(state)
    state.reserved_quantity = max(0, state.reserved_quantity - order.requested_quantity)
    _audit(
        db,
        request,
        admin,
        action="UNKNOWN_ORDER_RESOLVED",
        target_type="redemption_order",
        target_id=order.order_no,
        detail={
            "outcome": payload.outcome,
            "deliveredQuantity": delivered,
            "upstreamTransactionId": payload.upstream_transaction_id,
            "remark": payload.remark,
        },
    )
    db.commit()
    return {"code": "OK", "message": "未知订单已人工处理", "data": _order_data(order)}


@router.get("/queue")
def get_queue(admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    del admin
    state = db.get(SupplierState, 1) or SupplierState(id=1)
    active = db.scalars(
        select(RedemptionOrder)
        .where(RedemptionOrder.status.in_(("PROCESSING", "UNKNOWN")))
        .order_by(RedemptionOrder.queue_sequence.asc())
    ).all()
    queued = db.scalar(select(func.count(RedemptionOrder.id)).where(RedemptionOrder.status == "QUEUED")) or 0
    return {
        "code": "OK",
        "message": "success",
        "data": {
            "paused": state.queue_paused,
            "pauseReason": state.pause_reason,
            "queuedOrders": queued,
            "activeOrders": [_order_data(item) for item in active],
        },
    }


@router.post("/queue/pause")
def pause_queue(
    payload: QueuePauseRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    state = db.get(SupplierState, 1, with_for_update=True)
    if state is None:
        state = SupplierState(id=1)
        db.add(state)
    state.queue_paused = True
    state.pause_reason = payload.reason
    _audit(
        db,
        request,
        admin,
        action="QUEUE_PAUSED",
        target_type="queue",
        target_id="1",
        detail={"reason": payload.reason},
    )
    db.commit()
    return {"code": "OK", "message": "兑换队列已暂停", "data": {"paused": True, "reason": payload.reason}}


@router.post("/queue/resume")
def resume_queue(
    payload: QueueResumeRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    unknown_count = db.scalar(select(func.count(RedemptionOrder.id)).where(RedemptionOrder.status == "UNKNOWN")) or 0
    if unknown_count:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="UNKNOWN_ORDERS_REQUIRE_RESOLUTION")
    state = db.get(SupplierState, 1, with_for_update=True)
    if state is None:
        state = SupplierState(id=1)
        db.add(state)
    previous_reason = state.pause_reason
    state.queue_paused = False
    state.pause_reason = ""
    _audit(
        db,
        request,
        admin,
        action="QUEUE_RESUMED",
        target_type="queue",
        target_id="1",
        detail={"previousReason": previous_reason, "remark": payload.remark},
    )
    db.commit()
    return {"code": "OK", "message": "兑换队列已恢复", "data": {"paused": False}}


@router.get("/audit-logs")
def list_audit_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200, alias="pageSize"),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    del admin
    total = db.scalar(select(func.count(AdminAuditLog.id))) or 0
    items = db.scalars(
        select(AdminAuditLog)
        .order_by(AdminAuditLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        "code": "OK",
        "message": "success",
        "data": {
            "items": [
                {
                    "id": item.id,
                    "adminUserId": item.admin_user_id,
                    "action": item.action,
                    "targetType": item.target_type,
                    "targetId": item.target_id,
                    "requestId": item.request_id,
                    "detail": item.detail_json,
                    "ipAddress": item.ip_address,
                    "createdAt": item.created_at,
                }
                for item in items
            ],
            "total": total,
            "page": page,
            "pageSize": page_size,
        },
    }


@router.post("/upstream/refresh")
async def refresh_upstream(
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    supplier = getattr(request.app.state, "supplier_client", None)
    if supplier is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="UPSTREAM_NOT_CONFIGURED")
    try:
        preview = await supplier.preview()
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="UPSTREAM_PREVIEW_FAILED") from exc
    state = db.get(SupplierState, 1, with_for_update=True)
    if state is None:
        state = SupplierState(id=1)
        db.add(state)
    state.customer_id = preview.customer_id
    state.upstream_balance = preview.balance
    state.available_stock = preview.available_stock
    state.max_quantity = preview.max_quantity
    state.snapshot_status = "available"
    state.snapshot_at = utcnow()
    _audit(
        db,
        request,
        admin,
        action="UPSTREAM_REFRESHED",
        target_type="supplier",
        target_id="1",
        detail={
            "balance": preview.balance,
            "availableStock": preview.available_stock,
            "maxQuantity": preview.max_quantity,
        },
    )
    db.commit()
    return {
        "code": "OK",
        "message": "上游库存已刷新",
        "data": {
            "customerId": preview.customer_id,
            "upstreamBalance": preview.balance,
            "availableStock": preview.available_stock,
            "maxQuantity": preview.max_quantity,
            "reservedQuantity": state.reserved_quantity,
            "snapshotStatus": state.snapshot_status,
            "snapshotAt": state.snapshot_at,
        },
    }
