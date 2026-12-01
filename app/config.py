"""Configurações centralizadas da aplicação via Pydantic Settings."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Variáveis de ambiente e parâmetros globais da API ArenaCode."""

    app_name: str = Field(default="ArenaCode API", description="Nome da aplicação")
    app_version: str = Field(default="1.0.0", description="Versão da API")
    mongodb_url: str = Field(
        default="mongodb://mongodb:27017",
        description="URI de conexão com o MongoDB 7",
    )
    mongodb_db_name: str = Field(
        default="arenacode",
        description="Nome do banco de dados no MongoDB",
    )
    redis_url: str = Field(
        default="redis://redis:6379/0",
        description="URI de conexão com o Redis 7",
    )
    recent_submissions_limit: int = Field(
        default=100,
        ge=1,
        le=1000,
        description="Quantidade máxima de submissões mantidas nas listas recentes do Redis",
    )

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Retorna a instância cacheada das configurações."""
    return Settings()
