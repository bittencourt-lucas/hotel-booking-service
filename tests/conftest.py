import os

# Set required env vars before any hotel_booking_service module is imported,
# so pydantic-settings can instantiate Settings() without a .env file.
_TEST_ENV = {
    "DATABASE_URL": "postgresql+asyncpg://test:test@localhost/test",
    "REDIS_URL": "redis://localhost:6379/0",
    "SECRET_KEY": "test-secret-key-for-testing-only",
    "GOOGLE_CLIENT_ID": "test-google-client-id",
    "GOOGLE_CLIENT_SECRET": "test-google-client-secret",
    "META_CLIENT_ID": "test-meta-client-id",
    "META_CLIENT_SECRET": "test-meta-client-secret",
    "STRIPE_SERVICE_URL": "http://localhost:8001",
    "STRIPE_SERVICE_API_KEY": "test-stripe-api-key",
}
for _key, _val in _TEST_ENV.items():
    os.environ.setdefault(_key, _val)
