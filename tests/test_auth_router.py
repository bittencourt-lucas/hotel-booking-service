"""Phase 4.2 — Router tests for authentication endpoints."""

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.responses import RedirectResponse
from httpx import ASGITransport, AsyncClient
from jose import jwt

from hotel_booking_service.database import get_db
from hotel_booking_service.main import app
from hotel_booking_service.payments.client import get_stripe_client

_SECRET = "test-secret-key-for-testing-only"  # matches conftest TEST_ENV

_TRANSPORT = ASGITransport(app=app)
_BASE = "http://test"
_PWD_CTX = "hotel_booking_service.auth.router.pwd_context"


def _db_with_user(user):
    db = AsyncMock()
    db.add = MagicMock()  # sync call in router; prevent unawaited-coroutine warning
    result = MagicMock()
    result.scalar_one_or_none.return_value = user
    db.execute = AsyncMock(return_value=result)
    return db


def _db_override(db):
    async def _dep():
        yield db
    return _dep


@pytest.fixture(autouse=True)
def clear_overrides():
    yield
    app.dependency_overrides.clear()


# ─── Register ─────────────────────────────────────────────────────────────────

class TestRegister:
    async def test_success_returns_201_and_token(self):
        app.dependency_overrides[get_db] = _db_override(_db_with_user(None))
        with patch(f"{_PWD_CTX}.hash", return_value="hashed-pass"):
            async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
                resp = await c.post("/auth/register", json={
                    "email": "new@example.com",
                    "password": "pass123",
                    "full_name": "Alice",
                })
        assert resp.status_code == 201
        body = resp.json()
        assert "access_token" in body
        assert body["token_type"] == "bearer"

    async def test_duplicate_email_returns_409(self):
        app.dependency_overrides[get_db] = _db_override(_db_with_user(MagicMock()))
        async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
            resp = await c.post("/auth/register", json={
                "email": "taken@example.com",
                "password": "pass123",
            })
        assert resp.status_code == 409

    async def test_invalid_email_format_returns_422(self):
        async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
            resp = await c.post("/auth/register", json={
                "email": "not-an-email",
                "password": "pass123",
            })
        assert resp.status_code == 422

    async def test_missing_password_returns_422(self):
        async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
            resp = await c.post("/auth/register", json={"email": "user@example.com"})
        assert resp.status_code == 422


# ─── Login ────────────────────────────────────────────────────────────────────

class TestLogin:
    async def test_success_returns_200_and_token(self):
        user = MagicMock()
        user.id = uuid.uuid4()
        user.hashed_password = "stored-hash"
        app.dependency_overrides[get_db] = _db_override(_db_with_user(user))
        with patch(f"{_PWD_CTX}.verify", return_value=True):
            async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
                resp = await c.post("/auth/login", json={
                    "email": "user@example.com",
                    "password": "correct",
                })
        assert resp.status_code == 200
        assert "access_token" in resp.json()

    async def test_wrong_password_returns_401(self):
        user = MagicMock()
        user.id = uuid.uuid4()
        user.hashed_password = "stored-hash"
        app.dependency_overrides[get_db] = _db_override(_db_with_user(user))
        with patch(f"{_PWD_CTX}.verify", return_value=False):
            async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
                resp = await c.post("/auth/login", json={
                    "email": "user@example.com",
                    "password": "wrong",
                })
        assert resp.status_code == 401

    async def test_unknown_user_returns_401(self):
        app.dependency_overrides[get_db] = _db_override(_db_with_user(None))
        async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
            resp = await c.post("/auth/login", json={
                "email": "ghost@example.com",
                "password": "pass",
            })
        assert resp.status_code == 401

    async def test_oauth_user_without_password_returns_401(self):
        user = MagicMock()
        user.id = uuid.uuid4()
        user.hashed_password = None
        app.dependency_overrides[get_db] = _db_override(_db_with_user(user))
        async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
            resp = await c.post("/auth/login", json={
                "email": "oauth@example.com",
                "password": "any",
            })
        assert resp.status_code == 401


# ─── OAuth Redirects ──────────────────────────────────────────────────────────

class TestOAuthRedirects:
    async def test_google_redirects_to_provider(self):
        with patch(
            "hotel_booking_service.auth.router.oauth.google.authorize_redirect",
            new_callable=AsyncMock,
            return_value=RedirectResponse(url="https://accounts.google.com/o/oauth2/auth"),
        ):
            async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
                resp = await c.get("/auth/oauth/google", follow_redirects=False)
        assert resp.status_code in (302, 307)

    async def test_meta_redirects_to_provider(self):
        with patch(
            "hotel_booking_service.auth.router.oauth.meta.authorize_redirect",
            new_callable=AsyncMock,
            return_value=RedirectResponse(url="https://www.facebook.com/dialog/oauth"),
        ):
            async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
                resp = await c.get("/auth/oauth/meta", follow_redirects=False)
        assert resp.status_code in (302, 307)


# ─── get_current_user dependency ──────────────────────────────────────────────

def _make_jwt(user_id, *, expired=False, secret=_SECRET):
    exp = datetime.now(timezone.utc) + timedelta(hours=(-1 if expired else 24))
    return jwt.encode({"sub": str(user_id), "exp": exp}, secret, algorithm="HS256")


class TestGetCurrentUser:
    """Tests that exercise the real get_current_user function (no dependency override)."""

    async def test_valid_token_grants_access(self):
        user_id = uuid.uuid4()
        user = MagicMock()
        user.id = user_id

        db = AsyncMock()
        db.get = AsyncMock(return_value=user)

        async def _dep():
            yield db

        reservation = MagicMock()
        reservation.id = uuid.uuid4()
        reservation.type = "individual"
        reservation.status = "ready"
        reservation.guest_id = user_id
        reservation.stripe_payment_intent_id = None
        reservation.total_amount_cents = None
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        reservation.created_at = now
        reservation.updated_at = now
        reservation.room_bookings = []
        reservation.event_details = None

        app.dependency_overrides[get_db] = _dep
        app.dependency_overrides[get_stripe_client] = lambda: AsyncMock()

        token = _make_jwt(user_id)
        with patch(
            "hotel_booking_service.reservations.service.get_reservation",
            AsyncMock(return_value=reservation),
        ):
            async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
                resp = await c.get(
                    f"/reservations/{uuid.uuid4()}",
                    headers={"Authorization": f"Bearer {token}"},
                )

        assert resp.status_code == 200

    async def test_invalid_token_returns_401(self):
        async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
            resp = await c.get(
                f"/reservations/{uuid.uuid4()}",
                headers={"Authorization": "Bearer not.a.valid.jwt"},
            )
        assert resp.status_code == 401

    async def test_expired_token_returns_401(self):
        token = _make_jwt(uuid.uuid4(), expired=True)
        async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
            resp = await c.get(
                f"/reservations/{uuid.uuid4()}",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert resp.status_code == 401

    async def test_token_without_sub_claim_returns_401(self):
        token = jwt.encode({"exp": datetime.now(timezone.utc) + timedelta(hours=24)}, _SECRET, algorithm="HS256")
        async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
            resp = await c.get(
                f"/reservations/{uuid.uuid4()}",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert resp.status_code == 401

    async def test_valid_token_but_missing_user_returns_401(self):
        user_id = uuid.uuid4()
        db = AsyncMock()
        db.get = AsyncMock(return_value=None)  # user deleted from DB

        async def _dep():
            yield db

        app.dependency_overrides[get_db] = _dep
        app.dependency_overrides[get_stripe_client] = lambda: AsyncMock()

        token = _make_jwt(user_id)
        async with AsyncClient(transport=_TRANSPORT, base_url=_BASE) as c:
            resp = await c.get(
                f"/reservations/{uuid.uuid4()}",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert resp.status_code == 401
