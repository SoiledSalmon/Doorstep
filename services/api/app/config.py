from pydantic_settings import BaseSettings
from pydantic import Field
from typing import Optional
import json


class Settings(BaseSettings):
    # Registry DB
    registry_db_host: str = "registry-db"
    registry_db_port: int = 5432
    registry_db_name: str = "doorstep"
    registry_db_user: str = "doorstep"
    registry_db_password: str

    # Vault DB
    vault_db_host: str = "vault-db"
    vault_db_port: int = 5432
    vault_db_name: str = "doorstep_vault"
    vault_db_user: str = "vault"
    vault_db_password: str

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
    test_dispatch_number: str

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

    @property
    def vault_db_url(self) -> str:
        return f"postgresql+asyncpg://{self.vault_db_user}:{self.vault_db_password}@{self.vault_db_host}:{self.vault_db_port}/{self.vault_db_name}"

    def get_emergency_numbers(self) -> set[str]:
        """Load emergency numbers from fixtures."""
        try:
            with open("/app/fixtures/emergency-numbers.json") as f:
                data = json.load(f)
                return set(data.get("numbers", []))
        except Exception:
            return set()

    def validate_test_number(self) -> bool:
        """Validate TEST_DISPATCH_NUMBER is set and not an emergency number."""
        if not self.test_dispatch_number:
            return False
        emergency_numbers = self.get_emergency_numbers()
        return self.test_dispatch_number not in emergency_numbers


settings = Settings()