from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./dev.db"
    secret_key: str = "dev-only-change-me"   # подпись токена устройства, CSRF
    hmac_secret: str = "dev-only-change-me"  # HMAC для ip_hash
    show_voter_count: bool = False           # ТЗ 3.1: по умолчанию выключен
    default_lang: str = "ru"
    languages: tuple[str, ...] = ("ru", "en")


settings = Settings()
