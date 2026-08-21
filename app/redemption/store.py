from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.models import DeliveredAccount, PointAccount, PointLedger, RedemptionOrder, SupplierState
from app.redemption.constants import FAILED, PARTIAL_SUCCESS, PROCESSING, QUEUED, SUCCESS, UNKNOWN
from app.redemption.worker import WorkItem
from app.supplier import ClaimResult, PreviewResult


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class SQLAlchemyRedemptionStore:
    """Transactional queue and points settlement backed by SQLAlchemy."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        encrypt_payload: Callable[[bytes], bytes],
    ) -> None:
        self._session_factory = session_factory
        self._encrypt_payload = encrypt_payload

    async def take_next(self, *, worker_id: str, lease: timedelta) -> WorkItem | None:
        return await asyncio.to_thread(self._take_next, worker_id, lease)

    async def heartbeat(self, order_id: int, *, lease: timedelta) -> None:
        await asyncio.to_thread(self._heartbeat, order_id, lease)

    async def record_preview(self, preview: PreviewResult) -> None:
        await asyncio.to_thread(self._record_preview, preview)

    async def complete(
        self,
        item: WorkItem,
        *,
        preview: PreviewResult,
        result: ClaimResult,
    ) -> None:
        await asyncio.to_thread(self._complete, item, preview, result)

    async def fail(self, item: WorkItem, *, code: str, message: str) -> None:
        await asyncio.to_thread(self._fail, item, code, message)

    async def mark_unknown(self, item: WorkItem, *, code: str, message: str) -> None:
        await asyncio.to_thread(self._mark_unknown, item, code, message)

    def _take_next(self, worker_id: str, lease: timedelta) -> WorkItem | None:
        now = _utcnow()
        with self._session_factory.begin() as session:
            state = self._state_for_update(session)
            if state.queue_paused:
                return None

            unknown = session.scalar(
                select(RedemptionOrder.id).where(RedemptionOrder.status == UNKNOWN).limit(1)
            )
            if unknown is not None:
                state.queue_paused = True
                state.pause_reason = "存在结果待核查的兑换订单"
                return None

            processing = session.scalar(
                select(RedemptionOrder)
                .where(RedemptionOrder.status == PROCESSING)
                .order_by(RedemptionOrder.queue_sequence.asc(), RedemptionOrder.id.asc())
                .with_for_update()
                .limit(1)
            )
            if processing is not None:
                expires_at = processing.lease_expires_at
                if expires_at is not None and _as_utc(expires_at) > now:
                    return None
                processing.status = UNKNOWN
                processing.failure_code = "WORKER_LEASE_EXPIRED"
                processing.failure_message = "兑换进程租约已过期，结果需要人工核查"
                processing.updated_at = now
                state.queue_paused = True
                state.pause_reason = f"订单 {processing.order_no} 的处理租约已过期"
                return None

            order = session.scalar(
                select(RedemptionOrder)
                .where(RedemptionOrder.status == QUEUED)
                .order_by(RedemptionOrder.queue_sequence.asc(), RedemptionOrder.id.asc())
                .with_for_update()
                .limit(1)
            )
            if order is None:
                return None

            order.status = PROCESSING
            order.worker_id = worker_id
            order.processing_started_at = now
            order.heartbeat_at = now
            order.lease_expires_at = now + lease
            order.failure_code = None
            order.failure_message = None
            order.updated_at = now
            session.flush()
            return WorkItem(
                order_id=order.id,
                user_id=order.user_id,
                requested_quantity=order.requested_quantity,
                frozen_points=order.frozen_points,
            )

    def _heartbeat(self, order_id: int, lease: timedelta) -> None:
        now = _utcnow()
        with self._session_factory.begin() as session:
            order = session.get(RedemptionOrder, order_id, with_for_update=True)
            if order is None or order.status != PROCESSING:
                raise RuntimeError("processing order no longer owns its lease")
            order.heartbeat_at = now
            order.lease_expires_at = now + lease
            order.updated_at = now

    def _record_preview(self, preview: PreviewResult) -> None:
        now = _utcnow()
        with self._session_factory.begin() as session:
            state = self._state_for_update(session)
            state.customer_id = preview.customer_id
            state.upstream_balance = preview.balance
            state.available_stock = preview.available_stock
            state.max_quantity = preview.max_quantity
            state.snapshot_status = "available"
            state.snapshot_at = now
            state.updated_at = now

    def _complete(self, item: WorkItem, preview: PreviewResult, result: ClaimResult) -> None:
        delivered = result.delivered_quantity
        if not 0 < delivered <= item.requested_quantity:
            raise RuntimeError("claim settlement requires a positive, bounded delivery count")

        serialized_accounts: list[tuple[bytes, str]] = []
        for account in result.accounts:
            plaintext = _canonical_json(account)
            serialized_accounts.append((plaintext, hashlib.sha256(plaintext).hexdigest()))

        now = _utcnow()
        with self._session_factory.begin() as session:
            order = self._processing_order_for_update(session, item.order_id)
            account = self._point_account_for_update(session, order.user_id)
            if account.frozen_balance < order.frozen_points:
                raise RuntimeError("frozen points are insufficient for settlement")

            fingerprints = [fingerprint for _, fingerprint in serialized_accounts]
            if fingerprints:
                existing = session.scalar(
                    select(DeliveredAccount.id)
                    .where(DeliveredAccount.payload_fingerprint.in_(fingerprints))
                    .limit(1)
                )
                if existing is not None:
                    raise RuntimeError("supplier returned an account delivered by an earlier order")

            charged = delivered
            refunded = order.frozen_points - charged
            account.frozen_balance -= charged
            account.version += 1
            account.updated_at = now
            session.add(
                PointLedger(
                    user_id=order.user_id,
                    type="REDEEM_CHARGE",
                    available_delta=0,
                    frozen_delta=-charged,
                    available_after=account.available_balance,
                    frozen_after=account.frozen_balance,
                    order_id=order.id,
                    remark=f"兑换订单 {order.order_no} 成功交付 {charged} 个账号",
                )
            )

            if refunded:
                account.available_balance += refunded
                account.frozen_balance -= refunded
                account.version += 1
                session.add(
                    PointLedger(
                        user_id=order.user_id,
                        type="REDEEM_REFUND",
                        available_delta=refunded,
                        frozen_delta=-refunded,
                        available_after=account.available_balance,
                        frozen_after=account.frozen_balance,
                        order_id=order.id,
                        remark=f"兑换订单 {order.order_no} 未交付部分退回 {refunded} 积分",
                    )
                )

            for index, (plaintext, fingerprint) in enumerate(serialized_accounts, start=1):
                session.add(
                    DeliveredAccount(
                        order_id=order.id,
                        user_id=order.user_id,
                        account_index=index,
                        encrypted_payload=self._encrypt_payload(plaintext),
                        payload_fingerprint=fingerprint,
                    )
                )

            order.delivered_quantity = delivered
            order.charged_points = charged
            order.status = SUCCESS if delivered == order.requested_quantity else PARTIAL_SUCCESS
            order.upstream_transaction_id = result.transaction_id
            order.upstream_customer_id = _claim_customer_id(result.customer) or preview.customer_id
            order.completed_at = now
            order.heartbeat_at = now
            order.lease_expires_at = None
            order.failure_code = None
            order.failure_message = None
            order.updated_at = now

            state = self._state_for_update(session)
            state.reserved_quantity = max(0, state.reserved_quantity - order.requested_quantity)
            _apply_claim_customer_snapshot(state, result.customer, preview, delivered)
            state.snapshot_at = now
            state.snapshot_status = "available"
            state.updated_at = now

    def _fail(self, item: WorkItem, code: str, message: str) -> None:
        now = _utcnow()
        with self._session_factory.begin() as session:
            order = self._processing_order_for_update(session, item.order_id)
            account = self._point_account_for_update(session, order.user_id)
            refund = order.frozen_points
            if account.frozen_balance < refund:
                raise RuntimeError("frozen points are insufficient for refund")

            account.available_balance += refund
            account.frozen_balance -= refund
            account.version += 1
            account.updated_at = now
            session.add(
                PointLedger(
                    user_id=order.user_id,
                    type="REDEEM_REFUND",
                    available_delta=refund,
                    frozen_delta=-refund,
                    available_after=account.available_balance,
                    frozen_after=account.frozen_balance,
                    order_id=order.id,
                    remark=f"兑换订单 {order.order_no} 失败，退回 {refund} 积分",
                )
            )

            order.status = FAILED
            order.delivered_quantity = 0
            order.charged_points = 0
            order.failure_code = code[:80]
            order.failure_message = message[:500]
            order.completed_at = now
            order.heartbeat_at = now
            order.lease_expires_at = None
            order.updated_at = now

            state = self._state_for_update(session)
            state.reserved_quantity = max(0, state.reserved_quantity - order.requested_quantity)
            state.updated_at = now

    def _mark_unknown(self, item: WorkItem, code: str, message: str) -> None:
        now = _utcnow()
        with self._session_factory.begin() as session:
            order = session.get(RedemptionOrder, item.order_id, with_for_update=True)
            if order is None:
                raise RuntimeError("redemption order does not exist")
            if order.status not in {PROCESSING, UNKNOWN}:
                raise RuntimeError(f"cannot mark {order.status} order as UNKNOWN")
            order.status = UNKNOWN
            order.failure_code = code[:80]
            order.failure_message = message[:500]
            order.heartbeat_at = now
            order.lease_expires_at = None
            order.updated_at = now

            state = self._state_for_update(session)
            state.queue_paused = True
            state.pause_reason = f"订单 {order.order_no} 的上游兑换结果待核查"
            state.updated_at = now

    @staticmethod
    def _state_for_update(session: Session) -> SupplierState:
        state = session.get(SupplierState, 1, with_for_update=True)
        if state is None:
            state = SupplierState(id=1)
            session.add(state)
            session.flush()
        return state

    @staticmethod
    def _processing_order_for_update(session: Session, order_id: int) -> RedemptionOrder:
        order = session.get(RedemptionOrder, order_id, with_for_update=True)
        if order is None:
            raise RuntimeError("redemption order does not exist")
        if order.status != PROCESSING:
            raise RuntimeError(f"expected PROCESSING order, got {order.status}")
        return order

    @staticmethod
    def _point_account_for_update(session: Session, user_id: int) -> PointAccount:
        account = session.get(PointAccount, user_id, with_for_update=True)
        if account is None:
            raise RuntimeError("point account does not exist")
        return account


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _claim_customer_id(customer: Mapping[str, Any]) -> str | None:
    value = customer.get("customerId", customer.get("id"))
    return str(value).strip() if isinstance(value, (str, int)) and str(value).strip() else None


def _non_negative_customer_int(customer: Mapping[str, Any], *keys: str) -> int | None:
    for key in keys:
        value = customer.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return None


def _apply_claim_customer_snapshot(
    state: SupplierState,
    customer: Mapping[str, Any],
    preview: PreviewResult,
    delivered: int,
) -> None:
    state.customer_id = _claim_customer_id(customer) or preview.customer_id
    balance = _non_negative_customer_int(customer, "balance")
    available_stock = _non_negative_customer_int(customer, "availableStock", "available_stock")
    state.upstream_balance = balance if balance is not None else max(0, preview.balance - delivered)
    state.available_stock = (
        available_stock
        if available_stock is not None
        else max(0, preview.available_stock - delivered)
    )
    max_quantity = _non_negative_customer_int(customer, "maxQuantity", "max_quantity")
    if max_quantity is not None:
        state.max_quantity = max_quantity
    else:
        state.max_quantity = min(state.upstream_balance, state.available_stock)
