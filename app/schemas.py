"""Schemas Pydantic v2 para validação de entrada e serialização de saída."""

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class ScoringMode(str, Enum):
    """Modos de pontuação suportados por uma competição."""

    BEST_PER_PROBLEM = "best_per_problem"
    CUMULATIVE = "cumulative"


class CompetitionStatus(str, Enum):
    """Estados possíveis do ciclo de vida de uma competição."""

    SCHEDULED = "scheduled"
    ACTIVE = "active"
    FINISHED = "finished"


class SubmissionStatus(str, Enum):
    """Veredictos possíveis de uma submissão de código."""

    ACCEPTED = "ACCEPTED"
    PARTIAL = "PARTIAL"
    WRONG_ANSWER = "WRONG_ANSWER"
    TIME_LIMIT_EXCEEDED = "TIME_LIMIT_EXCEEDED"
    MEMORY_LIMIT_EXCEEDED = "MEMORY_LIMIT_EXCEEDED"
    RUNTIME_ERROR = "RUNTIME_ERROR"
    COMPILATION_ERROR = "COMPILATION_ERROR"


class HealthResponse(BaseModel):
    """Resposta da verificação de saúde da API e seus bancos."""

    status: Literal["ok", "degraded"]
    mongodb: Literal["ok", "error"]
    redis: Literal["ok", "error"]
    timestamp: datetime


class CompetitionCreate(BaseModel):
    """Payload de criação de competição."""

    name: str = Field(..., min_length=3, max_length=120, examples=["Maratona ArenaCode 2026"])
    description: str | None = Field(
        default=None,
        max_length=500,
        examples=["Competição oficial com ranking em tempo real."],
    )
    scoring_mode: ScoringMode = Field(
        default=ScoringMode.BEST_PER_PROBLEM,
        description="Regra de pontuação: 'best_per_problem' ou 'cumulative'",
    )
    status: CompetitionStatus = Field(default=CompetitionStatus.ACTIVE)
    starts_at: datetime | None = Field(default=None)
    ends_at: datetime | None = Field(default=None)

    model_config = ConfigDict(str_strip_whitespace=True)


class CompetitionResponse(BaseModel):
    """Representação pública de uma competição."""

    id: str
    name: str
    description: str | None = None
    scoring_mode: ScoringMode
    status: CompetitionStatus
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    created_at: datetime


class CompetitionListResponse(BaseModel):
    """Lista paginada de competições."""

    total: int
    limit: int
    skip: int
    items: list[CompetitionResponse]


class ParticipantCreate(BaseModel):
    """Payload de inscrição de participante em uma competição."""

    name: str = Field(..., min_length=2, max_length=120, examples=["Arthur da Rosa Lacerda"])
    handle: str = Field(
        ...,
        pattern=r"^[a-zA-Z0-9_.-]{3,32}$",
        examples=["arthur_lacerda"],
        description="Identificador público único na competição (3-32 chars alfanuméricos, _, ., -)",
    )
    email: EmailStr = Field(..., examples=["arthur.lacerda@arenacode.dev"])
    institution: str | None = Field(default=None, max_length=120, examples=["Dupla 04"])

    model_config = ConfigDict(str_strip_whitespace=True)


class ParticipantResponse(BaseModel):
    """Representação pública de um participante inscrito."""

    id: str
    competition_id: str
    name: str
    handle: str
    email: EmailStr
    institution: str | None = None
    registered_at: datetime


class ParticipantListResponse(BaseModel):
    """Lista paginada de participantes de uma competição."""

    competition_id: str
    total: int
    limit: int
    skip: int
    items: list[ParticipantResponse]


class SubmissionCreate(BaseModel):
    """Payload de registro de submissão de código."""

    participant_id: str = Field(..., min_length=1, description="ID do participante (ObjectId)")
    problem_id: str = Field(
        ...,
        pattern=r"^[a-zA-Z0-9_-]{1,64}$",
        examples=["PROB-A"],
        description="Identificador do problema (apenas letras, números, _ e -)",
    )
    language: str = Field(..., min_length=1, max_length=32, examples=["python3.12"])
    status: SubmissionStatus = Field(default=SubmissionStatus.ACCEPTED)
    score: float = Field(..., ge=0.0, le=100000.0, examples=[100.0])
    execution_time_ms: int = Field(..., ge=0, examples=[42])
    code_hash: str | None = Field(
        default=None,
        min_length=4,
        max_length=128,
        examples=["sha256:9f86d081884c7d659a2feaa0c55ad015"],
    )

    model_config = ConfigDict(str_strip_whitespace=True)

    @field_validator("status", mode="before")
    @classmethod
    def normalize_status(cls, value: object) -> object:
        """Normaliza o status da submissão para caixa alta."""
        if isinstance(value, str):
            return value.strip().upper()
        return value


class SubmissionResponse(BaseModel):
    """Representação imutável de uma submissão registrada."""

    id: str
    competition_id: str
    participant_id: str
    participant_handle: str
    problem_id: str
    language: str
    status: SubmissionStatus
    score: float
    execution_time_ms: int
    code_hash: str
    submitted_at: datetime


class SubmissionCreateResponse(SubmissionResponse):
    """Resposta imediata após envio de submissão com pontuação e posição atualizadas."""

    updated_total_score: float
    current_rank: int | None = None


class SubmissionHistoryResponse(BaseModel):
    """Histórico paginado de submissões de um participante."""

    competition_id: str
    participant_id: str
    problem_id: str | None = None
    total: int
    limit: int
    skip: int
    items: list[SubmissionResponse]


class RecentSubmissionsResponse(BaseModel):
    """Submissões recentes servidas pelo Redis com fallback/reidratação do MongoDB."""

    scope: str
    source: Literal["redis", "rehydrated_from_mongodb", "mongodb_fallback"]
    limit: int
    count: int
    items: list[SubmissionResponse]


class ParticipantScoreResponse(BaseModel):
    """Pontuação consolidada e posição atual de um participante na competição."""

    competition_id: str
    participant_id: str
    participant_name: str
    participant_handle: str
    scoring_mode: ScoringMode
    total_score: float
    rank: int | None = None
    submissions_count: int
    best_problem_scores: dict[str, float]
    last_submission_at: datetime | None = None


class RankingEntry(BaseModel):
    """Linha individual no ranking em tempo real."""

    rank: int
    participant_id: str
    name: str
    handle: str
    total_score: float
    submissions_count: int


class RankingResponse(BaseModel):
    """Ranking paginado da competição."""

    competition_id: str
    total_participants: int
    limit: int
    offset: int
    rehydrated: bool
    source: Literal["redis", "rehydrated_from_mongodb", "mongodb_fallback"]
    items: list[RankingEntry]


class TopRankingResponse(BaseModel):
    """Top N colocados no ranking da competição."""

    competition_id: str
    total_participants: int
    limit: int
    rehydrated: bool
    source: Literal["redis", "rehydrated_from_mongodb", "mongodb_fallback"]
    items: list[RankingEntry]


class RankingRebuildResponse(BaseModel):
    """Resultado da reconstrução manual do ranking no Redis via MongoDB."""

    competition_id: str
    rebuilt_participants: int
    rebuilt_recent_submissions: int
    message: str
