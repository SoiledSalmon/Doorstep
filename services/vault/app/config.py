from pydantic_settings import BaseSettings
from pydantic import Field
from typing import Optional


class Settings(BaseSettings):
    # Vault DB
    vault_db_host: str = "vault-db"
    vault_db_port: int = 5432
    vault_db_name: str = "doorstep_vault"
    vault_db_user: str = "vault"
    vault_db_password: str

    # Service token (shared with core API)
    vault_service_token: str

    # App
    app_host: str = "0.0.0.0"
    app_port: int = 8100

    # Logging
    log_level: str = "INFO"

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = False

    @property
    def vault_db_url(self) -> str:
        return f"postgresql+asyncpg://{self.vault_db_user}:{self.vault_db_password}@{self.vault_db_host}:{self.vault_db_port}/{self.vault_db_name}"


settings = Settings()