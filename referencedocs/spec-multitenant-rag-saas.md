### Multi-Tenant RAG SaaS — System Specification (Containerized Microservices)

This specification translates the research in `referencedocs/researchongraphrag.md` into an actionable design for a production-ready, multi-tenant Retrieval-Augmented Generation (RAG) SaaS platform. The system emphasizes tenant isolation, security, cost efficiency, and operability. It is delivered as containerized microservices orchestrated via Docker Compose for local/dev; production deployment can target Kubernetes with minimal changes.


## 1. Goals and Non-Goals

- **Goals**:
  - **Multi-tenant RAG**: Serve many tenants with strict data isolation and configurable retrieval pipelines.
  - **Fast onboarding**: Self-serve tenant provisioning and ingestion from common sources (web, PDFs, files).
  - **Low-latency chat**: p50 < 2.0s, p95 < 5.0s for typical queries with cached embeddings and warmed services.
  - **Security-first**: AuthN/AuthZ, encryption in transit/at rest, audit logs, least-privileged access.
  - **Observability**: Traces/metrics/logs per tenant; rate limiting and quota enforcement.
  - **Cost controls**: Per-tenant quotas, usage metering, and backpressure controls to avoid noisy neighbors.
- **Non-Goals**:
  - Custom fine-tuned LLMs per tenant (RAG is primary; optional later).
  - Full Graph-RAG in v1 (graph integration is optional and deferred).


## 2. Tenancy Model

- **Model**: Organization-level tenancy. Each tenant has an internal ID (`tenant_id`) and can own multiple RAG bots (`bot_id`).
- **Isolation pattern**: **Bridge** — shared infrastructure with per-tenant and per-bot logical isolation in the vector/graph store and object storage namespaces. Optional upgrade to silo (dedicated resources) for VIP tenants.
- **Data boundaries**:
  - All embeddings/chunks/graph nodes carry `tenant_id` and `bot_id` metadata. Queries enforce both filters server-side.
  - Object storage paths: `tenants/{tenant_id}/bots/{bot_id}/...`.
  - Application-layer mandatory filters ensure no cross-tenant or cross-bot leakage.


## 3. High-Level Architecture

- **API Gateway & Auth**: HTTP ingress, JWT validation, request routing, rate limiting.
- **Control Plane**: Tenant lifecycle management, configuration, quotas, API keys.
- **Data Plane**: Ingestion, embedding, storage (object + vector), retrieval, LLM orchestration, chat API.
- **Observability Plane**: Metrics, logs, traces, audit events; per-tenant views.


## 4. Microservices (Dockerized)

- **gateway** (Traefik or Nginx): TLS termination, routing, rate limits.
- **auth** (optional Keycloak; else JWT via api): OIDC provider for user login and service-to-service tokens.
- **api** (FastAPI/Python): Public REST API for chat, ingestion triggers, tenant/bot config. Enforces AuthZ.
- **orchestrator** (Python worker or part of api): Executes RAG flow (retrieve → construct prompt → LLM call → return).
- **ingestion-worker** (Celery/RQ worker): Crawls/loads sources (web, PDFs), chunks, metadata tagging, embedding requests.
- **scheduler** (Celery beat/cron): Periodic jobs (refreshes, re-embeddings, retention).
- **embedding-service** (optional local model; else external API): HTTP service to batch-generate embeddings.
- **graph+vector-db**: Neo4j 5.x (native vector index) for MVP; stores graph and embedding vectors together. Optional future: Weaviate/pgvector.
- **object-store**: MinIO (S3-compatible) for raw artifacts and chunked text.
- **cache/broker**: Redis for queues, caching, rate limiting tokens.
- **admin-ui**: Web admin for accounts, subscriptions, bots, flows, and tuning.
- **billing-webhooks**: Stripe webhook receiver to sync subscription state and enforce plan limits.
- **metrics**: Prometheus.
- **dashboards**: Grafana.
- **logs**: Loki (optional) or ship stdout to a central collector.


## 5. Data Flow (RAG)

- Ingestion:
  1. Source registered via `api` with `tenant_id` and connector config.
  2. `scheduler` enqueues ingestion job for `ingestion-worker`.
  3. Worker fetches source → extracts text → chunks → attaches metadata (`tenant_id`, `source_id`, `doc_id`, timestamps).
  4. Chunks sent to `embedding-service` (or OpenAI Embeddings API) → vectors returned.
  5. Vectors upserted to `vector-db` in tenant’s namespace/collection with metadata. Artifacts saved to `object-store`.
- Query:
  1. Client calls `api` `POST /tenants/{tenant_id}/bots/{bot_id}/chat` with query and session context.
  2. `api` enforces JWT/API key, tenant membership, plan quotas, and that `bot_id` belongs to the tenant.
  3. `orchestrator` performs vector/graph search with mandatory filters `tenant_id` and `bot_id`, returns top-k chunks/facts.
  4. Prompt constructed (system + user + citations) and sent to LLM.
  5. Response returned with source citations and usage metrics.


## 6. Storage Choices

- **Graph + Vector (MVP)**: Neo4j 5.x with native vector indexes. Store nodes for chunks/documents with properties:
  - `tenant_id`, `bot_id`, `doc_id`, `source_id`, `mime`, `created_at`, `text`, `embedding` (vector).
  - Create vector indexes per bot or use a global index filtered by `tenant_id`+`bot_id`.
- **Object**: MinIO — `tenants/{tenant_id}/bots/{bot_id}/sources/{source_id}/{doc_id}`.
- **Relational (control plane)**: Postgres — tenants, users, api_keys, quotas, invoices, connectors, tasks, subscriptions.


## 7. Security & Isolation

- **AuthN**: OIDC (Keycloak) or stateless JWT validation in `api`. Service-to-service credentials via short-lived tokens.
- **AuthZ**: Tenant membership and role checks on every request; per-document ACL optional field for future.
- **Mandatory tenant filters**: Vector search requests always include `tenant_id` namespace/filters; enforced by Orchestrator.
- **Encryption**: TLS for all services; object storage and Postgres at-rest encryption; secrets via Docker env/Secret files.
- **Audit**: Log auth events, admin changes, ingestion jobs, and chat accesses (hashed user identifiers where needed).


## 8. Non-Functional Requirements

- **Latency**: p50 2s, p95 5s per chat (excluding first-cold start). Parallelize retrieval + LLM token streaming.
- **Throughput**: Horizontally scale `api`, `orchestrator`, `ingestion-worker`.
- **Availability**: Dev with Compose; prod target 99.9%+ with HA Postgres/vector-db and redundancy.
- **Scalability**: Scale per tenant with quotas; optional move to dedicated indices for heavy tenants.
- **Cost**: Per-tenant limits for docs, tokens, RPS; background tasks off-peak.
- **Observability**: OpenTelemetry tracing with `tenant_id` attribute; per-tenant dashboards.


## 9. APIs (Selected)

- Tenant Admin:
  - `POST /tenants` — create tenant.
  - `POST /tenants/{tenant_id}/api-keys` — issue API key.
  - `POST /tenants/{tenant_id}/bots` — create a RAG bot (name, flow config, limits).
  - `PATCH /tenants/{tenant_id}/bots/{bot_id}` — update bot config (chunking, top_k, prompt, temperature).
  - `POST /tenants/{tenant_id}/connectors` — register source (web, s3, file).
  - `POST /tenants/{tenant_id}/bots/{bot_id}/ingest` — on-demand ingest for a bot.
- Chat:
  - `POST /tenants/{tenant_id}/bots/{bot_id}/chat` — body: `{ messages: [...], top_k, filters }` → returns `{ answer, citations[], usage }`.
- Billing:
  - `POST /billing/stripe/webhook` — Stripe webhook receiver (subscriptions, invoices, payment status).
- Health/Meta:
  - `GET /healthz`, `GET /metrics`.

All endpoints require JWT/API key with `tenant_id` scope. The `api` enforces quotas (tokens/min, docs total, requests/min).


## 10. Data Model (Control Plane)

- `tenants(id, name, status, plan, created_at, stripe_customer_id)`
- `users(id, email, hashed_password, status)`
- `tenant_users(tenant_id, user_id, role)`
- `api_keys(id, tenant_id, prefix, hashed_secret, expires_at, scopes[])`
- `plans(id, code, name, price_id, max_bots, max_storage_bytes, max_rps, max_tokens_month)`
- `subscriptions(id, tenant_id, plan_id, stripe_subscription_id, status, current_period_end)`
- `rag_bots(id, tenant_id, name, status, created_at)`
- `bot_configs(bot_id, chunk_size, chunk_overlap, top_k, prompt_template, temperature, retrieve_graph boolean)`
- `connectors(id, tenant_id, bot_id, type, config_json, status)`
- `ingestion_tasks(id, tenant_id, bot_id, connector_id, status, created_at, stats_json)`
- `quotas(tenant_id, max_docs, max_tokens_month, rps_limit, max_storage_bytes, max_bots)`
- `usage(tenant_id, bot_id, period, tokens_in, tokens_out, docs_ingested, storage_bytes)`


## 11. Docker Compose (Dev) — Reference Template

```yaml
version: "3.9"

services:
  gateway:
    image: traefik:v3.0
    command:
      - --api.insecure=true
      - --providers.docker=true
      - --entrypoints.web.address=:8080
    ports:
      - "8080:8080"
    networks: [rag]
    depends_on: [api]

  api:
    build: ./services/api
    environment:
      - DATABASE_URL=postgresql://rag:rag@postgres:5432/rag
      - REDIS_URL=redis://redis:6379/0
      - OBJECT_STORE_ENDPOINT=http://minio:9000
      - OBJECT_STORE_ACCESS_KEY=minio
      - OBJECT_STORE_SECRET_KEY=minio123
      - VECTOR_DB_URL=http://weaviate:8080
      - EMBEDDING_PROVIDER=openai
      - OPENAI_API_KEY=${OPENAI_API_KEY}
      - JWT_PUBLIC_KEY=${JWT_PUBLIC_KEY}
      - OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4317
    ports:
      - "8000:8000"
    depends_on: [postgres, redis, weaviate, minio]
    networks: [rag]

  orchestrator:
    build: ./services/orchestrator
    environment:
      - VECTOR_DB_URL=http://weaviate:8080
      - OPENAI_API_KEY=${OPENAI_API_KEY}
      - REDIS_URL=redis://redis:6379/0
    depends_on: [redis, weaviate]
    networks: [rag]

  ingestion-worker:
    build: ./services/ingestion-worker
    environment:
      - REDIS_URL=redis://redis:6379/0
      - OBJECT_STORE_ENDPOINT=http://minio:9000
      - OBJECT_STORE_ACCESS_KEY=minio
      - OBJECT_STORE_SECRET_KEY=minio123
      - VECTOR_DB_URL=http://weaviate:8080
      - OPENAI_API_KEY=${OPENAI_API_KEY}
    depends_on: [redis, minio, weaviate]
    networks: [rag]

  scheduler:
    build: ./services/scheduler
    environment:
      - REDIS_URL=redis://redis:6379/0
    depends_on: [redis]
    networks: [rag]

  weaviate:
    image: semitechnologies/weaviate:1.25.6
    environment:
      - QUERY_DEFAULTS_LIMIT=25
      - AUTHENTICATION_ANONYMOUS_ACCESS_ENABLED=true
      - PERSISTENCE_DATA_PATH=/var/lib/weaviate
    ports:
      - "8081:8080"
    volumes:
      - weaviate_data:/var/lib/weaviate
    networks: [rag]

  postgres:
    image: postgres:15
    environment:
      - POSTGRES_USER=rag
      - POSTGRES_PASSWORD=rag
      - POSTGRES_DB=rag
    ports:
      - "5433:5432"
    volumes:
      - pg_data:/var/lib/postgresql/data
    networks: [rag]

  redis:
    image: redis:7
    ports:
      - "6379:6379"
    networks: [rag]

  minio:
    image: minio/minio:RELEASE.2024-07-13T01-46-15Z
    command: server /data --console-address :9001
    environment:
      - MINIO_ROOT_USER=minio
      - MINIO_ROOT_PASSWORD=minio123
    ports:
      - "9000:9000"
      - "9001:9001"
    volumes:
      - minio_data:/data
    networks: [rag]

  prometheus:
    image: prom/prometheus:v2.53.0
    ports:
      - "9090:9090"
    networks: [rag]

  grafana:
    image: grafana/grafana:10.4.6
    ports:
      - "3000:3000"
    networks: [rag]

networks:
  rag: {}

volumes:
  weaviate_data: {}
  pg_data: {}
  minio_data: {}
```

Notes:
- Replace `OPENAI_API_KEY` and `JWT_PUBLIC_KEY` via `.env`.
- For fully local embedding, replace `embedding-service` references and add a container (e.g., `sentence-transformers` served via FastAPI).


### 11a. MVP Compose (Neo4j + OpenAI Embeddings + Stripe)

```yaml
version: "3.9"

services:
  gateway:
    image: traefik:v3.0
    command:
      - --api.insecure=true
      - --providers.docker=true
      - --entrypoints.web.address=:8080
    ports:
      - "8080:8080"
    networks: [rag]
    depends_on: [api]

  api:
    build: ./services/api
    environment:
      - DATABASE_URL=postgresql://rag:rag@postgres:5432/rag
      - REDIS_URL=redis://redis:6379/0
      - OBJECT_STORE_ENDPOINT=http://minio:9000
      - OBJECT_STORE_ACCESS_KEY=minio
      - OBJECT_STORE_SECRET_KEY=minio123
      - NEO4J_URI=bolt://neo4j:7687
      - NEO4J_USER=neo4j
      - NEO4J_PASSWORD=neo4j_password
      - OPENAI_API_KEY=${OPENAI_API_KEY}
      - OPENAI_EMBEDDING_MODEL=text-embedding-3-small
      - STRIPE_SECRET_KEY=${STRIPE_SECRET_KEY}
      - STRIPE_WEBHOOK_SECRET=${STRIPE_WEBHOOK_SECRET}
      - JWT_PUBLIC_KEY=${JWT_PUBLIC_KEY}
    ports:
      - "8000:8000"
    depends_on: [postgres, redis, neo4j, minio]
    networks: [rag]

  orchestrator:
    build: ./services/orchestrator
    environment:
      - NEO4J_URI=bolt://neo4j:7687
      - NEO4J_USER=neo4j
      - NEO4J_PASSWORD=neo4j_password
      - OPENAI_API_KEY=${OPENAI_API_KEY}
      - OPENAI_EMBEDDING_MODEL=text-embedding-3-small
      - REDIS_URL=redis://redis:6379/0
    depends_on: [redis, neo4j]
    networks: [rag]

  ingestion-worker:
    build: ./services/ingestion-worker
    environment:
      - REDIS_URL=redis://redis:6379/0
      - OBJECT_STORE_ENDPOINT=http://minio:9000
      - OBJECT_STORE_ACCESS_KEY=minio
      - OBJECT_STORE_SECRET_KEY=minio123
      - NEO4J_URI=bolt://neo4j:7687
      - NEO4J_USER=neo4j
      - NEO4J_PASSWORD=neo4j_password
      - OPENAI_API_KEY=${OPENAI_API_KEY}
      - OPENAI_EMBEDDING_MODEL=text-embedding-3-small
    depends_on: [redis, minio, neo4j]
    networks: [rag]

  scheduler:
    build: ./services/scheduler
    environment:
      - REDIS_URL=redis://redis:6379/0
    depends_on: [redis]
    networks: [rag]

  neo4j:
    image: neo4j:5.20.0
    environment:
      - NEO4J_AUTH=neo4j/neo4j_password
      - NEO4J_server_memory_pagecache_size=1G
      - NEO4J_server_memory_heap_initial__size=1G
      - NEO4J_server_memory_heap_max__size=2G
      - NEO4J_dbms_security_auth__enabled=true
    ports:
      - "7474:7474"   # HTTP UI
      - "7687:7687"   # Bolt
    volumes:
      - neo4j_data:/data
    networks: [rag]

  postgres:
    image: postgres:15
    environment:
      - POSTGRES_USER=rag
      - POSTGRES_PASSWORD=rag
      - POSTGRES_DB=rag
    ports:
      - "5433:5432"
    volumes:
      - pg_data:/var/lib/postgresql/data
    networks: [rag]

  redis:
    image: redis:7
    ports:
      - "6379:6379"
    networks: [rag]

  minio:
    image: minio/minio:RELEASE.2024-07-13T01-46-15Z
    command: server /data --console-address :9001
    environment:
      - MINIO_ROOT_USER=minio
      - MINIO_ROOT_PASSWORD=minio123
    ports:
      - "9000:9000"
      - "9001:9001"
    volumes:
      - minio_data:/data
    networks: [rag]

  billing-webhooks:
    build: ./services/billing-webhooks
    environment:
      - STRIPE_SECRET_KEY=${STRIPE_SECRET_KEY}
      - STRIPE_WEBHOOK_SECRET=${STRIPE_WEBHOOK_SECRET}
    depends_on: []
    networks: [rag]

networks:
  rag: {}

volumes:
  neo4j_data: {}
  pg_data: {}
  minio_data: {}
```


## 12. Prompting and Orchestration

- Base prompt includes: system instructions, guardrails (“use provided context only”), tenant and compliance caveats.
- Retrieval: HNSW, top_k 4–8, hybrid lexical+semantic optional.
- Response: streaming tokens, citations with `doc_id` and `source_id`.

- Embeddings: OpenAI `text-embedding-3-small` used for chunk embeddings (MVP). Store in Neo4j vector index.


## 13. Observability & SRE

- OpenTelemetry across `api`, `orchestrator`, `ingestion-worker` with `tenant_id` span attribute.
- Metrics: RPS, latency percentiles, vector query times, LLM tokens, queue depths, ingestion durations.
- Logs: Structured JSON with request ID, tenant ID.
- Alerts: Error rate spikes, queue backlogs, vector-db latency, token spend anomalies per tenant.


## 14. Quotas and Rate Limiting

- Token quotas per tenant/month; RPS per API key; max docs per tenant; plan-based `max_bots` and `max_storage_bytes`.
- Leaky bucket in Redis for RPS; consumption recorded to Postgres for billing.


## 15. Security Considerations

- JWT validation required; ensure `tenant_id` in claims or API key → tenant mapping.
- Mandatory server-side filters (do not trust client-provided tenant IDs without verification).
- Sanitize and size-limit prompts and retrieved context.
- PII protection: redact logs; optional encryption of stored chunks.


## 16. Migration Path to Graph-RAG (Optional)

- Introduce a graph store (Neo4j/Neptune) for entities/relations for tenants with complex queries.
- Hybrid retrieval: entity-aware prompts and graph lookups in parallel with vector search.
- Per-tenant graph databases or logical isolation with strict filters.


## 17. Testing & QA

- Unit tests for RAG orchestration; integration tests for ingestion and retrieval correctness.
- Isolation tests: honeytokens per tenant must never appear in other tenants’ results.
- Load tests: concurrent tenants; ensure SLOs with backpressure.


## 18. Rollout Plan & Milestones

- M0: Compose up with Weaviate/MinIO/Redis/Postgres; skeleton `api`, worker, scheduler.
- M1: Ingestion from files/URLs, embeddings via OpenAI, search, basic chat with citations.
- M2: AuthN/AuthZ, per-tenant quotas, dashboards, alerts.
- M3: Batch re-embedding, connectors (S3/GDrive), admin UI, billing usage reports.
- M4: Optional local embeddings service and A/B model routing.


## 19. Directory Layout (Proposed)

- `services/api` — FastAPI app (REST, JWT, RAG orchestration entrypoints).
- `services/orchestrator` — Shared lib/module or worker logic for retrieval and LLM calls.
- `services/ingestion-worker` — Crawlers, chunkers, embedding client.
- `services/scheduler` — Beat/cron configs triggering ingestion.
- `deploy/compose` — Docker Compose overrides, environment files.
- `referencedocs/` — Research and specification documents.


## 20. Running Locally

- Prereqs: Docker, `.env` with `OPENAI_API_KEY`, `JWT_PUBLIC_KEY` (or disable for dev).
- Start: `docker compose up -d --build`
- Test: `curl -X POST http://localhost:8000/tenants/{tenant_id}/chat ...`


## 21. Risks & Mitigations

- Cross-tenant data leakage → mandatory server-side filters + isolation tests.
- Cost spikes → quotas, rate limits, alerting, usage dashboards.
- Vendor lock-in → abstract embedding/vector DB clients; support local embeddings.
- Latency variance → caching, parallel retrieval, streaming responses, warm pools.


## 22. Acceptance Criteria

- Per-tenant ingestion and chat flows with isolation verified by tests.
- Observability dashboards by tenant.
- Quotas enforced; errors and limits return actionable messages.
- One-command local up via Docker Compose.


## 23. Detailed API Contracts (MVP)

- Authentication: Bearer JWT (user context) or API key header `X-API-Key` (bot/server-to-server). All endpoints validate tenant and plan limits.

- Create Tenant
  - POST `/tenants`
  - Request:
```json
{ "name": "Acme Inc", "admin_email": "admin@acme.com" }
```
  - Response:
```json
{ "tenant_id": "tnt_123", "stripe_customer_id": "cus_abc" }
```

- Create Bot
  - POST `/tenants/{tenant_id}/bots`
  - Request:
```json
{ "name": "Support Bot", "config": {"chunk_size": 800, "chunk_overlap": 100, "top_k": 6, "prompt_template": "default_v1", "temperature": 0.2, "retrieve_graph": false } }
```
  - Response:
```json
{ "bot_id": "bot_123", "limits": {"max_docs": 10000} }
```

- Register Connector
  - POST `/tenants/{tenant_id}/connectors`
  - Request (example website):
```json
{ "bot_id": "bot_123", "type": "website", "config": {"start_urls": ["https://docs.example.com"], "max_depth": 2} }
```

- Trigger Ingest
  - POST `/tenants/{tenant_id}/bots/{bot_id}/ingest`
  - Response: `{ "task_id": "task_123" }`

- Chat
  - POST `/tenants/{tenant_id}/bots/{bot_id}/chat`
  - Request:
```json
{ "messages": [{"role": "user", "content": "What is your refund policy?"}], "top_k": 6, "filters": {"source_id": ["helpcenter"]} }
```
  - Response:
```json
{ "answer": "...", "citations": [{"doc_id": "doc_1", "snippet": "...", "source_id": "helpcenter"}], "usage": {"prompt_tokens": 523, "completion_tokens": 182} }
```

- Stripe Webhook
  - POST `/billing/stripe/webhook`
  - Handles: `checkout.session.completed`, `customer.subscription.created|updated|deleted`, `invoice.payment_succeeded|failed`.


## 24. Neo4j Schema & Indexes (Graph + Vectors)

- Labels
  - `Tenant { tenant_id }`
  - `Bot { bot_id, name, created_at }`
  - `Document { doc_id, source_id, mime, created_at, size_bytes }`
  - `Chunk { chunk_id, text, created_at, embedding: Vector }`
  - `Entity { name, type }` (optional future)

- Relationships
  - `(t:Tenant)-[:OWNS]->(b:Bot)`
  - `(b:Bot)-[:HAS_DOCUMENT]->(d:Document)`
  - `(d:Document)-[:HAS_CHUNK]->(c:Chunk)`
  - `(c:Chunk)-[:MENTIONS]->(e:Entity)` (optional)

- Required Properties
  - All `Document` and `Chunk` nodes store `tenant_id` and `bot_id` for fast filtering.

- Constraints (Cypher examples)
```cypher
CREATE CONSTRAINT tenant_id_unique IF NOT EXISTS FOR (t:Tenant) REQUIRE t.tenant_id IS UNIQUE;
CREATE CONSTRAINT bot_id_unique IF NOT EXISTS FOR (b:Bot) REQUIRE b.bot_id IS UNIQUE;
CREATE INDEX doc_lookup IF NOT EXISTS FOR (d:Document) ON (d.doc_id);
CREATE INDEX chunk_lookup IF NOT EXISTS FOR (c:Chunk) ON (c.chunk_id);
```

- Vector Index (OpenAI text-embedding-3-small: 1536 dims)
```cypher
CREATE VECTOR INDEX chunk_embedding IF NOT EXISTS
FOR (c:Chunk) ON (c.embedding)
OPTIONS { indexConfig: {`vector.dimensions`: 1536, `vector.similarity_function`: 'cosine'} };
```

- Retrieval (Cypher pattern)
```cypher
// Parameterized with $tenant_id, $bot_id, $queryEmbedding (float[1536]), $top_k
CALL db.index.vector.queryNodes('chunk_embedding', $top_k, $queryEmbedding)
YIELD node AS c, score
WHERE c.tenant_id = $tenant_id AND c.bot_id = $bot_id
RETURN c.chunk_id AS chunk_id, c.text AS text, c.doc_id AS doc_id, score
ORDER BY score ASC;
```


## 25. Ingestion Pipeline (Detailed)

- Connectors: `website`, `file_upload`, `s3`, `gdrive` (extendable).
- Steps:
  1. Fetch source content (respect robots/crawl budgets for websites).
  2. Parse to text (PDF/HTML/docx via Unstructured.io or equivalent).
  3. Normalize and clean (remove boilerplate, nav, duplicate blocks).
  4. Chunking: configurable `chunk_size`, `chunk_overlap`; attach metadata `tenant_id`, `bot_id`, `doc_id`, `source_id`.
  5. Embeddings: batch call OpenAI `text-embedding-3-small`.
  6. Upsert:
     - MinIO: store raw + normalized artifacts under `tenants/{tenant_id}/bots/{bot_id}/...`.
     - Neo4j: upsert `Document` and `Chunk` nodes; set `embedding` vectors; link relationships.
  7. Post-ingest: create/update `storage_bytes` per bot; emit metrics and audit logs.

- Idempotency: compute content hash; skip re-ingest if unchanged unless forced.
- Deletion: soft-delete and optional hard-delete path that prunes nodes and MinIO objects.


## 26. Admin UI (Back Office)

- Sections:
  - Tenants: list/create, plan, status, usage, Stripe links.
  - Bots: per-tenant CRUD, config editor (chunking, prompt), keys, webhooks.
  - Connectors: setup, status, last run, logs.
  - Ingestion Tasks: queue state, durations, errors, retry.
  - Usage & Quotas: tokens in/out, storage bytes, docs count, RPS.
  - Billing: subscriptions, invoices, payment status; plan upgrades/downgrades.
  - Observability: per-tenant dashboards and traces.

- Roles (per tenant):
  - Admin: full access including billing.
  - Editor: manage bots/connectors and ingestion.
  - Viewer: read-only usage and logs.


## 27. Billing & Stripe Integration

- Plans table maps to Stripe `price_id`. Example fields: `max_bots`, `max_storage_bytes`, `max_rps`, `max_tokens_month`.
- Flow:
  - On tenant creation: create Stripe customer; store `stripe_customer_id`.
  - Checkout/portal: client uses Stripe Checkout/Billing Portal; webhook updates our `subscriptions`.
  - Webhooks handled:
    - `checkout.session.completed`: mark subscription active.
    - `customer.subscription.updated`: adjust plan, limits, and `current_period_end`.
    - `invoice.payment_succeeded`/`failed`: set status; enforce grace/disable on failure.
- Enforcement: `api` gates bot creation and ingestion by plan limits; `orchestrator` enforces token and RPS limits.


## 28. Security & RBAC

- JWT contains `sub`, `tenant_id`, `roles[]`. API keys map to a specific `bot_id` with minimal scopes.
- Mandatory server-side filters on `tenant_id` and `bot_id` for all reads/writes.
- Secrets: provided via Docker/Compose env; prefer mounted secrets/SSM in prod.
- Threat model:
  - Data exfiltration via mis-scoped queries → enforced filters + automated honeytoken tests.
  - Credential leakage → rotate keys, short-lived tokens, no secrets in logs.
  - DoS/noisy neighbor → per-tenant rate limits and quotas.


## 29. Observability (Details)

- Tracing: OpenTelemetry attributes `{tenant_id, bot_id, endpoint, task_id}`.
- Key metrics:
  - API: RPS, latency p50/p95, 4xx/5xx, rate-limit events.
  - Orchestrator: retrieval latency, LLM latency, tokens in/out.
  - Ingestion: docs/sec, failures, duration percentiles.
  - Storage: storage_bytes per bot, doc/chunk counts.
- Dashboards: per-tenant overview; ingestion pipeline; LLM cost and token usage; error heatmaps.


## 30. Quotas & Enforcement Logic

- On bot creation: check `current_bots < max_bots`.
- On ingest: estimate and check `storage_bytes + new_bytes <= max_storage_bytes`.
- On chat: leaky bucket in Redis keyed by `tenant_id` with `max_rps`; token counters per period with soft caps and 429 on exceed.
- Background reconcile task to sync usage from events to `usage` table and Stripe metered items (optional).


## 31. Sample Prompts (Configurable)

- System template `default_v1`:
```
You are a helpful assistant for the "{{bot_name}}" knowledge base. Only answer using the provided context.
If the answer is not in the context, say you don't know and suggest where to look.
Return concise, factual responses with citations.
```

- Context assembly: top-k chunk texts with source and doc refs.


## 32. Extended Directory & Service Scaffolds (Spec)

- `services/api`: FastAPI app with routers (`tenants`, `bots`, `connectors`, `chat`, `billing`).
- `services/orchestrator`: library/worker for retrieval and LLM calls; Neo4j client; embedding client.
- `services/ingestion-worker`: connectors, parsers, chunkers; Neo4j and MinIO clients.
- `services/billing-webhooks`: Stripe webhook receiver service.
- `services/scheduler`: cron/beat to enqueue ingestion and reconcile tasks.
- `packages/shared`: common models (Pydantic), clients, and utilities.


## 33. Environment & Configuration (MVP)

- Required env:
  - `OPENAI_API_KEY`, `OPENAI_EMBEDDING_MODEL=text-embedding-3-small`
  - `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`
  - `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`
  - `DATABASE_URL`, `REDIS_URL`, MinIO credentials
  - `JWT_PUBLIC_KEY`

- Health checks on all services; readiness depends on DB connectivity.


## 34. Acceptance Tests & Staging Plan (Expanded)

- Tests:
  - Isolation: honeytokens per bot; cross-bot queries must not retrieve.
  - Billing: plan downgrade prevents new bot creation; storage limit blocks ingest with clear error.
  - Observability: traces include `tenant_id`/`bot_id`; metrics exported.
  - End-to-end: create tenant → create bot → ingest sample → chat with citations.

- Staging:
  - Separate Compose profile or namespace; seeded sample tenant and bot.
  - Synthetic load to validate SLOs and rate limits.

## 35. RAG Orchestration Details and Quality Controls

- Retrieval strategy:
  - Primary: vector similarity (cosine) with `top_k` 6–12, dedupe by `doc_id` and semantic near-duplicate (cosine > 0.98).
  - Optional lexical boost: BM25 fallback or keyword highlight using simple inverted index per bot (future).
  - Re-ranking: MMR or LLM-based re-ranker (future) to diversify context.
- Chunk selection:
  - Merge adjacent chunks from same `doc_id` up to token budget to preserve coherence.
  - Token budgeting: reserve 60–70% for model completion; cap context to fit model window.
- Hallucination controls:
  - System prompt guardrails (“answer only from context; otherwise say you don’t know”).
  - Refuse on unsafe categories (moderation optional) or return fallback link set.
- Citations:
  - Include `doc_id`, `source_id`, and representative snippet; ensure each citation corresponds to included context.
  - Optionally score-threshold filter (e.g., drop results with similarity < 0.65) and expose threshold in config.
- Caching:
  - Embed cache keyed by SHA256(content+model) in Redis/MinIO manifest.
  - Response cache for identical prompts per bot (short TTL; configurable).

## 36. Error Handling and API Error Schema

- Timeouts: 3–5s per external call (embeddings/LLM), 2s vector query, end-to-end 10s default.
- Retries: exponential backoff with jitter for 5xx from providers; no retry on 4xx.
- Degraded mode: if LLM fails, return top citations with a “data only” response when `allow_degraded=true`.
- Error schema:
```json
{ "error": { "code": "RATE_LIMIT_EXCEEDED", "message": "Rate limit exceeded for tenant", "details": {"limit": 10, "window": "1s"}, "request_id": "req_abc" } }
```
- Common codes: `UNAUTHENTICATED`, `UNAUTHORIZED`, `NOT_FOUND`, `INVALID_ARGUMENT`, `RATE_LIMIT_EXCEEDED`, `QUOTA_EXCEEDED`, `PROVIDER_UNAVAILABLE`, `INTERNAL`.

## 37. Data Governance, Retention, and Privacy

- Retention defaults: documents/chunks kept until deleted; chat logs optional and off by default; configurable per tenant.
- Right to be forgotten: delete by `doc_id` → remove MinIO objects and Neo4j nodes/edges; purge from caches.
- PII controls: optional redaction at ingestion; redact logs; encrypt sensitive config (API keys).
- Compliance: document data flow for GDPR; enable export of tenant’s data (MinIO prefix + CSV dumps from Neo4j/Postgres).

## 38. Backup and Disaster Recovery

- Postgres: daily full + WAL shipping; 7–30 day retention; PITR tested monthly.
- Neo4j: use `neo4j-admin database backup` nightly; store in separate MinIO bucket with versioning.
- MinIO: bucket versioning and lifecycle rules (e.g., retain last 5 versions, 30 days).
- DR runbook: RTO 4h, RPO 24h for MVP; document restore steps and validation checks.

## 39. Connectors: Config Schemas and Incremental Ingest

- Website connector config (JSON Schema sketch):
```json
{ "type": "object", "properties": { "start_urls": {"type":"array","items":{"type":"string"}}, "max_depth": {"type":"integer","minimum":0}, "allow": {"type":"array","items":{"type":"string"}}, "deny": {"type":"array","items":{"type":"string"}}, "rate_limit_rps": {"type":"number","minimum":0.1} }, "required": ["start_urls"] }
```
- File upload: accept PDF/HTML/DOCX/TXT; compute content-hash to dedupe.
- S3/GDrive: track `etag`/`lastModified` for incremental re-ingest.

## 40. Prompt Templates and A/B Testing

- Templates stored per bot; variables: `{{bot_name}}`, `{{date}}`, `{{tenant_name}}`.
- A/B: percentage split between templates; track answer quality feedback events to compare.
- Safety prepend and post-processing hooks (e.g., strip speculative phrases).

## 41. Streaming Responses

- Endpoint: `POST /tenants/{tenant_id}/bots/{bot_id}/chat:stream` returns SSE.
- Events: `delta`, `citation`, `done`; include `request_id` for correlation.
- Backpressure: buffer limit; drop with graceful close if client too slow.

## 42. Kubernetes Production Deployment Blueprint

- Use Helm charts; components:
  - Deployments: `api`, `orchestrator`, `ingestion-worker`, `billing-webhooks` (HPA on CPU/latency),
  - Stateful: Postgres (HA managed), Neo4j (HA optional later), MinIO (erasure-coded cluster or managed S3 in prod).
  - Ingress: TLS via cert-manager; WAF optional.
  - Secrets: External Secrets Operator (AWS/GCP KMS backed).
  - Observability: OTel Collector DaemonSet; Prometheus Operator; Loki stack.
- Resources: start small (api 250m/512Mi) and scale via HPA; set PDBs and readiness probes.

## 43. Performance and Sizing Guidelines

- Embedding throughput: batch size 64–128; parallelism capped to respect OpenAI QPS limits.
- Neo4j:
  - Vector index tuned for 1536 dims; increase pagecache; monitor `dbms.queryExecution` times.
  - Heap 1–4GB for MVP; adjust with data size; keep GC logs.
- Token budgets: typical 2–6 retrieved chunks (400–800 tokens); keep completion under 800 tokens for latency.

## 44. Control Plane SQL Schema (Sketch)

```sql
CREATE TABLE tenants (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  plan TEXT NOT NULL,
  stripe_customer_id TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE rag_bots (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE bot_configs (
  bot_id TEXT PRIMARY KEY REFERENCES rag_bots(id) ON DELETE CASCADE,
  chunk_size INT NOT NULL,
  chunk_overlap INT NOT NULL,
  top_k INT NOT NULL,
  prompt_template TEXT NOT NULL,
  temperature NUMERIC NOT NULL,
  retrieve_graph BOOLEAN NOT NULL DEFAULT FALSE
);
```

## 45. Cypher Upsert Templates

```cypher
MERGE (t:Tenant {tenant_id: $tenant_id})
MERGE (b:Bot {bot_id: $bot_id})-[:OWNED_BY]->(t)
MERGE (d:Document {doc_id: $doc_id})
  ON CREATE SET d.tenant_id=$tenant_id, d.bot_id=$bot_id, d.source_id=$source_id, d.mime=$mime, d.created_at=timestamp()
WITH d
UNWIND $chunks AS ch
MERGE (c:Chunk {chunk_id: ch.id})
  ON CREATE SET c.text=ch.text, c.embedding=ch.embedding, c.created_at=timestamp(), c.doc_id=$doc_id, c.tenant_id=$tenant_id, c.bot_id=$bot_id
MERGE (d)-[:HAS_CHUNK]->(c);
```

## 46. Security Hardening Checklist

- JWT audience/issuer validation; short TTL access tokens; refresh via OIDC.
- Rotate API keys; store hashed with salt; prefix for lookup.
- CSP/HTTPS only; HSTS; secure cookies (admin UI).
- Input validation with strict schemas; size limits; file type allowlists.
- Resource quotas per namespace; deny-all default network policies in K8s.

## 47. Cost Monitoring and Budgets

- Track tokens per tenant/bot; alert on 80% of monthly quota.
- Storage bytes and object counts per bot with warnings at 90% of limit.
- Embed/LLM cost estimation surfaced in admin.

## 48. Roadmap Extensions

- Graph-RAG enrichment: entity extraction → graph traversal for multi-hop reasoning.
- Per-tenant custom tools (function calling) and private APIs.
- Hybrid search (vector+keyword) and semantic reranking.
- Multi-region active/active for premium tier.

