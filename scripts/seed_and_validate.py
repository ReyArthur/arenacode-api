"""Script de carga realista e validação ponta a ponta da API ArenaCode."""

import argparse
import os
import sys
import uuid
from typing import Any

import httpx


def assert_status(response: httpx.Response, expected: int, context: str) -> dict[str, Any]:
    """Valida o HTTP status code e decodifica o payload JSON."""
    if response.status_code != expected:
        raise AssertionError(
            f"[FALHA] {context}: esperado HTTP {expected}, recebido "
            f"{response.status_code} -> {response.text}"
        )
    return response.json()


def run_validation(base_url: str) -> None:
    """Popula dados realistas e valida todos os endpoints da API ArenaCode."""
    run_tag = uuid.uuid4().hex[:6]
    print(f"=== ArenaCode: Iniciando validação ponta a ponta (base_url={base_url}, run={run_tag}) ===")

    with httpx.Client(base_url=base_url.rstrip("/"), timeout=15.0) as client:
        # 1. Health check
        resp = client.get("/health")
        health = assert_status(resp, 200, "GET /health")
        assert health["status"] == "ok", f"Health inesperado: {health}"
        assert health["mongodb"] == "ok", f"MongoDB não saudável: {health}"
        assert health["redis"] == "ok", f"Redis não saudável: {health}"
        print("[OK] 1. GET /health -> MongoDB e Redis ativos.")

        # 2. Validação de erros 400 e 404 em competições
        resp = client.get("/competitions/id-invalido")
        assert_status(resp, 400, "GET /competitions/{invalid_id} deve retornar 400")
        resp = client.get("/competitions/000000000000000000000000")
        assert_status(resp, 404, "GET /competitions/{missing_id} deve retornar 404")
        print("[OK] 2. Tratamento HTTP 400 e 404 validado em /competitions.")

        # 3. Criação de competições (best_per_problem e cumulative)
        comp_best_payload = {
            "name": f"Maratona ArenaCode Best {run_tag}",
            "description": "Competição principal (melhor nota por problema).",
            "scoring_mode": "best_per_problem",
            "status": "active",
        }
        comp_best = assert_status(
            client.post("/competitions", json=comp_best_payload),
            201,
            "POST /competitions (best_per_problem)",
        )
        comp_best_id = comp_best["id"]

        comp_cum_payload = {
            "name": f"Sprint ArenaCode Cumulative {run_tag}",
            "description": "Competição acumulativa para validação do modo cumulative.",
            "scoring_mode": "cumulative",
            "status": "active",
        }
        comp_cum = assert_status(
            client.post("/competitions", json=comp_cum_payload),
            201,
            "POST /competitions (cumulative)",
        )
        comp_cum_id = comp_cum["id"]

        comp_list = assert_status(
            client.get("/competitions", params={"limit": 10, "skip": 0}),
            200,
            "GET /competitions",
        )
        assert comp_list["total"] >= 2
        comp_fetched = assert_status(
            client.get(f"/competitions/{comp_best_id}"),
            200,
            "GET /competitions/{id}",
        )
        assert comp_fetched["scoring_mode"] == "best_per_problem"
        print(
            f"[OK] 3. Competições criadas e consultadas "
            f"(best_per_problem={comp_best_id}, cumulative={comp_cum_id})."
        )

        # 4. Cadastro de participantes e validação de unicidade (409)
        participants_seed = [
            {
                "name": "Jefferson Carneiro Lopes Lemos Júnior",
                "handle": f"jefferson_jr_{run_tag}",
                "email": f"jefferson.{run_tag}@arenacode.dev",
                "institution": "Dupla 04",
            },
            {
                "name": "Arthur da Rosa Lacerda",
                "handle": f"arthur_lacerda_{run_tag}",
                "email": f"arthur.{run_tag}@arenacode.dev",
                "institution": "Dupla 04",
            },
            {
                "name": "Marina Silva Costa",
                "handle": f"marina_costa_{run_tag}",
                "email": f"marina.{run_tag}@arenacode.dev",
                "institution": "UFC",
            },
            {
                "name": "Lucas Andrade Moura",
                "handle": f"lucas_moura_{run_tag}",
                "email": f"lucas.{run_tag}@arenacode.dev",
                "institution": "USP",
            },
        ]

        registered: dict[str, dict[str, Any]] = {}
        for item in participants_seed:
            created = assert_status(
                client.post(f"/competitions/{comp_best_id}/participants", json=item),
                201,
                f"POST participante {item['handle']}",
            )
            registered[item["handle"]] = created

        # Testa 409 por e-mail duplicado
        dup_email_payload = {
            "name": "Outro Nome",
            "handle": f"outro_handle_{run_tag}",
            "email": participants_seed[0]["email"],
        }
        assert_status(
            client.post(f"/competitions/{comp_best_id}/participants", json=dup_email_payload),
            409,
            "POST participante com email duplicado deve retornar 409",
        )

        # Testa 409 por handle duplicado
        dup_handle_payload = {
            "name": "Outro Nome",
            "handle": participants_seed[1]["handle"],
            "email": f"outro.{run_tag}@arenacode.dev",
        }
        assert_status(
            client.post(f"/competitions/{comp_best_id}/participants", json=dup_handle_payload),
            409,
            "POST participante com handle duplicado deve retornar 409",
        )

        plist = assert_status(
            client.get(f"/competitions/{comp_best_id}/participants"),
            200,
            "GET /competitions/{id}/participants",
        )
        assert plist["total"] == 4
        print("[OK] 4. Participantes cadastrados e unicidade (409) validada.")

        jeff_id = registered[f"jefferson_jr_{run_tag}"]["id"]
        arthur_id = registered[f"arthur_lacerda_{run_tag}"]["id"]
        marina_id = registered[f"marina_costa_{run_tag}"]["id"]
        lucas_id = registered[f"lucas_moura_{run_tag}"]["id"]

        # 5. Submissões em best_per_problem (incluindo múltiplas submissões no mesmo problema)
        submissions_best = [
            # Jefferson envia 3 vezes no PROB-A: 40 -> 100 -> 60 (melhor deve permanecer 100)
            (jeff_id, "PROB-A", "python3.12", "PARTIAL", 40.0, 95),
            (jeff_id, "PROB-A", "python3.12", "ACCEPTED", 100.0, 38),
            (jeff_id, "PROB-A", "cpp20", "PARTIAL", 60.0, 22),
            (jeff_id, "PROB-B", "python3.12", "ACCEPTED", 100.0, 44),
            # Arthur resolve PROB-A, PROB-B e PROB-C (total = 285.0)
            (arthur_id, "PROB-A", "python3.12", "WRONG_ANSWER", 0.0, 19),
            (arthur_id, "PROB-A", "python3.12", "ACCEPTED", 100.0, 31),
            (arthur_id, "PROB-B", "go1.23", "ACCEPTED", 100.0, 27),
            (arthur_id, "PROB-C", "rust", "PARTIAL", 85.0, 51),
            # Marina (total = 150.0)
            (marina_id, "PROB-A", "java21", "ACCEPTED", 100.0, 80),
            (marina_id, "PROB-B", "java21", "PARTIAL", 50.0, 110),
            # Lucas (total = 70.0)
            (lucas_id, "PROB-A", "python3.12", "TIME_LIMIT_EXCEEDED", 20.0, 2000),
            (lucas_id, "PROB-C", "python3.12", "PARTIAL", 50.0, 120),
        ]

        for pid, prob, lang, verdict, sc, exec_ms in submissions_best:
            assert_status(
                client.post(
                    f"/competitions/{comp_best_id}/submissions",
                    json={
                        "participant_id": pid,
                        "problem_id": prob,
                        "language": lang,
                        "status": verdict,
                        "score": sc,
                        "execution_time_ms": exec_ms,
                    },
                ),
                201,
                f"POST submission {prob} ({verdict})",
            )

        # Valida pontuação consolidada de Jefferson (PROB-A=100, PROB-B=100 -> total=200, 4 submissões)
        jeff_score = assert_status(
            client.get(f"/competitions/{comp_best_id}/participants/{jeff_id}/score"),
            200,
            "GET participant score (Jefferson)",
        )
        assert jeff_score["total_score"] == 200.0, f"Esperado 200.0, obtido {jeff_score}"
        assert jeff_score["submissions_count"] == 4
        assert jeff_score["best_problem_scores"]["PROB-A"] == 100.0
        assert jeff_score["best_problem_scores"]["PROB-B"] == 100.0
        assert jeff_score["rank"] == 2, f"Esperado rank 2, obtido {jeff_score['rank']}"

        # Valida pontuação consolidada de Arthur (total=285.0 -> rank 1)
        arthur_score = assert_status(
            client.get(f"/competitions/{comp_best_id}/participants/{arthur_id}/score"),
            200,
            "GET participant score (Arthur)",
        )
        assert arthur_score["total_score"] == 285.0
        assert arthur_score["rank"] == 1
        print("[OK] 5. Submissões em modo best_per_problem e consolidação de notas validadas.")

        # 6. Valida modo cumulative em competição separada
        cum_part = assert_status(
            client.post(
                f"/competitions/{comp_cum_id}/participants",
                json={
                    "name": "Participante Cumulative",
                    "handle": f"cum_tester_{run_tag}",
                    "email": f"cum.{run_tag}@arenacode.dev",
                },
            ),
            201,
            "POST participante em competição cumulative",
        )
        cum_pid = cum_part["id"]
        assert_status(
            client.post(
                f"/competitions/{comp_cum_id}/submissions",
                json={
                    "participant_id": cum_pid,
                    "problem_id": "PROB-A",
                    "language": "python3.12",
                    "status": "PARTIAL",
                    "score": 40.0,
                    "execution_time_ms": 50,
                },
            ),
            201,
            "POST cumulative sub 1",
        )
        assert_status(
            client.post(
                f"/competitions/{comp_cum_id}/submissions",
                json={
                    "participant_id": cum_pid,
                    "problem_id": "PROB-A",
                    "language": "python3.12",
                    "status": "ACCEPTED",
                    "score": 100.0,
                    "execution_time_ms": 30,
                },
            ),
            201,
            "POST cumulative sub 2",
        )
        cum_score = assert_status(
            client.get(f"/competitions/{comp_cum_id}/participants/{cum_pid}/score"),
            200,
            "GET cumulative participant score",
        )
        assert cum_score["total_score"] == 140.0, f"Esperado 140.0, obtido {cum_score}"
        assert cum_score["best_problem_scores"]["PROB-A"] == 100.0
        print("[OK] 6. Modo cumulative validado (40 + 100 = 140.0).")

        # 7. Histórico de submissões (filtro por problem_id + paginação)
        hist_all = assert_status(
            client.get(
                f"/competitions/{comp_best_id}/participants/{jeff_id}/submissions",
                params={"limit": 2, "skip": 0},
            ),
            200,
            "GET histórico paginado do participante",
        )
        assert hist_all["total"] == 4
        assert len(hist_all["items"]) == 2

        hist_prob_a = assert_status(
            client.get(
                f"/competitions/{comp_best_id}/participants/{jeff_id}/submissions",
                params={"problem_id": "PROB-A", "limit": 10, "skip": 0},
            ),
            200,
            "GET histórico filtrado por problem_id=PROB-A",
        )
        assert hist_prob_a["total"] == 3
        assert all(item["problem_id"] == "PROB-A" for item in hist_prob_a["items"])
        print("[OK] 7. Histórico imutável de submissões (filtro e paginação) validado.")

        # 8. Submissões recentes (competição e global)
        recent_comp = assert_status(
            client.get(f"/competitions/{comp_best_id}/submissions/recent", params={"limit": 5}),
            200,
            "GET submissões recentes da competição",
        )
        assert recent_comp["count"] == 5
        assert recent_comp["source"] == "redis"

        recent_global = assert_status(
            client.get("/submissions/recent", params={"limit": 5}),
            200,
            "GET submissões recentes globais",
        )
        assert recent_global["count"] == 5
        assert recent_global["source"] == "redis"
        print("[OK] 8. Endpoints de submissões recentes (Redis) validados.")

        # 9. Ranking paginado e Top N
        ranking_page1 = assert_status(
            client.get(
                f"/competitions/{comp_best_id}/ranking",
                params={"limit": 2, "offset": 0},
            ),
            200,
            "GET /ranking página 1",
        )
        assert ranking_page1["total_participants"] == 4
        assert len(ranking_page1["items"]) == 2
        assert ranking_page1["items"][0]["rank"] == 1
        assert ranking_page1["items"][0]["total_score"] == 285.0
        assert ranking_page1["items"][1]["rank"] == 2
        assert ranking_page1["items"][1]["total_score"] == 200.0

        ranking_page2 = assert_status(
            client.get(
                f"/competitions/{comp_best_id}/ranking",
                params={"limit": 2, "offset": 2},
            ),
            200,
            "GET /ranking página 2",
        )
        assert len(ranking_page2["items"]) == 2
        assert ranking_page2["items"][0]["rank"] == 3
        assert ranking_page2["items"][0]["total_score"] == 150.0
        assert ranking_page2["items"][1]["rank"] == 4
        assert ranking_page2["items"][1]["total_score"] == 70.0

        top_ranking = assert_status(
            client.get(f"/competitions/{comp_best_id}/ranking/top", params={"limit": 3}),
            200,
            "GET /ranking/top?limit=3",
        )
        assert len(top_ranking["items"]) == 3
        print("[OK] 9. Ranking paginado e /ranking/top validados.")

        # 10. Rebuild manual do ranking no Redis
        rebuild_res = assert_status(
            client.post(f"/competitions/{comp_best_id}/ranking/rebuild"),
            200,
            "POST /ranking/rebuild",
        )
        assert rebuild_res["rebuilt_participants"] == 4
        assert rebuild_res["rebuilt_recent_submissions"] == 12

        ranking_after_rebuild = assert_status(
            client.get(f"/competitions/{comp_best_id}/ranking", params={"limit": 10, "offset": 0}),
            200,
            "GET /ranking após rebuild",
        )
        assert [item["total_score"] for item in ranking_after_rebuild["items"]] == [
            285.0,
            200.0,
            150.0,
            70.0,
        ]
        print("[OK] 10. Rebuild manual do ranking validado com consistência exata.")
        print(
            "\n=== TODOS OS TESTES PONTA A PONTA PASSARAM! ===\n"
            f"Competição Principal (best_per_problem): {comp_best_id}\n"
            f"Competição Secundária (cumulative):      {comp_cum_id}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Popula e valida todos os endpoints da API ArenaCode."
    )
    parser.add_argument(
        "--base-url",
        default=os.getenv("API_BASE_URL", "http://localhost:8000"),
        help="URL base da API (padrão: http://localhost:8000)",
    )
    args = parser.parse_args()

    try:
        run_validation(args.base_url)
    except Exception as exc:
        print(f"\n[ERRO] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
