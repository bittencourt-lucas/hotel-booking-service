from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

from hotel_booking_service.auth.router import router as auth_router
from hotel_booking_service.config import settings
from hotel_booking_service.reservations.router import router as reservations_router

app = FastAPI(title="Hotel Booking Service", version="0.1.0")

app.add_middleware(SessionMiddleware, secret_key=settings.secret_key)

if settings.allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.allowed_origins.split(",") if o.strip()],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.include_router(auth_router)
app.include_router(reservations_router)


@app.get("/health")
async def health():
    return {"status": "ok", "version": "0.1.0"}
