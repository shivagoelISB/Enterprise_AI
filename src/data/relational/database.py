"""SQLAlchemy engine and session factory."""

import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, DeclarativeBase

DATABASE_URL = os.getenv("DATABASE_URL") or (
    "postgresql://aiuser:{password}@{host}:5432/enterprise_ai".format(
        password=os.getenv("POSTGRES_PASSWORD", "devpassword"),
        host="localhost",
    )
)

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    pool_size=20,
    max_overflow=10,
    pool_recycle=3600,
)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


class Base(DeclarativeBase):
    pass


def get_db():
    """Yield a database session (use as a context manager or FastAPI dependency)."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
