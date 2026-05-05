from pydantic import BaseModel


class CreatePaymentIntentRequest(BaseModel):
    amount: int
    currency: str
    customer_id: str | None = None
    metadata: dict[str, str] | None = None


class PaymentIntentResponse(BaseModel):
    id: str
    amount: int
    currency: str
    status: str
    client_secret: str
    customer: str | None = None
    metadata: dict[str, str] | None = None


class ConfirmPaymentIntentRequest(BaseModel):
    payment_method: str | None = None
    return_url: str | None = None


class CreateCustomerRequest(BaseModel):
    email: str
    name: str | None = None
    metadata: dict[str, str] | None = None


class CustomerResponse(BaseModel):
    id: str
    email: str
    name: str | None = None
    metadata: dict[str, str] | None = None
    created: int


class CreateRefundRequest(BaseModel):
    payment_intent_id: str
    amount: int | None = None
    reason: str | None = None
    metadata: dict[str, str] | None = None


class RefundResponse(BaseModel):
    id: str
    amount: int
    currency: str
    status: str
    payment_intent: str
    reason: str | None = None
    metadata: dict[str, str] | None = None
