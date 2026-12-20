from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./dev.db"
    secret_key: str = "dev-only-change-me"   # подпись токена устройства, CSRF
    hmac_secret: str = "dev-only-change-me"  # HMAC для ip_hash
    show_voter_count: bool = False           # ТЗ 3.1: по умолчанию выключен
    default_lang: str = "ru"
    languages: tuple[str, ...] = ("ru", "en")
    captcha_enabled: bool = True             # ALTCHA (proof-of-work), ТЗ 3.7/5
    trust_proxy: bool = False                # брать IP из X-Forwarded-For (за nginx — true)
    max_votes_per_ip_day: int = 3            # ТЗ 3.7 п.3, теперь за сутки
    young_token_seconds: int = 60            # ТЗ 3.7 п.5
    young_token_weight: float = 0.5


settings = Settings()
