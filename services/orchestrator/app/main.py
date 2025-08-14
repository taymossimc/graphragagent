from typing import Dict, Any, List, Optional
from fastapi import FastAPI, HTTPException
import os
from neo4j import GraphDatabase, Driver
from pydantic import BaseModel
import hashlib
from openai import OpenAI

app = FastAPI(title="Orchestrator", version="0.1.0")

_neo4j_driver: Driver | None = None
_openai_client: Optional[OpenAI] = None


class IngestTextRequest(BaseModel):
    tenant_id: str
    bot_id: str
    doc_id: str
    source_id: str
    text: str


@app.on_event("startup")
def on_startup() -> None:
    global _neo4j_driver, _openai_client
    uri = os.getenv("NEO4J_URI", "bolt://neo4j:7687")
    user = os.getenv("NEO4J_USER", "neo4j")
    password = os.getenv("NEO4J_PASSWORD", "neo4j_password")
    _neo4j_driver = GraphDatabase.driver(uri, auth=(user, password))
    # Schema and vector index
    cypher_statements: List[str] = [
        "CREATE CONSTRAINT tenant_id_unique IF NOT EXISTS FOR (t:Tenant) REQUIRE t.tenant_id IS UNIQUE",
        "CREATE CONSTRAINT bot_id_unique IF NOT EXISTS FOR (b:Bot) REQUIRE b.bot_id IS UNIQUE",
        "CREATE INDEX doc_lookup IF NOT EXISTS FOR (d:Document) ON (d.doc_id)",
        "CREATE INDEX chunk_lookup IF NOT EXISTS FOR (c:Chunk) ON (c.chunk_id)",
        (
            "CREATE VECTOR INDEX chunk_embedding IF NOT EXISTS "
            "FOR (c:Chunk) ON (c.embedding) "
            "OPTIONS { indexConfig: {`vector.dimensions`: 1536, `vector.similarity_function`: 'cosine'} }"
        ),
    ]
    with _neo4j_driver.session() as session:
        for stmt in cypher_statements:
            try:
                session.run(stmt).consume()
            except Exception as e:
                print(f"[startup] schema stmt failed: {e}")

    api_key = os.getenv("OPENAI_API_KEY")
    if api_key:
        _openai_client = OpenAI(api_key=api_key)
        print("[startup] OpenAI client initialized")
    else:
        print("[startup] OPENAI_API_KEY not set; using zero vectors")


@app.on_event("shutdown")
def on_shutdown() -> None:
    global _neo4j_driver
    if _neo4j_driver is not None:
        _neo4j_driver.close()
        _neo4j_driver = None


@app.get("/healthz")
async def healthz() -> Dict[str, str]:
    try:
        if _neo4j_driver is None:
            raise RuntimeError("neo4j not initialized")
        with _neo4j_driver.session() as session:
            session.run("RETURN 1 AS ok").single()
        return {"status": "ok"}
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "detail": str(exc)}


def _simple_chunk(text: str, chunk_size: int = 800, overlap: int = 100) -> List[str]:
    chunks: List[str] = []
    idx = 0
    n = len(text)
    while idx < n:
        end = min(n, idx + chunk_size)
        chunks.append(text[idx:end])
        if end == n:
            break
        idx = max(idx + chunk_size - overlap, idx + 1)
    return chunks


def _embed_texts(texts: List[str]) -> List[List[float]]:
    if not _openai_client:
        # Return zero vectors if no API key (dev mode)
        return [[0.0] * 1536 for _ in texts]
    resp = _openai_client.embeddings.create(model=os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small"), input=texts)
    return [d.embedding for d in resp.data]


@app.post("/ingest-text")
async def ingest_text(req: IngestTextRequest) -> Dict[str, Any]:
    print(f"[ingest] tenant={req.tenant_id} bot={req.bot_id} doc={req.doc_id} bytes={len(req.text)}")
    if _neo4j_driver is None:
        raise HTTPException(status_code=500, detail="neo4j not initialized")

    try:
        chunks = _simple_chunk(req.text)
        vectors = _embed_texts(chunks)
        with _neo4j_driver.session() as session:
            session.run(
                "MERGE (t:Tenant {tenant_id: $tenant_id}) RETURN t",
                tenant_id=req.tenant_id,
            )
            session.run(
                "MATCH (t:Tenant {tenant_id: $tenant_id}) MERGE (b:Bot {bot_id: $bot_id})-[:OWNED_BY]->(t)",
                bot_id=req.bot_id,
                tenant_id=req.tenant_id,
            )
            session.run(
                "MERGE (d:Document {doc_id: $doc_id}) SET d.tenant_id=$tenant_id, d.bot_id=$bot_id, d.source_id=$source_id",
                doc_id=req.doc_id,
                tenant_id=req.tenant_id,
                bot_id=req.bot_id,
                source_id=req.source_id,
            )
            for i, (text, vec) in enumerate(zip(chunks, vectors)):
                chunk_id = hashlib.sha1(f"{req.doc_id}:{i}".encode()).hexdigest()[:16]
                session.run(
                    (
                        "MERGE (c:Chunk {chunk_id: $chunk_id}) "
                        "SET c.text=$text, c.embedding=$embedding, c.doc_id=$doc_id, c.tenant_id=$tenant_id, c.bot_id=$bot_id "
                        "WITH c MATCH (d:Document {doc_id: $doc_id}) MERGE (d)-[:HAS_CHUNK]->(c)"
                    ),
                    chunk_id=chunk_id,
                    text=text,
                    embedding=vec,
                    doc_id=req.doc_id,
                    tenant_id=req.tenant_id,
                    bot_id=req.bot_id,
                )
        print(f"[ingest] upserted chunks={len(chunks)}")
        return {"status": "ok", "chunks": len(chunks)}
    except Exception as e:
        print(f"[ingest][error] {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/orchestrate")
async def orchestrate(payload: Dict[str, Any]) -> Dict[str, Any]:
    tenant_id = payload.get("tenant_id")
    bot_id = payload.get("bot_id")
    messages = payload.get("messages", [])
    top_k = int(payload.get("top_k", 6))
    if _neo4j_driver is None:
        raise HTTPException(status_code=500, detail="neo4j not initialized")

    question = ""
    for m in messages:
        if m.get("role") == "user":
            question = m.get("content", "")
            break

    try:
        q_vec = _embed_texts([question])[0]
        with _neo4j_driver.session() as session:
            result = session.run(
                (
                    "CALL db.index.vector.queryNodes('chunk_embedding', $top_k, $q_vec) "
                    "YIELD node AS c, score "
                    "WHERE c.tenant_id = $tenant_id AND c.bot_id = $bot_id "
                    "RETURN c.chunk_id AS chunk_id, c.text AS text, c.doc_id AS doc_id, score "
                    "ORDER BY score ASC"
                ),
                top_k=top_k,
                q_vec=q_vec,
                tenant_id=tenant_id,
                bot_id=bot_id,
            )
            rows = list(result)
        citations = [
            {"doc_id": r["doc_id"], "snippet": (r["text"][:200] + ("..." if len(r["text"]) > 200 else ""))}
            for r in rows
        ]
        answer = f"Found {len(citations)} relevant chunks."
        return {"answer": answer, "citations": citations, "usage": {"prompt_tokens": 0, "completion_tokens": 0}}
    except Exception as e:
        print(f"[orchestrate][error] {e}")
        raise HTTPException(status_code=500, detail=str(e))
