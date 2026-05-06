"""Phase 4.1b — Unit tests for the Stripe payments client."""

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from hotel_booking_service.payments.client import (
    StripeClient,
    _auth_headers,
    _request_with_retry,
)
from hotel_booking_service.payments.schemas import CreatePaymentIntentRequest


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _mock_response(status_code: int, json_data: dict | None = None) -> MagicMock:
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status_code
    resp.json.return_value = json_data or {}
    if status_code >= 400:
        resp.raise_for_status.side_effect = httpx.HTTPStatusError(
            message=f"HTTP {status_code}",
            request=MagicMock(spec=httpx.Request),
            response=resp,
        )
    else:
        resp.raise_for_status.return_value = None
    return resp


def _patch_httpx(*responses):
    """Return (patcher, mock_client_instance) for patching httpx.AsyncClient."""
    mock_inst = AsyncMock()
    mock_inst.__aenter__ = AsyncMock(return_value=mock_inst)
    mock_inst.__aexit__ = AsyncMock(return_value=False)
    mock_inst.request = AsyncMock(
        return_value=responses[0] if len(responses) == 1 else None,
        side_effect=list(responses) if len(responses) > 1 else None,
    )
    patcher = patch(
        "hotel_booking_service.payments.client.httpx.AsyncClient",
        return_value=mock_inst,
    )
    return patcher, mock_inst


# ─── _auth_headers ────────────────────────────────────────────────────────────

class TestAuthHeaders:
    def test_authorization_header_uses_bearer_token(self):
        with patch("hotel_booking_service.payments.client.settings") as s:
            s.stripe_service_api_key = "sk-test-12345"
            headers = _auth_headers()
        assert headers["Authorization"] == "Bearer sk-test-12345"

    def test_idempotency_key_included_when_provided(self):
        with patch("hotel_booking_service.payments.client.settings") as s:
            s.stripe_service_api_key = "sk-test"
            headers = _auth_headers("my-idem-key")
        assert headers["Idempotency-Key"] == "my-idem-key"

    def test_no_idempotency_key_by_default(self):
        with patch("hotel_booking_service.payments.client.settings") as s:
            s.stripe_service_api_key = "sk-test"
            headers = _auth_headers()
        assert "Idempotency-Key" not in headers


# ─── _request_with_retry ──────────────────────────────────────────────────────

class TestRequestWithRetry:
    async def test_retries_on_429(self):
        patcher, mock_client = _patch_httpx(
            _mock_response(429),
            _mock_response(429),
            _mock_response(200),
        )
        with patcher:
            with patch("hotel_booking_service.payments.client.asyncio.sleep",
                       new_callable=AsyncMock) as mock_sleep:
                result = await _request_with_retry("GET", "http://test/", headers={})

        assert mock_client.request.call_count == 3
        assert mock_sleep.call_count == 2
        assert result.status_code == 200

    async def test_retries_on_503(self):
        patcher, mock_client = _patch_httpx(
            _mock_response(503),
            _mock_response(200),
        )
        with patcher:
            with patch("hotel_booking_service.payments.client.asyncio.sleep",
                       new_callable=AsyncMock):
                result = await _request_with_retry("GET", "http://test/", headers={})

        assert mock_client.request.call_count == 2
        assert result.status_code == 200

    async def test_no_retry_on_400(self):
        patcher, mock_client = _patch_httpx(_mock_response(400))
        with patcher:
            with patch("hotel_booking_service.payments.client.asyncio.sleep",
                       new_callable=AsyncMock) as mock_sleep:
                with pytest.raises(httpx.HTTPStatusError):
                    await _request_with_retry("GET", "http://test/", headers={})

        assert mock_client.request.call_count == 1
        mock_sleep.assert_not_called()

    async def test_no_retry_on_404(self):
        patcher, mock_client = _patch_httpx(_mock_response(404))
        with patcher:
            with patch("hotel_booking_service.payments.client.asyncio.sleep",
                       new_callable=AsyncMock) as mock_sleep:
                with pytest.raises(httpx.HTTPStatusError):
                    await _request_with_retry("GET", "http://test/", headers={})

        assert mock_client.request.call_count == 1
        mock_sleep.assert_not_called()

    async def test_exhausted_retries_raises(self):
        patcher, mock_client = _patch_httpx(
            _mock_response(429),
            _mock_response(429),
            _mock_response(429),
        )
        with patcher:
            with patch("hotel_booking_service.payments.client.asyncio.sleep",
                       new_callable=AsyncMock):
                with pytest.raises(httpx.HTTPStatusError):
                    await _request_with_retry("GET", "http://test/", headers={})

        assert mock_client.request.call_count == 3


# ─── StripeClient ─────────────────────────────────────────────────────────────

class TestStripeClientHeaders:
    async def test_create_payment_intent_sends_bearer_and_idempotency_key(self):
        pi_json = {
            "id": "pi_abc",
            "amount": 10_000,
            "currency": "usd",
            "status": "requires_confirmation",
            "client_secret": "sec_test",
        }
        patcher, mock_client = _patch_httpx(_mock_response(200, pi_json))

        with patch("hotel_booking_service.payments.client.settings") as s:
            s.stripe_service_api_key = "sk-live-secret"
            s.stripe_service_url = "http://stripe.example.com"

            with patcher:
                client = StripeClient()
                await client.create_payment_intent(
                    CreatePaymentIntentRequest(amount=10_000, currency="usd")
                )

        call_kwargs = mock_client.request.call_args.kwargs
        headers = call_kwargs["headers"]
        assert headers["Authorization"] == "Bearer sk-live-secret"
        assert "Idempotency-Key" in headers
        uuid.UUID(headers["Idempotency-Key"])  # must be a valid UUID v4
