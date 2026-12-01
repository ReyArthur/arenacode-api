# ArenaCode — Plataforma de Competições de Programação

**Case 03 — Duplas Fechadas**  
API REST de alta performance para gerenciamento de competições de programação com **persistência poliglota** (**MongoDB 7** + **Redis 7**), oferecendo leitura de ranking em tempo real e trilha completa de auditoria para centenas ou milhares de submissões.

---

## 1. Integrantes (Dupla 04)

- **Jefferson Carneiro Lopes Lemos Júnior**
- **Arthur da Rosa Lacerda**

---

## 2. Visão Geral e Diagrama da Arquitetura

A solução adota o padrão de **Persistência Poliglota**, separando a **Fonte de Verdade / Auditoria** (MongoDB 7) da **Camada de Tempo Real / Cache Derivado** (Redis 7):

```text
                        +---------------------------------------+
                        |       Clientes / Juiz Automático      |
                        |     (HTTP REST + Swagger /docs)       |
                        +-------------------+-------------------+
                                            |
                                            v
                        +---------------------------------------+
                        |        FastAPI + Uvicorn (API)        |
                        |         Python 3.12 (AsyncIO)         |
                        +---------+-------------------+---------+
                                  |                   |
          Escrita durável,        |                   | Leitura O(log N) de ranking,
          auditoria append-only   |                   | metadados e feed recente
          e reidratação (miss)    |                   | (ZSET / Hash / List)
                                  v                   v
                 +--------------------+           +--------------------+
                 |     MongoDB 7      |           |      Redis 7       |
                 |  (Fonte de Verdade)|           | (Tempo Real/Cache) |
                 +--------------------+           +--------------------+
                 | - competitions     |           | - ZSET ranking:*   |
                 | - participants     |  Rebuild  | - HASH part:meta:* |
                 | - submissions      +---------->| - LIST recent:*    |
                 | - scores           | Auto/POST |   (AOF persistente)  |
                 +--------------------+           +--------------------+
```

### Fluxo Principal de Dados
1. **Escrita (`POST /competitions/{id}/submissions`)**:
   - Persiste o registro imutável na collection `submissions` do MongoDB.
   - Atualiza atomicamente a pontuação consolidada na collection `scores` (`$max` no modo `best_per_problem` ou `$inc` no modo `cumulative`).
   - Atualiza em pipeline no Redis: `ZADD` no ranking, `HSET` nos metadados do participante e `LPUSH` + `LTRIM` nas listas de submissões recentes (da competição e global).
2. **Leitura de Ranking (`GET .../ranking`, `GET .../ranking/top`)**:
   - Lê diretamente do Redis (`ZREVRANGE` + `HGETALL`) em tempo `O(log N + K)`, sem consultar o MongoDB no caminho quente.
   - Em caso de *cache miss* (Redis vazio ou reiniciado), a API reidrata automaticamente o ranking a partir de `scores` e `participants` no MongoDB.

---

## 3. Stack Obrigatória

- **Python 3.12** + **FastAPI** + **Uvicorn**
- **MongoDB 7** (`motor` / `pymongo` assíncronos)
- **Redis 7** (`redis.asyncio`, persistência AOF habilitada via `--appendonly yes`)
- **Pydantic v2** + **pydantic-settings** + **email-validator**
- **Docker** + **Docker Compose**

---

## 4. Passo a Passo de Execução e Validação (Docker Compose)

> Não é necessário configurar Python, MongoDB ou Redis localmente na máquina — todo o ambiente sobe containerizado.

### 4.1. Subir os serviços
Na raiz do projeto:

```bash
docker compose up --build -d
```

Verifique se os 3 containers (`arenacode-mongodb`, `arenacode-redis`, `arenacode-api`) estão `healthy` / `running`:

```bash
docker compose ps
```

A documentação interativa Swagger ficará disponível em:
- **Swagger UI**: `http://localhost:8000/docs`
- **OpenAPI JSON**: `http://localhost:8000/openapi.json`

### 4.2. Verificar saúde da API
```bash
curl -s http://localhost:8000/health
```

Resposta esperada (`HTTP 200`):
```json
{
  "status": "ok",
  "mongodb": "ok",
  "redis": "ok",
  "timestamp": "2026-01-01T12:00:00Z"
}
```

### 4.3. Executar o script de carga e validação ponta a ponta
```bash
docker compose exec api python scripts/seed_and_validate.py
```

O script cria duas competições (`best_per_problem` e `cumulative`), cadastra participantes (testando unicidade `409`), envia múltiplas submissões do mesmo participante no mesmo problema, valida histórico, submissões recentes, pontuação individual, paginação do ranking, top N e rebuild manual. Ao final, exibe os IDs das competições criadas.

### 4.4. Inspecionar o Redis
Liste as chaves criadas e consulte o ranking ordenado (substitua `<COMPETITION_ID>` pelo ID impresso pelo script):

```bash
docker compose exec redis redis-cli KEYS "*"
docker compose exec redis redis-cli ZREVRANGE "ranking:<COMPETITION_ID>" 0 -1 WITHSCORES
```

### 4.5. Inspecionar o MongoDB (Collections e Índices)
```bash
docker compose exec mongodb mongosh arenacode --quiet --eval "
  print('Collections:', db.getCollectionNames());
  ['competitions', 'participants', 'submissions', 'scores'].forEach(c => {
    print('\n=== Índices de ' + c + ' ===');
    printjson(db.getCollection(c).getIndexes());
  });
"
```

### 4.6. Testar Resiliência (Cache Miss / Limpeza do Redis)
Limpe todo o Redis e consulte imediatamente o ranking para comprovar a reidratação automática via MongoDB:

```bash
docker compose exec redis redis-cli FLUSHDB
curl -s "http://localhost:8000/competitions/<COMPETITION_ID>/ranking"
```

Observe no JSON retornado os campos `"rehydrated": true` e `"source": "rehydrated_from_mongodb"`. Em uma segunda chamada imediata, `"rehydrated"` volta a `false` e `"source"` passa a `"redis"`.

---

## 5. Modelagem do MongoDB (Fonte de Verdade e Auditoria)

Todos os índices são criados automaticamente na inicialização da aplicação (`lifespan` em `app/main.py` -> `DatabaseManager.ensure_indexes()`).

### 5.1. Collection `competitions`
Armazena os metadados e a regra de pontuação (`best_per_problem` ou `cumulative`) da competição.

```json
{
  "_id": { "$oid": "674f1c2a9b1e4c0012a10001" },
  "name": "Maratona ArenaCode 2026",
  "description": "Competição oficial com ranking em tempo real.",
  "scoring_mode": "best_per_problem",
  "status": "active",
  "starts_at": null,
  "ends_at": null,
  "created_at": "2026-01-01T12:00:00Z"
}
```

**Índices:**
- `{ "created_at": -1 }` (`idx_competitions_created_at_desc`)

### 5.2. Collection `participants`
Armazena os participantes inscritos vinculados a uma `competition_id`.

```json
{
  "_id": { "$oid": "674f1c2a9b1e4c0012a10010" },
  "competition_id": "674f1c2a9b1e4c0012a10001",
  "name": "Arthur da Rosa Lacerda",
  "handle": "arthur_lacerda",
  "email": "arthur.lacerda@arenacode.dev",
  "institution": "Dupla 04",
  "registered_at": "2026-01-01T12:01:00Z"
}
```

**Índices:**
- `{ "competition_id": 1, "email": 1 }` — **único** (`uq_participants_competition_email`)
- `{ "competition_id": 1, "handle": 1 }` — **único** (`uq_participants_competition_handle`)

### 5.3. Collection `submissions`
Collection separada, **append-only e imutável**, contendo todas as tentativas de código para auditoria e histórico completo.

```json
{
  "_id": { "$oid": "674f1c2a9b1e4c0012a10099" },
  "competition_id": "674f1c2a9b1e4c0012a10001",
  "participant_id": "674f1c2a9b1e4c0012a10010",
  "participant_handle": "arthur_lacerda",
  "problem_id": "PROB-A",
  "language": "python3.12",
  "status": "ACCEPTED",
  "score": 100.0,
  "execution_time_ms": 31,
  "code_hash": "sha256:9f86d081884c7d659a2feaa0c55ad015",
  "submitted_at": "2026-01-01T12:05:12Z"
}
```

**Índices:**
- `{ "competition_id": 1, "participant_id": 1, "submitted_at": -1 }` (`idx_submissions_comp_part_time`)
- `{ "competition_id": 1, "submitted_at": -1 }` (`idx_submissions_comp_time`)
- `{ "submitted_at": -1 }` (`idx_submissions_time`)
- `{ "competition_id": 1, "problem_id": 1 }` (`idx_submissions_comp_problem`)

### 5.4. Collection `scores`
Armazena a pontuação consolidada por participante em cada competição, permitindo atualização atômica (`$max` em `best_per_problem` ou `$inc` em `cumulative`) e reconstrução rápida do ranking.

```json
{
  "_id": { "$oid": "674f1c2a9b1e4c0012a10050" },
  "competition_id": "674f1c2a9b1e4c0012a10001",
  "participant_id": "674f1c2a9b1e4c0012a10010",
  "participant_name": "Arthur da Rosa Lacerda",
  "participant_handle": "arthur_lacerda",
  "total_score": 285.0,
  "best_problem_scores": {
    "PROB-A": 100.0,
    "PROB-B": 100.0,
    "PROB-C": 85.0
  },
  "submissions_count": 4,
  "last_submission_at": "2026-01-01T12:09:44Z"
}
```

**Índices:**
- `{ "competition_id": 1, "participant_id": 1 }` — **único** (`uq_scores_competition_participant`)
- `{ "competition_id": 1, "total_score": -1 }` (`idx_scores_competition_total_score_desc`)

---

## 6. Estruturas de Dados no Redis (Camada de Tempo Real)

| Padrão de Chave | Tipo | Comandos Principais | Finalidade |
| --- | --- | --- | --- |
| `ranking:{competition_id}` | **Sorted Set (`ZSET`)** | `ZADD`, `ZREVRANGE`, `ZSCORE`, `ZREVRANK`, `ZCARD` | Mantém `participant_id` ordenado pela pontuação total (`total_score`) em tempo real. |
| `participant:meta:{competition_id}:{participant_id}` | **Hash** | `HSET`, `HGETALL` | Cache de `name`, `handle` e `submissions_count` para montar o ranking sem consultar o MongoDB. |
| `recent_submissions:{competition_id}` | **List** (máx. 100) | `LPUSH`, `LTRIM`, `LRANGE`, `RPUSH` | Últimas submissões da competição em JSON serializado (mais recente no índice `0`). |
| `recent_submissions:global` | **List** (máx. 100) | `LPUSH`, `LTRIM`, `LRANGE`, `RPUSH` | Últimas submissões globais da plataforma em JSON serializado. |

---

## 7. Justificativa Técnica das Decisões de Modelagem

1. **Referenciamento (`submissions` separada) vs. Embedding (array dentro de `participants` ou `competitions`)**:
   - No MongoDB, cada documento possui o limite rígido de **16 MB (BSON)**. Em competições com centenas de participantes e milhares de submissões, embutir submissões em arrays causaria crescimento ilimitado de documentos, fragmentação, realocação constante em disco e eventual falha de escrita ao atingir 16 MB.
   - Adotando uma collection `submissions` **append-only e imutável** com referências (`competition_id`, `participant_id`), cada submissão é um documento pequeno e independente, indexado para paginação rápida e auditoria completa sem risco de estourar o limite do BSON.

2. **Collection `scores` separada para durabilidade e reidratação**:
   - Recalcular o placar varrendo milhares de documentos em `submissions` a cada leitura ou *rebuild* seria custoso (`O(M)` no total de submissões).
   - A collection `scores` materializa o estado consolidado de cada participante por competição (`total_score`, `best_problem_scores`, `submissions_count`) com atualizações atômicas via `find_one_and_update`:
     - No modo `best_per_problem`, um pipeline atômico calcula `$max` por `problem_id` em `best_problem_scores` e recalcula `total_score` somando os valores do mapa.
     - No modo `cumulative`, `$inc` soma diretamente em `total_score` enquanto `$max` registra o melhor resultado por problema.
   - Se o Redis perder dados ou sofrer `FLUSHDB`, a reidratação lê apenas `scores` + `participants` (`O(P)` no número de participantes), reconstruindo o ranking em milissegundos.

3. **Redis `ZSET` + `Hash` para o ranking em tempo real**:
   - Um `Sorted Set` (`ranking:{competition_id}`) mantém a ordenação contínua a cada submissão em `O(log N)` via `ZADD`, permitindo consultar páginas (`ZREVRANGE`), top N e posição individual (`ZREVRANK`) em sub-milissegundos.
   - Armazenar apenas `participant_id` no `ZSET` exigiria ir ao MongoDB para buscar nome e handle em toda leitura de ranking. O uso complementar do **Hash** `participant:meta:{competition_id}:{participant_id}` via pipeline `HGETALL` elimina qualquer consulta ao MongoDB durante o caminho quente de leitura do placar.

4. **Redis `LIST` limitada (`LPUSH` + `LTRIM`) para submissões recentes**:
   - A combinação `LPUSH` + `LTRIM 0 99` mantém a lista estritamente limitada às 100 entradas mais recentes em `O(1)` amortizado, evitando crescimento infinito de memória e entregando o feed recente via `LRANGE` sem queries de ordenação no banco primário.
   - Na reidratação a partir do MongoDB (que retorna ordenado por `submitted_at DESC`), a API utiliza `RPUSH` após limpar a chave para preservar a ordem cronológica decrescente (mais recente primeiro).

5. **Resiliência e Persistência do Redis**:
   - O container Redis sobe com `--appendonly yes` (AOF) para durabilidade entre reinicializações.
   - Ainda assim, caso ocorra limpeza manual (`FLUSHDB`) ou *cache miss*, os endpoints de ranking, score individual e submissões recentes detectam a ausência, reidratam automaticamente o Redis a partir do MongoDB e sinalizam `"rehydrated": true` / `"source": "rehydrated_from_mongodb"` — além de possuírem *fallback* direto para o MongoDB caso o Redis esteja temporariamente indisponível.

---

## 8. Tabela Completa de Endpoints e Exemplos com `curl`

| Método | Rota | Descrição | Status de Sucesso |
| --- | --- | --- | --- |
| `GET` | `/` | Metadados básicos da API | `200 OK` |
| `GET` | `/health` | Verifica conexão ativa com MongoDB e Redis (`503` se degradado) | `200 OK` |
| `POST` | `/competitions` | Cadastra nova competição (`best_per_problem` ou `cumulative`) | `201 Created` |
| `GET` | `/competitions` | Lista competições com paginação (`limit`, `skip`) | `200 OK` |
| `GET` | `/competitions/{competition_id}` | Consulta detalhes de uma competição | `200 OK` |
| `POST` | `/competitions/{competition_id}/participants` | Inscreve participante (unicidade de `handle` e `email`) | `201 Created` |
| `GET` | `/competitions/{competition_id}/participants` | Lista participantes da competição (`limit`, `skip`) | `200 OK` |
| `POST` | `/competitions/{competition_id}/submissions` | Registra submissão imutável, atualiza `scores` e sincroniza Redis | `201 Created` |
| `GET` | `/competitions/{competition_id}/participants/{participant_id}/submissions` | Histórico de submissões do participante (`problem_id`, `limit`, `skip`) | `200 OK` |
| `GET` | `/competitions/{competition_id}/submissions/recent` | Submissões recentes da competição (Redis + fallback MongoDB) | `200 OK` |
| `GET` | `/submissions/recent` | Submissões recentes globais (Redis + fallback MongoDB) | `200 OK` |
| `GET` | `/competitions/{competition_id}/participants/{participant_id}/score` | Pontuação total, posição no ranking, total de submissões e melhores notas | `200 OK` |
| `GET` | `/competitions/{competition_id}/ranking` | Ranking paginado da competição (`limit`, `offset`) | `200 OK` |
| `GET` | `/competitions/{competition_id}/ranking/top` | Primeiros colocados da competição (`?limit=10`) | `200 OK` |
| `POST` | `/competitions/{competition_id}/ranking/rebuild` | Reconstrói ranking e recentes no Redis a partir do MongoDB | `200 OK` |

### Exemplos Práticos com `curl`

#### 1. Criar uma competição
```bash
curl -X POST http://localhost:8000/competitions \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Copa ArenaCode 2026",
    "description": "Competição oficial da Dupla 04",
    "scoring_mode": "best_per_problem",
    "status": "active"
  }'
```

#### 2. Cadastrar participante na competição
```bash
curl -X POST http://localhost:8000/competitions/<COMPETITION_ID>/participants \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Arthur da Rosa Lacerda",
    "handle": "arthur_lacerda",
    "email": "arthur@arenacode.dev",
    "institution": "Dupla 04"
  }'
```

#### 3. Enviar submissão
```bash
curl -X POST http://localhost:8000/competitions/<COMPETITION_ID>/submissions \
  -H "Content-Type: application/json" \
  -d '{
    "participant_id": "<PARTICIPANT_ID>",
    "problem_id": "PROB-A",
    "language": "python3.12",
    "status": "ACCEPTED",
    "score": 100.0,
    "execution_time_ms": 35
  }'
```

#### 4. Consultar ranking, top 10 e pontuação do participante
```bash
curl -s "http://localhost:8000/competitions/<COMPETITION_ID>/ranking?limit=20&offset=0"
curl -s "http://localhost:8000/competitions/<COMPETITION_ID>/ranking/top?limit=10"
curl -s "http://localhost:8000/competitions/<COMPETITION_ID>/participants/<PARTICIPANT_ID>/score"
```

#### 5. Consultar histórico e submissões recentes
```bash
curl -s "http://localhost:8000/competitions/<COMPETITION_ID>/participants/<PARTICIPANT_ID>/submissions?problem_id=PROB-A&limit=10&skip=0"
curl -s "http://localhost:8000/competitions/<COMPETITION_ID>/submissions/recent?limit=10"
curl -s "http://localhost:8000/submissions/recent?limit=10"
```

#### 6. Reconstruir manualmente o ranking no Redis via MongoDB
```bash
curl -X POST "http://localhost:8000/competitions/<COMPETITION_ID>/ranking/rebuild"
```
