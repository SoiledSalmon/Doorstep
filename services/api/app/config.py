from pydantic_settings import BaseSettings
from typing import Optional
import json
from pathlib import Path

from app.dispatch_number import is_test_dispatch_number


class Settings(BaseSettings):
    # Registry DB
    registry_db_host: str = "registry-db"
    registry_db_port: int = 5432
    registry_db_name: str = "doorstep"
    registry_db_user: str = "doorstep"
    registry_db_password: str

    # Vault service
    vault_base_url: str = "http://vault:8100"
    vault_service_token: str

    # App
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    app_workers: int = 2

    # Security
    secret_key: str
    refresh_token_secret: str
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 30

    # Test number guard
    test_dispatch_number: str = ""

    # Concurrency
    max_concurrent_requests: int = 200

    # Public address
    public_address: Optional[str] = None

    # Admin
    seed_admin_password: str

    # Logging
    log_level: str = "INFO"

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = False

    @property
    def registry_db_url(self) -> str:
        return f"postgresql+asyncpg://{self.registry_db_user}:{self.registry_db_password}@{self.registry_db_host}:{self.registry_db_port}/{self.registry_db_name}"


    def get_emergency_numbers(self) -> set[str]:
        fixture = Path("/app/fixtures/emergency-numbers.json")
        if not fixture.is_file():
            fixture = Path(__file__).resolve().parents[3] / "fixtures" / "emergency-numbers.json"
        try:
            entries = json.loads(fixture.read_text(encoding="utf-8"))["numbers"]
        except (OSError, ValueError, KeyError, TypeError):
            return set()
        if not isinstance(entries, list) or not all(
            isinstance(entry, str) and entry.isascii() and entry.isdecimal() for entry in entries
        ):
            return set()
        return set(entries)

    def validate_test_number(self) -> bool:
        return is_test_dispatch_number(self.test_dispatch_number, self.get_emergency_numbers())


settings = Settings()
