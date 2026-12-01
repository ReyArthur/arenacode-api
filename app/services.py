"""Camada de serviços e persistência poliglota (MongoDB 7 + Redis 7)."""

import hashlib
import logging
from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException, status
from pymongo import DESCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError
from redis.exceptions import RedisError

from app.config import Settings
from app.database import DatabaseManager
from app.schemas import (
    CompetitionCreate,
    CompetitionListResponse,
    CompetitionResponse,
    CompetitionStatus,
    HealthResponse,
    ParticipantCreate,
    ParticipantListResponse,
    ParticipantResponse,
    ParticipantScoreResponse,
    RankingEntry,
    RankingRebuildResponse,
    RankingResponse,
    RecentSubmissionsResponse,
    ScoringMode,
    SubmissionCreate,
    SubmissionCreateResponse,
    SubmissionHistoryResponse,
    SubmissionResponse,
    TopRankingResponse,
)

logger = logging.getLogger(__name__)


class ArenaCodeService:
    """Orquestra operações transacionais/auditáveis no MongoDB e cache em tempo real no Redis."""

    def __init__(self, db_manager: DatabaseManager, settings: Settings) -> None:
        self.db_manager = db_manager
        self.settings = settings

    @property
    def db(self):
        if self.db_manager.db is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Conexão com o MongoDB não está disponível.",
            )
        return self.db_manager.db

    @property
    def redis(self):
        if self.db_manager.redis is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Conexão com o Redis não está disponível.",
            )
        return self.db_manager.redis

    @staticmethod
    def _ranking_key(competition_id: str) -> str:
        return f"ranking:{competition_id}"

    @staticmethod
    def _participant_meta_key(competition_id: str, participant_id: str) -> str:
        return f"participant:meta:{competition_id}:{participant_id}"

    @staticmethod
    def _recent_comp_key(competition_id: str) -> str:
        return f"recent_submissions:{competition_id}"

    @staticmethod
    def _recent_global_key() -> str:
        return "recent_submissions:global"

    @staticmethod
    def _utc_now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _parse_object_id(raw_id: str, field_name: str = "id") -> ObjectId:
        try:
            return ObjectId(raw_id)
        except (InvalidId, TypeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Identificador inválido para '{field_name}': '{raw_id}'.",
            ) from exc

    @staticmethod
    def _serialize_competition(doc: dict[str, Any]) -> CompetitionResponse:
        return CompetitionResponse(
            id=str(doc["_id"]),
            name=doc["name"],
            description=doc.get("description"),
            scoring_mode=doc["scoring_mode"],
            status=doc["status"],
            starts_at=doc.get("starts_at"),
            ends_at=doc.get("ends_at"),
            created_at=doc["created_at"],
        )

    @staticmethod
    def _serialize_participant(doc: dict[str, Any]) -> ParticipantResponse:
        return ParticipantResponse(
            id=str(doc["_id"]),
            competition_id=doc["competition_id"],
            name=doc["name"],
            handle=doc["handle"],
            email=doc["email"],
            institution=doc.get("institution"),
            registered_at=doc["registered_at"],
        )

    @staticmethod
    def _serialize_submission(doc: dict[str, Any]) -> SubmissionResponse:
        return SubmissionResponse(
            id=str(doc["_id"]),
            competition_id=doc["competition_id"],
            participant_id=doc["participant_id"],
            participant_handle=doc["participant_handle"],
            problem_id=doc["problem_id"],
            language=doc["language"],
            status=doc["status"],
            score=float(doc["score"]),
            execution_time_ms=int(doc["execution_time_ms"]),
            code_hash=doc["code_hash"],
            submitted_at=doc["submitted_at"],
        )

    async def _get_competition_doc(self, competition_id: str) -> dict[str, Any]:
        oid = self._parse_object_id(competition_id, "competition_id")
        doc = await self.db["competitions"].find_one({"_id": oid})
        if doc is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Competição '{competition_id}' não encontrada.",
            )
        return doc

    async def _get_participant_doc(
        self, competition_id: str, participant_id: str
    ) -> dict[str, Any]:
        pid_oid = self._parse_object_id(participant_id, "participant_id")
        doc = await self.db["participants"].find_one(
            {"_id": pid_oid, "competition_id": competition_id}
        )
        if doc is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=(
                    f"Participante '{participant_id}' não encontrado na competição "
                    f"'{competition_id}'."
                ),
            )
        return doc

    async def check_health(self) -> HealthResponse:
        """Verifica conectividade ativa com MongoDB e Redis."""
        mongo_ok = await self.db_manager.ping_mongodb()
        redis_ok = await self.db_manager.ping_redis()
        overall = "ok" if (mongo_ok and redis_ok) else "degraded"
        return HealthResponse(
            status=overall,
            mongodb="ok" if mongo_ok else "error",
            redis="ok" if redis_ok else "error",
            timestamp=self._utc_now(),
        )

    async def create_competition(self, payload: CompetitionCreate) -> CompetitionResponse:
        """Cria uma nova competição no MongoDB."""
        if (
            payload.starts_at is not None
            and payload.ends_at is not None
            and payload.ends_at <= payload.starts_at
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="O campo 'ends_at' deve ser posterior a 'starts_at'.",
            )

        doc: dict[str, Any] = {
            "name": payload.name,
            "description": payload.description,
            "scoring_mode": payload.scoring_mode.value,
            "status": payload.status.value,
            "starts_at": payload.starts_at,
            "ends_at": payload.ends_at,
            "created_at": self._utc_now(),
        }
        result = await self.db["competitions"].insert_one(doc)
        doc["_id"] = result.inserted_id
        return self._serialize_competition(doc)

    async def list_competitions(self, limit: int, skip: int) -> CompetitionListResponse:
        """Lista competições paginadas ordenadas da mais recente para a mais antiga."""
        total = await self.db["competitions"].count_documents({})
        cursor = (
            self.db["competitions"]
            .find({})
            .sort("created_at", DESCENDING)
            .skip(skip)
            .limit(limit)
        )
        docs = await cursor.to_list(length=limit)
        return CompetitionListResponse(
            total=total,
            limit=limit,
            skip=skip,
            items=[self._serialize_competition(doc) for doc in docs],
        )

    async def get_competition(self, competition_id: str) -> CompetitionResponse:
        """Retorna os metadados de uma competição pelo ID."""
        doc = await self._get_competition_doc(competition_id)
        return self._serialize_competition(doc)

    async def register_participant(
        self, competition_id: str, payload: ParticipantCreate
    ) -> ParticipantResponse:
        """Cadastra participante com unicidade de handle e email por competição."""
        await self._get_competition_doc(competition_id)

        normalized_email = str(payload.email).strip().lower()
        normalized_handle = payload.handle.strip()
        now = self._utc_now()

        participant_doc: dict[str, Any] = {
            "competition_id": competition_id,
            "name": payload.name.strip(),
            "handle": normalized_handle,
            "email": normalized_email,
            "institution": payload.institution.strip() if payload.institution else None,
            "registered_at": now,
        }

        try:
            result = await self.db["participants"].insert_one(participant_doc)
        except DuplicateKeyError as exc:
            err_msg = str(exc)
            if "email" in err_msg:
                detail = (
                    f"O e-mail '{normalized_email}' já está cadastrado nesta competição."
                )
            elif "handle" in err_msg:
                detail = (
                    f"O handle '{normalized_handle}' já está cadastrado nesta competição."
                )
            else:
                detail = "Participante com e-mail ou handle duplicado nesta competição."
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail) from exc

        participant_id = str(result.inserted_id)
        participant_doc["_id"] = result.inserted_id

        # Cria documento inicial de pontuação consolidada para garantir durabilidade e reidratação
        await self.db["scores"].update_one(
            {"competition_id": competition_id, "participant_id": participant_id},
            {
                "$setOnInsert": {
                    "competition_id": competition_id,
                    "participant_id": participant_id,
                    "participant_name": participant_doc["name"],
                    "participant_handle": participant_doc["handle"],
                    "total_score": 0.0,
                    "best_problem_scores": {},
                    "submissions_count": 0,
                    "last_submission_at": None,
                }
            },
            upsert=True,
        )

        # Inicializa participante no Redis (ZSET + Hash de metadados)
        try:
            async with self.redis.pipeline(transaction=True) as pipe:
                pipe.zadd(self._ranking_key(competition_id), {participant_id: 0.0})
                pipe.hset(
                    self._participant_meta_key(competition_id, participant_id),
                    mapping={
                        "name": participant_doc["name"],
                        "handle": participant_doc["handle"],
                        "submissions_count": "0",
                    },
                )
                await pipe.execute()
        except RedisError as exc:
            logger.warning(
                "Erro ao inicializar participante '%s' no Redis (seguindo via MongoDB): %s",
                participant_id,
                exc,
            )

        return self._serialize_participant(participant_doc)

    async def list_participants(
        self, competition_id: str, limit: int, skip: int
    ) -> ParticipantListResponse:
        """Lista participantes inscritos em uma competição."""
        await self._get_competition_doc(competition_id)
        filt = {"competition_id": competition_id}
        total = await self.db["participants"].count_documents(filt)
        cursor = (
            self.db["participants"]
            .find(filt)
            .sort("registered_at", DESCENDING)
            .skip(skip)
            .limit(limit)
        )
        docs = await cursor.to_list(length=limit)
        return ParticipantListResponse(
            competition_id=competition_id,
            total=total,
            limit=limit,
            skip=skip,
            items=[self._serialize_participant(doc) for doc in docs],
        )

    async def create_submission(
        self, competition_id: str, payload: SubmissionCreate
    ) -> SubmissionCreateResponse:
        """Registra submissão imutável no MongoDB, atualiza scores e sincroniza Redis."""
        competition = await self._get_competition_doc(competition_id)
        if competition.get("status") == CompetitionStatus.FINISHED.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Não é possível registrar submissões em uma competição encerrada.",
            )

        participant = await self._get_participant_doc(
            competition_id, payload.participant_id
        )
        participant_id = str(participant["_id"])
        submitted_at = self._utc_now()
        submission_score = round(float(payload.score), 2)

        code_hash = payload.code_hash
        if not code_hash:
            raw_sig = (
                f"{competition_id}:{participant_id}:{payload.problem_id}:"
                f"{payload.language}:{submitted_at.isoformat()}"
            )
            code_hash = f"sha256:{hashlib.sha256(raw_sig.encode('utf-8')).hexdigest()}"

        submission_doc: dict[str, Any] = {
            "competition_id": competition_id,
            "participant_id": participant_id,
            "participant_handle": participant["handle"],
            "problem_id": payload.problem_id,
            "language": payload.language.strip().lower(),
            "status": payload.status.value,
            "score": submission_score,
            "execution_time_ms": payload.execution_time_ms,
            "code_hash": code_hash,
            "submitted_at": submitted_at,
        }

        # 1. Auditoria append-only no MongoDB
        insert_res = await self.db["submissions"].insert_one(submission_doc)
        submission_doc["_id"] = insert_res.inserted_id

        # 2. Atualização atômica da pontuação consolidada em `scores`
        scoring_mode = ScoringMode(competition["scoring_mode"])
        score_filter = {
            "competition_id": competition_id,
            "participant_id": participant_id,
        }

        if scoring_mode == ScoringMode.BEST_PER_PROBLEM:
            update_pipeline = [
                {
                    "$set": {
                        "participant_name": participant["name"],
                        "participant_handle": participant["handle"],
                        "submissions_count": {
                            "$add": [{"$ifNull": ["$submissions_count", 0]}, 1]
                        },
                        "last_submission_at": submitted_at,
                        "best_problem_scores": {
                            "$mergeObjects": [
                                {"$ifNull": ["$best_problem_scores", {}]},
                                {
                                    payload.problem_id: {
                                        "$max": [
                                            {
                                                "$ifNull": [
                                                    f"$best_problem_scores.{payload.problem_id}",
                                                    0.0,
                                                ]
                                            },
                                            submission_score,
                                        ]
                                    }
                                },
                            ]
                        },
                    }
                },
                {
                    "$set": {
                        "total_score": {
                            "$round": [
                                {
                                    "$reduce": {
                                        "input": {
                                            "$objectToArray": "$best_problem_scores"
                                        },
                                        "initialValue": 0.0,
                                        "in": {"$add": ["$$value", "$$this.v"]},
                                    }
                                },
                                2,
                            ]
                        }
                    }
                },
            ]
            updated_score_doc = await self.db["scores"].find_one_and_update(
                score_filter,
                update_pipeline,
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )
        else:
            updated_score_doc = await self.db["scores"].find_one_and_update(
                score_filter,
                {
                    "$inc": {
                        "total_score": submission_score,
                        "submissions_count": 1,
                    },
                    "$max": {
                        f"best_problem_scores.{payload.problem_id}": submission_score
                    },
                    "$set": {
                        "last_submission_at": submitted_at,
                        "participant_name": participant["name"],
                        "participant_handle": participant["handle"],
                    },
                },
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )

        updated_total_score = round(float(updated_score_doc["total_score"]), 2)
        submissions_count = int(updated_score_doc["submissions_count"])

        # 3. Sincronização imediata no Redis (ZSET, Hash de metadados e Lists recentes)
        serialized = self._serialize_submission(submission_doc)
        serialized_json = serialized.model_dump_json()
        recent_max_idx = self.settings.recent_submissions_limit - 1
        ranking_key = self._ranking_key(competition_id)
        comp_recent_key = self._recent_comp_key(competition_id)
        global_recent_key = self._recent_global_key()

        current_rank: int | None = None
        try:
            async with self.redis.pipeline(transaction=True) as pipe:
                pipe.zadd(ranking_key, {participant_id: updated_total_score})
                pipe.hset(
                    self._participant_meta_key(competition_id, participant_id),
                    mapping={
                        "name": participant["name"],
                        "handle": participant["handle"],
                        "submissions_count": str(submissions_count),
                    },
                )
                pipe.lpush(comp_recent_key, serialized_json)
                pipe.ltrim(comp_recent_key, 0, recent_max_idx)
                pipe.lpush(global_recent_key, serialized_json)
                pipe.ltrim(global_recent_key, 0, recent_max_idx)
                pipe.zrevrank(ranking_key, participant_id)
                pipe_results = await pipe.execute()

            rank_zero_based = pipe_results[-1]
            if rank_zero_based is not None:
                current_rank = int(rank_zero_based) + 1
        except RedisError as exc:
            logger.warning(
                "Submissão persistida no MongoDB, mas houve falha ao atualizar Redis: %s",
                exc,
            )

        return SubmissionCreateResponse(
            **serialized.model_dump(),
            updated_total_score=updated_total_score,
            current_rank=current_rank,
        )

    async def get_participant_submissions(
        self,
        competition_id: str,
        participant_id: str,
        problem_id: str | None,
        limit: int,
        skip: int,
    ) -> SubmissionHistoryResponse:
        """Consulta o histórico imutável de submissões de um participante no MongoDB."""
        await self._get_competition_doc(competition_id)
        await self._get_participant_doc(competition_id, participant_id)

        filt: dict[str, Any] = {
            "competition_id": competition_id,
            "participant_id": participant_id,
        }
        if problem_id:
            filt["problem_id"] = problem_id

        total = await self.db["submissions"].count_documents(filt)
        cursor = (
            self.db["submissions"]
            .find(filt)
            .sort("submitted_at", DESCENDING)
            .skip(skip)
            .limit(limit)
        )
        docs = await cursor.to_list(length=limit)

        return SubmissionHistoryResponse(
            competition_id=competition_id,
            participant_id=participant_id,
            problem_id=problem_id,
            total=total,
            limit=limit,
            skip=skip,
            items=[self._serialize_submission(doc) for doc in docs],
        )

    async def get_recent_submissions(
        self, limit: int, competition_id: str | None = None
    ) -> RecentSubmissionsResponse:
        """Recupera submissões recentes do Redis com fallback e reidratação via MongoDB."""
        if competition_id is not None:
            self._parse_object_id(competition_id, "competition_id")
            redis_key = self._recent_comp_key(competition_id)
            scope = f"competition:{competition_id}"
        else:
            redis_key = self._recent_global_key()
            scope = "global"

        try:
            cached_entries = await self.redis.lrange(redis_key, 0, limit - 1)
            if cached_entries:
                items = [
                    SubmissionResponse.model_validate_json(entry)
                    for entry in cached_entries
                ]
                return RecentSubmissionsResponse(
                    scope=scope,
                    source="redis",
                    limit=limit,
                    count=len(items),
                    items=items,
                )
        except RedisError as exc:
            logger.warning("Erro ao ler submissões recentes no Redis (%s): %s", scope, exc)
            return await self._load_recent_from_mongodb(
                limit=limit,
                competition_id=competition_id,
                scope=scope,
                source="mongodb_fallback",
                rehydrate_redis=False,
            )

        # Cache miss (lista vazia no Redis) -> consulta MongoDB e reidrata o Redis
        return await self._load_recent_from_mongodb(
            limit=limit,
            competition_id=competition_id,
            scope=scope,
            source="rehydrated_from_mongodb",
            rehydrate_redis=True,
        )

    async def _load_recent_from_mongodb(
        self,
        limit: int,
        competition_id: str | None,
        scope: str,
        source: str,
        rehydrate_redis: bool,
    ) -> RecentSubmissionsResponse:
        if competition_id is not None:
            await self._get_competition_doc(competition_id)
            filt: dict[str, Any] = {"competition_id": competition_id}
            redis_key = self._recent_comp_key(competition_id)
        else:
            filt = {}
            redis_key = self._recent_global_key()

        cache_cap = max(limit, self.settings.recent_submissions_limit)
        cursor = (
            self.db["submissions"]
            .find(filt)
            .sort("submitted_at", DESCENDING)
            .limit(cache_cap)
        )
        docs = await cursor.to_list(length=cache_cap)
        serialized_items = [self._serialize_submission(doc) for doc in docs]

        if rehydrate_redis and serialized_items:
            try:
                payloads = [item.model_dump_json() for item in serialized_items]
                max_idx = self.settings.recent_submissions_limit - 1
                async with self.redis.pipeline(transaction=True) as pipe:
                    pipe.delete(redis_key)
                    pipe.rpush(redis_key, *payloads[: self.settings.recent_submissions_limit])
                    pipe.ltrim(redis_key, 0, max_idx)
                    await pipe.execute()
            except RedisError as exc:
                logger.warning("Falha ao reidratar lista recente no Redis: %s", exc)

        sliced = serialized_items[:limit]
        actual_source = source if serialized_items else "redis"
        if source == "mongodb_fallback":
            actual_source = "mongodb_fallback"

        return RecentSubmissionsResponse(
            scope=scope,
            source=actual_source,  # type: ignore[arg-type]
            limit=limit,
            count=len(sliced),
            items=sliced,
        )

    async def get_participant_score(
        self, competition_id: str, participant_id: str
    ) -> ParticipantScoreResponse:
        """Retorna pontuação consolidada, posição no ranking e melhores notas por problema."""
        competition = await self._get_competition_doc(competition_id)
        participant = await self._get_participant_doc(competition_id, participant_id)

        score_doc = await self.db["scores"].find_one(
            {"competition_id": competition_id, "participant_id": participant_id}
        )
        total_score = round(float(score_doc["total_score"]), 2) if score_doc else 0.0
        submissions_count = int(score_doc["submissions_count"]) if score_doc else 0
        best_problem_scores = (
            {k: round(float(v), 2) for k, v in score_doc.get("best_problem_scores", {}).items()}
            if score_doc
            else {}
        )
        last_submission_at = score_doc.get("last_submission_at") if score_doc else None

        rank: int | None = None
        ranking_key = self._ranking_key(competition_id)
        try:
            rank_zero = await self.redis.zrevrank(ranking_key, participant_id)
            if rank_zero is None:
                await self.rebuild_ranking(competition_id)
                rank_zero = await self.redis.zrevrank(ranking_key, participant_id)
            if rank_zero is not None:
                rank = int(rank_zero) + 1
        except RedisError as exc:
            logger.warning(
                "Erro ao consultar posição no Redis; calculando via MongoDB: %s", exc
            )
            higher_count = await self.db["scores"].count_documents(
                {
                    "competition_id": competition_id,
                    "total_score": {"$gt": total_score},
                }
            )
            rank = int(higher_count) + 1

        return ParticipantScoreResponse(
            competition_id=competition_id,
            participant_id=participant_id,
            participant_name=participant["name"],
            participant_handle=participant["handle"],
            scoring_mode=ScoringMode(competition["scoring_mode"]),
            total_score=total_score,
            rank=rank,
            submissions_count=submissions_count,
            best_problem_scores=best_problem_scores,
            last_submission_at=last_submission_at,
        )

    async def get_ranking(
        self, competition_id: str, limit: int, offset: int
    ) -> RankingResponse:
        """Retorna o ranking paginado da competição via Redis com reidratação automática."""
        total, rehydrated, source, entries = await self._fetch_ranking_slice(
            competition_id=competition_id,
            limit=limit,
            offset=offset,
        )
        return RankingResponse(
            competition_id=competition_id,
            total_participants=total,
            limit=limit,
            offset=offset,
            rehydrated=rehydrated,
            source=source,  # type: ignore[arg-type]
            items=entries,
        )

    async def get_top_ranking(
        self, competition_id: str, limit: int
    ) -> TopRankingResponse:
        """Retorna os primeiros colocados da competição via Redis."""
        total, rehydrated, source, entries = await self._fetch_ranking_slice(
            competition_id=competition_id,
            limit=limit,
            offset=0,
        )
        return TopRankingResponse(
            competition_id=competition_id,
            total_participants=total,
            limit=limit,
            rehydrated=rehydrated,
            source=source,  # type: ignore[arg-type]
            items=entries,
        )

    async def _fetch_ranking_slice(
        self, competition_id: str, limit: int, offset: int
    ) -> tuple[int, bool, str, list[RankingEntry]]:
        self._parse_object_id(competition_id, "competition_id")
        ranking_key = self._ranking_key(competition_id)
        rehydrated = False
        source = "redis"

        try:
            total_participants = int(await self.redis.zcard(ranking_key))
            if total_participants == 0:
                await self._get_competition_doc(competition_id)
                has_mongo_data = (
                    await self.db["scores"].count_documents(
                        {"competition_id": competition_id}, limit=1
                    )
                    > 0
                    or await self.db["participants"].count_documents(
                        {"competition_id": competition_id}, limit=1
                    )
                    > 0
                )
                if has_mongo_data:
                    rebuild_res = await self.rebuild_ranking(competition_id)
                    total_participants = rebuild_res.rebuilt_participants
                    rehydrated = True
                    source = "rehydrated_from_mongodb"
                else:
                    return 0, False, "redis", []

            raw_entries = await self.redis.zrevrange(
                ranking_key, offset, offset + limit - 1, withscores=True
            )
            if not raw_entries:
                return total_participants, rehydrated, source, []

            async with self.redis.pipeline(transaction=False) as pipe:
                for participant_id, _ in raw_entries:
                    pipe.hgetall(
                        self._participant_meta_key(competition_id, participant_id)
                    )
                metas: list[dict[str, str]] = await pipe.execute()

            missing_ids = [
                pid
                for (pid, _), meta in zip(raw_entries, metas)
                if not meta or "handle" not in meta
            ]
            fallback_meta_map: dict[str, dict[str, str]] = {}
            if missing_ids:
                fallback_meta_map = await self._backfill_participant_metas(
                    competition_id, missing_ids
                )

            entries: list[RankingEntry] = []
            for idx, ((participant_id, score), meta) in enumerate(zip(raw_entries, metas)):
                resolved = meta if (meta and "handle" in meta) else fallback_meta_map.get(participant_id, {})
                entries.append(
                    RankingEntry(
                        rank=offset + idx + 1,
                        participant_id=participant_id,
                        name=resolved.get("name", "Participante"),
                        handle=resolved.get("handle", participant_id),
                        total_score=round(float(score), 2),
                        submissions_count=int(resolved.get("submissions_count", 0)),
                    )
                )

            return total_participants, rehydrated, source, entries
        except RedisError as exc:
            logger.warning(
                "Falha ao ler ranking no Redis para '%s'; usando fallback MongoDB: %s",
                competition_id,
                exc,
            )
            return await self._ranking_from_mongodb_fallback(
                competition_id=competition_id, limit=limit, offset=offset
            )

    async def _backfill_participant_metas(
        self, competition_id: str, participant_ids: list[str]
    ) -> dict[str, dict[str, str]]:
        """Recupera metadados ausentes de participantes no MongoDB e repopula no Redis."""
        oids = [ObjectId(pid) for pid in participant_ids if ObjectId.is_valid(pid)]
        participants_docs = await self.db["participants"].find(
            {"_id": {"$in": oids}, "competition_id": competition_id}
        ).to_list(length=len(oids))
        scores_docs = await self.db["scores"].find(
            {"competition_id": competition_id, "participant_id": {"$in": participant_ids}}
        ).to_list(length=len(participant_ids))

        counts_by_pid = {
            doc["participant_id"]: int(doc.get("submissions_count", 0))
            for doc in scores_docs
        }

        meta_map: dict[str, dict[str, str]] = {}
        for pdoc in participants_docs:
            pid = str(pdoc["_id"])
            meta_map[pid] = {
                "name": pdoc["name"],
                "handle": pdoc["handle"],
                "submissions_count": str(counts_by_pid.get(pid, 0)),
            }

        if meta_map:
            try:
                async with self.redis.pipeline(transaction=True) as pipe:
                    for pid, mapping in meta_map.items():
                        pipe.hset(self._participant_meta_key(competition_id, pid), mapping=mapping)
                    await pipe.execute()
            except RedisError:
                pass

        return meta_map

    async def _ranking_from_mongodb_fallback(
        self, competition_id: str, limit: int, offset: int
    ) -> tuple[int, bool, str, list[RankingEntry]]:
        await self._get_competition_doc(competition_id)
        participants_docs = await self.db["participants"].find(
            {"competition_id": competition_id}
        ).to_list(length=None)
        scores_docs = await self.db["scores"].find(
            {"competition_id": competition_id}
        ).to_list(length=None)

        scores_by_pid = {doc["participant_id"]: doc for doc in scores_docs}
        merged: list[dict[str, Any]] = []
        for pdoc in participants_docs:
            pid = str(pdoc["_id"])
            sdoc = scores_by_pid.get(pid)
            merged.append(
                {
                    "participant_id": pid,
                    "name": pdoc["name"],
                    "handle": pdoc["handle"],
                    "total_score": round(float(sdoc["total_score"]), 2) if sdoc else 0.0,
                    "submissions_count": int(sdoc.get("submissions_count", 0)) if sdoc else 0,
                }
            )

        merged.sort(key=lambda item: (-item["total_score"], item["handle"]))
        total = len(merged)
        page = merged[offset : offset + limit]
        entries = [
            RankingEntry(
                rank=offset + idx + 1,
                participant_id=item["participant_id"],
                name=item["name"],
                handle=item["handle"],
                total_score=item["total_score"],
                submissions_count=item["submissions_count"],
            )
            for idx, item in enumerate(page)
        ]
        return total, False, "mongodb_fallback", entries

    async def rebuild_ranking(self, competition_id: str) -> RankingRebuildResponse:
        """Reconstrói ranking, metadados e submissões recentes da competição no Redis via MongoDB."""
        await self._get_competition_doc(competition_id)

        participants_docs = await self.db["participants"].find(
            {"competition_id": competition_id}
        ).to_list(length=None)
        scores_docs = await self.db["scores"].find(
            {"competition_id": competition_id}
        ).to_list(length=None)

        scores_by_pid = {doc["participant_id"]: doc for doc in scores_docs}
        zset_mapping: dict[str, float] = {}
        meta_mappings: dict[str, dict[str, str]] = {}

        for pdoc in participants_docs:
            pid = str(pdoc["_id"])
            sdoc = scores_by_pid.get(pid)
            total_score = round(float(sdoc["total_score"]), 2) if sdoc else 0.0
            sub_count = int(sdoc.get("submissions_count", 0)) if sdoc else 0
            zset_mapping[pid] = total_score
            meta_mappings[pid] = {
                "name": pdoc["name"],
                "handle": pdoc["handle"],
                "submissions_count": str(sub_count),
            }

        # Garante inclusão de registros órfãos em `scores`, caso existam
        for pid, sdoc in scores_by_pid.items():
            if pid not in zset_mapping:
                zset_mapping[pid] = round(float(sdoc["total_score"]), 2)
                meta_mappings[pid] = {
                    "name": sdoc.get("participant_name", "Participante"),
                    "handle": sdoc.get("participant_handle", pid),
                    "submissions_count": str(int(sdoc.get("submissions_count", 0))),
                }

        recent_limit = self.settings.recent_submissions_limit
        recent_docs = (
            await self.db["submissions"]
            .find({"competition_id": competition_id})
            .sort("submitted_at", DESCENDING)
            .limit(recent_limit)
            .to_list(length=recent_limit)
        )
        recent_payloads = [
            self._serialize_submission(doc).model_dump_json() for doc in recent_docs
        ]

        ranking_key = self._ranking_key(competition_id)
        recent_comp_key = self._recent_comp_key(competition_id)

        try:
            async with self.redis.pipeline(transaction=True) as pipe:
                pipe.delete(ranking_key)
                if zset_mapping:
                    pipe.zadd(ranking_key, zset_mapping)
                for pid, mapping in meta_mappings.items():
                    pipe.hset(
                        self._participant_meta_key(competition_id, pid),
                        mapping=mapping,
                    )
                pipe.delete(recent_comp_key)
                if recent_payloads:
                    pipe.rpush(recent_comp_key, *recent_payloads)
                    pipe.ltrim(recent_comp_key, 0, recent_limit - 1)
                await pipe.execute()
        except RedisError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Falha ao reconstruir ranking no Redis: {exc}",
            ) from exc

        return RankingRebuildResponse(
            competition_id=competition_id,
            rebuilt_participants=len(zset_mapping),
            rebuilt_recent_submissions=len(recent_payloads),
            message="Ranking e cache de submissões recentes reconstruídos com sucesso a partir do MongoDB.",
        )
