import uuid
from datetime import datetime, timedelta, timezone

import httpx
from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import Response
from jose import jwt
from passlib.context import CryptContext
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from hotel_booking_service.auth.models import User
from hotel_booking_service.auth.schemas import LoginRequest, RegisterRequest, TokenResponse
from hotel_booking_service.config import settings
from hotel_booking_service.database import get_db

# Requires starlette.middleware.sessions.SessionMiddleware on the FastAPI app for OAuth state.

ALGORITHM = "HS256"
_TOKEN_EXPIRE_HOURS = 24

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

oauth = OAuth()
oauth.register(
    name="google",
    client_id=settings.google_client_id,
    client_secret=settings.google_client_secret,
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile"},
)
oauth.register(
    name="meta",
    client_id=settings.meta_client_id,
    client_secret=settings.meta_client_secret,
    authorize_url="https://www.facebook.com/v18.0/dialog/oauth",
    access_token_url="https://graph.facebook.com/v18.0/oauth/access_token",
    client_kwargs={"scope": "email,public_profile"},
)

router = APIRouter(prefix="/auth", tags=["auth"])


def _create_token(user_id: uuid.UUID) -> str:
    expire = datetime.now(timezone.utc) + timedelta(hours=_TOKEN_EXPIRE_HOURS)
    return jwt.encode({"sub": str(user_id), "exp": expire}, settings.secret_key, algorithm=ALGORITHM)


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest, db: AsyncSession = Depends(get_db)) -> TokenResponse:
    result = await db.execute(select(User).where(User.email == body.email))
    if result.scalar_one_or_none() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")
    user = User(
        email=body.email,
        hashed_password=pwd_context.hash(body.password),
        full_name=body.full_name,
    )
    db.add(user)
    try:
        await db.commit()
        await db.refresh(user)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")
    return TokenResponse(access_token=_create_token(user.id))


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, db: AsyncSession = Depends(get_db)) -> TokenResponse:
    result = await db.execute(select(User).where(User.email == body.email))
    user = result.scalar_one_or_none()
    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if user is None or user.hashed_password is None:
        raise invalid
    if not pwd_context.verify(body.password, user.hashed_password):
        raise invalid
    return TokenResponse(access_token=_create_token(user.id))


@router.get("/oauth/google")
async def oauth_google(request: Request) -> Response:
    redirect_uri = str(request.url_for("oauth_google_callback"))
    return await oauth.google.authorize_redirect(request, redirect_uri)


@router.get("/oauth/google/callback", name="oauth_google_callback", include_in_schema=False)
async def oauth_google_callback(request: Request, db: AsyncSession = Depends(get_db)) -> TokenResponse:
    try:
        token = await oauth.google.authorize_access_token(request)
    except OAuthError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    info = token.get("userinfo") or {}
    sub: str = info.get("sub", "")
    email: str = info.get("email", "")
    full_name: str | None = info.get("name")
    if not sub or not email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing user info from Google")
    return TokenResponse(access_token=_create_token(await _upsert_oauth_user(db, email, full_name, google_sub=sub)))


@router.get("/oauth/meta")
async def oauth_meta(request: Request) -> Response:
    redirect_uri = str(request.url_for("oauth_meta_callback"))
    return await oauth.meta.authorize_redirect(request, redirect_uri)


@router.get("/oauth/meta/callback", name="oauth_meta_callback", include_in_schema=False)
async def oauth_meta_callback(request: Request, db: AsyncSession = Depends(get_db)) -> TokenResponse:
    try:
        token = await oauth.meta.authorize_access_token(request)
    except OAuthError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    async with httpx.AsyncClient() as client:
        resp = await client.get(
            "https://graph.facebook.com/me",
            params={"fields": "id,name,email", "access_token": token.get("access_token", "")},
        )
    info = resp.json()
    sub: str = info.get("id", "")
    email: str = info.get("email", "")
    full_name: str | None = info.get("name")
    if not sub or not email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing user info from Meta")
    return TokenResponse(access_token=_create_token(await _upsert_oauth_user(db, email, full_name, meta_sub=sub)))


async def _upsert_oauth_user(
    db: AsyncSession,
    email: str,
    full_name: str | None,
    *,
    google_sub: str | None = None,
    meta_sub: str | None = None,
) -> uuid.UUID:
    if google_sub:
        result = await db.execute(select(User).where(User.google_sub == google_sub))
    else:
        result = await db.execute(select(User).where(User.meta_sub == meta_sub))
    user = result.scalar_one_or_none()

    if user is None:
        result = await db.execute(select(User).where(User.email == email))
        user = result.scalar_one_or_none()

    if user is None:
        user = User(email=email, full_name=full_name, google_sub=google_sub, meta_sub=meta_sub)
        db.add(user)
    else:
        if google_sub:
            user.google_sub = google_sub
        if meta_sub:
            user.meta_sub = meta_sub
        if not user.full_name:
            user.full_name = full_name

    await db.commit()
    await db.refresh(user)
    return user.id
