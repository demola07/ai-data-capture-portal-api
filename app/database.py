from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from .config import settings

engine = create_engine(
    settings.database_url,
    # Per worker process. The server's DATABASE_URL goes through Neon's connection pooler.
    pool_size=10,
    max_overflow=10,
    pool_timeout=30,
    pool_recycle=300,  # Neon closes idle connections; recycle before it does
    pool_pre_ping=True,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
