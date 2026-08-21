from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.supplier import (
    KiroSupplierClient,
    SupplierProtocolError,
    SupplierRejectedError,
    SupplierUncertainError,
)


def _client(handler: httpx.MockTransport) -> tuple[KiroSupplierClient, httpx.AsyncClient]:
    http = httpx.AsyncClient(base_url="https://supplier.test", transport=handler)
    return (
        KiroSupplierClient(
            base_url="https://supplier.test",
            email="service@example.com",
            password="secret",
            client=http,
        ),
        http,
    )


def test_preview_parses_known_response() -> None:
    async def scenario() -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/api/customer/preview"
            assert json.loads(request.content) == {
                "email": "service@example.com",
                "password": "secret",
            }
            return httpx.Response(
                200,
                json={
                    "customerId": "CUS-1",
                    "email": "service@example.com",
                    "balance": 377,
                    "availableStock": 9025,
                    "maxQuantity": 377,
                },
            )

        supplier, http = _client(httpx.MockTransport(handler))
        try:
            result = await supplier.preview()
        finally:
            await http.aclose()
        assert result.customer_id == "CUS-1"
        assert result.balance == 377
        assert result.available_stock == 9025
        assert result.max_quantity == 377

    asyncio.run(scenario())


def test_preview_rejects_inconsistent_max_quantity() -> None:
    async def scenario() -> None:
        supplier, http = _client(
            httpx.MockTransport(
                lambda _: httpx.Response(
                    200,
                    json={
                        "customerId": "CUS-1",
                        "email": "service@example.com",
                        "balance": 1,
                        "availableStock": 5,
                        "maxQuantity": 2,
                    },
                )
            )
        )
        try:
            with pytest.raises(SupplierProtocolError):
                await supplier.preview()
        finally:
            await http.aclose()

    asyncio.run(scenario())


def test_claim_parses_partial_delivery() -> None:
    async def scenario() -> None:
        supplier, http = _client(
            httpx.MockTransport(
                lambda request: httpx.Response(
                    200,
                    json={
                        "accounts": [
                            {"email": "one@example.com", "password": "p1"},
                            {"email": "two@example.com", "password": "p2"},
                        ],
                        "customer": {"customerId": "CUS-1", "balance": 8},
                        "transaction": {"id": "TX-1"},
                    },
                    request=request,
                )
            )
        )
        try:
            result = await supplier.claim(3)
        finally:
            await http.aclose()
        assert result.delivered_quantity == 2
        assert result.transaction_id == "TX-1"

    asyncio.run(scenario())


def test_claim_timeout_is_uncertain_and_never_retried() -> None:
    async def scenario() -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            raise httpx.ReadTimeout("timed out", request=request)

        supplier, http = _client(httpx.MockTransport(handler))
        try:
            with pytest.raises(SupplierUncertainError):
                await supplier.claim(1)
        finally:
            await http.aclose()
        assert calls == 1

    asyncio.run(scenario())


def test_claim_invalid_success_body_is_uncertain() -> None:
    async def scenario() -> None:
        supplier, http = _client(
            httpx.MockTransport(
                lambda request: httpx.Response(200, text="not-json", request=request)
            )
        )
        try:
            with pytest.raises(SupplierUncertainError):
                await supplier.claim(1)
        finally:
            await http.aclose()

    asyncio.run(scenario())


def test_claim_duplicate_accounts_is_uncertain() -> None:
    async def scenario() -> None:
        supplier, http = _client(
            httpx.MockTransport(
                lambda request: httpx.Response(
                    200,
                    json={
                        "accounts": [
                            {"email": "same@example.com", "password": "p1"},
                            {"email": "same@example.com", "password": "p1"},
                        ],
                        "customer": {},
                        "transaction": {"id": "TX-2"},
                    },
                    request=request,
                )
            )
        )
        try:
            with pytest.raises(SupplierUncertainError):
                await supplier.claim(2)
        finally:
            await http.aclose()

    asyncio.run(scenario())


def test_claim_server_error_is_uncertain_but_auth_rejection_is_definite() -> None:
    async def scenario() -> None:
        for status_code, error_type in (
            (500, SupplierUncertainError),
            (401, SupplierRejectedError),
        ):
            supplier, http = _client(
                httpx.MockTransport(
                    lambda request, code=status_code: httpx.Response(code, request=request)
                )
            )
            try:
                with pytest.raises(error_type):
                    await supplier.claim(1)
            finally:
                await http.aclose()

    asyncio.run(scenario())
