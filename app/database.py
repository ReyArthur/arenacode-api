"""Gerenciamento de conexões assíncronas com MongoDB 7 e Redis 7."""

import logging

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from pymongo import ASCENDING, DESCENDING, IndexModel
from redis.asyncio import Redis, from_url as redis_from_url

from app.config import Settings

logger = logging.getLogger(__name__)


class DatabaseManager:
    """Encapsula os clientes assíncronos do MongoDB e do Redis."""

    def __init__(self) -> None:
        self.mongo_client: AsyncIOMotorClient | None = None
        self.db: AsyncIOMotorDatabase | None = None
        self.redis: Redis | None = None

    async def connect(self, settings: Settings) -> None:
        """Inicializa os pools de conexão com MongoDB e Redis."""
        self.mongo_client = AsyncIOMotorClient(
            settings.mongodb_url,
            serverSelectionTimeoutMS=5000,
        )
        self.db = self.mongo_client[settings.mongodb_db_name]
        self.redis = redis_from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5,
        )

    async def ensure_indexes(self) -> None:
        """Cria todos os índices do MongoDB de forma idempotente na inicialização."""
        if self.db is None:
            raise RuntimeError("Conexão com o MongoDB não inicializada.")

        await self.db["competitions"].create_indexes(
            [
                IndexModel(
                    [("created_at", DESCENDING)],
                    name="idx_competitions_created_at_desc",
                ),
            ]
        )

        await self.db["participants"].create_indexes(
            [
                IndexModel(
                    [("competition_id", ASCENDING), ("email", ASCENDING)],
                    unique=True,
                    name="uq_participants_competition_email",
                ),
                IndexModel(
                    [("competition_id", ASCENDING), ("handle", ASCENDING)],
                    unique=True,
                    name="uq_participants_competition_handle",
                ),
            ]
        )

        await self.db["submissions"].create_indexes(
            [
                IndexModel(
                    [
                        ("competition_id", ASCENDING),
                        ("participant_id", ASCENDING),
                        ("submitted_at", DESCENDING),
                    ],
                    name="idx_submissions_comp_part_time",
                ),
                IndexModel(
                    [("competition_id", ASCENDING), ("submitted_at", DESCENDING)],
                    name="idx_submissions_comp_time",
                ),
                IndexModel(
                    [("submitted_at", DESCENDING)],
                    name="idx_submissions_time",
                ),
                IndexModel(
                    [("competition_id", ASCENDING), ("problem_id", ASCENDING)],
                    name="idx_submissions_comp_problem",
                ),
            ]
        )

        await self.db["scores"].create_indexes(
            [
                IndexModel(
                    [("competition_id", ASCENDING), ("participant_id", ASCENDING)],
                    unique=True,
                    name="uq_scores_competition_participant",
                ),
                IndexModel(
                    [("competition_id", ASCENDING), ("total_score", DESCENDING)],
                    name="idx_scores_competition_total_score_desc",
                ),
            ]
        )
        logger.info("Índices do MongoDB verificados/criados com sucesso.")

    async def close(self) -> None:
        """Encerra graciosamente as conexões com MongoDB e Redis."""
        if self.redis is not None:
            await self.redis.aclose()
            self.redis = None
        if self.mongo_client is not None:
            self.mongo_client.close()
            self.mongo_client = None
            self.db = None

    async def ping_mongodb(self) -> bool:
        """Verifica conectividade ativa com o MongoDB."""
        if self.mongo_client is None:
            return False
        try:
            result = await self.mongo_client.admin.command("ping")
            return bool(result.get("ok"))
        except Exception as exc:
            logger.warning("Falha no ping do MongoDB: %s", exc)
            return False

    async def ping_redis(self) -> bool:
        """Verifica conectividade ativa com o Redis."""
        if self.redis is None:
            return False
        try:
            return bool(await self.redis.ping())
        except Exception as exc:
            logger.warning("Falha no ping do Redis: %s", exc)
            return False


db_manager = DatabaseManager()


def get_db_manager() -> DatabaseManager:
    """Dependência FastAPI para injeção do DatabaseManager."""
    return db_manager
