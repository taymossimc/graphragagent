### Implementation Plan — Multi-Tenant RAG SaaS (from `spec-multitenant-rag-saas.md`)

This document is the step-by-step plan to implement the system specified in `referencedocs/spec-multitenant-rag-saas.md`. It is structured by phases and workstreams with concrete tasks, sequencing, acceptance criteria, and runbooks.


## Guiding Principles

- Ship in thin vertical slices that deliver end-to-end value.
- Enforce tenant and bot isolation at every layer (filters and schemas) from day one.
- Prefer simplicity first; add optimizations after correctness and observability are in place.
- Keep services stateless; centralize state in Postgres/Neo4j/MinIO.


## Milestones (Target Sequence)

- M0: Local environment bootstrapped (Compose), health checks pass, skeleton services online.
- M1: Minimal RAG: create tenant → create bot → ingest file/URL → chat with citations via Neo4j vectors.
- M2: AuthN/AuthZ + quotas + Stripe subscription gating; per-bot configs; metrics/dashboards.
- M3: Additional connectors (S3/GDrive), admin UI basics, re-embedding jobs, deletion lifecycle, backups.
- M4: Performance hardening, cost controls, streaming, A/B prompts, K8s blueprint readiness.


## Workstreams and Tasks

### 1) Control Plane (Postgres, Stripe, Quotas)

- Schema setup (DDL)
  - Create tables: `tenants`, `rag_bots`, `bot_configs`, `api_keys`, `plans`, `subscriptions`, `connectors`, `ingestion_tasks`, `usage`, `quotas`.
  - Migrations tooling (Alembic or equivalent) in `services/api`.
  - Acceptance: DB migrates cleanly; `SELECT` sanity queries pass.
- API Endpoints (FastAPI in `services/api`)
  - POST `/tenants` create, GET `/tenants/{id}` read.
  - POST `/tenants/{tenant_id}/bots` create, GET list/read, PATCH config.
  - POST `/tenants/{tenant_id}/api-keys` issue, revoke.
  - Acceptance: 2xx for valid ops; 4xx for invalid; OpenAPI docs render.
- Stripe integration (`services/billing-webhooks` and `api`)
  - Plans seeded with `price_id`.
  - Webhook handling: `checkout.session.completed`, `customer.subscription.updated|deleted`, `invoice.payment_*`.
  - Enforce plan limits in `api` (max_bots, max_storage_bytes, rps, tokens).
  - Acceptance: Test webhook payloads update DB and gate actions.

### 2) Data Plane (Neo4j Graph + Vectors, Orchestrator)

- Neo4j setup
  - Constraints: unique tenant/bot, indexes for doc/chunk lookup.
  - Vector index for `Chunk.embedding` (1536 dims, cosine).
  - Acceptance: Cypher `CREATE`/`MATCH`/vector query works with sample data.
- Orchestrator (`services/orchestrator`)
  - Neo4j driver init, health probe.
  - Retrieval: vector query with mandatory `tenant_id` + `bot_id` filters.
  - Prompt assembly: top-k chunks, citations.
  - LLM call: placeholder (return demo) → then integrate OpenAI for completion.
  - Acceptance: endpoint returns deterministic demo response; then real LLM response when key provided.
- API ↔ Orchestrator wiring
  - `POST /tenants/{tenant_id}/bots/{bot_id}/chat` forwards to orchestrator; stream later.
  - Acceptance: full request-response path returns answer + citations.

### 3) Ingestion (Worker + Scheduler + Connectors)

- Connectors (MVP)
  - `file_upload`: accept PDF/HTML/TXT; parse via Unstructured-like approach (stub if needed).
  - `website`: crawl seed URLs with depth/rate-limits; extract text.
  - Acceptance: can register connector; trigger ingest; see chunks in Neo4j and objects in MinIO.
- Chunking and Embeddings
  - Implement configurable chunking; compute OpenAI `text-embedding-3-small` in batches.
  - Cache by content hash; idempotent upserts.
  - Acceptance: repeated ingest of same doc is a no-op; embeddings persisted and queryable.
- Deletion lifecycle
  - Soft-delete and hard-delete flow; prune nodes and MinIO objects.
  - Acceptance: deleted content is not retrievable; storage usage decrements.

### 4) Auth, RBAC, and API Keys

- JWT validation (public key env), roles: `admin`, `editor`, `viewer`.
- API keys scoped to `bot_id` for server-to-server chat.
- Enforce tenant/bot ownership on every endpoint.
- Acceptance: unauthorized requests rejected; authorized flows pass.

### 5) Observability and SRE

- OpenTelemetry integration in `api`, `orchestrator`, `ingestion-worker` (trace attrs: tenant_id, bot_id, request_id).
- Prometheus metrics: API latencies, queue depths, retrieval/LLM timings, token usage.
- Grafana dashboards per tenant; basic alerts (error rate, queue backlog, vector latency).
- Acceptance: /metrics emits series; dashboards show live values.

### 6) Admin UI (Back Office)

- Minimal UI (stack choice tbd) to manage tenants, bots, connectors, usage.
- Stripe portal links; plan upgrades/downgrades.
- Acceptance: CRUD works; data reflects server state.

### 7) Backups/DR and Cost Controls

- Postgres backups (WAL), Neo4j backups, MinIO versioning.
- Quotas: enforce `max_storage_bytes`, `max_bots`, `max_rps`, `max_tokens_month`.
- Acceptance: restore test documented; limits trigger 4xx with clear messages.


## Detailed Sequencing (Step-by-Step)

1. Stabilize scaffold
   - Ensure `compose up` starts Neo4j, Postgres, Redis, MinIO, and services; add readiness checks.
   - DoD: `/healthz` OK for all services; logs clean.
2. Postgres migrations and seed
   - Add Alembic (or SQL scripts) to `services/api`; create all control-plane tables; seed `plans`.
   - DoD: migrations up/down; plans available.
3. Tenant and bot CRUD
   - Implement DB persistence in `api`; return real IDs; validation.
   - DoD: create/list bots; store configs.
4. Stripe webhooks and enforcement
   - Implement webhook handlers; update `subscriptions`; gating in `api` (e.g., on create bot, on ingest, on chat).
   - DoD: unit tests with Stripe sample events; manual end-to-end via test endpoint.
5. Neo4j schema + vector index
   - Apply constraints and index; test vector query with dummy vectors.
   - DoD: sample query returns top-k nodes filtered by tenant/bot.
6. Ingestion: file upload path
   - Minimal endpoint to accept text (MVP), compute embeddings, upsert nodes/edges, store artifact to MinIO.
   - DoD: ingestion task creates chunks and vectors; visible via Cypher.
7. Orchestrator retrieval + API wiring
   - Implement orchestrator retrieval; `api` forwards chat; return demo answer + citations from retrieved chunks.
   - DoD: chat returns citations from ingested content.
8. OpenAI embedding + completion integration
   - Configure batching for embeddings; add completion call with prompt assembly; handle errors/timeouts.
   - DoD: real answers appear; environment-injected keys only.
9. Quotas and rate-limits
   - Add Redis leaky-bucket; tokens/month counters; storage limits check on ingest.
   - DoD: limits enforced; proper 429/403 responses.
10. Observability
   - Add tracing; export metrics; create basic Grafana dashboards; alert rules.
   - DoD: metrics visible; traces contain tenant/bot IDs.
11. Website connector
   - Add crawler; HTML → text; respect robots and rate limits; incremental by checksum.
   - DoD: site content ingested; dedupe works.
12. Deletion lifecycle
   - Implement soft/hard delete; backfill storage usage reconciliation.
   - DoD: deletes reflected across stores; queries exclude deleted.
13. Backups & DR runbook
   - Scripts for Postgres/Neo4j backups to MinIO; test restore.
   - DoD: documented, tested restore.
14. Streaming and A/B prompts (optional for MVP)
   - SSE endpoint and split testing of prompt templates.
   - DoD: streaming chunks delivered; basic A/B assignment recorded.


## Test Plan

- Unit: API payload validation, DB repos, webhook handlers, chunker.
- Integration: ingest + retrieve + chat; Stripe event flows; rate limit behavior.
- Isolation: honeytokens per bot; cross-bot/tenant queries must not match.
- Load: concurrent chat and ingestion; measure p50/p95.
- Staging: seeded tenant/bot; regression checklist before deploy.


## Runbooks & Commands

- Build: `docker compose -f deploy/compose/docker-compose.yml build`
- Up: `docker compose -f deploy/compose/docker-compose.yml up -d`
- Logs: `docker compose -f deploy/compose/docker-compose.yml logs -f api`
- Neo4j shell: `cypher-shell -u neo4j -p $NEO4J_PASSWORD -a bolt://localhost:7687`
- Postgres shell: `psql postgresql://rag:rag@localhost:5433/rag`


## Risks & Mitigations

- Provider limits/costs → quotas, caching, batching, backoff.
- Data leakage → mandatory filters, tests, code review gates.
- Schema drift → migrations discipline and versioning.
- Latency spikes → streaming, parallel retrieval, caching.


## Definition of Done (Project)

- End-to-end demo: create tenant → create bot → upload doc → ask question → get grounded answer with citations.
- Auth, quotas, and basic billing enforcement active.
- Observability covers key paths; backups documented and tested.
- Compose local runs with one command; K8s blueprint drafted.
