from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx

from app.supplier.errors import (
    SupplierProtocolError,
    SupplierRejectedError,
    SupplierTransportError,
    SupplierUncertainError,
)
from app.supplier.types import ClaimResult, PreviewResult


class KiroSupplierClient:
    """Small async adapter for the Kiro supplier API.

    ``claim`` intentionally has no retry policy. A timeout, connection failure or
    invalid success response is treated as uncertain because the supplier may
    already have consumed balance and issued accounts.
    """

    def __init__(
        self,
        *,
        base_url: str,
        email: str,
        password: str,
        preview_timeout: float = 10.0,
        claim_timeout: float = 60.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._email = email
        self._password = password
        self._preview_timeout = preview_timeout
        self._claim_timeout = claim_timeout
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Accept": "application/json"},
        )

    async def __aenter__(self) -> KiroSupplierClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def preview(self) -> PreviewResult:
        payload = await self._post(
            "/api/customer/preview",
            {"email": self._email, "password": self._password},
            timeout=self._preview_timeout,
            claim=False,
        )
        try:
            customer_id = _required_text(payload, "customerId")
            email = _required_text(payload, "email")
            balance = _non_negative_int(payload, "balance")
            available_stock = _non_negative_int(payload, "availableStock")
            max_quantity = _non_negative_int(payload, "maxQuantity")
        except (TypeError, ValueError, KeyError) as exc:
            raise SupplierProtocolError("上游库存响应结构无效") from exc

        if max_quantity > min(balance, available_stock):
            raise SupplierProtocolError("上游可兑换数量与余额或库存不一致")

        return PreviewResult(
            customer_id=customer_id,
            email=email,
            balance=balance,
            available_stock=available_stock,
            max_quantity=max_quantity,
        )

    async def claim(self, quantity: int) -> ClaimResult:
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            raise ValueError("quantity must be a positive integer")

        payload = await self._post(
            "/api/customer/claim",
            {
                "email": self._email,
                "password": self._password,
                "quantity": quantity,
            },
            timeout=self._claim_timeout,
            claim=True,
        )

        try:
            accounts_value = payload["accounts"]
            customer_value = payload["customer"]
            transaction_value = payload["transaction"]
            if not isinstance(accounts_value, list):
                raise TypeError("accounts must be a list")
            if not isinstance(customer_value, Mapping):
                raise TypeError("customer must be an object")
            if not isinstance(transaction_value, Mapping):
                raise TypeError("transaction must be an object")
            accounts = tuple(_account_object(value) for value in accounts_value)
        except (TypeError, KeyError) as exc:
            raise SupplierUncertainError("上游兑换响应结构无效，兑换结果待核查") from exc

        if len(accounts) > quantity:
            raise SupplierUncertainError("上游交付数量超过申请数量，兑换结果待核查")

        fingerprints = {_stable_account_identity(account) for account in accounts}
        if len(fingerprints) != len(accounts):
            raise SupplierUncertainError("上游返回了重复账号，兑换结果待核查")

        transaction_id = _optional_transaction_id(transaction_value)
        if accounts and transaction_id is None:
            raise SupplierUncertainError("上游已返回账号但缺少交易编号，兑换结果待核查")

        return ClaimResult(
            accounts=accounts,
            customer=dict(customer_value),
            transaction=dict(transaction_value),
            transaction_id=transaction_id,
        )

    async def _post(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        timeout: float,
        claim: bool,
    ) -> Mapping[str, Any]:
        try:
            response = await self._client.post(path, json=payload, timeout=timeout)
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            if claim:
                raise SupplierUncertainError("上游兑换请求未获得确定响应") from exc
            raise SupplierTransportError("无法连接上游库存服务") from exc
        except httpx.HTTPError as exc:
            if claim:
                raise SupplierUncertainError("上游兑换连接异常，结果待核查") from exc
            raise SupplierTransportError("上游库存请求失败") from exc

        if not response.is_success:
            if claim and (
                response.status_code >= 500
                or response.status_code in {408, 425, 429}
            ):
                raise SupplierUncertainError(
                    "上游兑换返回临时错误，兑换结果待核查",
                    status_code=response.status_code,
                )
            raise SupplierRejectedError(
                "上游明确拒绝了请求",
                status_code=response.status_code,
            )

        try:
            data = response.json()
        except ValueError as exc:
            error_type = SupplierUncertainError if claim else SupplierProtocolError
            message = (
                "上游兑换响应不是有效 JSON，兑换结果待核查"
                if claim
                else "上游库存响应不是有效 JSON"
            )
            raise error_type(message) from exc

        if not isinstance(data, Mapping):
            error_type = SupplierUncertainError if claim else SupplierProtocolError
            raise error_type("上游响应必须是 JSON 对象")
        return data


def _required_text(data: Mapping[str, Any], key: str) -> str:
    value = data[key]
    if not isinstance(value, str) or not value.strip():
        raise TypeError(f"{key} must be non-empty text")
    return value.strip()


def _non_negative_int(data: Mapping[str, Any], key: str) -> int:
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise TypeError(f"{key} must be a non-negative integer")
    return value


def _account_object(value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping) or not value:
        raise TypeError("account must be a non-empty object")
    return dict(value)


def _stable_account_identity(account: Mapping[str, Any]) -> str:
    for key in ("email", "username", "account", "id"):
        value = account.get(key)
        if isinstance(value, str) and value.strip():
            return f"{key}:{value.strip().casefold()}"
    # This is only an in-memory consistency check. It is never logged.
    return repr(sorted((str(key), repr(value)) for key, value in account.items()))


def _optional_transaction_id(transaction: Mapping[str, Any]) -> str | None:
    for key in ("transactionId", "transaction_id", "id"):
        value = transaction.get(key)
        if isinstance(value, (str, int)) and str(value).strip():
            return str(value).strip()
    return None
