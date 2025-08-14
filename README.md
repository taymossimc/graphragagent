# Multi-Tenant RAG SaaS (MVP Scaffold)

This repository contains a containerized scaffold for a multi-tenant RAG SaaS with services for API, orchestrator, ingestion worker, scheduler, billing webhooks, and backing services (Postgres, Neo4j, Redis, MinIO).

## Prerequisites

- Docker and Docker Compose
- A `.env` file at repo root with at least:
  - `OPENAI_API_KEY`
  - `OPENAI_EMBEDDING_MODEL` (default: `text-embedding-3-small`)
  - Optional: `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `JWT_PUBLIC_KEY`

## Services (dev ports)

- API: http://localhost:8010
- Orchestrator: http://localhost:8110
- Neo4j Browser: http://localhost:7474 (user: `neo4j`, pass: from `.env` or compose)
- MinIO Console: http://localhost:9001 (user/pass in compose)

## Quickstart

1. Build and start:

```
docker compose -f deploy/compose/docker-compose.yml up -d --build
```

2. Health checks:

```
curl http://localhost:8010/healthz
curl http://localhost:8110/healthz
```

3. Create a tenant and a bot:

```
TENANT=$(curl -s -X POST http://localhost:8010/tenants \
  -H 'Content-Type: application/json' \
  -d '{"name":"Acme Inc","admin_email":"admin@acme.com"}' | jq -r .tenant_id)
BOT=$(curl -s -X POST http://localhost:8010/tenants/$TENANT/bots \
  -H 'Content-Type: application/json' \
  -d '{"name":"Support Bot","config":{}}' | jq -r .bot_id)
```

4. Ingest sample text:

```
curl -s -X POST http://localhost:8010/tenants/$TENANT/bots/$BOT/ingest-text \
  -H 'Content-Type: application/json' \
  -d '{"source_id":"manual","text":"Refund policy: returns within 30 days with receipt."}'
```

5. Ask a question:

```
curl -s -X POST http://localhost:8010/tenants/$TENANT/bots/$BOT/chat \
  -H 'Content-Type: application/json' \
  -d '{"messages":[{"role":"user","content":"What is your refund policy?"}],"top_k":3}'
```

## Notes

- Without `OPENAI_API_KEY`, the orchestrator uses zero vectors and Neo4j vector search will fail. Ensure your `.env` has a valid key before ingesting and querying.
- Postgres, Neo4j, and MinIO credentials/paths are set in `deploy/compose/docker-compose.yml`.
- See `referencedocs/spec-multitenant-rag-saas.md` and `referencedocs/builingplan.md` for the full specification and implementation plan.
