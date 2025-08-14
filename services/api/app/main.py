from typing import List, Optional, Dict, Any
from fastapi import FastAPI, Header, HTTPException, Path, Depends
from pydantic import BaseModel, Field
import os
import uuid
from sqlalchemy.orm import Session
from .db import Base, engine, SessionLocal
from .models import Tenant, RagBot, BotConfig as BotConfigModel
import httpx

app = FastAPI(title="RAG SaaS API", version="0.1.0")


def get_db() -> Session:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@app.on_event("startup")
def on_startup() -> None:
    Base.metadata.create_all(bind=engine)


class CreateTenantRequest(BaseModel):
    name: str
    admin_email: str


class CreateTenantResponse(BaseModel):
    tenant_id: str
    stripe_customer_id: Optional[str] = None


class BotConfig(BaseModel):
    chunk_size: int = 800
    chunk_overlap: int = 100
    top_k: int = 6
    prompt_template: str = "default_v1"
    temperature: float = 0.2
    retrieve_graph: bool = False


class CreateBotRequest(BaseModel):
    name: str
    config: BotConfig = Field(default_factory=BotConfig)


class CreateBotResponse(BaseModel):
    bot_id: str
    limits: Dict[str, Any] = Field(default_factory=dict)


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    messages: List[ChatMessage]
    top_k: int = 6
    filters: Dict[str, Any] = Field(default_factory=dict)


class Citation(BaseModel):
    doc_id: str
    snippet: str
    source_id: Optional[str] = None


class ChatUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0


class ChatResponse(BaseModel):
    answer: str
    citations: List[Citation] = Field(default_factory=list)
    usage: ChatUsage = Field(default_factory=ChatUsage)


class IngestTextRequest(BaseModel):
    doc_id: Optional[str] = None
    source_id: str = "manual"
    text: str


class IngestResponse(BaseModel):
    status: str
    doc_id: str


@app.get("/healthz")
async def healthz() -> Dict[str, str]:
    return {"status": "ok"}


@app.post("/tenants", response_model=CreateTenantResponse)
async def create_tenant(payload: CreateTenantRequest, db: Session = Depends(get_db)) -> CreateTenantResponse:
    tenant_id = f"tnt_{uuid.uuid4().hex[:8]}"
    tenant = Tenant(id=tenant_id, name=payload.name, plan="basic", stripe_customer_id=None)
    db.add(tenant)
    db.commit()
    return CreateTenantResponse(tenant_id=tenant_id, stripe_customer_id=None)


@app.post("/tenants/{tenant_id}/bots", response_model=CreateBotResponse)
async def create_bot(
    payload: CreateBotRequest,
    tenant_id: str = Path(..., description="Tenant identifier"),
    db: Session = Depends(get_db),
) -> CreateBotResponse:
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="tenant not found")

    bot_id = f"bot_{uuid.uuid4().hex[:8]}"
    bot = RagBot(id=bot_id, tenant_id=tenant_id, name=payload.name)
    db.add(bot)
    db.flush()

    cfg = payload.config
    cfg_model = BotConfigModel(
        bot_id=bot_id,
        chunk_size=cfg.chunk_size,
        chunk_overlap=cfg.chunk_overlap,
        top_k=cfg.top_k,
        prompt_template=cfg.prompt_template,
        temperature=cfg.temperature,
        retrieve_graph=cfg.retrieve_graph,
    )
    db.add(cfg_model)
    db.commit()

    limits = {"max_docs": 10000}
    return CreateBotResponse(bot_id=bot_id, limits=limits)


@app.post("/tenants/{tenant_id}/bots/{bot_id}/ingest-text", response_model=IngestResponse)
async def ingest_text(
    payload: IngestTextRequest,
    tenant_id: str = Path(...),
    bot_id: str = Path(...),
    db: Session = Depends(get_db),
) -> IngestResponse:
    bot = db.get(RagBot, bot_id)
    if bot is None or bot.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="bot not found")

    orchestrator_ingest_url = os.getenv("ORCHESTRATOR_INGEST_URL", "http://orchestrator:8100/ingest-text")
    doc_id = payload.doc_id or f"doc_{uuid.uuid4().hex[:8]}"
    req = {"tenant_id": tenant_id, "bot_id": bot_id, "doc_id": doc_id, "source_id": payload.source_id, "text": payload.text}

    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(orchestrator_ingest_url, json=req)
        try:
            resp.raise_for_status()
        except httpx.HTTPError as exc:  # noqa: BLE001
            detail = getattr(resp, "text", str(exc))
            raise HTTPException(status_code=502, detail=f"ingest error: {detail}") from exc

    return IngestResponse(status="ok", doc_id=doc_id)


@app.post("/tenants/{tenant_id}/bots/{bot_id}/chat", response_model=ChatResponse)
async def chat(
    payload: ChatRequest,
    tenant_id: str = Path(...),
    bot_id: str = Path(...),
    x_api_key: Optional[str] = Header(default=None, convert_underscores=False),
    db: Session = Depends(get_db),
) -> ChatResponse:
    bot = db.get(RagBot, bot_id)
    if bot is None or bot.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="bot not found")

    if not payload.messages:
        raise HTTPException(status_code=400, detail="messages required")

    orchestrator_url = os.getenv("ORCHESTRATOR_URL", "http://orchestrator:8100/orchestrate")
    request_body = {
        "tenant_id": tenant_id,
        "bot_id": bot_id,
        "messages": [m.model_dump() for m in payload.messages],
        "top_k": payload.top_k,
        "filters": payload.filters,
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            resp = await client.post(orchestrator_url, json=request_body)
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPError as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"orchestrator error: {exc}") from exc

    return ChatResponse(
        answer=data.get("answer", ""),
        citations=[Citation(**c) for c in data.get("citations", [])],
        usage=ChatUsage(**data.get("usage", {})),
    )
