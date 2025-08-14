import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

raw_url = os.getenv("DATABASE_URL", "postgresql://rag:rag@localhost:5433/rag")
if raw_url.startswith("postgresql://") and "+" not in raw_url.split("://", 1)[1].split(":", 1)[0]:
    # Force psycopg3 driver if not explicitly specified
    DATABASE_URL = raw_url.replace("postgresql://", "postgresql+psycopg://", 1)
else:
    DATABASE_URL = raw_url

engine = create_engine(DATABASE_URL, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base = declarative_base()
