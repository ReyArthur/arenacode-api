"""Ponto de entrada da aplicação FastAPI ArenaCode."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import get_settings
from app.database import db_manager
from app.routes import router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Gerencia conexões com MongoDB/Redis e garante criação de índices no startup."""
    settings = get_settings()
    logger.info("Iniciando %s v%s...", settings.app_name, settings.app_version)
    await db_manager.connect(settings)
    await db_manager.ensure_indexes()
    logger.info("Conexões e índices prontos.")
    try:
        yield
    finally:
        logger.info("Encerrando conexões com MongoDB e Redis...")
        await db_manager.close()


settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description=(
        "Plataforma de Competições de Programação com persistência poliglota "
        "(MongoDB 7 para auditoria e fonte de verdade + Redis 7 para ranking e "
        "submissões recentes em tempo real)."
    ),
    lifespan=lifespan,
)

app.include_router(router)


@app.get("/", tags=["Sistema"], summary="Informações gerais da API")
async def root() -> dict[str, str]:
    """Retorna metadados básicos e links para documentação."""
    return {
        "name": settings.app_name,
        "version": settings.app_version,
        "docs": "/docs",
        "health": "/health",
    }
