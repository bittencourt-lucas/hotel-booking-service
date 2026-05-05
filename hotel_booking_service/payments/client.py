import asyncio
import uuid

import httpx

from hotel_booking_service.config import settings
from hotel_booking_service.payments.schemas import (
    ConfirmPaymentIntentRequest,
    CreateCustomerRequest,
    CreatePaymentIntentRequest,
    CreateRefundRequest,
    CustomerResponse,
    PaymentIntentResponse,
    RefundResponse,
)

_RETRYABLE_STATUS_CODES = {429, 503}
_MAX_RETRIES = 3
_BASE_BACKOFF_SECONDS = 1.0


def _auth_headers(idempotency_key: str | None = None) -> dict[str, str]:
    headers: dict[str, str] = {"Authorization": f"Bearer {settings.stripe_service_api_key}"}
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    return headers


async def _request_with_retry(method: str, url: str, **kwargs) -> httpx.Response:
    response: httpx.Response | None = None
    async with httpx.AsyncClient() as client:
        for attempt in range(_MAX_RETRIES):
            response = await client.request(method, url, **kwargs)
            if response.status_code not in _RETRYABLE_STATUS_CODES:
                break
            if attempt < _MAX_RETRIES - 1:
                await asyncio.sleep(_BASE_BACKOFF_SECONDS * (2 ** attempt))
    assert response is not None
    response.raise_for_status()
    return response


class StripeClient:
    def __init__(self) -> None:
        self._base_url = settings.stripe_service_url.rstrip("/")

    async def create_payment_intent(self, request: CreatePaymentIntentRequest) -> PaymentIntentResponse:
        response = await _request_with_retry(
            "POST",
            f"{self._base_url}/payments",
            json=request.model_dump(exclude_none=True),
            headers=_auth_headers(str(uuid.uuid4())),
        )
        return PaymentIntentResponse.model_validate(response.json())

    async def confirm_payment_intent(
        self, payment_intent_id: str, request: ConfirmPaymentIntentRequest
    ) -> PaymentIntentResponse:
        response = await _request_with_retry(
            "POST",
            f"{self._base_url}/payments/{payment_intent_id}/confirm",
            json=request.model_dump(exclude_none=True),
            headers=_auth_headers(str(uuid.uuid4())),
        )
        return PaymentIntentResponse.model_validate(response.json())

    async def cancel_payment_intent(self, payment_intent_id: str) -> PaymentIntentResponse:
        response = await _request_with_retry(
            "POST",
            f"{self._base_url}/payments/{payment_intent_id}/cancel",
            headers=_auth_headers(),
        )
        return PaymentIntentResponse.model_validate(response.json())

    async def create_customer(self, request: CreateCustomerRequest) -> CustomerResponse:
        response = await _request_with_retry(
            "POST",
            f"{self._base_url}/customers",
            json=request.model_dump(exclude_none=True),
            headers=_auth_headers(str(uuid.uuid4())),
        )
        return CustomerResponse.model_validate(response.json())

    async def get_customer(self, customer_id: str) -> CustomerResponse:
        response = await _request_with_retry(
            "GET",
            f"{self._base_url}/customers/{customer_id}",
            headers=_auth_headers(),
        )
        return CustomerResponse.model_validate(response.json())

    async def create_refund(self, request: CreateRefundRequest) -> RefundResponse:
        response = await _request_with_retry(
            "POST",
            f"{self._base_url}/refunds",
            json=request.model_dump(exclude_none=True),
            headers=_auth_headers(str(uuid.uuid4())),
        )
        return RefundResponse.model_validate(response.json())


stripe_client = StripeClient()


def get_stripe_client() -> StripeClient:
    return stripe_client
