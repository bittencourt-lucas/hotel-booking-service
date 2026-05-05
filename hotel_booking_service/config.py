from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    redis_url: str
    secret_key: str

    google_client_id: str
    google_client_secret: str
    meta_client_id: str
    meta_client_secret: str

    stripe_service_url: str
    stripe_service_api_key: str

    allowed_origins: str = ""


settings = Settings()
