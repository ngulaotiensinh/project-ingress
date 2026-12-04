import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from dotenv import load_dotenv

load_dotenv()

# Default to local Podman/Docker Postgres if not set
DATABASE_URL = os.environ.get(
    "DB_URL", # Changed from SQL_CONNECTION_STRING to match .env
    "sqlite:///./tasks.db" 
)

connect_args = {}
if DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+pg8000://")

if "sqlite" in DATABASE_URL:
    connect_args = {"check_same_thread": False}

engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db_session():
    """
    Create a fresh, isolated DB session.
    Caller is responsible for closing it in a finally block.
    """
    return SessionLocal()
