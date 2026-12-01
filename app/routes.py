"""Definição das rotas REST da plataforma ArenaCode."""

from fastapi import APIRouter, Depends, Query, Response, status

from app.config import Settings, get_settings
from app.database import DatabaseManager, get_db_manager
from app.schemas import (
    CompetitionCreate,
    CompetitionListResponse,
    CompetitionResponse,
    HealthResponse,
    ParticipantCreate,
    ParticipantListResponse,
    ParticipantResponse,
    ParticipantScoreResponse,
    RankingRebuildResponse,
    RankingResponse,
    RecentSubmissionsResponse,
    SubmissionCreate,
    SubmissionCreateResponse,
    SubmissionHistoryResponse,
    TopRankingResponse,
)
from app.services import ArenaCodeService

router = APIRouter()


def get_service(
    db_manager: DatabaseManager = Depends(get_db_manager),
    settings: Settings = Depends(get_settings),
) -> ArenaCodeService:
    """Dependência FastAPI que instancia o serviço de negócio."""
    return ArenaCodeService(db_manager=db_manager, settings=settings)


@router.get(
    "/health",
    response_model=HealthResponse,
    tags=["Saúde"],
    summary="Verifica conexão ativa com MongoDB e Redis",
)
async def health_check(
    response: Response,
    service: ArenaCodeService = Depends(get_service),
) -> HealthResponse:
    """Retorna HTTP 200 quando MongoDB e Redis respondem; caso contrário HTTP 503."""
    health = await service.check_health()
    if health.status != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return health


@router.post(
    "/competitions",
    response_model=CompetitionResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Competições"],
    summary="Cadastrar nova competição",
)
async def create_competition(
    payload: CompetitionCreate,
    service: ArenaCodeService = Depends(get_service),
) -> CompetitionResponse:
    """Cria uma competição suportando `scoring_mode` `best_per_problem` ou `cumulative`."""
    return await service.create_competition(payload)


@router.get(
    "/competitions",
    response_model=CompetitionListResponse,
    tags=["Competições"],
    summary="Listar competições",
)
async def list_competitions(
    limit: int = Query(default=20, ge=1, le=100),
    skip: int = Query(default=0, ge=0),
    service: ArenaCodeService = Depends(get_service),
) -> CompetitionListResponse:
    """Retorna lista paginada das competições cadastradas."""
    return await service.list_competitions(limit=limit, skip=skip)


@router.get(
    "/competitions/{competition_id}",
    response_model=CompetitionResponse,
    tags=["Competições"],
    summary="Consultar competição por ID",
)
async def get_competition(
    competition_id: str,
    service: ArenaCodeService = Depends(get_service),
) -> CompetitionResponse:
    """Retorna detalhes de uma competição específica."""
    return await service.get_competition(competition_id)


@router.post(
    "/competitions/{competition_id}/participants",
    response_model=ParticipantResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Participantes"],
    summary="Cadastrar participante em uma competição",
)
async def register_participant(
    competition_id: str,
    payload: ParticipantCreate,
    service: ArenaCodeService = Depends(get_service),
) -> ParticipantResponse:
    """Inscreve participante garantindo unicidade de `handle` e `email` na competição."""
    return await service.register_participant(competition_id, payload)


@router.get(
    "/competitions/{competition_id}/participants",
    response_model=ParticipantListResponse,
    tags=["Participantes"],
    summary="Listar participantes de uma competição",
)
async def list_participants(
    competition_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    skip: int = Query(default=0, ge=0),
    service: ArenaCodeService = Depends(get_service),
) -> ParticipantListResponse:
    """Retorna participantes inscritos na competição informada."""
    return await service.list_participants(
        competition_id=competition_id, limit=limit, skip=skip
    )


@router.post(
    "/competitions/{competition_id}/submissions",
    response_model=SubmissionCreateResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Submissões"],
    summary="Registrar nova submissão",
)
async def create_submission(
    competition_id: str,
    payload: SubmissionCreate,
    service: ArenaCodeService = Depends(get_service),
) -> SubmissionCreateResponse:
    """Persiste submissão imutável no MongoDB, atualiza `scores` e sincroniza o Redis em tempo real."""
    return await service.create_submission(competition_id, payload)


@router.get(
    "/competitions/{competition_id}/participants/{participant_id}/submissions",
    response_model=SubmissionHistoryResponse,
    tags=["Submissões"],
    summary="Consultar histórico de submissões de um participante",
)
async def get_participant_submissions(
    competition_id: str,
    participant_id: str,
    problem_id: str | None = Query(default=None, pattern=r"^[a-zA-Z0-9_-]{1,64}$"),
    limit: int = Query(default=20, ge=1, le=200),
    skip: int = Query(default=0, ge=0),
    service: ArenaCodeService = Depends(get_service),
) -> SubmissionHistoryResponse:
    """Consulta o histórico completo de submissões com filtro opcional por `problem_id`."""
    return await service.get_participant_submissions(
        competition_id=competition_id,
        participant_id=participant_id,
        problem_id=problem_id,
        limit=limit,
        skip=skip,
    )


@router.get(
    "/competitions/{competition_id}/submissions/recent",
    response_model=RecentSubmissionsResponse,
    tags=["Submissões"],
    summary="Recuperar submissões recentes da competição",
)
async def get_competition_recent_submissions(
    competition_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    service: ArenaCodeService = Depends(get_service),
) -> RecentSubmissionsResponse:
    """Lê as submissões recentes da competição no Redis com fallback para o MongoDB."""
    return await service.get_recent_submissions(
        limit=limit, competition_id=competition_id
    )


@router.get(
    "/submissions/recent",
    response_model=RecentSubmissionsResponse,
    tags=["Submissões"],
    summary="Recuperar submissões recentes globais",
)
async def get_global_recent_submissions(
    limit: int = Query(default=20, ge=1, le=100),
    service: ArenaCodeService = Depends(get_service),
) -> RecentSubmissionsResponse:
    """Lê as submissões recentes globais no Redis com fallback para o MongoDB."""
    return await service.get_recent_submissions(limit=limit, competition_id=None)


@router.get(
    "/competitions/{competition_id}/participants/{participant_id}/score",
    response_model=ParticipantScoreResponse,
    tags=["Ranking e Pontuação"],
    summary="Consultar pontuação consolidada e posição do participante",
)
async def get_participant_score(
    competition_id: str,
    participant_id: str,
    service: ArenaCodeService = Depends(get_service),
) -> ParticipantScoreResponse:
    """Retorna pontuação total, posição atual no ranking, contagem de submissões e melhores notas por problema."""
    return await service.get_participant_score(competition_id, participant_id)


@router.get(
    "/competitions/{competition_id}/ranking",
    response_model=RankingResponse,
    tags=["Ranking e Pontuação"],
    summary="Recuperar ranking paginado da competição",
)
async def get_ranking(
    competition_id: str,
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    service: ArenaCodeService = Depends(get_service),
) -> RankingResponse:
    """Retorna ranking em tempo real via Redis ZSET com reidratação automática via MongoDB."""
    return await service.get_ranking(
        competition_id=competition_id, limit=limit, offset=offset
    )


@router.get(
    "/competitions/{competition_id}/ranking/top",
    response_model=TopRankingResponse,
    tags=["Ranking e Pontuação"],
    summary="Consultar os primeiros colocados da competição",
)
async def get_top_ranking(
    competition_id: str,
    limit: int = Query(default=10, ge=1, le=100),
    service: ArenaCodeService = Depends(get_service),
) -> TopRankingResponse:
    """Retorna os N primeiros colocados do ranking em tempo real."""
    return await service.get_top_ranking(competition_id=competition_id, limit=limit)


@router.post(
    "/competitions/{competition_id}/ranking/rebuild",
    response_model=RankingRebuildResponse,
    tags=["Ranking e Pontuação"],
    summary="Reconstruir ranking no Redis via MongoDB",
)
async def rebuild_ranking(
    competition_id: str,
    service: ArenaCodeService = Depends(get_service),
) -> RankingRebuildResponse:
    """Reconstrói o Sorted Set, metadados e lista recente no Redis a partir da fonte de verdade no MongoDB."""
    return await service.rebuild_ranking(competition_id)
