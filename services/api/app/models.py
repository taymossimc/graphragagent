from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import String, Text, ForeignKey, Integer, Boolean, Numeric
from .db import Base


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    plan: Mapped[str] = mapped_column(String, default="basic", nullable=False)
    stripe_customer_id: Mapped[str | None] = mapped_column(String, nullable=True)

    bots: Mapped[list["RagBot"]] = relationship("RagBot", back_populates="tenant", cascade="all, delete")


class RagBot(Base):
    __tablename__ = "rag_bots"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, default="active", nullable=False)

    tenant: Mapped[Tenant] = relationship("Tenant", back_populates="bots")
    config: Mapped["BotConfig"] = relationship("BotConfig", back_populates="bot", uselist=False, cascade="all, delete")


class BotConfig(Base):
    __tablename__ = "bot_configs"

    bot_id: Mapped[str] = mapped_column(String, ForeignKey("rag_bots.id", ondelete="CASCADE"), primary_key=True)
    chunk_size: Mapped[int] = mapped_column(Integer, default=800)
    chunk_overlap: Mapped[int] = mapped_column(Integer, default=100)
    top_k: Mapped[int] = mapped_column(Integer, default=6)
    prompt_template: Mapped[str] = mapped_column(Text, default="default_v1")
    temperature: Mapped[Numeric] = mapped_column(Numeric, default=0.2)
    retrieve_graph: Mapped[bool] = mapped_column(Boolean, default=False)

    bot: Mapped[RagBot] = relationship("RagBot", back_populates="config")
